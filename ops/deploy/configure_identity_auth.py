#!/usr/bin/env python3
"""Point hosted Supabase Auth at the Identity origin: Site URL, redirect allowlist,
native OAuth server, sign-up closed (accounts only by invitation), anonymous sign-in and passkeys
(WebAuthn relying party).

  python3 ops/deploy/configure_identity_auth.py plan   --project-ref REF --identity-origin https://id.example
  python3 ops/deploy/configure_identity_auth.py apply  --project-ref REF --identity-origin https://id.example
  python3 ops/deploy/configure_identity_auth.py verify --project-ref REF --identity-origin https://id.example

Reads SUPABASE_ACCESS_TOKEN from the environment. Patches only the fields below and reads them
back. OAuth server, sign-up and anonymous sign-in values come from supabase/config.toml; the origin is
explicit because config.toml holds local development URLs.

Email (SMTP): with --smtp-sender the Auth email goes out through Cloudflare Email Sending
(smtp.mx.cloudflare.net:465, user "api_token"). The password is a Cloudflare API token with
Email Sending: Edit, read from SMTP_PASSWORD and sent only when the SMTP settings change
(or with --rotate-smtp). It is never printed or compared on readback.
"""
import argparse
import json
import os
from pathlib import Path
import re
import tomllib
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

try:
    from ops.deploy.supabase_api import ConfigError, NoRedirect, request_json
except ImportError:  # run as python3 ops/deploy/configure_identity_auth.py
    from supabase_api import ConfigError, NoRedirect, request_json

CONFIG = Path(__file__).resolve().parents[2] / "supabase" / "config.toml"
CALLBACK_PATH = "/auth/callback"
DISPLAY_NAME = "mini-ID"
SMTP_HOST = "smtp.mx.cloudflare.net"
SMTP_PORT = "465"
SMTP_USER = "api_token"
USER_AGENT = "mini-id-deploy-verify/1.0 (+https://github.com/dan-powerhouse/mini-iD)"


def identity_origin(value):
    parts = urlsplit(value or "")
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or parts.path not in ("", "/") or parts.query or parts.fragment or parts.port
            or parts.hostname in ("localhost", "127.0.0.1")):
        raise ConfigError("Use the permanent HTTPS Identity origin, for example https://id.example.com.")
    return f"https://{parts.hostname}"


INVITE_LINK = "{{ .SiteURL }}/auth/confirm?token_hash={{ .TokenHash }}&amp;type=invite"


def invite_email(auth):
    """Invitation email from supabase/config.toml: its link must reach /auth/confirm with the token hash."""
    template = auth.get("email", {}).get("template", {}).get("invite", {})
    path = CONFIG.parent.parent / str(template.get("content_path", ""))
    if not template.get("subject") or not path.is_file():
        raise ConfigError("supabase/config.toml must declare the invitation email (auth.email.template.invite).")
    content = path.read_text(encoding="utf-8")
    if INVITE_LINK not in content:
        raise ConfigError("The invitation email must link to /auth/confirm with the token hash.")
    return {"mailer_subjects_invite": template["subject"], "mailer_templates_invite_content": content}


def desired_settings(origin, passkeys, smtp_sender=None, smtp_name=DISPLAY_NAME):
    with CONFIG.open("rb") as source:
        auth = tomllib.load(source)["auth"]
    oauth = auth["oauth_server"]
    if oauth.get("allow_dynamic_registration") is not False or auth.get("enable_anonymous_sign_ins") is not False:
        raise ConfigError("Repository Auth configuration no longer disables dynamic registration and anonymous sign-in.")
    if auth.get("enable_signup") is not False or auth.get("email", {}).get("enable_signup") is not False:
        raise ConfigError("Repository Auth configuration no longer closes sign-up (accounts are by invitation only).")
    settings = {
        "site_url": origin,
        "uri_allow_list": f"{origin}{CALLBACK_PATH}",
        "oauth_server_enabled": oauth["enabled"] is True,
        "oauth_server_authorization_path": oauth["authorization_url_path"],
        "oauth_server_allow_dynamic_registration": False,
        "external_anonymous_users_enabled": False,
        "disable_signup": True,
        "passkey_enabled": passkeys,
        **invite_email(auth),
    }
    if passkeys:
        settings.update({
            "webauthn_rp_id": urlsplit(origin).hostname,
            "webauthn_rp_origins": origin,
            "webauthn_rp_display_name": DISPLAY_NAME,
        })
    if smtp_sender:
        if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", smtp_sender):
            raise ConfigError("Use a plain sender address, for example no-reply@example.com.")
        settings.update({
            "smtp_admin_email": smtp_sender,
            "smtp_sender_name": smtp_name,
            "smtp_host": SMTP_HOST,
            "smtp_port": SMTP_PORT,
            "smtp_user": SMTP_USER,
        })
    return settings


