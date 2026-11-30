#!/usr/bin/env bash
# Deploy mini system to production. The same script runs locally and in GitHub Actions
# (.github/workflows/deploy.yml), with the same settings file and pinned tool versions.
#
#   bash ops/deploy/deploy.sh all       [--dry-run]   resolve, backend, identity, verify
#   bash ops/deploy/deploy.sh resolve   [--dry-run]   find the Cloudflare account and workers.dev origin
#   bash ops/deploy/deploy.sh backend   [--dry-run]   migrations, Edge Functions, secrets, Auth, OAuth apps
#   bash ops/deploy/deploy.sh identity  [--dry-run]   build and publish the Identity Worker
#   bash ops/deploy/deploy.sh verify    [--dry-run]   read-only checks of the live deployment
#
# Public settings: ops/deploy/config/production.env (committed, read as data, never executed). A blank
# IDENTITY_ORIGIN or CLOUDFLARE_ACCOUNT_ID is resolved from the Cloudflare token (`resolve`).
# Secrets, never written to disk or printed (hidden prompt locally, environment secrets in CI):
#   SUPABASE_ACCESS_TOKEN, SUPABASE_DB_PASSWORD   backend and verify
#   CLOUDFLARE_API_TOKEN                          resolve and identity
# Never resets or seeds the database and never runs `supabase config push`.
# On a computer without the tools, it installs Git, Python 3.11+ and Node.js 22 (asking first).
# shellcheck source-path=SCRIPTDIR
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=lib/prereqs.sh
source ops/deploy/lib/prereqs.sh

SUPABASE_CLI_VERSION=2.76.8        # same as the CI database gates
FUNCTIONS=(mcp import export publish exchange-cleanup)
SETTINGS=ops/deploy/config/production.env

usage() { echo 'Usage: bash ops/deploy/deploy.sh <all|resolve|backend|identity|verify> [--dry-run]' >&2; exit 2; }
step() { printf '\n== %s\n' "$*"; }
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

target="${1:-}"; mode="${2:-}"
case "$target" in all|resolve|backend|identity|verify) ;; *) usage ;; esac
case "$mode" in ''|--dry-run) ;; *) usage ;; esac
dry=false; [[ "$mode" == --dry-run ]] && dry=true
ci=false; [[ "${GITHUB_ACTIONS:-}" == true ]] && ci=true

run() { if $dry; then printf '  [dry-run] %s\n' "$*"; else "$@"; fi; }

# Locally: install what is missing. In CI the setup actions provide the tools (this only checks).
ensure_tools git python node

# --- settings: parse KEY=VALUE lines for known keys only; nothing is sourced or evaluated ---
setting() {
  local value
  value="$(grep -E "^$1=" "$SETTINGS" | tail -n 1 | cut -d= -f2-)" || true
  printf '%s' "$value"
}
SUPABASE_PROJECT_REF="$(setting SUPABASE_PROJECT_REF)"
SUPABASE_PUBLISHABLE_KEY="$(setting SUPABASE_PUBLISHABLE_KEY)"
IDENTITY_PASSKEYS="$(setting IDENTITY_PASSKEYS)"
# The settings file wins; otherwise a value resolved earlier in this run or CI job (resolve step).
IDENTITY_ORIGIN="$(setting IDENTITY_ORIGIN)"; IDENTITY_ORIGIN="${IDENTITY_ORIGIN:-${MINI_IDENTITY_ORIGIN:-}}"
CLOUDFLARE_ACCOUNT_ID="$(setting CLOUDFLARE_ACCOUNT_ID)"; CLOUDFLARE_ACCOUNT_ID="${CLOUDFLARE_ACCOUNT_ID:-${MINI_CLOUDFLARE_ACCOUNT_ID:-}}"
[[ "$SUPABASE_PROJECT_REF" =~ ^[a-z0-9]{20}$ ]] || fail "$SETTINGS: SUPABASE_PROJECT_REF is not a project ref"
[[ "$SUPABASE_PUBLISHABLE_KEY" =~ ^sb_publishable_[A-Za-z0-9_-]+$ ]] || fail "$SETTINGS: SUPABASE_PUBLISHABLE_KEY must be a publishable key"
[[ "$IDENTITY_PASSKEYS" =~ ^(on|off)$ ]] || fail "$SETTINGS: IDENTITY_PASSKEYS must be on or off"
origin_pattern='^https://[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$'
identity_known() { [[ "$IDENTITY_ORIGIN" =~ $origin_pattern && "$CLOUDFLARE_ACCOUNT_ID" =~ ^[0-9a-f]{32}$ ]]; }
if [[ -n "$IDENTITY_ORIGIN" && ! "$IDENTITY_ORIGIN" =~ $origin_pattern ]]; then fail "IDENTITY_ORIGIN must be https://host"; fi
if [[ -n "$CLOUDFLARE_ACCOUNT_ID" && ! "$CLOUDFLARE_ACCOUNT_ID" =~ ^[0-9a-f]{32}$ ]]; then fail 'CLOUDFLARE_ACCOUNT_ID must be 32 hexadecimal characters'; fi
ref="$SUPABASE_PROJECT_REF"
project_url="https://${ref}.supabase.co"

