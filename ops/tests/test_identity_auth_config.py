from argparse import Namespace
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
from threading import Thread
import unittest
from unittest.mock import patch

from ops.deploy import configure_identity_auth as identity
from ops.deploy.supabase_api import ConfigError


REF = "testprojectreference"
ORIGIN = "https://id.example.test"
CONFIG = f"https://api.supabase.com/v1/projects/{REF}/config/auth"
DESIRED = {
    "site_url": ORIGIN,
    "uri_allow_list": f"{ORIGIN}/auth/callback",
    "oauth_server_enabled": True,
    "oauth_server_authorization_path": "/oauth/consent",
    "oauth_server_allow_dynamic_registration": False,
    "external_anonymous_users_enabled": False,
    "disable_signup": True,
    "passkey_enabled": True,
    "webauthn_rp_id": "id.example.test",
    "webauthn_rp_origins": ORIGIN,
    "webauthn_rp_display_name": "mini-ID",
}
with identity.CONFIG.open("rb") as _source:
    DESIRED.update(identity.invite_email(identity.tomllib.load(_source)["auth"]))
DEFAULTS = {"site_url": "http://localhost:3000", "uri_allow_list": "", "oauth_server_enabled": False,
            "passkey_enabled": False, "smtp_host": "", "smtp_pass": "unrelated-secret"}


class IdentityAuthConfigurationTest(unittest.TestCase):
    def configure(self, mode, responses, origin=ORIGIN, passkeys="on", reachable=True):
        args = Namespace(mode=mode, project_ref=REF, identity_origin=origin, passkeys=passkeys)
        output = io.StringIO()
        check = patch.object(identity, "check_identity",
                             side_effect=None if reachable else ConfigError("not reachable"))
        with patch.object(identity, "request_json", side_effect=responses) as request, check as page:
            with redirect_stdout(output):
                try:
                    identity.configure(args, "synthetic-management-token")
                finally:
                    self.calls = request.call_args_list
                    self.page_checked = page.called
                    self.output = output.getvalue()

    def operations(self):
        return [(call.kwargs.get("method", "GET"), call.args[0]) for call in self.calls]

    def test_plan_is_read_only_and_prints_only_owned_fields(self):
        self.configure("plan", [DEFAULTS])
        self.assertEqual(self.operations(), [("GET", CONFIG)])
        self.assertIn('"webauthn_rp_id": "id.example.test"', self.output)
        self.assertNotIn("unrelated-secret", self.output)

    def test_apply_patches_the_difference_and_reads_back(self):
        self.configure("apply", [DEFAULTS, None, {**DEFAULTS, **DESIRED}])
        self.assertEqual(self.operations(), [("GET", CONFIG), ("PATCH", CONFIG), ("GET", CONFIG)])
        self.assertEqual(self.calls[1].kwargs["data"], {k: v for k, v in DESIRED.items() if DEFAULTS.get(k) != v})
        self.assertIn("no custom SMTP", self.output)

    def test_apply_is_idempotent(self):
        self.configure("apply", [{**DEFAULTS, **DESIRED, "smtp_host": "smtp.example.test"}])
        self.assertEqual(self.operations(), [("GET", CONFIG)])
        self.assertNotIn("no custom SMTP", self.output)

    def test_apply_fails_if_the_readback_disagrees(self):
        with self.assertRaisesRegex(ConfigError, "readback"):
            self.configure("apply", [DEFAULTS, None, DEFAULTS])

    def test_provisional_origin_leaves_passkeys_off(self):
        self.configure("apply", [DEFAULTS, None, {**DEFAULTS, **DESIRED, "passkey_enabled": False}], passkeys="off")
        sent = self.calls[1].kwargs["data"]
        self.assertNotIn("passkey_enabled", sent)
        self.assertNotIn("webauthn_rp_id", sent)

    def test_open_sign_up_fails_verify_and_apply_closes_it(self):
        with self.assertRaisesRegex(ConfigError, "disable_signup"):
            self.configure("verify", [{**DEFAULTS, **DESIRED, "disable_signup": False}])
        self.configure("apply", [{**DEFAULTS, **DESIRED, "disable_signup": False}, None, {**DEFAULTS, **DESIRED}])
        self.assertEqual(self.calls[1].kwargs["data"], {"disable_signup": True})

    def test_repository_must_keep_sign_up_closed(self):
        for auth in ({"enable_signup": True, "email": {"enable_signup": False}},
                     {"enable_signup": False, "email": {"enable_signup": True}}, {}):
            config = {"auth": {"enable_anonymous_sign_ins": False, "oauth_server": {
                "enabled": True, "authorization_url_path": "/oauth/consent", "allow_dynamic_registration": False}, **auth}}
            with patch.object(identity.tomllib, "load", return_value=config):
                with self.assertRaisesRegex(ConfigError, "sign-up"):
                    identity.desired_settings(ORIGIN, True)

    def test_invitation_email_links_to_the_confirm_page(self):
        self.assertEqual(DESIRED["mailer_subjects_invite"], "You’re invited to mini-ID")
        self.assertIn("/auth/confirm?token_hash={{ .TokenHash }}&amp;type=invite", DESIRED["mailer_templates_invite_content"])
        with patch.object(identity.Path, "read_text", return_value="<a href='{{ .ConfirmationURL }}'>x</a>"):
            with self.assertRaisesRegex(ConfigError, "/auth/confirm"):
                identity.desired_settings(ORIGIN, True)

    def test_rejects_insecure_or_non_origin_values_before_any_request(self):
        for origin in ("http://id.example.test", "https://id.example.test/path", "https://id.example.test?x=1",
                       "https://user:pass@id.example.test", "https://localhost", "https://id.example.test:8443", ""):
            with self.assertRaises(ConfigError):
                self.configure("plan", [DEFAULTS], origin=origin)
            self.assertEqual(self.calls, [])

    def test_verify_requires_matching_config_and_a_live_identity_page(self):
        self.configure("verify", [{**DEFAULTS, **DESIRED}])
        self.assertTrue(self.page_checked)
        with self.assertRaisesRegex(ConfigError, "differs"):
            self.configure("verify", [DEFAULTS])
        with self.assertRaisesRegex(ConfigError, "not reachable"):
            self.configure("verify", [{**DEFAULTS, **DESIRED}], reachable=False)


