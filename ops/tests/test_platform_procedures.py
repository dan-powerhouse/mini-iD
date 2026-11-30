import json
from pathlib import Path
import tempfile
import unittest

from ops.deploy import platform_procedures as pp
from ops.deploy.configure_mcp_auth import ConfigError

W = "11111111-1111-1111-1111-111111111111"


class FakeOwner:
    def __init__(self, templates=(), entities=None):
        self.templates, self.entities, self.calls = list(templates), entities or {}, []

    def get(self, path):
        if path.startswith("type_templates?"):
            return self.templates
        key = path.split("attributes->>key=eq.")[1].split("&")[0]
        return self.entities.get(key, [])

    def rpc(self, name, args):
        self.calls.append((name, args))
        return {}

    def named(self, name):
        return [a for n, a in self.calls if n == name]


class PackagesTest(unittest.TestCase):
    def test_repository_packages_are_valid_procedures(self):
        packages = pp.load_packages()
        self.assertEqual([p["key"] for p in packages],
                         ["agent-onboarding", "app-onboarding", "person-onboarding", "workspace-setup"])
        for p in packages:
            self.assertEqual(p["type"], "procedure")
            self.assertEqual(p["attributes"]["maintainer"], "platform")
            self.assertTrue(p["attributes"]["executor"])
            self.assertLess(len(p["notes"]), 20000)

    def write(self, root, name, front, body="Do it.\n"):
        (root / name).mkdir()
        (root / name / "SKILL.md").write_text("---\n" + front + "\n---\n" + body)

    def test_invalid_packages_are_rejected(self):
        templates = pp.load_templates()
        good = "name: {n}\ntitle: T\ntype: procedure\nversion: 1.0.0\nexecutor: x\ndescription: Do it."
        cases = {
            "folder name": ("other", good.format(n="a")),
            "version": ("a", good.format(n="a").replace("1.0.0", "1.0")),
            "type": ("a", good.format(n="a").replace("procedure", "process")),
            "front matter": ("a", good.format(n="a") + "\nowner: me"),
            "executor": ("a", good.format(n="a").replace("executor: x\n", "")),
            "description": ("a", good.format(n="a").replace("Do it.", "Something else.")),
        }
        for label, (folder, front) in cases.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as d:
                self.write(Path(d), folder, front)
                with self.assertRaises(ConfigError):
                    pp.load_packages(Path(d), templates)

    def test_templates_reject_required_fields(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "templates.json").write_text(json.dumps({"procedure": [
                {"name": "key", "dataType": "text", "required": True},
                {"name": "maintainer", "dataType": "text"}, {"name": "package_version", "dataType": "text"}]}))
            with self.assertRaisesRegex(ConfigError, "optional"):
                pp.load_templates(Path(d))


class InstallTest(unittest.TestCase):
    def test_fresh_workspace_gets_templates_and_procedures(self):
        owner = FakeOwner()
        results = pp.install(owner, W)
        self.assertEqual({a["p_type"] for a in owner.named("template_upsert")}, {"capability", "procedure"})
        self.assertTrue(all("p_expected_version" not in a for a in owner.named("template_upsert")))
        creates = owner.named("entity_create")
        self.assertEqual(len(creates), 4)
        first = creates[0]["p_input"]
        self.assertEqual((first["kind"], first["type"], first["tags"]), ("process_kind", "procedure", ["system"]))
        self.assertEqual({s for _, s in results}, {"installed"})

    def test_existing_template_only_gains_missing_fields(self):
        mine = [{"name": "key", "dataType": "text"}, {"name": "owner_team", "dataType": "text"}]
        owner = FakeOwner(templates=[{"type": "procedure", "version": 3, "fields": mine},
                                     {"type": "capability", "version": 1, "fields": pp.load_templates()["capability"]}])
        pp.install(owner, W)
        upserts = owner.named("template_upsert")
        self.assertEqual(len(upserts), 1)  # capability already matches
        fields = upserts[0]["p_fields"]
        self.assertEqual(fields[:2], mine)
        self.assertEqual([f["name"] for f in fields[2:]], ["maintainer", "package_version", "executor"])
        self.assertEqual(upserts[0]["p_expected_version"], 3)

    def test_conflicting_template_field_stops(self):
        owner = FakeOwner(templates=[{"type": "procedure", "version": 1, "fields": [{"name": "key", "dataType": "number"}]}])
        with self.assertRaisesRegex(ConfigError, "different key field"):
            pp.install(owner, W)
        self.assertEqual(owner.named("entity_create"), [])

    def test_ownership_rules(self):
        current = pp.load_templates()
        templates = [{"type": t, "version": 1, "fields": f} for t, f in current.items()]
        def entity(maintainer="platform", version="1.0.0", status="active"):
            return [{"id": "e1", "status": status, "version": 5, "tags": ["ops"],
                     "attributes": {"key": "k", "maintainer": maintainer, "package_version": version}}]
        owner = FakeOwner(templates, {"agent-onboarding": entity(),
                                      "app-onboarding": entity(maintainer="workspace", version="0.1.0"),
                                      "person-onboarding": entity(status="archived", version="0.1.0"),
                                      "workspace-setup": entity(version="0.9.0")})
        results = dict(pp.install(owner, W))
        self.assertEqual(results["agent-onboarding"], "up to date")
        self.assertEqual(results["app-onboarding"], "left alone: maintained by the workspace")
        self.assertEqual(results["person-onboarding"], "left alone: archived")
        self.assertEqual(results["workspace-setup"], "updated to 1.0.0")
        (update,) = owner.named("entity_update")
        self.assertEqual(update["p_expected_version"], 5)
        self.assertEqual(update["p_patch"]["tags"], ["ops", "system"])
        self.assertEqual(update["p_patch"]["attributes"]["package_version"], "1.0.0")
        self.assertEqual(owner.named("template_upsert"), [])

    def test_duplicate_keys_are_reported_not_guessed(self):
        owner = FakeOwner(entities={"workspace-setup": [{"id": "a"}, {"id": "b"}]})
        results = dict(pp.install(owner, W))
        self.assertIn("several", results["workspace-setup"])


if __name__ == "__main__":
    unittest.main()
