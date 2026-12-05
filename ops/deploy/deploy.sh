#!/usr/bin/env bash
# Deploy the Supabase side of mini-ID. The same script runs in GitHub Actions (.github/workflows/deploy.yml)
# and locally, with the same settings file and pinned tool versions. The Identity Worker is not
# deployed here: Cloudflare Workers Builds publishes apps/identity on every push to main.
#
#   bash ops/deploy/deploy.sh backend  [--dry-run]   database migrations, then everything in auth
#   bash ops/deploy/deploy.sh auth     [--dry-run]   token hook, Auth settings, OAuth apps, functions and buckets
#   bash ops/deploy/deploy.sh verify   [--dry-run]   read-only checks of the live project and sign-in page
#
# Public settings: ops/deploy/config/production.env (committed, read as data, never executed).
# Secrets, never written to disk or printed (environment secrets in CI, hidden prompt locally):
#   SUPABASE_ACCESS_TOKEN   all targets
#   SUPABASE_DB_PASSWORD    optional, backend: without it the Supabase CLI signs in to the database
#                           with a temporary login role created through the access token
#   SMTP_PASSWORD           auth/backend, only when the SMTP settings change (Cloudflare token, Email Sending: Edit)
# Never resets or seeds the database and never runs `supabase config push`.
# shellcheck source-path=SCRIPTDIR
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=lib/prereqs.sh
source ops/deploy/lib/prereqs.sh

SUPABASE_CLI_VERSION=2.76.8
SETTINGS=ops/deploy/config/production.env

usage() { echo 'Usage: bash ops/deploy/deploy.sh <backend|auth|verify> [--dry-run]' >&2; exit 2; }
step() { printf '\n== %s\n' "$*"; }
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

target="${1:-}"; mode="${2:-}"
case "$target" in backend|auth|verify) ;; *) usage ;; esac
case "$mode" in ''|--dry-run) ;; *) usage ;; esac
dry=false; [[ "$mode" == --dry-run ]] && dry=true
ci=false; [[ "${GITHUB_ACTIONS:-}" == true ]] && ci=true

run() { if $dry; then printf '  [dry-run] %s\n' "$*"; else "$@"; fi; }

# Locally: install what is missing (asking first). In CI the setup actions provide the tools.
ensure_tools git python node

