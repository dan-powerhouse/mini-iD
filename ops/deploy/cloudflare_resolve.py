#!/usr/bin/env python3
"""Find the Cloudflare account and the Identity's workers.dev origin from the API token.
If the account has no workers.dev subdomain yet, create one (mini-system, or mini-system-<hex>).

Reads CLOUDFLARE_API_TOKEN (and optionally CLOUDFLARE_ACCOUNT_ID) from the environment and prints
  CLOUDFLARE_ACCOUNT_ID=<32 hex>
  IDENTITY_ORIGIN=https://<worker>.<subdomain>.workers.dev
Neither value is secret. Errors never include the token or raw API bodies.
"""
import json
import os
import secrets
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.request import Request, build_opener

try:
    from ops.deploy.configure_mcp_auth import ConfigError, NoRedirect
except ImportError:  # run as python3 ops/deploy/cloudflare_resolve.py
    from configure_mcp_auth import ConfigError, NoRedirect

API = "https://api.cloudflare.com/client/v4"
WRANGLER = Path(__file__).resolve().parents[2] / "apps" / "identity" / "wrangler.jsonc"


class NotFound(ConfigError):
    pass


def cloudflare(path, token, method="GET", data=None):
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    body = None if data is None else json.dumps(data).encode()
    request = Request(f"{API}{path}", data=body, headers=headers, method=method)
    try:
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            body = json.load(response)
    except HTTPError as error:
        with error:
            if error.code == 404:
                raise NotFound(f"Cloudflare API {path.split('?')[0]} found nothing.") from None
            hint = " Check that the token is valid and uses the Edit Cloudflare Workers permissions." if error.code in (401, 403) else ""
            raise ConfigError(f"Cloudflare API {path.split('?')[0]} returned HTTP {error.code}.{hint}") from None
    except (OSError, ValueError):
        raise ConfigError(f"Cloudflare API {path.split('?')[0]} did not return a valid response.") from None
    if not isinstance(body, dict) or body.get("success") is not True:
        raise ConfigError(f"Cloudflare API {path.split('?')[0]} reported an error.")
    return body.get("result")


def worker_name():
    text = re.sub(r"^\s*//.*$", "", WRANGLER.read_text(), flags=re.M)
    name = json.loads(text).get("name", "")
    if not re.fullmatch(r"[a-z0-9-]+", name):
        raise ConfigError("apps/identity/wrangler.jsonc has no valid Worker name.")
    return name


def resolve(token, account_id=None):
    if not token or not token.isascii() or any(ch.isspace() or not ch.isprintable() for ch in token):
        raise ConfigError("Set CLOUDFLARE_API_TOKEN in the environment.")
    if account_id:
        if not re.fullmatch(r"[0-9a-f]{32}", account_id):
            raise ConfigError("CLOUDFLARE_ACCOUNT_ID must be 32 hexadecimal characters.")
    else:
        accounts = cloudflare("/accounts?per_page=50", token)
        ids = [a.get("id") for a in accounts or [] if isinstance(a, dict) and re.fullmatch(r"[0-9a-f]{32}", str(a.get("id")))]
        if len(ids) != 1:
            raise ConfigError(f"The token reaches {len(ids)} Cloudflare accounts; set CLOUDFLARE_ACCOUNT_ID in ops/deploy/config/production.env.")
        account_id = ids[0]
    return account_id, f"https://{worker_name()}.{workers_subdomain(account_id, token)}.workers.dev"


def valid_subdomain(result):
    name = result.get("subdomain") if isinstance(result, dict) else None
    return name if name and re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", name) else None


def workers_subdomain(account_id, token):
    path = f"/accounts/{account_id}/workers/subdomain"
    try:
        existing = valid_subdomain(cloudflare(path, token))
    except NotFound:
        existing = None
    if existing:
        return existing
    # New accounts: claim a workers.dev subdomain once (it becomes part of the Identity address).
    for name in ("mini-system", f"mini-system-{secrets.token_hex(3)}"):
        try:
            return valid_subdomain(cloudflare(path, token, method="PUT", data={"subdomain": name})) or name
        except ConfigError:
            continue
    raise ConfigError("Could not create a workers.dev subdomain: open Workers & Pages in the Cloudflare "
                      "dashboard once to create it, then run again.")


def main():
    try:
        account_id, origin = resolve(os.environ.get("CLOUDFLARE_API_TOKEN"), os.environ.get("CLOUDFLARE_ACCOUNT_ID") or None)
    except ConfigError as error:
        raise SystemExit(f"ERROR: {error}") from None
    sys.stdout.write(f"CLOUDFLARE_ACCOUNT_ID={account_id}\nIDENTITY_ORIGIN={origin}\n")


if __name__ == "__main__":
    main()
