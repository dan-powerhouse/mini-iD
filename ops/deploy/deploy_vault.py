#!/usr/bin/env python3
"""Upsert the Vault secrets used by the exchange-cleanup Cron job (see
supabase/migrations/20261126170020_native_platform.sql). Called by ops/deploy/deploy.sh.

Environment: PROJECT_REF, PROJECT_URL, EXCHANGE_CLEANUP_SECRET, SUPABASE_ACCESS_TOKEN.
The values never reach stdout or logs; HTTP errors report only the status code.
"""
import os
import re

try:
    from ops.deploy.configure_mcp_auth import ConfigError, request_json
except ImportError:  # run as python3 ops/deploy/deploy_vault.py
    from configure_mcp_auth import ConfigError, request_json


def vault_query(project_url, secret):
    # Both values are validated, so they are safe inside SQL string literals.
    if not re.fullmatch(r"https://[a-z0-9]{20}\.supabase\.co", project_url):
        raise ConfigError("PROJECT_URL must be the canonical https://<ref>.supabase.co origin.")
    if not re.fullmatch(r"[0-9a-f]{64}", secret):
        raise ConfigError("EXCHANGE_CLEANUP_SECRET must be 64 hexadecimal characters.")
    return f"""do $$ declare sid uuid; begin
 select id into sid from vault.secrets where name='project_url';
 if sid is null then perform vault.create_secret('{project_url}','project_url');
 else perform vault.update_secret(sid,'{project_url}'); end if;
 select id into sid from vault.secrets where name='exchange_cleanup_secret';
 if sid is null then perform vault.create_secret('{secret}','exchange_cleanup_secret');
 else perform vault.update_secret(sid,'{secret}'); end if;
end $$;"""


def main():
    ref = os.environ.get("PROJECT_REF", "")
    if not re.fullmatch(r"[a-z0-9]{20}", ref):
        raise SystemExit("ERROR: PROJECT_REF is not a project ref")
    try:
        query = vault_query(os.environ.get("PROJECT_URL", ""), os.environ.get("EXCHANGE_CLEANUP_SECRET", ""))
        request_json(f"https://api.supabase.com/v1/projects/{ref}/database/query", method="POST",
                     token=os.environ.get("SUPABASE_ACCESS_TOKEN"), data={"query": query})
    except ConfigError as error:
        raise SystemExit(f"ERROR: Vault update failed: {error}") from None
    print("  Vault: project_url and exchange_cleanup_secret set")


if __name__ == "__main__":
    main()
