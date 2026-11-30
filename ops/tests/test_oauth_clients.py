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


BASE = [{"client_name": "Claude", "redirect_uris": CLAUDE["redirect_uris"]},
        {"client_name": "ChatGPT", "redirect_uris": CHATGPT["redirect_uris"]}]


class OAuthClientsTest(unittest.TestCase):
    def setUp(self):
        pinned = patch.object(oc, "desired_clients", return_value=BASE)
        pinned.start()
        self.addCleanup(pinned.stop)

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


LAB_ID = "1b2c3d4e-0000-4000-8000-00000000abcd"
LAB = {"client_name": "Powerhouse Lab · Claude", "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
       "audience": "https://lab.danpowerhouse.com/mcp"}


class AudienceTest(unittest.TestCase):
    run_sync = OAuthClientsTest.run_sync

    def wanted(self, clients):
        return patch.object(oc, "desired_clients", return_value=clients)

    def test_new_client_gets_its_audience_in_the_same_apply(self):
        with self.wanted([LAB]):
            self.run_sync("apply", [KEYS, {"clients": []}, {"client_id": LAB_ID}, None])
        method, url, body = self.calls[3]
        self.assertEqual((method, url), ("POST", f"https://api.supabase.com/v1/projects/{REF}/database/query"))
        self.assertIn(f"'{LAB_ID}'::uuid, 'https://lab.danpowerhouse.com/mcp'", body["query"])
        self.assertIn("aud https://lab.danpowerhouse.com/mcp", self.output)

    def test_plan_does_not_touch_the_audience(self):
        with self.wanted([LAB]):
            self.run_sync("plan", [KEYS, {"clients": []}])
        self.assertEqual([c[0] for c in self.calls], ["GET", "GET"])

    def test_bad_audience_is_rejected_before_any_call(self):
        bad = {**LAB, "audience": "https://lab.example/mcp'; drop table x;--"}
        path = os.path.join(tempfile.mkdtemp(), "c.json")
        with open(path, "w") as f:
            import json; json.dump({"clients": [bad]}, f)
        with patch.object(oc, "CLIENTS", __import__("pathlib").Path(path)), self.assertRaises(ConfigError):
            oc.desired_clients()


class RepositoryListTest(unittest.TestCase):
    def test_real_list_has_the_lab_client_with_its_audience(self):
        clients = {c["client_name"]: c for c in oc.desired_clients()}
        self.assertEqual(list(clients), ["Claude", "ChatGPT", "Powerhouse Lab · Claude"])
        self.assertEqual(clients["Powerhouse Lab · Claude"]["audience"], "https://lab.danpowerhouse.com/mcp")
        self.assertNotIn("audience", clients["Claude"])  # registry client keeps the old hook path
