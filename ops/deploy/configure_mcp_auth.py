#!/usr/bin/env python3
"""Apply or inspect the hosted MCP Auth hook for an explicit Supabase project."""
import argparse
import json
import os
from pathlib import Path
import re
import tomllib
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener


CONFIG = Path(__file__).resolve().parents[2] / "supabase" / "config.toml"
ENABLED = "hook_custom_access_token_enabled"
URI = "hook_custom_access_token_uri"
HOOK_URI = "pg-functions://postgres/private/mcp_access_token_hook"
HOOK_CHECK = """
select exists (
  select 1
  from pg_catalog.pg_proc p
  join pg_catalog.pg_namespace n on n.oid = p.pronamespace
  where n.nspname = 'private'
    and p.proname = 'mcp_access_token_hook'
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


class ConfigError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(url, *, method="GET", token=None, data=None):
    headers = {"Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    body = None if data is None else json.dumps(data).encode()
    try:
        request = Request(url, data=body, headers=headers, method=method)
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            return None if method == "PATCH" else json.load(response)
    except HTTPError as error:
        with error:
            # Auth config and API error bodies may contain secrets.
            raise ConfigError(f"{method} {url} returned HTTP {error.code}.") from None
    except (OSError, ValueError):
        raise ConfigError(f"{method} {url} failed to return a valid response.") from None


def read_hook_state(config):
    if not isinstance(config, dict) or not {ENABLED, URI} <= config.keys():
        raise ConfigError("Management API did not return the expected Auth hook fields.")
    enabled, uri = config[ENABLED], config[URI]
    if (enabled is not None and type(enabled) is not bool) or (enabled is True and not uri):
        raise ConfigError("Management API returned an invalid Auth hook state.")
    if uri not in (None, "", HOOK_URI):
        raise ConfigError("A different custom access token hook is configured on this project.")
    return enabled is True


def check_database(base, token):
    result = request_json(f"{base}/database/query/read-only", method="POST", token=token,
                          data={"query": HOOK_CHECK, "disable_statement_timeout": False})
    if (not isinstance(result, list) or len(result) != 1 or
            not isinstance(result[0], dict) or result[0].get("ready") is not True):
        raise ConfigError("The database preflight did not confirm the hook and its privileges.")


def verify_discovery(origin):
    issuer = f"{origin}/auth/v1"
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
    resource = f"{origin}/functions/v1/mcp"
    mcp = request_json(f"{resource}/.well-known/oauth-protected-resource")
    if not isinstance(mcp, dict) or mcp.get("resource") != resource or mcp.get("authorization_servers") != [issuer]:
        raise ConfigError("MCP discovery does not advertise the expected resource and issuer.")


def configure(args, token):
    if not re.fullmatch(r"[a-z0-9]{20}", args.project_ref):
        raise ConfigError("Use the explicit 20-character Supabase project ref.")
    if not token or not token.isascii() or any(not ch.isprintable() or ch.isspace() for ch in token):
        raise ConfigError("Set SUPABASE_ACCESS_TOKEN in the process environment.")
    with CONFIG.open("rb") as source:
        auth = tomllib.load(source)["auth"]
    hook = auth["hook"]["custom_access_token"]
    if hook.get("enabled") is not True or hook.get("uri") != HOOK_URI:
        raise ConfigError("Repository Auth hook configuration does not match the database preflight.")

    base = f"https://api.supabase.com/v1/projects/{args.project_ref}"
    url = f"{base}/config/auth"
    current = request_json(url, token=token)
    enabled = read_hook_state(current)
    if args.mode == "plan":
        print(json.dumps({
            "project_ref": args.project_ref,
            "current_enabled": enabled,
            "patch": {} if enabled else {ENABLED: True, URI: HOOK_URI},
        }, indent=2))
        return

    if args.mode == "verify":
        oauth = auth["oauth_server"]
        if (not enabled or current.get("oauth_server_enabled") is not oauth["enabled"]
                or current.get("oauth_server_allow_dynamic_registration") is not oauth["allow_dynamic_registration"]
                or current.get("oauth_server_authorization_path") != oauth["authorization_url_path"]):
            raise ConfigError("Hosted hook or native OAuth settings differ from the repository configuration.")
        check_database(base, token)
        verify_discovery(f"https://{args.project_ref}.supabase.co")
        print("Hosted hook, database privileges, OIDC, JWKS and MCP discovery verified.")
        return

    desired = args.mode == "apply"
    if desired:
        check_database(base, token)
    if enabled == desired:
        print("MCP Auth hook already enabled." if desired else "MCP Auth hook already disabled.")
        return
    patch = {ENABLED: True, URI: HOOK_URI} if desired else {ENABLED: False}
    request_json(url, method="PATCH", token=token, data=patch)
    readback = request_json(url, token=token)
    if read_hook_state(readback) != desired:
        raise ConfigError("Auth hook readback did not match the requested state.")
    print("MCP Auth hook enabled." if desired else "MCP Auth hook disabled.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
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
