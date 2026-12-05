#!/usr/bin/env python3
"""Give the Identity Worker its own Supabase secret key (Worker secret SUPABASE_SECRET_KEY).

  python3 ops/deploy/identity_worker_key.py apply
  python3 ops/deploy/identity_worker_key.py verify

Settings come from ops/deploy/config/production.env (SUPABASE_PROJECT_REF, CLOUDFLARE_ACCOUNT_ID,
IDENTITY_WORKER). Reads SUPABASE_ACCESS_TOKEN and CLOUDFLARE_API_TOKEN from the environment.

apply: uses the project's secret API key named mini_identity, creating it if missing, writes it to
the Worker as SUPABASE_SECRET_KEY and checks the secret is there. verify: only checks the secret is
there. The key value is never printed (in GitHub Actions it is also masked).
"""
import argparse
import os
from pathlib import Path
import re

try:
    from ops.deploy.supabase_api import ConfigError, check_ref, check_token, project_api, request_json
except ImportError:  # run as python3 ops/deploy/identity_worker_key.py
    from supabase_api import ConfigError, check_ref, check_token, project_api, request_json

SETTINGS = Path(__file__).resolve().parent / "config" / "production.env"
KEY_NAME = "mini_identity"
KEY_DESCRIPTION = "mini-ID Identity Worker (/admin): invitations, blocking and deleting accounts"
SECRET_NAME = "SUPABASE_SECRET_KEY"
CLOUDFLARE = "https://api.cloudflare.com/client/v4"


def settings(path=SETTINGS):
    """KEY=VALUE lines of the committed settings file, read as data."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def identity_key(ref, token):
    """The secret key named mini_identity, created on first use. Kept in memory only."""
    url = f"{project_api(ref)}/api-keys?reveal=true"
    for key in request_json(url, token=token, what="Supabase api-keys") or []:
        if isinstance(key, dict) and key.get("type") == "secret" and key.get("name") == KEY_NAME:
            value = key.get("api_key")
            if isinstance(value, str) and value.startswith("sb_secret_"):
                return value, False
            raise ConfigError(f"The secret key {KEY_NAME} exists but its value could not be read.")
    created = request_json(url, method="POST", token=token, what="Supabase create api-key",
                           data={"type": "secret", "name": KEY_NAME, "description": KEY_DESCRIPTION})
    value = created.get("api_key") if isinstance(created, dict) else None
    if not isinstance(value, str) or not value.startswith("sb_secret_"):
        raise ConfigError(f"Supabase did not return the new secret key {KEY_NAME}.")
    return value, True


def cloudflare(method, path, token, data=None):
    try:
        return request_json(f"{CLOUDFLARE}{path}", method=method, token=token, data=data, what=f"Cloudflare {method} Worker secrets")
    except ConfigError as error:
        if "HTTP 401" in str(error) or "HTTP 403" in str(error):
            raise ConfigError(f"{error} CLOUDFLARE_API_TOKEN needs the permission Workers Scripts: Edit on this account.") from None
        raise


def worker_secret_names(account, worker, token):
    body = cloudflare("GET", f"/accounts/{account}/workers/scripts/{worker}/secrets", token)
    return {s.get("name") for s in (body or {}).get("result") or [] if isinstance(s, dict)}


def run(mode, env, values):
    ref = check_ref(values.get("SUPABASE_PROJECT_REF"))
    account = values.get("CLOUDFLARE_ACCOUNT_ID", "")
    worker = values.get("IDENTITY_WORKER", "")
    if not re.fullmatch(r"[0-9a-f]{32}", account) or not re.fullmatch(r"[a-z0-9-]{1,63}", worker):
        raise ConfigError("Set CLOUDFLARE_ACCOUNT_ID and IDENTITY_WORKER in ops/deploy/config/production.env.")
    cf_token = env.get("CLOUDFLARE_API_TOKEN", "")
    if not cf_token or any(ch.isspace() or not ch.isprintable() for ch in cf_token):
        raise ConfigError("Set CLOUDFLARE_API_TOKEN in the process environment.")

    if mode == "apply":
        key, created = identity_key(ref, check_token(env.get("SUPABASE_ACCESS_TOKEN")))
        if env.get("GITHUB_ACTIONS") == "true":
            print(f"::add-mask::{key}")
        cloudflare("PUT", f"/accounts/{account}/workers/scripts/{worker}/secrets", cf_token,
                   data={"name": SECRET_NAME, "text": key, "type": "secret_text"})
        print(f"Secret key {KEY_NAME} {'created' if created else 'reused'} and written to {worker} as {SECRET_NAME}.")

    if SECRET_NAME not in worker_secret_names(account, worker, cf_token):
        raise ConfigError(f"The Worker {worker} has no secret {SECRET_NAME}. Run the 'Worker key' workflow.")
    print(f"{worker} has {SECRET_NAME}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("apply", "verify"))
    args = parser.parse_args()
    try:
        run(args.mode, os.environ, settings())
    except ConfigError as error:
        raise SystemExit(f"ERROR: {error}") from None


if __name__ == "__main__":
    main()
