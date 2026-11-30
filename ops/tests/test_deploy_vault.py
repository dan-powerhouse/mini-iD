import os
import unittest
from unittest.mock import patch

from ops.deploy import deploy_vault
from ops.deploy.configure_mcp_auth import ConfigError

REF = "testprojectreference"
URL = f"https://{REF}.supabase.co"
SECRET = "a" * 64


class VaultQueryTest(unittest.TestCase):
    def test_rejects_values_that_are_not_safe_sql_literals(self):
        for url, secret in ((URL + "'", SECRET), ("https://evil.example", SECRET), (URL, "a" * 63),
                            (URL, "A" * 64), (URL, SECRET[:-1] + "'")):
            with self.assertRaises(ConfigError):
                deploy_vault.vault_query(url, secret)

    def test_upserts_both_secrets_by_name(self):
        query = deploy_vault.vault_query(URL, SECRET)
        for name in ("project_url", "exchange_cleanup_secret"):
            self.assertIn(f"perform vault.create_secret(", query)
            self.assertIn(f"where name='{name}'", query)
        self.assertIn("vault.update_secret", query)

    def test_posts_to_the_explicit_project_and_prints_no_secret(self):
        env = {"PROJECT_REF": REF, "PROJECT_URL": URL, "EXCHANGE_CLEANUP_SECRET": SECRET,
               "SUPABASE_ACCESS_TOKEN": "synthetic-management-token"}
        with patch.dict(os.environ, env), patch.object(deploy_vault, "request_json", return_value=[]) as request, \
                patch("builtins.print") as printed:
            deploy_vault.main()
        self.assertEqual(request.call_args.args[0], f"https://api.supabase.com/v1/projects/{REF}/database/query")
        self.assertEqual(request.call_args.kwargs["method"], "POST")
        self.assertNotIn(SECRET, str(printed.call_args_list))


if __name__ == "__main__":
    unittest.main()
