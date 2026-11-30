#!/usr/bin/env python3
"""Bootstrap the owner's workspace and the MCP access for the OAuth apps.

  python3 ops/deploy/bootstrap_access.py [--email you@example.com] [--workspace NAME --slug SLUG]
                                      [--wait SECONDS] [--project-ref REF]

Run it on your own computer (go-live step 5/5 runs it for you). It is idempotent: run it again to
add an app or to renew the grants, which last 89 days.

1. Makes the OAuth apps match ops/deploy/config/oauth-clients.json (ops/deploy/oauth_clients.py).
2. Opens a short-lived session as the account owner: a sign-in link generated through the Auth admin
   API is exchanged immediately for a session. No email is sent. The session stays in memory and is
   signed out at the end.
3. Uses the public Data API with that session and the publishable key, the same channel as the
   Registry app: workspace_create (or reuse of your workspace), the platform procedures from
   registry/process-kinds (ops/deploy/platform_procedures.py) and oauth_grant_issue per app.
   A grant needs your consent to the app first, so the script waits while you connect the app.

Reads SUPABASE_ACCESS_TOKEN (asked for, hidden, when missing). Nothing is stored or printed except
the workspace, the MCP URL and the client IDs, which are not secret.
"""
import argparse
from argparse import Namespace
from datetime import datetime, timedelta, timezone
import getpass
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, build_opener

try:
    from ops.deploy import oauth_clients, platform_procedures
    from ops.deploy.configure_mcp_auth import ConfigError, NoRedirect
except ImportError:  # run as python3 ops/deploy/bootstrap_access.py
    import oauth_clients
    import platform_procedures
    from configure_mcp_auth import ConfigError, NoRedirect

SETTINGS = Path(__file__).resolve().parent / "config" / "production.env"
READS = ["search_entities", "get_entity", "traverse", "resource_predicates", "resource_template", "get_context",
         "list_templates", "get_template", "list_predicates", "get_dashboard", "run_path_report",
         "list_saved_views", "get_entity_history"]
WRITES = ["create_entity", "update_entity", "archive_entity", "create_relation", "update_relation", "delete_relation"]
GRANT_DAYS = 89  # the database accepts at most 90
POLL_SECONDS = 5
HOW_TO = {
    "Claude": "Claude: Settings > Connectors > Add custom connector. Paste the MCP URL, open Advanced settings and "
              "paste the OAuth Client ID (leave the secret empty). Sign in and approve.",
    "ChatGPT": "ChatGPT: Settings > Apps & Connectors > Advanced > Developer mode, then Create. Paste the MCP URL, "
               "choose OAuth and paste the Client ID (no secret). Sign in and approve.",
}


class ApiError(ConfigError):
    def __init__(self, what, status, message):
        self.status, self.message = status, message
        super().__init__(f"{what} returned HTTP {status}{': ' + message if message else ''}.")


def request(url, headers, method="GET", data=None, what="request"):
    headers = {"Accept": "application/json", **headers}
    body = None
    if data is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(data).encode()
    try:
        with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers, method=method), timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except HTTPError as error:
        with error:
            try:
                detail = json.loads(error.read() or b"{}")
            except ValueError:
                detail = {}
        message = next((detail[k] for k in ("message", "msg", "error_description", "error")
                        if isinstance(detail, dict) and isinstance(detail.get(k), str)), "")
        raise ApiError(what, error.code, message[:200]) from None
    except (OSError, ValueError):
        raise ConfigError(f"{what} did not return a valid response.") from None


def setting(name):
    for line in SETTINGS.read_text().splitlines():
        key, _, value = line.partition("=")
        if key.strip() == name:
            return value.strip()
    return ""


class Owner:
    """The account owner's session on the public Auth and Data APIs."""

    def __init__(self, ref, publishable, secret, email):
        self.base, self.publishable = f"https://{ref}.supabase.co", publishable
        admin = {"apikey": secret, "Authorization": f"Bearer {secret}"}
        try:
            link = request(f"{self.base}/auth/v1/admin/generate_link", admin, "POST",
                           {"type": "magiclink", "email": email}, what="Auth admin sign-in link")
        except ApiError as error:
            if error.status in (400, 404, 422):
                raise ConfigError(f"No confirmed account for {email}. Sign up on the Identity first.") from None
            raise
        token_hash = (link or {}).get("hashed_token") or ((link or {}).get("properties") or {}).get("hashed_token")
        if not token_hash:
            raise ConfigError("Auth did not return a sign-in link.")
        session = request(f"{self.base}/auth/v1/verify", {"apikey": publishable}, "POST",
                          {"type": "magiclink", "token_hash": token_hash}, what="Auth sign-in")
        self.access = (session or {}).get("access_token")
        self.user_id = ((session or {}).get("user") or {}).get("id")
        if not self.access or not self.user_id:
            raise ConfigError("Auth did not return a session.")

    def headers(self):
        return {"apikey": self.publishable, "Authorization": f"Bearer {self.access}"}

    def get(self, path):
        return request(f"{self.base}/rest/v1/{path}", self.headers(), what=path.split("?")[0] + " read")

    def rpc(self, name, args):
        return request(f"{self.base}/rest/v1/rpc/{name}", self.headers(), "POST", args, what=f"{name}")

    def workspaces(self):
        rows = request(f"{self.base}/rest/v1/workspace_member?select=role,workspace(id,name,slug)"
                       f"&user_id=eq.{quote(self.user_id)}", self.headers(), what="workspace list")
        return [{"role": r["role"], **r["workspace"]} for r in rows or [] if isinstance(r.get("workspace"), dict)]

    def sign_out(self):
        try:
            request(f"{self.base}/auth/v1/logout?scope=local", self.headers(), "POST", {}, what="sign out")
        except ConfigError:
            pass  # the access token expires on its own within the hour


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workspace"


