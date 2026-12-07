#!/usr/bin/env python3
"""Shared secret of the notices from mini-ID to the Powerhouse Lab (migration lab_eventos).

  python3 ops/deploy/lab_hook_secret.py apply
  python3 ops/deploy/lab_hook_secret.py verify

Settings come from ops/deploy/config/production.env (SUPABASE_PROJECT_REF, CLOUDFLARE_ACCOUNT_ID,
LAB_WORKER). Reads SUPABASE_ACCESS_TOKEN and CLOUDFLARE_API_TOKEN from the environment.

apply: makes a new random secret, writes it to the Lab Worker as MINI_ID_HOOK_SECRET and then to the
Supabase Vault as lab_hook_secret (the database sends notices only while Vault has it), and checks
both. Running it again rotates the secret. verify: only checks both are there. The value is never
printed (in GitHub Actions it is also masked).
"""
import argparse
import os
import re
import secrets

try:
    from ops.deploy.identity_worker_key import cloudflare, settings
    from ops.deploy.supabase_api import ConfigError, check_ref, check_token, project_api, request_json
except ImportError:  # run as python3 ops/deploy/lab_hook_secret.py
    from identity_worker_key import cloudflare, settings
    from supabase_api import ConfigError, check_ref, check_token, project_api, request_json

VAULT_NAME = "lab_hook_secret"
WORKER_SECRET = "MINI_ID_HOOK_SECRET"
VAULT_NOTE = "Powerhouse Lab notices (POST /hooks/mini-id); same value as the Lab Worker secret MINI_ID_HOOK_SECRET"


def sql(ref, token, query):
    return request_json(f"{project_api(ref)}/database/query", method="POST", token=token,
                        what="Supabase database query", data={"query": query})


def run(mode, env, values):
    ref = check_ref(values.get("SUPABASE_PROJECT_REF"))
    account = values.get("CLOUDFLARE_ACCOUNT_ID", "")
    worker = values.get("LAB_WORKER", "")
    if not re.fullmatch(r"[0-9a-f]{32}", account) or not re.fullmatch(r"[a-z0-9-]{1,63}", worker):
        raise ConfigError("Set CLOUDFLARE_ACCOUNT_ID and LAB_WORKER in ops/deploy/config/production.env.")
    cf_token = env.get("CLOUDFLARE_API_TOKEN", "")
    if not cf_token or any(ch.isspace() or not ch.isprintable() for ch in cf_token):
        raise ConfigError("Set CLOUDFLARE_API_TOKEN in the process environment.")
    sb_token = check_token(env.get("SUPABASE_ACCESS_TOKEN"))
    secrets_path = f"/accounts/{account}/workers/scripts/{worker}/secrets"

    if mode == "apply":
        value = secrets.token_urlsafe(48)  # only [A-Za-z0-9_-]: safe inside a SQL string literal
        if env.get("GITHUB_ACTIONS") == "true":
            print(f"::add-mask::{value}")
        cloudflare("PUT", secrets_path, cf_token, data={"name": WORKER_SECRET, "text": value, "type": "secret_text"})
        # vault.update_secret returns void and vault.create_secret a uuid: one PL/pgSQL block, not a CASE.
        sql(ref, sb_token,
            "do $$ declare existing uuid; begin "
            f"select id into existing from vault.secrets where name = '{VAULT_NAME}'; "
            f"if existing is null then perform vault.create_secret('{value}', '{VAULT_NAME}', '{VAULT_NOTE}'); "
            f"else perform vault.update_secret(existing, '{value}'); end if; end $$")
        print(f"New secret written to {worker} as {WORKER_SECRET} and to the Supabase Vault as {VAULT_NAME}.")

    names = {s.get("name") for s in (cloudflare("GET", secrets_path, cf_token) or {}).get("result") or [] if isinstance(s, dict)}
    if WORKER_SECRET not in names:
        raise ConfigError(f"The Worker {worker} has no secret {WORKER_SECRET}. Run the 'Lab hook secret' workflow.")
    rows = sql(ref, sb_token, f"select count(*) as n from vault.secrets where name = '{VAULT_NAME}'") or []
    if not rows or int(rows[0].get("n", 0)) != 1:
        raise ConfigError(f"The Supabase Vault has no {VAULT_NAME}. Run the 'Lab hook secret' workflow.")
    print(f"{worker} has {WORKER_SECRET} and the Vault has {VAULT_NAME}.")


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