supabase_cli() {
  if [[ "$(supabase --version 2>/dev/null || true)" == "$SUPABASE_CLI_VERSION" ]]; then
    supabase "$@"
  else
    npx --yes "supabase@${SUPABASE_CLI_VERSION}" "$@"
  fi
}

preflight() {
  step "Preflight: ${target} → ${project_url}"
  git fetch --quiet origin main
  local branch; branch="$(git rev-parse --abbrev-ref HEAD)"
  if $ci; then branch="${GITHUB_REF_NAME:-$branch}"; fi
  if [[ "$branch" != main || -n "$(git status --porcelain)" || "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]]; then
    local msg head
    head="$(git rev-parse --short HEAD)"
    msg="deploy only from a clean main that matches origin/main (now: ${branch} ${head})"
    if $dry; then echo "  WARNING: $msg"; else fail "$msg"; fi
  fi
  python3 ops/ci/check-migration-history.py
  # Locally a person confirms the target; in CI the protected environment's reviewer does.
  if ! $ci && ! $dry && [[ "$target" != resolve ]]; then
    read -r -p "Type the project ref to deploy ${target} to ${project_url}: " confirm
    [[ "$confirm" == "$ref" ]] || fail 'project ref did not match; nothing changed'
  fi
}

supabase_credentials() {
  if $dry; then echo '  [dry-run] SUPABASE_ACCESS_TOKEN and SUPABASE_DB_PASSWORD from the environment or a hidden prompt'; return; fi
  if [[ -z "${SUPABASE_ACCESS_TOKEN:-}" ]]; then
    $ci && fail 'SUPABASE_ACCESS_TOKEN is not set in the production environment'
    read -r -s -p '  Supabase access token: ' SUPABASE_ACCESS_TOKEN; echo
  fi
  if [[ -z "${SUPABASE_DB_PASSWORD:-}" ]]; then
    $ci && fail 'SUPABASE_DB_PASSWORD is not set in the production environment'
    read -r -s -p '  Database password: ' SUPABASE_DB_PASSWORD; echo
  fi
  [[ -n "$SUPABASE_ACCESS_TOKEN" && -n "$SUPABASE_DB_PASSWORD" ]] || fail 'both Supabase credentials are required'
  export SUPABASE_ACCESS_TOKEN SUPABASE_DB_PASSWORD
}

deploy_backend() {
  supabase_credentials
  step 'Backend 1/6 Database migrations'
  run supabase_cli link --project-ref "$ref"
  # Lists the pending migrations; asks locally, and the environment approval covers CI.
  if $ci; then run supabase_cli db push --yes; else run supabase_cli db push; fi

  step 'Backend 2/6 Exchange-cleanup secret (Edge secret and Vault)'
  if $dry; then
    echo '  [dry-run] generate a random secret; set EXCHANGE_CLEANUP_SECRET; upsert Vault project_url and exchange_cleanup_secret'
  else
    local secret envfile
    secret="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
    $ci && echo "::add-mask::${secret}"
    # Passed through a 0600 temp file so it never appears in the process list.
    envfile="$(mktemp)"; chmod 600 "$envfile"
    printf 'EXCHANGE_CLEANUP_SECRET=%s\n' "$secret" > "$envfile"
    supabase_cli secrets set --project-ref "$ref" --env-file "$envfile" >/dev/null || { rm -f "$envfile"; fail 'could not set the Edge secret'; }
    rm -f "$envfile"
    EXCHANGE_CLEANUP_SECRET="$secret" PROJECT_REF="$ref" PROJECT_URL="$project_url" python3 ops/deploy/deploy_vault.py
  fi

  step 'Backend 3/6 Edge Functions'
  # config.toml keeps the functions disabled for the local stack and CI, and the CLI skips disabled
  # functions, so publish from a temporary workdir whose config enables exactly these five.
  # Each function authenticates its own callers (config.toml sets verify_jwt = false).
  local workdir=""
  if ! $dry; then
    workdir="$(mktemp -d)"
    mkdir -p "$workdir/supabase"
    cp -R supabase/functions "$workdir/supabase/functions"
    python3 ops/deploy/functions_deploy_config.py "$workdir/supabase/config.toml" "${FUNCTIONS[@]}"
  fi
  for name in "${FUNCTIONS[@]}"; do
    run supabase_cli --workdir "${workdir:-<copy of supabase/>}" functions deploy "$name" --project-ref "$ref" --no-verify-jwt --use-api
  done
  [[ -n "$workdir" && -d "$workdir/supabase" ]] && rm -rf -- "$workdir"

  step 'Backend 4/6 MCP access-token hook'
  run python3 ops/deploy/configure_mcp_auth.py plan --project-ref "$ref"
  run python3 ops/deploy/configure_mcp_auth.py apply --project-ref "$ref"

  step 'Backend 5/6 Auth URLs, OAuth server and passkeys for the Identity'
  if identity_known; then
    run python3 ops/deploy/configure_identity_auth.py plan --project-ref "$ref" --identity-origin "$IDENTITY_ORIGIN" --passkeys "$IDENTITY_PASSKEYS"
    run python3 ops/deploy/configure_identity_auth.py apply --project-ref "$ref" --identity-origin "$IDENTITY_ORIGIN" --passkeys "$IDENTITY_PASSKEYS"
  else
    echo "  Skipped: the Identity origin is not known yet (run resolve first, or deploy all)."
  fi

  step 'Backend 6/6 OAuth apps (ops/deploy/config/oauth-clients.json)'
  if identity_known; then
    run python3 ops/deploy/oauth_clients.py apply --project-ref "$ref"
  else
    echo "  Skipped: the OAuth server is enabled together with the Identity Auth settings."
  fi
}

cloudflare_credentials() {
  if $dry; then echo '  [dry-run] CLOUDFLARE_API_TOKEN from the environment or a hidden prompt'; return; fi
  if [[ -z "${CLOUDFLARE_API_TOKEN:-}" ]]; then
    $ci && fail 'CLOUDFLARE_API_TOKEN is not set in the production environment'
    read -r -s -p '  Cloudflare API token: ' CLOUDFLARE_API_TOKEN; echo
  fi
  [[ -n "$CLOUDFLARE_API_TOKEN" ]] || fail 'the Cloudflare API token is required'
  export CLOUDFLARE_API_TOKEN
}

resolve_identity() {
  step 'Resolve: Cloudflare account and Identity origin'
  if identity_known; then echo "  From $SETTINGS: ${IDENTITY_ORIGIN}"; return; fi
  cloudflare_credentials
  if $dry; then
    echo '  [dry-run] python3 ops/deploy/cloudflare_resolve.py'
    # Example values so the rest of the dry run shows the real flow.
    IDENTITY_ORIGIN="${IDENTITY_ORIGIN:-https://mini-identity.example-subdomain.workers.dev}"
    CLOUDFLARE_ACCOUNT_ID="${CLOUDFLARE_ACCOUNT_ID:-00000000000000000000000000000000}"
    echo "  [dry-run] example origin: ${IDENTITY_ORIGIN}"
    return
  fi
  local line
  while IFS= read -r line; do
    case "$line" in
      CLOUDFLARE_ACCOUNT_ID=*) CLOUDFLARE_ACCOUNT_ID="${line#*=}" ;;
      IDENTITY_ORIGIN=*) [[ -n "$IDENTITY_ORIGIN" ]] || IDENTITY_ORIGIN="${line#*=}" ;;
    esac
  done < <(CLOUDFLARE_ACCOUNT_ID="$CLOUDFLARE_ACCOUNT_ID" python3 ops/deploy/cloudflare_resolve.py || echo FAILED)
  identity_known || fail 'could not resolve the Identity origin (see the error above)'
  echo "  Identity origin: ${IDENTITY_ORIGIN}"
  # Later steps of the same CI job read these (they are not secrets).
  if $ci && [[ -n "${GITHUB_ENV:-}" ]]; then
    printf 'MINI_IDENTITY_ORIGIN=%s\nMINI_CLOUDFLARE_ACCOUNT_ID=%s\n' "$IDENTITY_ORIGIN" "$CLOUDFLARE_ACCOUNT_ID" >> "$GITHUB_ENV"
  fi
}

