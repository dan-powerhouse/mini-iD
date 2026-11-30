#!/usr/bin/env python3
"""Load the platform procedures in registry/process-kinds and install them into a workspace.

  python3 ops/deploy/platform_procedures.py check     validate every package (no network)
  python3 ops/deploy/platform_procedures.py payloads  print the templates and entity inputs as JSON

Installation runs inside ops/deploy/bootstrap_access.py with the owner's session, through the
public Registry API (type_templates and entity reads, template_upsert, entity_create, entity_update).
See registry/README.md for the package format and the ownership rules.
"""
import json
from pathlib import Path
import re
import sys
from urllib.parse import quote

try:
    from ops.deploy.configure_mcp_auth import ConfigError
except ImportError:  # run as python3 ops/deploy/platform_procedures.py
    from configure_mcp_auth import ConfigError

PACKAGES = Path(__file__).resolve().parents[2] / "registry" / "process-kinds"
FRONT = ("name", "title", "type", "version", "executor", "description")
DATA_TYPES = ("text", "number", "date", "select", "multiselect", "entity_ref")
SYSTEM_TAG = "system"


def load_templates(root=PACKAGES):
    data = json.loads((root / "templates.json").read_text())
    templates = {k: v for k, v in data.items() if not k.startswith("_")}
    for type_, fields in templates.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*", type_) or not isinstance(fields, list):
            raise ConfigError(f"templates.json: bad template {type_!r}.")
        names = [f.get("name") for f in fields]
        if len(set(names)) != len(names):
            raise ConfigError(f"templates.json: {type_} repeats a field name.")
        for f in fields:
            if (not re.fullmatch(r"[a-z][a-z0-9_]*", str(f.get("name"))) or f.get("dataType") not in DATA_TYPES
                    or f.get("required")):
                raise ConfigError(f"templates.json: {type_}.{f.get('name')} must be a valid optional field.")
        if not {"key", "maintainer", "package_version"} <= set(names):
            raise ConfigError(f"templates.json: {type_} needs key, maintainer and package_version.")
    return templates


