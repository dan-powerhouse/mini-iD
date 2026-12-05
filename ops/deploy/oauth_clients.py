#!/usr/bin/env python3
"""Make the hosted OAuth apps match ops/deploy/config/oauth-clients.json exactly.

  python3 ops/deploy/oauth_clients.py plan  --project-ref REF
  python3 ops/deploy/oauth_clients.py apply --project-ref REF

The file is the only source: a missing app is created, a changed one is updated, an app that is
not in the file is deleted (its consents and tokens stop working). Every app is a public client
(PKCE, token_endpoint_auth_method "none"): there is no client secret. Client IDs are not secret and
are printed (and added to the GitHub step summary). An app with `audience` gets tokens whose `aud`
is that address (private.oauth_client_audience, read by private.access_token_hook).

Reads SUPABASE_ACCESS_TOKEN. The project's secret API key, needed by the Auth admin API, is fetched
through the Management API, kept in memory only and never printed.
"""
import argparse
import json
import os
from pathlib import Path
import re

try:
    from ops.deploy.supabase_api import ConfigError, check_ref, check_token, key_headers, project_api, request_json
except ImportError:  # run as python3 ops/deploy/oauth_clients.py
    from supabase_api import ConfigError, check_ref, check_token, key_headers, project_api, request_json

CLIENTS = Path(__file__).resolve().parent / "config" / "oauth-clients.json"
AUDIENCE = re.compile(r"https://[a-z0-9.-]+(:[0-9]+)?(/[^?#'\s]*)?")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
PUBLIC = {"token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
          "response_types": ["code"]}


def call(url, headers, method="GET", data=None, what="request"):
    try:
        return request_json(url, method=method, headers=headers, data=data, what=what)
    except ConfigError as error:
        if " 404." in str(error):
            raise ConfigError(f"{error} The OAuth server is disabled: deploy the Auth settings first.") from None
        raise


def desired_clients():
    data = json.loads(CLIENTS.read_text())
    clients = data.get("clients") if isinstance(data, dict) else None
    if not isinstance(clients, list) or not clients:
        raise ConfigError("ops/deploy/config/oauth-clients.json has no clients.")
    names = set()
    for client in clients:
        name, uris = client.get("client_name"), client.get("redirect_uris")
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ConfigError("Every client needs a unique client_name.")
        if (not isinstance(uris, list) or not uris
                or not all(isinstance(u, str) and re.fullmatch(r"https://[^\s#]+", u) for u in uris)):
            raise ConfigError(f"{name}: redirect_uris must be a list of https URLs.")
        audience = client.get("audience")
        if audience is not None and (not isinstance(audience, str) or not AUDIENCE.fullmatch(audience)):
            raise ConfigError(f"{name}: audience must be the app's https URL.")
        names.add(name)
    return clients


def secret_key(ref, token):
    keys = call(f"{project_api(ref)}/api-keys?reveal=true", {"Authorization": f"Bearer {token}"},
                what="Management API api-keys")
    for key in keys or []:
        value = key.get("api_key") if isinstance(key, dict) else None
        if key.get("type") == "secret" and isinstance(value, str) and value.startswith("sb_secret_"):
            return value
    for key in keys or []:  # projects without the new keys: the legacy service_role JWT
        if isinstance(key, dict) and key.get("name") == "service_role" and key.get("api_key"):
            return key["api_key"]
    raise ConfigError("The project has no secret API key the deploy can use.")


def set_audience(ref, token, client_id, audience, name):
    if not UUID.fullmatch(str(client_id)):
        raise ConfigError(f"{name}: unexpected client id; audience not set.")
    note = name.replace("'", "''")
    query = ("insert into private.oauth_client_audience (client_id, audience, note) "
             f"values ('{client_id}'::uuid, '{audience}', '{note}') "
             "on conflict (client_id) do update set audience = excluded.audience, note = excluded.note "
             "where private.oauth_client_audience.audience is distinct from excluded.audience "
             "or private.oauth_client_audience.note is distinct from excluded.note")
    call(f"{project_api(ref)}/database/query", {"Authorization": f"Bearer {token}"},
         "POST", {"query": query}, what=f"Set the token audience of {name}")


def drop_audience(ref, token, client_id, name):
    if not UUID.fullmatch(str(client_id)):
        raise ConfigError(f"{name}: unexpected client id; audience not removed.")
    call(f"{project_api(ref)}/database/query", {"Authorization": f"Bearer {token}"}, "POST",
         {"query": f"delete from private.oauth_client_audience where client_id = '{client_id}'::uuid"},
         what=f"Remove the token audience of {name}")


def sync(args, token):
    ref = check_ref(args.project_ref)
    check_token(token)
    wanted = desired_clients()
    headers = key_headers(secret_key(ref, token))
    admin = f"https://{ref}.supabase.co/auth/v1/admin/oauth/clients"
    listed = call(f"{admin}?per_page=100", headers, what="Auth admin OAuth clients")
    existing = {c.get("client_name"): c for c in (listed or {}).get("clients", []) if isinstance(c, dict)}
    apply = args.mode == "apply"
    done = {"create": "created", "update": "updated", "delete": "deleted"}

    rows = []
    for client in wanted:
        name, uris = client["client_name"], client["redirect_uris"]
        current = existing.get(name)
        if current is None:
            action = "create"
        elif sorted(current.get("redirect_uris") or []) != sorted(uris) or current.get("token_endpoint_auth_method") != "none":
            action = "update"
        else:
            action = "unchanged"
        client_id = current.get("client_id") if current else None
        if apply and action == "create":
            created = call(admin, headers, "POST", {"client_name": name, "redirect_uris": uris, **PUBLIC},
                           what=f"Create OAuth client {name}")
            client_id = (created or {}).get("client_id")
        elif apply and action == "update":
            call(f"{admin}/{client_id}", headers, "PUT",
                 {"redirect_uris": uris, "token_endpoint_auth_method": "none"}, what=f"Update OAuth client {name}")
        if apply and client.get("audience") and client_id:
            set_audience(ref, token, client_id, client["audience"], name)
        rows.append((name, done.get(action, action) if apply else action, client_id or "(assigned on apply)",
                     ", ".join(uris) + (f" · aud {client['audience']}" if client.get("audience") else "")))

    keep = {c["client_name"] for c in wanted}
    for name, current in sorted(existing.items(), key=lambda item: str(item[0])):
        if name in keep:
            continue
        client_id = current.get("client_id")
        if apply:
            call(f"{admin}/{client_id}", headers, "DELETE", what=f"Delete OAuth client {name}")
            drop_audience(ref, token, client_id, name)
        rows.append((name, "deleted" if apply else "delete", client_id, "not in oauth-clients.json"))

    width = max([10] + [len(str(r[0])) for r in rows])
    print(f"{'App':<{width}} {'Status':<10} {'Client ID':<38} Redirect URIs")
    for row in rows:
        print(f"{row[0]:<{width}} {row[1]:<10} {row[2]:<38} {row[3]}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and apply:
        with open(summary, "a") as out:
            out.write("\n## OAuth apps\n\n| App | Status | Client ID | Redirect URIs |\n|---|---|---|---|\n")
            for name, status, client_id, uris in rows:
                out.write(f"| {name} | {status} | `{client_id}` | {uris} |\n")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("plan", "apply"))
    parser.add_argument("--project-ref", required=True)
    args = parser.parse_args()
    try:
        sync(args, os.environ.get("SUPABASE_ACCESS_TOKEN"))
    except ConfigError as error:
        raise SystemExit(f"ERROR: {error}") from None


if __name__ == "__main__":
    main()
