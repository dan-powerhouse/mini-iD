from argparse import Namespace
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
from threading import Thread
import unittest
from unittest.mock import patch

from ops.deploy import configure_auth_hook as hook
from ops.deploy import supabase_api
from ops.deploy.supabase_api import ConfigError

REF = "testprojectreference"
PROJECT = f"https://{REF}.supabase.co"
ISSUER = f"{PROJECT}/auth/v1"
BASE = f"https://api.supabase.com/v1/projects/{REF}"
CONFIG = f"{BASE}/config/auth"
PREFLIGHT = f"{BASE}/database/query/read-only"
URI = "pg-functions://postgres/private/access_token_hook"
OLD_URI = "pg-functions://postgres/private/mcp_access_token_hook"
ENABLED = "hook_custom_access_token_enabled"
HOOK_URI = "hook_custom_access_token_uri"


class HookTest(unittest.TestCase):
    def configure(self, mode, responses):
        output = io.StringIO()
        with patch.object(hook, "request_json", side_effect=responses) as request, redirect_stdout(output):
            try:
                hook.configure(Namespace(mode=mode, project_ref=REF), "synthetic-management-token")
            finally:
                self.calls = request.call_args_list
                self.output = output.getvalue()

    def operations(self):
        return [(call.kwargs.get("method", "GET"), call.args[0]) for call in self.calls]

    def test_plan_is_read_only_and_omits_unrelated_auth_fields(self):
        self.configure("plan", [{ENABLED: False, HOOK_URI: None, "smtp_pass": "unrelated-secret"}])
        self.assertEqual(self.operations(), [("GET", CONFIG)])
        self.assertIn(URI, self.output)
        self.assertNotIn("unrelated-secret", self.output)

    def test_apply_checks_database_before_patch_and_reads_back(self):
        self.configure("apply", [{ENABLED: False, HOOK_URI: None}, [{"ready": True}], None,
                                 {ENABLED: True, HOOK_URI: URI}])
        self.assertEqual(self.operations(), [("GET", CONFIG), ("POST", PREFLIGHT), ("PATCH", CONFIG), ("GET", CONFIG)])
        self.assertEqual(self.calls[2].kwargs["data"], {ENABLED: True, HOOK_URI: URI})

    def test_apply_replaces_a_previous_hook(self):
        self.configure("apply", [{ENABLED: True, HOOK_URI: OLD_URI}, [{"ready": True}], None,
                                 {ENABLED: True, HOOK_URI: URI}])
        self.assertEqual(self.calls[2].kwargs["data"], {ENABLED: True, HOOK_URI: URI})

    def test_apply_is_idempotent(self):
        self.configure("apply", [{ENABLED: True, HOOK_URI: URI}, [{"ready": True}]])
        self.assertEqual(self.operations(), [("GET", CONFIG), ("POST", PREFLIGHT)])

    def test_apply_refuses_unready_database(self):
        with self.assertRaisesRegex(ConfigError, "access_token_hook"):
            self.configure("apply", [{ENABLED: False, HOOK_URI: None}, [{"ready": False}]])
        self.assertEqual(self.operations(), [("GET", CONFIG), ("POST", PREFLIGHT)])

    def test_apply_fails_if_the_readback_disagrees(self):
        current = {ENABLED: False, HOOK_URI: None}
        with self.assertRaisesRegex(ConfigError, "readback"):
            self.configure("apply", [current, [{"ready": True}], None, current])

    def test_disable_turns_the_hook_off(self):
        self.configure("disable", [{ENABLED: True, HOOK_URI: URI}, None, {ENABLED: False, HOOK_URI: URI}])
        self.assertEqual(self.operations(), [("GET", CONFIG), ("PATCH", CONFIG), ("GET", CONFIG)])
        self.assertEqual(self.calls[1].kwargs["data"], {ENABLED: False})

    def test_verify_checks_discovery_without_management_bearer(self):
        self.configure("verify", [self.live(), [{"ready": True}],
                                  {"issuer": ISSUER, "jwks_uri": f"{ISSUER}/.well-known/jwks.json"},
                                  {"keys": [{"kty": "EC", "crv": "P-256", "kid": "key-1", "x": "x", "y": "y"}]}])
        self.assertEqual(self.operations(), [("GET", CONFIG), ("POST", PREFLIGHT),
                                             ("GET", f"{ISSUER}/.well-known/openid-configuration"),
                                             ("GET", f"{ISSUER}/.well-known/jwks.json")])
        self.assertTrue(all("token" not in call.kwargs for call in self.calls[2:]))

    def test_verify_rejects_the_previous_hook(self):
        with self.assertRaisesRegex(ConfigError, "does not call private.access_token_hook"):
            self.configure("verify", [{**self.live(), HOOK_URI: OLD_URI}])

    def test_verify_rejects_discovery_from_another_origin(self):
        with self.assertRaisesRegex(ConfigError, "OIDC discovery"):
            self.configure("verify", [self.live(), [{"ready": True}], {"issuer": "https://another.example.invalid/auth/v1"}])

    def test_verify_rejects_disabled_oauth(self):
        with self.assertRaisesRegex(ConfigError, "OAuth server settings differ"):
            self.configure("verify", [{**self.live(), "oauth_server_enabled": False}])
        self.assertEqual(self.operations(), [("GET", CONFIG)])

    @staticmethod
    def live():
        return {ENABLED: True, HOOK_URI: URI, "oauth_server_enabled": True,
                "oauth_server_allow_dynamic_registration": False,
                "oauth_server_authorization_path": "/oauth/consent"}


class TransportTest(unittest.TestCase):
    def test_bearer_is_not_followed_to_a_redirect_and_errors_hide_the_body(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/redirected")
                self.end_headers()
                self.wfile.write(b'{"secret":"synthetic-error-body"}')

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/management"
                with self.assertRaisesRegex(ConfigError, "HTTP 302") as error:
                    supabase_api.request_json(url, token="synthetic-management-token")
                self.assertNotIn("synthetic-error-body", str(error.exception))
                self.assertNotIn("synthetic-management-token", str(error.exception))
                self.assertEqual(requests, ["/management"])
            finally:
                server.shutdown()
                thread.join()

    def test_inputs_are_checked(self):
        with self.assertRaises(ConfigError):
            supabase_api.check_ref("BAD")
        with self.assertRaises(ConfigError):
            supabase_api.check_token("has space")


if __name__ == "__main__":
    unittest.main()
