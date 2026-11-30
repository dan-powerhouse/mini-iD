from contextlib import redirect_stderr, redirect_stdout
import io
import unittest
from unittest.mock import patch

from ops.deploy import bootstrap_access as ba
from ops.deploy.configure_mcp_auth import ConfigError

REF = "yhxvckavuwghgzbqrcxm"
BASE = f"https://{REF}.supabase.co"
SECRET = "sb_secret_synthetic_do_not_print"
ACCESS = "synthetic.user.access"
WS = {"id": "11111111-1111-1111-1111-111111111111", "name": "mini", "slug": "mini"}


class FakeApi:
    """Answers the Auth and Data API calls the bootstrap makes; consent arrives after `consent_after` grant tries."""

    def __init__(self, workspaces=(), consent_after=0, link=True):
        self.workspaces, self.consent_after, self.link = list(workspaces), consent_after, link
        self.calls, self.tries = [], 0

    def __call__(self, url, headers, method="GET", data=None, what="request"):
        self.calls.append((method, url.split("?")[0].replace(BASE, ""), data, headers))
        path = url.replace(BASE, "")
        if path.startswith("/auth/v1/admin/generate_link"):
            if not self.link:
                raise ba.ApiError(what, 404, "User not found")
            return {"properties": {"hashed_token": "hash"}}
        if path.startswith("/auth/v1/verify"):
            return {"access_token": ACCESS, "user": {"id": "u1"}}
        if path.startswith("/rest/v1/workspace_member"):
            return [{"role": w.get("role", "owner"), "workspace": w} for w in self.workspaces]
        if path == "/rest/v1/rpc/workspace_create":
            return {**WS, "name": data["p_name"], "slug": data["p_slug"]}
        if path == "/rest/v1/rpc/oauth_grant_issue":
            self.tries += 1
            if self.tries <= self.consent_after:
                raise ba.ApiError(what, 400, "NOT_FOUND")
            return {"expires_at": data["p_expires_at"]}
        if path.startswith("/rest/v1/type_templates") or path.startswith("/rest/v1/entity?"):
            return []
        if path in ("/rest/v1/rpc/template_upsert", "/rest/v1/rpc/entity_create"):
            return {}
        if path.startswith("/auth/v1/logout"):
            return None
        raise AssertionError(path)

    def paths(self, method=None):
        return [p for m, p, _, _ in self.calls if method in (None, m)]


class BootstrapTest(unittest.TestCase):
    def run_main(self, api, argv=("--email", "owner@example.com"), answers=None):
        out, err = io.StringIO(), io.StringIO()
        rows = [("Claude", "unchanged", "claude-id", "u")]
        with patch.object(ba, "request", side_effect=api), patch.object(ba.oauth_clients, "sync", return_value=rows), \
             patch.object(ba.oauth_clients, "secret_key", return_value=SECRET), patch.object(ba.time, "sleep"), \
             redirect_stdout(out), redirect_stderr(err):
            code = ba.main(list(argv), env={"SUPABASE_ACCESS_TOKEN": "sbp_synthetic"},
                           ask=lambda label, default="": (answers or {}).get(label, default))
        return code, out.getvalue() + err.getvalue()

    def test_creates_the_workspace_grants_after_consent_and_signs_out(self):
        api = FakeApi(consent_after=2)
        code, text = self.run_main(api)
        self.assertEqual(code, 0)
        create = next(d for m, p, d, _ in api.calls if p == "/rest/v1/rpc/workspace_create")
        self.assertEqual(create, {"p_name": "mini", "p_slug": "mini"})
        grant = [d for m, p, d, _ in api.calls if p == "/rest/v1/rpc/oauth_grant_issue"][-1]
        self.assertEqual(grant["p_client_id"], "claude-id")
        self.assertEqual(len(grant["p_operations"]), 19)
        self.assertEqual(api.paths()[-1], "/auth/v1/logout")
        self.assertIn("Waiting for you to connect", text)
        self.assertIn("claude-id", text)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(ACCESS, text)

    def test_data_api_calls_use_the_owner_session_and_publishable_key_not_the_secret(self):
        api = FakeApi()
        self.run_main(api)
        for _, path, _, headers in api.calls:
            if path.startswith("/rest/v1/"):
                self.assertEqual(headers["Authorization"], f"Bearer {ACCESS}")
                self.assertTrue(headers["apikey"].startswith("sb_publishable_"))
                self.assertNotIn(SECRET, str(headers))

    def test_reuses_the_only_workspace_and_viewer_gets_reads_only(self):
        api = FakeApi(workspaces=[{**WS, "role": "viewer"}])
        code, text = self.run_main(api)
        self.assertEqual(code, 0)
        self.assertNotIn("/rest/v1/rpc/workspace_create", api.paths())
        grant = next(d for m, p, d, _ in api.calls if p == "/rest/v1/rpc/oauth_grant_issue")
        self.assertEqual(grant["p_operations"], ba.READS)
        self.assertIn("existing", text)
        self.assertIn("only an owner or admin installs them", text)
        self.assertNotIn("/rest/v1/rpc/entity_create", api.paths())

    def test_owner_installs_the_platform_procedures(self):
        api = FakeApi()
        code, text = self.run_main(api)
        self.assertEqual(code, 0)
        self.assertEqual(api.paths("POST").count("/rest/v1/rpc/entity_create"), 4)
        self.assertIn("workspace-setup", text)

    def test_stops_waiting_and_reports_pending_apps(self):
        api = FakeApi(consent_after=10**6)
        code, text = self.run_main(api, ("--email", "owner@example.com", "--wait", "0"))
        self.assertEqual(code, 3)
        self.assertIn("Not approved yet: Claude", text)
        self.assertEqual(api.paths()[-1], "/auth/v1/logout")

    def test_several_workspaces_need_a_slug(self):
        api = FakeApi(workspaces=[WS, {**WS, "id": "2", "slug": "other"}])
        code, text = self.run_main(api)
        self.assertEqual(code, 1)
        self.assertIn("--slug: mini, other", text)
        self.assertEqual(api.paths()[-1], "/auth/v1/logout")

    def test_unknown_account_is_explained(self):
        code, text = self.run_main(FakeApi(link=False))
        self.assertEqual(code, 1)
        self.assertIn("No confirmed account for owner@example.com", text)

    def test_other_grant_errors_are_not_mistaken_for_missing_consent(self):
        api = FakeApi()
        def fail(url, *a, **k):
            if url.endswith("/rpc/oauth_grant_issue"):
                raise ba.ApiError("oauth_grant_issue", 400, "VALIDATION_ERROR: grant")
            return api(url, *a, **k)
        code, text = self.run_main(fail)
        self.assertEqual(code, 1)
        self.assertIn("VALIDATION_ERROR", text)

    def test_slug_rules(self):
        self.assertEqual(ba.slugify("Mini System!"), "mini-system")
        with self.assertRaises(ConfigError):
            ba.choose_workspace(type("O", (), {"workspaces": lambda self: []})(), "x", "Bad Slug", None)


if __name__ == "__main__":
    unittest.main()
