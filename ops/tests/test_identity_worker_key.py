from contextlib import redirect_stdout
import io
import unittest
from unittest.mock import patch

from ops.deploy import identity_worker_key as wk
from ops.deploy.supabase_api import ConfigError

REF = "testprojectreference"
ACCOUNT = "0" * 32
VALUES = {"SUPABASE_PROJECT_REF": REF, "CLOUDFLARE_ACCOUNT_ID": ACCOUNT, "IDENTITY_WORKER": "mini-identity"}
ENV = {"SUPABASE_ACCESS_TOKEN": "synthetic-management-token", "CLOUDFLARE_API_TOKEN": "synthetic-cloudflare-token"}
KEY = "sb_secret_synthetic_do_not_print"
KEYS = f"https://api.supabase.com/v1/projects/{REF}/api-keys?reveal=true"
SECRETS = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/workers/scripts/mini-identity/secrets"
HAS_SECRET = {"result": [{"name": "SUPABASE_SECRET_KEY", "type": "secret_text"}]}


class WorkerKeyTest(unittest.TestCase):
    def run_key(self, mode, responses, env=ENV, values=VALUES):
        out = io.StringIO()
        with patch.object(wk, "request_json", side_effect=responses) as api, redirect_stdout(out):
            try:
                wk.run(mode, env, values)
            finally:
                self.calls = api.call_args_list
                self.ops = [(c.kwargs.get("method", "GET"), c.args[0]) for c in api.call_args_list]
                self.output = out.getvalue()

    def test_reuses_the_named_key_and_writes_it_without_printing_it(self):
        keys = [{"type": "secret", "name": "default", "api_key": "sb_secret_other_key"},
                {"type": "secret", "name": "mini_identity", "api_key": KEY}]
        self.run_key("apply", [keys, None, HAS_SECRET])
        self.assertEqual(self.ops, [("GET", KEYS), ("PUT", SECRETS), ("GET", SECRETS)])
        self.assertEqual(self.calls[1].kwargs["data"], {"name": "SUPABASE_SECRET_KEY", "text": KEY, "type": "secret_text"})
        self.assertNotIn(KEY, self.output)
        self.assertIn("reused", self.output)

    def test_creates_the_key_when_missing(self):
        self.run_key("apply", [[{"type": "publishable", "name": "default"}], {"api_key": KEY}, None, HAS_SECRET])
        self.assertEqual(self.ops[1], ("POST", KEYS))
        self.assertEqual(self.calls[1].kwargs["data"]["name"], "mini_identity")
        self.assertEqual(self.calls[1].kwargs["data"]["type"], "secret")
        self.assertIn("created", self.output)
        self.assertNotIn(KEY, self.output)

    def test_masks_the_key_in_github_actions(self):
        self.run_key("apply", [[{"type": "secret", "name": "mini_identity", "api_key": KEY}], None, HAS_SECRET],
                     env={**ENV, "GITHUB_ACTIONS": "true"})
        self.assertEqual(self.output.splitlines()[0], f"::add-mask::{KEY}")
        self.assertEqual(self.output.count(KEY), 1)

    def test_missing_permission_explains_what_the_token_needs(self):
        with self.assertRaisesRegex(ConfigError, "Workers Scripts: Edit"):
            self.run_key("apply", [[{"type": "secret", "name": "mini_identity", "api_key": KEY}],
                                   ConfigError("Cloudflare PUT Worker secrets returned HTTP 403.")])

    def test_verify_only_reads_and_fails_without_the_secret(self):
        self.run_key("verify", [HAS_SECRET])
        self.assertEqual(self.ops, [("GET", SECRETS)])
        with self.assertRaisesRegex(ConfigError, "no secret SUPABASE_SECRET_KEY"):
            self.run_key("verify", [{"result": []}])

    def test_settings_and_tokens_are_checked_before_any_request(self):
        for values in ({**VALUES, "CLOUDFLARE_ACCOUNT_ID": "x"}, {**VALUES, "IDENTITY_WORKER": "Bad Name"}):
            with self.assertRaises(ConfigError):
                self.run_key("verify", [], values=values)
        with self.assertRaisesRegex(ConfigError, "CLOUDFLARE_API_TOKEN"):
            self.run_key("verify", [], env={"SUPABASE_ACCESS_TOKEN": "x"})
        self.assertEqual(self.ops, [])

    def test_committed_settings_name_the_production_worker(self):
        values = wk.settings()
        self.assertEqual(values["IDENTITY_WORKER"], "mini-identity")
        self.assertRegex(values["CLOUDFLARE_ACCOUNT_ID"], r"^[0-9a-f]{32}$")


if __name__ == "__main__":
    unittest.main()