deploy_identity() {
  identity_known || $dry || fail "no Identity origin: run the resolve step first or set IDENTITY_ORIGIN in $SETTINGS"
  cloudflare_credentials
  step 'Identity 1/2 Build for Cloudflare Workers'
  local host="${IDENTITY_ORIGIN#https://}"
  (
    cd apps/identity
    run npm ci --no-audit --no-fund
    export IDENTITY_DEPLOY_ENV=production NEXT_PUBLIC_SUPABASE_URL="$project_url" \
      NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="$SUPABASE_PUBLISHABLE_KEY" NEXT_PUBLIC_IDENTITY_BASE_URL="$IDENTITY_ORIGIN" \
      CLOUDFLARE_ACCOUNT_ID
    run npm run cf:build
    step 'Identity 2/2 Publish the Worker'
    # Generated from wrangler.jsonc for IDENTITY_ORIGIN (gitignored): a *.workers.dev origin uses the
    # account's free workers.dev address; any other host becomes a custom-domain route.
    run node -e '
      const fs = require("fs");
      const base = fs.readFileSync("wrangler.jsonc", "utf8").replace(/^\s*\/\/.*$/gm, "");
      const config = JSON.parse(base);
      const host = process.argv[1];
      if (host.endsWith(".workers.dev")) {
        if (!host.startsWith(config.name + ".")) {
          console.error("ERROR: a workers.dev origin must be https://" + config.name + ".<your-subdomain>.workers.dev");
          process.exit(1);
        }
        config.workers_dev = true;
        delete config.routes;
      } else {
        config.routes = [{ pattern: host, custom_domain: true }];
      }
      fs.writeFileSync("wrangler.deploy.jsonc", JSON.stringify(config, null, 2));
    ' "$host"
    run npx wrangler deploy --config wrangler.deploy.jsonc
  )
}