def choose_workspace(owner, name, slug, ask):
    mine = owner.workspaces()
    if slug:
        for w in mine:
            if w["slug"] == slug:
                return w, "existing"
    elif len(mine) == 1:
        return mine[0], "existing"
    elif len(mine) > 1:
        raise ConfigError("You have several workspaces; choose one with --slug: " + ", ".join(w["slug"] for w in mine))
    name = name or ask("Workspace name", "mini")
    slug = slug or slugify(name)
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug):
        raise ConfigError("The slug may use only lowercase letters, digits and single hyphens.")
    try:
        created = owner.rpc("workspace_create", {"p_name": name, "p_slug": slug})
    except ApiError as error:
        if "duplicate" in error.message or error.status == 409:
            raise ConfigError(f"The slug {slug} is taken by another workspace; pass another with --slug.") from None
        raise
    return {"role": "owner", **created}, "created"


def issue_grants(owner, workspace, apps, wait, clock=time.monotonic, sleep=time.sleep, say=print):
    operations = READS + ([] if workspace["role"] == "viewer" else WRITES)
    pending, granted, deadline, told = dict(apps), {}, clock() + wait, False
    while pending:
        for name, client_id in list(pending.items()):
            expires = (datetime.now(timezone.utc) + timedelta(days=GRANT_DAYS)).isoformat()
            try:
                grant = owner.rpc("oauth_grant_issue", {"p_workspace_id": workspace["id"], "p_client_id": client_id,
                                                        "p_operations": operations, "p_expires_at": expires})
            except ApiError as error:
                if error.message != "NOT_FOUND":  # NOT_FOUND here means: no consent to this app yet
                    raise
                continue
            granted[name] = (grant or {}).get("expires_at", expires)
            del pending[name]
            say(f"  {name}: access granted until {granted[name][:10]}.")
        if not pending or clock() >= deadline:
            break
        if not told:
            say("  Waiting for you to connect and approve: " + ", ".join(pending) + " (Ctrl-C to stop waiting).")
            told = True
        try:
            sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            break
    return granted, sorted(pending)


def main(argv=None, env=os.environ, ask=None, secret_input=getpass.getpass):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project-ref", default=setting("SUPABASE_PROJECT_REF"))
    parser.add_argument("--email")
    parser.add_argument("--workspace", help="name for a new workspace (default: mini)")
    parser.add_argument("--slug", help="slug of the workspace to use or create")
    parser.add_argument("--wait", type=int, default=600, help="seconds to wait for app consent (default 600)")
    args = parser.parse_args(argv)

    def prompt(label, default=""):
        answer = input(f"  {label}{f' [{default}]' if default else ''}: ").strip()
        return answer or default
    ask = ask or prompt

    try:
        publishable = setting("SUPABASE_PUBLISHABLE_KEY")
        if not re.fullmatch(r"[a-z0-9]{20}", args.project_ref or ""):
            raise ConfigError("Use the 20-character Supabase project ref (SUPABASE_PROJECT_REF in ops/deploy/config/production.env).")
        if not publishable.startswith("sb_publishable_"):
            raise ConfigError("ops/deploy/config/production.env needs SUPABASE_PUBLISHABLE_KEY.")
        token = env.get("SUPABASE_ACCESS_TOKEN") or secret_input("  Supabase access token (hidden): ").strip()
        email = (args.email or ask("Your account email")).strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ConfigError("Enter the email of your account on the Identity.")

        print("== OAuth apps")
        rows = oauth_clients.sync(Namespace(mode="apply", project_ref=args.project_ref), token)
        apps = {name: client_id for name, _, client_id, _ in rows}
        secret = oauth_clients.secret_key(args.project_ref, token)
        owner = Owner(args.project_ref, publishable, secret, email)
        del secret
        try:
            print("\n== Workspace")
            workspace, how = choose_workspace(owner, args.workspace, args.slug, ask)
            print(f"  {workspace['name']} ({workspace['slug']}): {how}, you are {workspace['role']}.")

            print("\n== Platform procedures (registry/process-kinds)")
            if workspace["role"] in ("owner", "admin"):
                for key, status in platform_procedures.install(owner, workspace["id"]):
                    print(f"  {key:<20} {status}")
            else:
                print("  Skipped: only an owner or admin installs them.")

            mcp = f"https://{args.project_ref}.supabase.co/functions/v1/mcp"
            print(f"\n== MCP access\n  MCP URL: {mcp}")
            for name, client_id in apps.items():
                print(f"  {name} Client ID: {client_id}")
                if name in HOW_TO:
                    print(f"    {HOW_TO[name]}")
            granted, pending = issue_grants(owner, workspace, apps, max(args.wait, 0))
        finally:
            owner.sign_out()

        print("\n== Done")
        if granted:
            print("  Now disconnect and connect again (or reconnect) in " + " and ".join(granted)
                  + ": the token from the first connection was issued before the grant.")
        if pending:
            print("  Not approved yet: " + ", ".join(pending)
                  + ". Connect the app, then run this again: python3 ops/deploy/bootstrap_access.py")
        print("  Grants last 89 days; run this again to renew them.")
        return 0 if not pending else 3
    except ConfigError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
