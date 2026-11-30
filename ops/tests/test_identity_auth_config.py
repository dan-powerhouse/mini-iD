from argparse import Namespace
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
from threading import Thread
import unittest
from unittest.mock import patch

from ops.deploy import configure_identity_auth as identity
from ops.deploy.configure_mcp_auth import ConfigError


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
    "passkey_enabled": True,
    "webauthn_rp_id": "id.example.test",
    "webauthn_rp_origins": ORIGIN,
    "webauthn_rp_display_name": "mini system",
}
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
        self.assertTrue(self.agents[0].startswith("mini-system-deploy-verify/"))
        self.assertNotIn("Python-urllib", self.agents[0])
        for status, frame in ((200, None), (404, "DENY"), (307, "DENY")):
            with self.assertRaises(ConfigError):
                identity.check_identity(self.serve(status, frame))


if __name__ == "__main__":
    unittest.main()
