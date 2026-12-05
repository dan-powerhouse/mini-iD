#!/usr/bin/env python3
"""Make the hosted Edge Functions and Storage buckets match supabase/config.toml.

  python3 ops/deploy/project_state.py plan   --project-ref REF
  python3 ops/deploy/project_state.py apply  --project-ref REF
  python3 ops/deploy/project_state.py verify --project-ref REF

supabase/config.toml is the only source: `[functions.<slug>]` (not `enabled = false`) and
`[storage.buckets.<id>]` are kept, anything else on the project is deleted (a bucket is emptied
first). mini-ID declares none of either.

Reads SUPABASE_ACCESS_TOKEN. The project's secret API key, needed by the Storage API, is fetched
through the Management API, kept in memory only and never printed.
"""
import argparse
import os
from pathlib import Path
import tomllib

try:
    from ops.deploy.supabase_api import (ConfigError, check_ref, check_token, key_headers, project_api,
                                         request_json, secret_key)
except ImportError:  # run as python3 ops/deploy/project_state.py
    from supabase_api import ConfigError, check_ref, check_token, key_headers, project_api, request_json, secret_key

CONFIG = Path(__file__).resolve().parents[2] / "supabase" / "config.toml"


def declared():
    with CONFIG.open("rb") as source:
        config = tomllib.load(source)
    functions = {slug for slug, f in (config.get("functions") or {}).items() if f.get("enabled", True) is not False}
    buckets = set(((config.get("storage") or {}).get("buckets") or {}).keys())
    return functions, buckets


def hosted(ref, token, headers):
    functions = request_json(f"{project_api(ref)}/functions", token=token, what="Management API functions") or []
    buckets = request_json(f"https://{ref}.supabase.co/storage/v1/bucket", headers=headers,
                           what="Storage API buckets") or []
    return ({f["slug"] for f in functions if isinstance(f, dict) and f.get("slug")},
            {b["id"] for b in buckets if isinstance(b, dict) and b.get("id")})


def run(args, token):
    ref = check_ref(args.project_ref)
    check_token(token)
    want_functions, want_buckets = declared()
    headers = key_headers(secret_key(ref, token))
    functions, buckets = hosted(ref, token, headers)
    extra_functions = sorted(functions - want_functions)
    extra_buckets = sorted(buckets - want_buckets)
    missing = sorted((want_functions - functions) | (want_buckets - buckets))

    if args.mode == "verify":
        if extra_functions or extra_buckets or missing:
            raise ConfigError("Hosted project differs from supabase/config.toml: "
                              f"extra functions {extra_functions}, extra buckets {extra_buckets}, missing {missing}.")
        print("Edge Functions and Storage buckets match supabase/config.toml.")
        return
    if missing:
        print(f"Declared but not on the project (deployed by their own step): {', '.join(missing)}")
    if not (extra_functions or extra_buckets):
        print("Edge Functions and Storage buckets already match supabase/config.toml.")
        return
    for slug in extra_functions:
        print(f"Edge Function {slug}: {'deleting' if args.mode == 'apply' else 'would delete'}")
        if args.mode == "apply":
            request_json(f"{project_api(ref)}/functions/{slug}", method="DELETE", token=token,
                         what=f"Delete Edge Function {slug}")
    for bucket in extra_buckets:
        print(f"Storage bucket {bucket}: {'emptying and deleting' if args.mode == 'apply' else 'would empty and delete'}")
        if args.mode == "apply":
            base = f"https://{ref}.supabase.co/storage/v1/bucket/{bucket}"
            request_json(f"{base}/empty", method="POST", headers=headers, data={}, what=f"Empty bucket {bucket}")
            request_json(base, method="DELETE", headers=headers, what=f"Delete bucket {bucket}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("plan", "apply", "verify"))
    parser.add_argument("--project-ref", required=True)
    args = parser.parse_args()
    try:
        run(args, os.environ.get("SUPABASE_ACCESS_TOKEN"))
    except ConfigError as error:
        raise SystemExit(f"ERROR: {error}") from None
    except (OSError, tomllib.TOMLDecodeError):
        raise SystemExit("ERROR: unable to read supabase/config.toml")


if __name__ == "__main__":
    main()
