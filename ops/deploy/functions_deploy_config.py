#!/usr/bin/env python3
"""Write a copy of supabase/config.toml in which the given Edge Functions are enabled.

supabase/config.toml keeps [functions.*] enabled = false for the local stack and CI, and the
Supabase CLI skips disabled functions even when they are named on `functions deploy`. The deploy
therefore runs from a temporary workdir whose config enables exactly the functions it publishes.

Usage: functions_deploy_config.py <output config.toml> <function> [<function> ...]
"""
from pathlib import Path
import re
import sys

SOURCE = Path(__file__).resolve().parents[2] / "supabase" / "config.toml"


def enable(text, names):
    out, section, seen = [], "", set()
    for line in text.splitlines(keepends=True):
        header = re.fullmatch(r"\s*\[([^\]]+)\]\s*", line)
        if header:
            section = header.group(1).strip()
        name = section[len("functions."):] if section.startswith("functions.") else None
        if name in names and re.fullmatch(r"\s*enabled\s*=\s*false\s*", line):
            line = line.replace("false", "true", 1)
            seen.add(name)
        elif name in names and re.fullmatch(r"\s*enabled\s*=\s*true\s*", line):
            seen.add(name)
        out.append(line)
    missing = set(names) - seen
    if missing:
        raise SystemExit(f"ERROR: no [functions.<name>] enabled setting for: {', '.join(sorted(missing))}")
    return "".join(out)


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    Path(sys.argv[1]).write_text(enable(SOURCE.read_text(), set(sys.argv[2:])))


if __name__ == "__main__":
    main()
