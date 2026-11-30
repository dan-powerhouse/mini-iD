from argparse import Namespace
from contextlib import redirect_stdout
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from ops.deploy import oauth_clients as oc
from ops.deploy.configure_mcp_auth import ConfigError

REF = "testprojectreference"
SECRET = "sb_secret_synthetic_do_not_print"
KEYS = [{"type": "publishable", "api_key": "sb_publishable_x"}, {"type": "secret", "api_key": SECRET}]
ADMIN = f"https://{REF}.supabase.co/auth/v1/admin/oauth/clients"
CLAUDE = {"client_name": "Claude", "client_id": "claude-id", "token_endpoint_auth_method": "none",
          "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]}
CHATGPT = {"client_name": "ChatGPT", "client_id": "chatgpt-id", "token_endpoint_auth_method": "none",
           "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"]}


class OAuthClientsTest(unittest.TestCase):
    def run_sync(self, mode, responses):
        out = io.StringIO()
        with patch.object(oc, "call", side_effect=responses) as api, redirect_stdout(out):
            try:
                oc.sync(Namespace(mode=mode, project_ref=REF), "synthetic-management-token")
            finally:
                self.calls = [(c.args[2] if len(c.args) > 2 else "GET", c.args[0], c.args[3] if len(c.args) > 3 else None)
                              for c in api.call_args_list]
                self.output = out.getvalue()

    def test_apply_creates_missing_public_clients_and_prints_ids_not_the_key(self):
        self.run_sync("apply", [KEYS, {"clients": []}, {"client_id": "new-claude"}, {"client_id": "new-chatgpt"}])
        posts = [c for c in self.calls if c[0] == "POST"]
        self.assertEqual([p[2]["client_name"] for p in posts], ["Claude", "ChatGPT"])
        for _, url, body in posts:
            self.assertEqual(url, ADMIN)
            self.assertEqual(body["token_endpoint_auth_method"], "none")
        self.assertIn("new-claude", self.output)
        self.assertNotIn(SECRET, self.output)

    def test_matching_clients_are_left_unchanged(self):
        self.run_sync("apply", [KEYS, {"clients": [CLAUDE, CHATGPT]}])
        self.assertEqual([c[0] for c in self.calls], ["GET", "GET"])
        self.assertIn("unchanged", self.output)

    def test_changed_redirect_or_confidential_client_is_updated(self):
        old = {**CLAUDE, "redirect_uris": ["https://old.example/cb"], "token_endpoint_auth_method": "client_secret_basic"}
        self.run_sync("apply", [KEYS, {"clients": [old, CHATGPT]}, None])
        method, url, body = self.calls[2]
        self.assertEqual((method, url), ("PUT", f"{ADMIN}/claude-id"))
        self.assertEqual(body, {"redirect_uris": CLAUDE["redirect_uris"], "token_endpoint_auth_method": "none"})

    def test_plan_never_writes(self):
        self.run_sync("plan", [KEYS, {"clients": [CHATGPT, {"client_name": "Other", "client_id": "x"}]}])
        self.assertEqual([c[0] for c in self.calls], ["GET", "GET"])
        self.assertIn("create", self.output)
        self.assertIn("left as they are): Other", self.output)

    def test_summary_lists_client_ids(self):
        with tempfile.NamedTemporaryFile("r", suffix=".md") as summary, patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": summary.name}):
            self.run_sync("apply", [KEYS, {"clients": [CLAUDE, CHATGPT]}])
            text = open(summary.name).read()
        self.assertIn("| Claude | `claude-id` |", text)
        self.assertNotIn(SECRET, text)

    def test_requires_a_secret_key_and_valid_inputs(self):
        with self.assertRaisesRegex(ConfigError, "no secret API key"):
            self.run_sync("plan", [[{"type": "publishable", "api_key": "sb_publishable_x"}]])
        with self.assertRaises(ConfigError):
            oc.sync(Namespace(mode="plan", project_ref="BAD"), "token")

    def test_repository_list_is_valid(self):
        names = [c["client_name"] for c in oc.desired_clients()]
        self.assertEqual(names, ["Claude", "ChatGPT"])


if __name__ == "__main__":
    unittest.main()
