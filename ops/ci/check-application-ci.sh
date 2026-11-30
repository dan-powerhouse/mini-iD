#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 || $1 != --confirm-disposable ]]; then
  echo 'Usage: bash ops/ci/check-application-ci.sh --confirm-disposable' >&2
  exit 2
fi
cd "$(dirname "$0")/../.."

# Extract only the public key. The CLI status command also returns server keys.
export NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="$(supabase status -o env | sed -n 's/^PUBLISHABLE_KEY="\(sb_publishable_[A-Za-z0-9_-]*\)"$/\1/p')"
: "${NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY:?Missing the disposable Supabase publishable key}"
export NEXT_PUBLIC_SUPABASE_URL=http://127.0.0.1:54321
export NEXT_PUBLIC_IDENTITY_BASE_URL=http://127.0.0.1:3000
export NEXT_TELEMETRY_DISABLED=1
export NODE_PATH="$PWD/tests/supabase/sdk/node_modules"

npm --prefix apps/identity run build
(
  cd apps/identity
  exec node node_modules/next/dist/bin/next start -H 127.0.0.1 -p 3000
) &
identity_pid=$!
# shellcheck disable=SC2329  # invoked by the EXIT trap below
cleanup() {
  kill "$identity_pid" 2>/dev/null || true
  wait "$identity_pid" 2>/dev/null || true
}
trap cleanup EXIT
for _ in {1..30}; do
  if ! kill -0 "$identity_pid" 2>/dev/null; then
    echo 'The disposable Identity server exited during startup' >&2
    exit 1
  fi
  if curl -fsS --max-time 1 -o /dev/null 'http://127.0.0.1:3000/login'; then
    python3 tests/supabase/run_application_local.py --confirm-disposable --sdk --browser
    exit
  fi
  sleep 1
done
echo 'The disposable Identity server did not become ready' >&2
exit 1