def parse_package(path):
    text = path.read_text()
    match = re.fullmatch(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not match:
        raise ConfigError(f"{path}: must start with a --- front matter block.")
    meta = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if not sep or key.strip() not in FRONT or key.strip() in meta:
            raise ConfigError(f"{path}: unexpected front matter line {line!r}.")
        meta[key.strip()] = value.strip()
    return meta, match.group(2).strip() + "\n"


def load_packages(root=PACKAGES, templates=None):
    templates = templates if templates is not None else load_templates(root)
    packages = []
    for skill in sorted(root.glob("*/SKILL.md")):
        meta, body = parse_package(skill)
        where = f"{skill.parent.name}/SKILL.md"
        missing = [f for f in FRONT if not meta.get(f) and not (f == "executor" and meta.get("type") != "procedure")]
        if missing:
            raise ConfigError(f"{where}: missing {', '.join(missing)}.")
        if meta["name"] != skill.parent.name or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", meta["name"]):
            raise ConfigError(f"{where}: name must be lowercase-hyphen words equal to the folder name.")
        if meta["type"] not in templates:
            raise ConfigError(f"{where}: type must be one of {', '.join(templates)}.")
        if not re.fullmatch(r"\d+\.\d+\.\d+", meta["version"]):
            raise ConfigError(f"{where}: version must be MAJOR.MINOR.PATCH.")
        if not 1 <= len(meta["title"]) <= 300:
            raise ConfigError(f"{where}: title must have 1 to 300 characters.")
        if not body.startswith(meta["description"]):
            raise ConfigError(f"{where}: the body must start with the description.")
        attributes = {"key": meta["name"], "maintainer": "platform", "package_version": meta["version"]}
        if meta.get("executor"):
            attributes["executor"] = meta["executor"]
        unknown = set(attributes) - {f["name"] for f in templates[meta["type"]]}
        if unknown:
            raise ConfigError(f"{where}: the {meta['type']} template has no field {', '.join(sorted(unknown))}.")
        packages.append({"key": meta["name"], "type": meta["type"], "title": meta["title"],
                         "attributes": attributes, "notes": body})
    if not packages:
        raise ConfigError("registry/process-kinds has no packages.")
    return packages


def entity_input(pkg):
    """The entity_create input for a package, exactly as installed."""
    return {"kind": "process_kind", "type": pkg["type"], "title": pkg["title"], "status": "active",
            "attributes": pkg["attributes"], "notes": pkg["notes"], "tags": [SYSTEM_TAG]}


def merge_fields(type_, current, wanted):
    """Fields to store: the current ones untouched plus the missing wanted ones; None if nothing to add."""
    by_name = {f.get("name"): f for f in current}
    added = []
    for field in wanted:
        mine = by_name.get(field["name"])
        if mine is None:
            added.append(field)
        elif mine.get("dataType") != field["dataType"] or (
                "options" in field and not set(field["options"]) <= set(mine.get("options") or [])):
            raise ConfigError(f"The workspace's {type_} template already has a different {field['name']} field; "
                              "rename it or align it with registry/process-kinds/templates.json.")
    return current + added if added else None


def install(owner, workspace_id, templates=None, packages=None):
    """Install the templates and packages; returns [(key, status)]."""
    templates = templates if templates is not None else load_templates()
    packages = packages if packages is not None else load_packages(templates=templates)
    w = quote(workspace_id)
    rows = owner.get(f"type_templates?workspace_id=eq.{w}&kind=eq.process_kind&select=type,version,fields")
    existing = {r["type"]: r for r in rows or []}
    for type_, fields in templates.items():
        current = existing.get(type_)
        if current is None:
            owner.rpc("template_upsert", {"p_workspace_id": workspace_id, "p_kind": "process_kind",
                                          "p_type": type_, "p_fields": fields})
            continue
        merged = merge_fields(type_, current.get("fields") or [], fields)
        if merged is not None:
            owner.rpc("template_upsert", {"p_workspace_id": workspace_id, "p_kind": "process_kind", "p_type": type_,
                                          "p_fields": merged, "p_expected_version": current["version"]})

    results = []
    for pkg in packages:
        found = owner.get(f"entity?workspace_id=eq.{w}&kind=eq.process_kind&attributes->>key=eq.{quote(pkg['key'])}"
                          "&select=id,status,version,attributes,tags")
        if len(found or []) > 1:
            results.append((pkg["key"], "skipped: several Process Kinds use this key"))
            continue
        if not found:
            owner.rpc("entity_create", {"p_workspace_id": workspace_id, "p_input": entity_input(pkg)})
            results.append((pkg["key"], "installed"))
            continue
        entity = found[0]
        attrs = entity.get("attributes") or {}
        if entity.get("status") == "archived":
            results.append((pkg["key"], "left alone: archived"))
        elif attrs.get("maintainer") != "platform":
            results.append((pkg["key"], "left alone: maintained by the workspace"))
        elif attrs.get("package_version") == pkg["attributes"]["package_version"]:
            results.append((pkg["key"], "up to date"))
        else:
            tags = list(entity.get("tags") or [])
            owner.rpc("entity_update", {"p_workspace_id": workspace_id, "p_id": entity["id"],
                                        "p_expected_version": entity["version"], "p_patch": {
                                            "title": pkg["title"], "notes": pkg["notes"],
                                            "attributes": {**attrs, **pkg["attributes"]},
                                            "tags": tags + ([] if SYSTEM_TAG in tags else [SYSTEM_TAG])}})
            results.append((pkg["key"], f"updated to {pkg['attributes']['package_version']}"))
    return results


def main(argv):
    if argv not in (["check"], ["payloads"]):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    try:
        templates = load_templates()
        packages = load_packages(templates=templates)
    except ConfigError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if argv == ["payloads"]:
        print(json.dumps({"templates": templates, "entities": [entity_input(p) for p in packages]}))
        return 0
    for pkg in packages:
        print(f"OK {pkg['type']:<10} {pkg['key']:<20} {pkg['attributes']['package_version']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
