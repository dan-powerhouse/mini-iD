from contextlib import redirect_stdout
import io
import unittest
from unittest.mock import patch

from ops.deploy import identity_worker_key as wk
from ops.deploy import lab_hook_secret as lh
from ops.deploy.supabase_api import ConfigError

REF = "testprojectreference"
ACCOUNT = "0" * 32
VALUES = {"SUPABASE_PROJECT_REF": REF, "CLOUDFLARE_ACCOUNT_ID": ACCOUNT, "LAB_WORKER": "powerhouse-lab"}
ENV = {"SUPABASE_ACCESS_TOKEN": "synthetic-management-token", "CLOUDFLARE_API_TOKEN": "synthetic-cloudflare-token"}
QUERY = f"https://api.supabase.com/v1/projects/{REF}/database/query"
SECRETS = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/workers/scripts/powerhouse-lab/secrets"
HAS_SECRET = {"result": [{"name": "MINI_ID_HOOK_SECRET", "type": "secret_text"}]}


class LabHookSecretTest(unittest.TestCase):
    def run_secret(self, mode, responses, env=ENV, values=VALUES):
        out = io.StringIO()
        with patch.object(lh, "request_json", side_effect=responses) as sb, \
             patch.object(wk, "request_json", side_effect=responses) as cf, redirect_stdout(out):
            try:
                lh.run(mode, env, values)
            finally:
                self.output = out.getvalue()
                self.sb, self.cf = sb.call_args_list, cf.call_args_list

    def test_writes_the_same_new_value_to_the_worker_and_the_vault_without_printing_it(self):
        responses = iter([None, [{"result": 1}], HAS_SECRET, [{"n": 1}]])
        self.run_secret("apply", lambda *a, **k: next(responses))
        put = next(c for c in self.cf if c.kwargs.get("method") == "PUT")
        value = put.kwargs["data"]["text"]
        self.assertEqual(put.args[0], SECRETS)
        self.assertEqual(put.kwargs["data"]["name"], "MINI_ID_HOOK_SECRET")
        self.assertRegex(value, r"^[A-Za-z0-9_-]{60,}$")
        vault = self.sb[0]
        self.assertEqual(vault.args[0], QUERY)
        self.assertIn(value, vault.kwargs["data"]["query"])
        self.assertIn("lab_hook_secret", vault.kwargs["data"]["query"])
        self.assertNotIn(value, self.output)

    def test_verify_fails_without_the_vault_secret(self):
        responses = iter([HAS_SECRET, [{"n": 0}]])
        with self.assertRaisesRegex(ConfigError, "Vault has no lab_hook_secret"):
            self.run_secret("verify", lambda *a, **k: next(responses))

    def test_refuses_a_bad_worker_name(self):
        with self.assertRaisesRegex(ConfigError, "LAB_WORKER"):
            self.run_secret("verify", [], values={**VALUES, "LAB_WORKER": "Bad Name"})


if __name__ == "__main__":
    unittest.main()
