#!/usr/bin/env python3
"""Custom access token hook of the Supabase Auth: plan, apply, verify or disable.

The hook (private.access_token_hook) sets `aud` to the app's address for OAuth clients listed in
private.oauth_client_audience. Every other token keeps the Supabase default.

  python3 ops/deploy/configure_auth_hook.py plan    --project-ref REF
  python3 ops/deploy/configure_auth_hook.py apply   --project-ref REF
  python3 ops/deploy/configure_auth_hook.py verify  --project-ref REF
  python3 ops/deploy/configure_auth_hook.py disable --project-ref REF   (emergency: sign-in without the hook)

Reads SUPABASE_ACCESS_TOKEN.
"""
import argparse
import json
import os
from pathlib import Path
import tomllib

try:
    from ops.deploy.supabase_api import ConfigError, check_ref, check_token, project_api, request_json
except ImportError:  # run as python3 ops/deploy/configure_auth_hook.py
    from supabase_api import ConfigError, check_ref, check_token, project_api, request_json

CONFIG = Path(__file__).resolve().parents[2] / "supabase" / "config.toml"
ENABLED = "hook_custom_access_token_enabled"
URI = "hook_custom_access_token_uri"
HOOK_URI = "pg-functions://postgres/private/access_token_hook"
HOOK_CHECK = """
select exists (
  select 1
  from pg_catalog.pg_proc p
  join pg_catalog.pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'private'
    and p.proname = 'access_token_hook'
    and p.pronargs = 1
    and p.proargtypes[0] = 'pg_catalog.jsonb'::pg_catalog.regtype
    and p.prorettype = 'pg_catalog.jsonb'::pg_catalog.regtype
    and p.prosecdef
    and p.proconfig @> array['search_path=""']
    and pg_catalog.has_schema_privilege('supabase_auth_admin', n.oid, 'USAGE')
    and pg_catalog.has_function_privilege('supabase_auth_admin', p.oid, 'EXECUTE')
    and not pg_catalog.has_function_privilege('anon', p.oid, 'EXECUTE')
    and not pg_catalog.has_function_privilege('authenticated', p.oid, 'EXECUTE')
    and not pg_catalog.has_function_privilege('service_role', p.oid, 'EXECUTE')
) as ready;
"""


def read_hook_state(config):
    """(enabled, uri) as the hosted Auth reports them."""
    if not isinstance(config, dict) or not {ENABLED, URI} <= config.keys():
        raise ConfigError("Management API did not return the expected Auth hook fields.")
    enabled, uri = config[ENABLED], config[URI]
    if enabled is not None and type(enabled) is not bool:
        raise ConfigError("Management API returned an invalid Auth hook state.")
    return enabled is True, uri or None


def check_database(base, token):
    result = request_json(f"{base}/database/query/read-only", method="POST", token=token,
                          data={"query": HOOK_CHECK, "disable_statement_timeout": False})
    if (not isinstance(result, list) or len(result) != 1 or
            not isinstance(result[0], dict) or result[0].get("ready") is not True):
        raise ConfigError("The database does not have private.access_token_hook with the expected privileges.")


def verify_discovery(project_url):
    issuer = f"{project_url}/auth/v1"
    jwks_url = f"{issuer}/.well-known/jwks.json"
    oidc = request_json(f"{issuer}/.well-known/openid-configuration")
    if not isinstance(oidc, dict) or oidc.get("issuer") != issuer or oidc.get("jwks_uri") != jwks_url:
        raise ConfigError("OIDC discovery does not advertise the expected issuer and JWKS URL.")
    jwks = request_json(jwks_url)
    keys = jwks.get("keys") if isinstance(jwks, dict) else None
    if not isinstance(keys, list) or not any(
        isinstance(key, dict) and key.get("kid") and key.get("use", "sig") == "sig" and (
            (key.get("kty") == "EC" and key.get("crv") == "P-256" and key.get("x") and key.get("y"))
            or (key.get("kty") == "RSA" and key.get("n") and key.get("e"))
        )
        for key in keys
    ):
        raise ConfigError("Auth JWKS does not advertise an asymmetric signing key.")


def repository_auth():
    with CONFIG.open("rb") as source:
        auth = tomllib.load(source)["auth"]
    hook = auth["hook"]["custom_access_token"]
    if hook.get("enabled") is not True or hook.get("uri") != HOOK_URI:
        raise ConfigError("supabase/config.toml does not declare private.access_token_hook.")
    return auth


def configure(args, token):
    ref = check_ref(args.project_ref)
    check_token(token)
    auth = repository_auth()
    base = project_api(ref)
    url = f"{base}/config/auth"
    current = request_json(url, token=token)
    enabled, uri = read_hook_state(current)
    wanted = {ENABLED: True, URI: HOOK_URI}

    if args.mode == "plan":
        patch = {} if (enabled and uri == HOOK_URI) else wanted
        print(json.dumps({"project_ref": ref, "enabled": enabled, "uri": uri, "patch": patch}, indent=2))
        return

    if args.mode == "verify":
        oauth = auth["oauth_server"]
        if not (enabled and uri == HOOK_URI):
            raise ConfigError("The hosted Auth does not call private.access_token_hook.")
        if (current.get("oauth_server_enabled") is not oauth["enabled"]
                or current.get("oauth_server_allow_dynamic_registration") is not oauth["allow_dynamic_registration"]
                or current.get("oauth_server_authorization_path") != oauth["authorization_url_path"]):
            raise ConfigError("Hosted OAuth server settings differ from supabase/config.toml.")
        check_database(base, token)
        verify_discovery(f"https://{ref}.supabase.co")
        print("Token hook, database privileges, OAuth server, OIDC and JWKS verified.")
        return

    if args.mode == "disable":
        if not enabled:
            print("Token hook already disabled.")
            return
        request_json(url, method="PATCH", token=token, data={ENABLED: False})
        if read_hook_state(request_json(url, token=token))[0]:
            raise ConfigError("Auth hook readback did not match the requested state.")
        print("Token hook disabled.")
        return

    check_database(base, token)
    if enabled and uri == HOOK_URI:
        print("Token hook already set.")
        return
    request_json(url, method="PATCH", token=token, data=wanted)
    if read_hook_state(request_json(url, token=token)) != (True, HOOK_URI):
        raise ConfigError("Auth hook readback did not match the requested state.")
    print("Token hook set to private.access_token_hook.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("plan", "apply", "verify", "disable"))
    parser.add_argument("--project-ref", required=True, help="Supabase project ref to target explicitly")
    args = parser.parse_args()
    try:
        configure(args, os.environ.get("SUPABASE_ACCESS_TOKEN"))
    except ConfigError as error:
        parser.exit(1, f"{error}\n")
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        parser.exit(1, "Unable to read the repository Auth configuration.\n")


if __name__ == "__main__":
    main()
