"""Shared HTTP access to the Supabase Management API and the project's Auth admin API.

Errors never include response bodies (Auth config and API errors may hold secrets), and
redirects are never followed with a bearer token.
"""
import json
import re
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

MANAGEMENT = "https://api.supabase.com/v1"


class ConfigError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(url, *, method="GET", token=None, headers=None, data=None, what=None):
    """Send one request and return the decoded JSON body (None when the body is empty)."""
    sent = {"Accept": "application/json", **(headers or {})}
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    body = None
    if data is not None:
        sent["Content-Type"] = "application/json"
        body = json.dumps(data).encode()
    label = what or f"{method} {url}"
    attempts = 2 if method == "GET" else 1  # a read is retried once after a network failure
    for attempt in range(1, attempts + 1):
        try:
            with build_opener(NoRedirect()).open(Request(url, data=body, headers=sent, method=method), timeout=30) as response:
                raw = response.read()
            return json.loads(raw) if raw else None
        except HTTPError as error:
            with error:
                raise ConfigError(f"{label} returned HTTP {error.code}.") from None
        except OSError as error:
            if attempt < attempts:
                time.sleep(2)
                continue
            raise ConfigError(f"{label} failed ({type(error).__name__}).") from None
        except ValueError:
            raise ConfigError(f"{label} did not return valid JSON.") from None


def check_ref(ref):
    if not isinstance(ref, str) or not re.fullmatch(r"[a-z0-9]{20}", ref):
        raise ConfigError("Use the explicit 20-character Supabase project ref.")
    return ref


def check_token(token):
    if not token or not token.isascii() or any(ch.isspace() or not ch.isprintable() for ch in token):
        raise ConfigError("Set SUPABASE_ACCESS_TOKEN in the process environment.")
    return token


def project_api(ref):
    return f"{MANAGEMENT}/projects/{ref}"


def secret_key(ref, token):
    """The project's secret API key, needed by the Auth admin and Storage APIs. Kept in memory only."""
    keys = request_json(f"{project_api(ref)}/api-keys?reveal=true", token=token, what="Management API api-keys")
    for key in keys or []:
        value = key.get("api_key") if isinstance(key, dict) else None
        if key.get("type") == "secret" and isinstance(value, str) and value.startswith("sb_secret_"):
            return value
    for key in keys or []:  # projects without the new keys: the legacy service_role JWT
        if isinstance(key, dict) and key.get("name") == "service_role" and key.get("api_key"):
            return key["api_key"]
    raise ConfigError("The project has no secret API key the deploy can use.")


def key_headers(key):
    return {"apikey": key, "Authorization": f"Bearer {key}"}
