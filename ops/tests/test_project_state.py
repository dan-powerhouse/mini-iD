from argparse import Namespace
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ops.deploy import project_state as ps
from ops.deploy.supabase_api import ConfigError

REF = "testprojectreference"
SECRET = "sb_secret_synthetic_do_not_print"
FUNCTIONS = f"https://api.supabase.com/v1/projects/{REF}/functions"
BUCKETS = f"https://{REF}.supabase.co/storage/v1/bucket"


class ProjectStateTest(unittest.TestCase):
    def run_state(self, mode, functions, buckets, extra=()):
        responses = [functions, buckets, *extra]
        out = io.StringIO()
        with patch.object(ps, "secret_key", return_value=SECRET), \
                patch.object(ps, "request_json", side_effect=responses) as api, redirect_stdout(out):
            try:
                ps.run(Namespace(mode=mode, project_ref=REF), "synthetic-management-token")
            finally:
                self.calls = [(c.kwargs.get("method", "GET"), c.args[0]) for c in api.call_args_list]
                self.output = out.getvalue()

    def test_apply_deletes_undeclared_functions_and_buckets(self):
        self.run_state("apply", [{"slug": "old-function"}], [{"id": "old-bucket"}], extra=[None, None, None])
        self.assertEqual(self.calls[2:], [("DELETE", f"{FUNCTIONS}/old-function"),
                                          ("POST", f"{BUCKETS}/old-bucket/empty"),
                                          ("DELETE", f"{BUCKETS}/old-bucket")])
        self.assertNotIn(SECRET, self.output)

    def test_plan_never_writes(self):
        self.run_state("plan", [{"slug": "old-function"}], [{"id": "b"}])
        self.assertEqual([c[0] for c in self.calls], ["GET", "GET"])
        self.assertIn("would delete", self.output)

    def test_matching_project_needs_nothing(self):
        self.run_state("apply", [], [])
        self.assertIn("already match", self.output)

    def test_verify_fails_on_anything_extra(self):
        with self.assertRaisesRegex(ConfigError, "differs"):
            self.run_state("verify", [{"slug": "old-function"}], [])
        self.run_state("verify", [], [])
        self.assertIn("match", self.output)

    def test_declared_resources_are_kept(self):
        config = Path(tempfile.mkdtemp()) / "config.toml"
        config.write_text('[functions.hello]\nverify_jwt = true\n[functions.old]\nenabled = false\n[storage.buckets.files]\npublic = false\n')
        with patch.object(ps, "CONFIG", config):
            self.assertEqual(ps.declared(), ({"hello"}, {"files"}))
            self.run_state("apply", [{"slug": "hello"}], [{"id": "files"}])
        self.assertIn("already match", self.output)

    def test_repository_declares_nothing(self):
        self.assertEqual(ps.declared(), (set(), set()))


if __name__ == "__main__":
    unittest.main()
