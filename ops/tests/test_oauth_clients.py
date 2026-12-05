from argparse import Namespace
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ops.deploy import oauth_clients as oc
from ops.deploy.supabase_api import ConfigError

REF = "testprojectreference"
SECRET = "sb_secret_synthetic_do_not_print"
KEYS = [{"type": "publishable", "api_key": "sb_publishable_x"}, {"type": "secret", "api_key": SECRET}]
ADMIN = f"https://{REF}.supabase.co/auth/v1/admin/oauth/clients"
QUERY = f"https://api.supabase.com/v1/projects/{REF}/database/query"
LAB_ID = "1b2c3d4e-0000-4000-8000-00000000abcd"
OLD_ID = "9e67a300-c574-4cf5-ae08-2faf38073481"
LAB = {"client_name": "Powerhouse Lab · Claude", "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
       "audience": "https://lab.danpowerhouse.com/mcp"}
LAB_HOSTED = {"client_name": LAB["client_name"], "client_id": LAB_ID, "token_endpoint_auth_method": "none",
              "redirect_uris": LAB["redirect_uris"]}
OLD = {"client_name": "Claude", "client_id": OLD_ID, "token_endpoint_auth_method": "none",
       "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]}


class OAuthClientsTest(unittest.TestCase):
    def setUp(self):
        pinned = patch.object(oc, "desired_clients", return_value=[LAB])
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

    def test_apply_creates_a_missing_public_client_with_its_audience(self):
        self.run_sync("apply", [KEYS, {"clients": []}, {"client_id": LAB_ID}, None])
        method, url, body = self.calls[2]
        self.assertEqual((method, url), ("POST", ADMIN))
        self.assertEqual(body["token_endpoint_auth_method"], "none")
        method, url, body = self.calls[3]
        self.assertEqual((method, url), ("POST", QUERY))
        self.assertIn(f"'{LAB_ID}'::uuid, 'https://lab.danpowerhouse.com/mcp'", body["query"])
        self.assertIn(LAB_ID, self.output)
        self.assertNotIn(SECRET, self.output)

    def test_matching_client_is_unchanged_and_audience_kept(self):
        self.run_sync("apply", [KEYS, {"clients": [LAB_HOSTED]}, None])
        self.assertEqual([c[0] for c in self.calls], ["GET", "GET", "POST"])
        self.assertIn("unchanged", self.output)

    def test_changed_redirect_or_confidential_client_is_updated(self):
        old = {**LAB_HOSTED, "redirect_uris": ["https://old.example/cb"], "token_endpoint_auth_method": "client_secret_basic"}
        self.run_sync("apply", [KEYS, {"clients": [old]}, None, None])
        method, url, body = self.calls[2]
        self.assertEqual((method, url), ("PUT", f"{ADMIN}/{LAB_ID}"))
        self.assertEqual(body, {"redirect_uris": LAB["redirect_uris"], "token_endpoint_auth_method": "none"})

    def test_apply_deletes_a_client_that_is_not_in_the_file(self):
        self.run_sync("apply", [KEYS, {"clients": [LAB_HOSTED, OLD]}, None, None, None])
        self.assertIn(("DELETE", f"{ADMIN}/{OLD_ID}", None), self.calls)
        self.assertIn(f"'{OLD_ID}'::uuid", self.calls[-1][2]["query"])
        self.assertIn("deleted", self.output)

    def test_plan_never_writes(self):
        self.run_sync("plan", [KEYS, {"clients": [OLD]}])
        self.assertEqual([c[0] for c in self.calls], ["GET", "GET"])
        self.assertIn("create", self.output)
        self.assertIn("delete", self.output)

    def test_summary_lists_client_ids_without_the_key(self):
        with tempfile.NamedTemporaryFile("r", suffix=".md") as summary, patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": summary.name}):
            self.run_sync("apply", [KEYS, {"clients": [LAB_HOSTED]}, None])
            text = open(summary.name).read()
        self.assertIn(f"`{LAB_ID}`", text)
        self.assertNotIn(SECRET, text)

    def test_requires_a_secret_key_and_valid_inputs(self):
        with self.assertRaisesRegex(ConfigError, "no secret API key"):
            self.run_sync("plan", [[{"type": "publishable", "api_key": "sb_publishable_x"}]])
        with self.assertRaises(ConfigError):
            oc.sync(Namespace(mode="plan", project_ref="BAD"), "token")


class RepositoryListTest(unittest.TestCase):
    def test_the_file_lists_only_the_lab_client_with_its_audience(self):
        clients = oc.desired_clients()
        self.assertEqual([c["client_name"] for c in clients], ["Powerhouse Lab · Claude"])
        self.assertEqual(clients[0]["audience"], "https://lab.danpowerhouse.com/mcp")

    def test_bad_audience_is_rejected(self):
        bad = {**LAB, "audience": "https://lab.example/mcp'; drop table x;--"}
        path = Path(tempfile.mkdtemp()) / "c.json"
        path.write_text(json.dumps({"clients": [bad]}))
        with patch.object(oc, "CLIENTS", path), self.assertRaises(ConfigError):
            oc.desired_clients()


if __name__ == "__main__":
    unittest.main()