# --- settings: KEY=VALUE lines for known keys only; nothing is sourced or evaluated ---
setting() {
  local value
  value="$(grep -E "^$1=" "$SETTINGS" | tail -n 1 | cut -d= -f2-)" || true
  printf '%s' "$value"
}
ref="$(setting SUPABASE_PROJECT_REF)"
IDENTITY_ORIGIN="$(setting IDENTITY_ORIGIN)"
IDENTITY_PASSKEYS="$(setting IDENTITY_PASSKEYS)"
SMTP_SENDER="$(setting SMTP_SENDER)"
[[ "$ref" =~ ^[a-z0-9]{20}$ ]] || fail "$SETTINGS: SUPABASE_PROJECT_REF is not a project ref"
[[ "$IDENTITY_ORIGIN" =~ ^https://[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] ||
  fail "$SETTINGS: IDENTITY_ORIGIN must be https://host"
[[ "$IDENTITY_PASSKEYS" =~ ^(on|off)$ ]] || fail "$SETTINGS: IDENTITY_PASSKEYS must be on or off"
[[ -z "$SMTP_SENDER" || "$SMTP_SENDER" =~ ^[A-Za-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$ ]] ||
  fail "$SETTINGS: SMTP_SENDER must be an email address"
smtp_args=(); [[ -n "$SMTP_SENDER" ]] && smtp_args=(--smtp-sender "$SMTP_SENDER")
identity_args=(--project-ref "$ref" --identity-origin "$IDENTITY_ORIGIN" --passkeys "$IDENTITY_PASSKEYS" "${smtp_args[@]}")
project_url="https://${ref}.supabase.co"

supabase_cli() {
  if [[ "$(supabase --version 2>/dev/null || true)" == "$SUPABASE_CLI_VERSION" ]]; then
    supabase "$@"
  else
    npx --yes "supabase@${SUPABASE_CLI_VERSION}" "$@"
  fi
}

secret() {  # secret NAME: from the environment, or a hidden prompt locally
  if $dry; then echo "  [dry-run] $1 from the environment or a hidden prompt"; return; fi
  if [[ -z "${!1:-}" ]]; then
    $ci && fail "$1 is not set in the production environment"
    local value; read -r -s -p "  $1: " value; echo
    printf -v "$1" '%s' "$value"
  fi
  [[ -n "${!1}" ]] || fail "$1 is required"
  export "${1?}"
}

preflight() {
  step "Preflight: ${target} → ${project_url}"
  git fetch --quiet origin main
  local branch; branch="$(git rev-parse --abbrev-ref HEAD)"
  if $ci; then branch="${GITHUB_REF_NAME:-$branch}"; fi
  if [[ "$branch" != main || -n "$(git status --porcelain)" || "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]]; then
    local head msg
    head="$(git rev-parse --short HEAD)"
    msg="deploy only from a clean main that matches origin/main (now: ${branch} ${head})"
    if $dry; then echo "  WARNING: $msg"; else fail "$msg"; fi
  fi
  python3 ops/ci/check-migration-history.py
  # Locally a person confirms the target; in CI the protected environment does.
  if ! $ci && ! $dry && [[ "$target" != verify ]]; then
    local confirm; read -r -p "Type the project ref to deploy ${target} to ${project_url}: " confirm
    [[ "$confirm" == "$ref" ]] || fail 'project ref did not match; nothing changed'
  fi
}

auth_steps() {
  step 'Auth 1/4 Token hook (private.access_token_hook)'
  run python3 ops/deploy/configure_auth_hook.py plan --project-ref "$ref"
  run python3 ops/deploy/configure_auth_hook.py apply --project-ref "$ref"
  step 'Auth 2/4 Auth settings: URLs, OAuth server, passkeys, email (SMTP)'
  run python3 ops/deploy/configure_identity_auth.py plan "${identity_args[@]}"
  run python3 ops/deploy/configure_identity_auth.py apply "${identity_args[@]}"
  step 'Auth 3/4 OAuth apps (ops/deploy/config/oauth-clients.json)'
  run python3 ops/deploy/oauth_clients.py apply --project-ref "$ref"
  step 'Auth 4/4 Edge Functions and Storage buckets (supabase/config.toml)'
  run python3 ops/deploy/project_state.py apply --project-ref "$ref"
}

deploy_backend() {
  secret SUPABASE_ACCESS_TOKEN
  if [[ -n "${SUPABASE_DB_PASSWORD:-}" ]]; then export SUPABASE_DB_PASSWORD; else unset SUPABASE_DB_PASSWORD; fi
  step 'Backend: database migrations'
  run supabase_cli link --project-ref "$ref"
  if $ci; then run supabase_cli db push --yes; else run supabase_cli db push; fi
  auth_steps
}

deploy_auth() {
  secret SUPABASE_ACCESS_TOKEN
  auth_steps
}

verify_deployment() {
  secret SUPABASE_ACCESS_TOKEN
  step 'Verify 1/3 Token hook, OAuth server, OIDC and JWKS'
  run python3 ops/deploy/configure_auth_hook.py verify --project-ref "$ref"
  step 'Verify 2/3 Auth settings and the live sign-in page'
  run python3 ops/deploy/configure_identity_auth.py verify "${identity_args[@]}"
  step 'Verify 3/3 No Edge Functions or Storage buckets outside supabase/config.toml'
  run python3 ops/deploy/project_state.py verify --project-ref "$ref"
}

preflight
case "$target" in
  backend) deploy_backend ;;
  auth) deploy_auth ;;
  verify) verify_deployment ;;
esac

step 'Done'
if $dry; then echo '  Dry run only: nothing was changed.'
else
  echo "  ${target} finished for ${project_url} and ${IDENTITY_ORIGIN}."
  [[ "$target" == verify ]] || echo "  If sign-in stops issuing tokens: python3 ops/deploy/configure_auth_hook.py disable --project-ref ${ref}"
fi