def differences(current, desired):
    if not isinstance(current, dict):
        raise ConfigError("Management API did not return the Auth configuration.")
    def same(key, value):
        have = current.get(key)
        return str(have) == str(value) if key == "smtp_port" and have is not None else have == value
    return {key: value for key, value in desired.items() if not same(key, value)}


def check_identity(origin):
    """The deployed Identity answers on its origin with the hardened headers."""
    try:
        # Cloudflare's browser checks refuse the default Python-urllib agent with HTTP 403.
        request = Request(f"{origin}/login", headers={"Accept": "text/html", "User-Agent": USER_AGENT})
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            status, frame = response.status, response.headers.get("X-Frame-Options")
    except HTTPError as error:
        with error:
            status, frame = error.code, None
    except (OSError, URLError):
        raise ConfigError(f"{origin}/login is not reachable.") from None
    if status != 200 or (frame or "").upper() != "DENY":
        raise ConfigError(f"{origin}/login did not return the Identity sign-in page (HTTP {status}).")


def configure(args, token):
    if not re.fullmatch(r"[a-z0-9]{20}", args.project_ref):
        raise ConfigError("Use the explicit 20-character Supabase project ref.")
    if not token or not token.isascii() or any(not ch.isprintable() or ch.isspace() for ch in token):
        raise ConfigError("Set SUPABASE_ACCESS_TOKEN in the process environment.")
    origin = identity_origin(args.identity_origin)
    smtp_sender = getattr(args, "smtp_sender", None)
    rotate_smtp = getattr(args, "rotate_smtp", False)
    desired = desired_settings(origin, args.passkeys == "on", smtp_sender, getattr(args, "smtp_name", DISPLAY_NAME))
    url = f"https://api.supabase.com/v1/projects/{args.project_ref}/config/auth"
    current = request_json(url, token=token)
    patch = differences(current, desired)
    default_email = not current.get("smtp_host")
    smtp_changes = any(key.startswith("smtp_") for key in patch) or bool(smtp_sender and rotate_smtp)

    if args.mode == "plan":
        # Only the fields this script owns are printed; the rest of the Auth config may hold secrets.
        print(json.dumps({"project_ref": args.project_ref, "identity_origin": origin, "patch": patch,
                          "custom_smtp": not default_email}, indent=2))
        return
    if args.mode == "verify":
        if patch:
            raise ConfigError("Hosted Auth differs from the Identity settings: " + ", ".join(sorted(patch)))
        check_identity(origin)
        print(f"Auth points at {origin}; Identity sign-in page reachable.")
    else:
        if smtp_changes and args.mode == "apply":
            password = os.environ.get("SMTP_PASSWORD", "")
            if not password or any(ch.isspace() for ch in password):
                raise ConfigError("Set SMTP_PASSWORD (Cloudflare API token with Email Sending: Edit) to change SMTP.")
            patch = {**patch, "smtp_pass": password}
        if patch:
            request_json(url, method="PATCH", token=token, data=patch)
            if differences(request_json(url, token=token), desired):
                raise ConfigError("Auth configuration readback did not match the requested settings.")
            print("Auth updated: " + ", ".join(sorted(patch)))  # names only, never values
        else:
            print("Auth already points at the Identity origin.")
    if default_email and not smtp_sender:
        print("NOTE: no custom SMTP. Supabase's default email is for testing only; configure SMTP before inviting users.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("plan", "apply", "verify"))
    parser.add_argument("--project-ref", required=True)
    parser.add_argument("--identity-origin", required=True)
    parser.add_argument("--passkeys", choices=("on", "off"), default="on",
                        help="off for a provisional origin: passkeys are bound to the domain")
    parser.add_argument("--smtp-sender", help="send Auth email through Cloudflare Email Sending from this address")
    parser.add_argument("--smtp-name", default=DISPLAY_NAME, help="sender display name")
    parser.add_argument("--rotate-smtp", action="store_true", help="send SMTP_PASSWORD even if nothing else changed")
    args = parser.parse_args()
    try:
        configure(args, os.environ.get("SUPABASE_ACCESS_TOKEN"))
    except ConfigError as error:
        raise SystemExit(f"ERROR: {error}") from None


if __name__ == "__main__":
    main()