class IdentityPageCheckTest(unittest.TestCase):
    def serve(self, status, frame):
        agents = self.agents = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                agents.append(self.headers.get("User-Agent", ""))
                self.send_response(status)
                if frame:
                    self.send_header("X-Frame-Options", frame)
                if status in (301, 302, 307):
                    self.send_header("Location", "https://elsewhere.example.invalid/")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def test_accepts_only_the_hardened_sign_in_page(self):
        identity.check_identity(self.serve(200, "DENY"))
        self.assertTrue(self.agents[0].startswith("mini-id-deploy-verify/"))
        self.assertNotIn("Python-urllib", self.agents[0])
        for status, frame in ((200, None), (404, "DENY"), (307, "DENY")):
            with self.assertRaises(ConfigError):
                identity.check_identity(self.serve(status, frame))


if __name__ == "__main__":
    unittest.main()


SMTP = {"smtp_admin_email": "no-reply@example.test", "smtp_sender_name": "mini-ID",
        "smtp_host": "smtp.mx.cloudflare.net", "smtp_port": "465", "smtp_user": "api_token"}


class CloudflareSmtpTest(unittest.TestCase):
    def run_apply(self, responses, password="cf-email-sending-token", rotate=False):
        args = Namespace(mode="apply", project_ref=REF, identity_origin=ORIGIN, passkeys="on",
                         smtp_sender="no-reply@example.test", smtp_name="mini-ID", rotate_smtp=rotate)
        output = io.StringIO()
        env = {"SMTP_PASSWORD": password} if password else {}
        with patch.dict("os.environ", env, clear=False), \
             patch.object(identity, "request_json", side_effect=responses) as request, \
             patch.object(identity, "check_identity"), redirect_stdout(output):
            if not password:
                import os; os.environ.pop("SMTP_PASSWORD", None)
            identity.configure(args, "synthetic-management-token")
        return request.call_args_list, output.getvalue()

    def test_first_setup_sends_the_password_once_and_never_prints_it(self):
        live = {**DEFAULTS, **DESIRED}
        calls, out = self.run_apply([live, None, {**live, **SMTP, "smtp_port": 465}])
        sent = calls[1].kwargs["data"]
        self.assertEqual(sent["smtp_pass"], "cf-email-sending-token")
        self.assertEqual({k: sent[k] for k in SMTP}, SMTP)
        self.assertNotIn("cf-email-sending-token", out)

    def test_unchanged_smtp_does_not_resend_the_password(self):
        live = {**DEFAULTS, **DESIRED, **SMTP, "smtp_port": 465}
        calls, out = self.run_apply([live])
        self.assertEqual(len(calls), 1)
        self.assertIn("already points", out)

    def test_rotation_resends_only_the_password(self):
        live = {**DEFAULTS, **DESIRED, **SMTP}
        calls, _ = self.run_apply([live, None, live], rotate=True)
        self.assertEqual(calls[1].kwargs["data"], {"smtp_pass": "cf-email-sending-token"})

    def test_missing_password_stops_before_any_change(self):
        with self.assertRaises(ConfigError):
            self.run_apply([{**DEFAULTS, **DESIRED}], password=None)