verify_deployment() {
  identity_known || $dry || fail "no Identity origin: run the resolve step first or set IDENTITY_ORIGIN in $SETTINGS"
  supabase_credentials
  step 'Verify: Auth hook, OAuth server, OIDC, JWKS and MCP discovery'
  run python3 ops/deploy/configure_mcp_auth.py verify --project-ref "$ref"
  step 'Verify: Auth settings and the live Identity sign-in page'
  run python3 ops/deploy/configure_identity_auth.py verify --project-ref "$ref" --identity-origin "$IDENTITY_ORIGIN" --passkeys "$IDENTITY_PASSKEYS"
}

preflight
case "$target" in
  resolve) resolve_identity ;;
  backend) deploy_backend ;;
  identity) deploy_identity ;;
  verify) verify_deployment ;;
  all) resolve_identity; deploy_backend; deploy_identity; verify_deployment ;;
esac

step 'Done'
if $dry; then echo '  Dry run only: nothing was changed.'
elif [[ "$target" == resolve ]]; then echo "  Resolved ${IDENTITY_ORIGIN} (nothing was changed)."
else
  echo "  ${target} finished for ${project_url}${IDENTITY_ORIGIN:+ and ${IDENTITY_ORIGIN}}."
  echo "  If sign-in stops issuing tokens: python3 ops/deploy/configure_mcp_auth.py disable --project-ref ${ref}"
fi
