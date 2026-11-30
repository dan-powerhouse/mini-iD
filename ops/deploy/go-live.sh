#!/usr/bin/env bash
# Put mini system in production with one command (safe to rerun, e.g. to rotate a token).
# Works on a new computer (macOS or Debian/Ubuntu): it installs Git, the GitHub CLI and Python if
# missing (asking first), clones the repository to ~/mini-system and continues from there.
#
#   bash ops/deploy/go-live.sh                     inside a checkout
#   curl -fsSLo go-live.sh https://raw.githubusercontent.com/dan-powerhouse/mini-system/main/ops/deploy/go-live.sh && bash go-live.sh
#
# Secrets already in GitHub (environment or repository level) are kept. Otherwise you paste two
# tokens; everything else is automatic:
#   1. GitHub environment "production": you as required reviewer, deployments from main only.
#   2. Secrets: the Supabase and Cloudflare tokens (hidden prompt, checked against their APIs) and a
#      new random database password, set on Supabase through its API. Sent to GitHub on stdin; never
#      printed, written to disk or put on a command line.
#   3. Optionally: merge the open pull requests that bring the deploy rails, approve and watch the
#      first deploy.
#   4. Branch protection on main: pull requests and the CI checks below must pass.
# shellcheck source-path=SCRIPTDIR
set -euo pipefail

REPO_SLUG=dan-powerhouse/mini-system
REQUIRED_CHECKS='["database","postgres-regression","mcp-typecheck","identity","gitleaks"]'
SETTINGS=ops/deploy/config/production.env

step() { printf '\n== %s\n' "$*"; }
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
ask() { local answer; read -r -p "$1 [y/N] " answer; [[ "$answer" =~ ^[Yy]$ ]]; }

# --- new computer: get the tools and the repository, then continue from the checkout -----------
bootstrap() {
  command -v curl >/dev/null || fail 'curl is required'
  local branch lib dir
  lib="$(mktemp)"
  branch=main
  curl -fsSL "https://raw.githubusercontent.com/${REPO_SLUG}/${branch}/ops/deploy/lib/prereqs.sh" -o "$lib" \
    || fail "could not download the setup helpers from github.com/${REPO_SLUG}"
  # shellcheck source=lib/prereqs.sh
  source "$lib"; rm -f "$lib"
  ensure_tools git gh python
  gh auth status >/dev/null 2>&1 || gh auth login
  dir="${MINI_DIR:-$HOME/mini-system}"
  if [[ -d "$dir/.git" ]]; then
    echo "  Using the existing checkout in ${dir}."
    git -C "$dir" fetch --quiet origin
  else
    gh repo clone "$REPO_SLUG" "$dir"
  fi
  git -C "$dir" checkout --quiet "$branch"
  git -C "$dir" pull --quiet --ff-only origin "$branch"
  exec bash "$dir/ops/deploy/go-live.sh"
}

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
if [[ -f "${script_dir}/lib/prereqs.sh" && -f "${script_dir}/config/production.env" ]]; then
  cd "${script_dir}/../.."
  # shellcheck source=lib/prereqs.sh
  source ops/deploy/lib/prereqs.sh
  ensure_tools git gh python
  gh auth status >/dev/null 2>&1 || gh auth login
else
  bootstrap
fi

repo="$(gh repo view --json nameWithOwner -q .nameWithOwner)" || fail 'run this inside the mini-system checkout'
ref="$(grep -E '^SUPABASE_PROJECT_REF=' "$SETTINGS" | cut -d= -f2-)"
[[ "$ref" =~ ^[a-z0-9]{20}$ ]] || fail "$SETTINGS has no SUPABASE_PROJECT_REF"
cat <<EOF
This puts mini system in production:
  GitHub repository  ${repo}
  Supabase project   ${ref}
Secrets already in GitHub are kept. Only if one is missing will you be asked for:
  a Supabase access token  (https://supabase.com/dashboard/account/tokens)
  a Cloudflare API token   (https://dash.cloudflare.com/profile/api-tokens,
                            template "Edit Cloudflare Workers", your account only)
EOF
ask 'Continue?' || fail 'nothing changed'

step '1/5 GitHub environment "production"'
user_id="$(gh api user -q .id)"
gh api -X PUT "repos/${repo}/environments/production" --input - >/dev/null <<EOF
{"wait_timer": 0, "reviewers": [{"type": "User", "id": ${user_id}}],
 "deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
EOF
if ! gh api "repos/${repo}/environments/production/deployment-branch-policies" -q '.branch_policies[].name' | grep -qx main; then
  gh api -X POST "repos/${repo}/environments/production/deployment-branch-policies" -f name=main -f type=branch >/dev/null
fi
echo "  Reviewer: $(gh api user -q .login); deployments from main only."

step '2/5 Secrets'
env_secrets="$(gh secret list --env production --repo "$repo" --json name -q '.[].name' 2>/dev/null || true)"
repo_secrets="$(gh secret list --repo "$repo" --json name -q '.[].name' 2>/dev/null || true)"
store() { printf '%s' "$2" | gh secret set "$1" --env production --repo "$repo"; echo "  Saved $1 in the production environment."; }
# A secret already in GitHub (environment or repository level) is kept as it is.
keep() {
  if grep -qx "$1" <<< "$env_secrets"; then echo "  $1: already set in the production environment."; return 0; fi
  if grep -qx "$1" <<< "$repo_secrets"; then echo "  $1: already set as a repository secret."; return 0; fi
  return 1
}

check_supabase_token() {
  CHECK_VALUE="$1" CHECK_REF="$ref" python3 - <<'PY'
import os, sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
ref, token = os.environ["CHECK_REF"], os.environ["CHECK_VALUE"]
try:
    with urlopen(Request(f"https://api.supabase.com/v1/projects/{ref}", headers={"Authorization": f"Bearer {token}"}), timeout=30):
        pass
except HTTPError as error:
    sys.exit(f"  Supabase rejected this token for project {ref} (HTTP {error.code}).")
except OSError:
    sys.exit("  Could not reach the Supabase API.")
print(f"  The token can manage project {ref}.")
PY
}

set_database_password() {
  # A new random password, applied on Supabase first and only then stored, so the two never disagree.
  SUPA_TOKEN="$1" CHECK_REF="$ref" python3 - <<'PY'
import json, os, secrets, sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
password = secrets.token_urlsafe(32)
request = Request(f"https://api.supabase.com/v1/projects/{os.environ['CHECK_REF']}/database/password", method="PATCH",
                  data=json.dumps({"password": password}).encode(),
                  headers={"Authorization": f"Bearer {os.environ['SUPA_TOKEN']}", "Content-Type": "application/json"})
try:
    with urlopen(request, timeout=60):
        pass
except (HTTPError, OSError) as error:
    sys.exit(f"  Could not set the database password ({getattr(error, 'code', 'network error')}).")
sys.stdout.write(password)
PY
}

supabase_token=""
if ! keep SUPABASE_ACCESS_TOKEN; then
  while true; do
    read -r -s -p '  Supabase access token: ' supabase_token; echo
    [[ -n "$supabase_token" ]] && check_supabase_token "$supabase_token" && break
    echo '  Try again, or press Ctrl+C to stop.'
  done
  store SUPABASE_ACCESS_TOKEN "$supabase_token"
fi

if ! keep SUPABASE_DB_PASSWORD; then
  if [[ -z "$supabase_token" ]]; then
    read -r -s -p '  Supabase access token (to set a new database password): ' supabase_token; echo
    check_supabase_token "$supabase_token" || fail 'the Supabase token was rejected'
  fi
  echo '  Setting a new random database password on Supabase (not shown)...'
  db_password="$(set_database_password "$supabase_token")" || fail 'could not set the database password'
  store SUPABASE_DB_PASSWORD "$db_password"
  unset db_password
fi
unset supabase_token

identity_origin=""
if ! keep CLOUDFLARE_API_TOKEN; then
  while true; do
    read -r -s -p '  Cloudflare API token: ' cloudflare_token; echo
    if [[ -n "$cloudflare_token" ]] && resolved="$(CLOUDFLARE_API_TOKEN="$cloudflare_token" CLOUDFLARE_ACCOUNT_ID="" python3 ops/deploy/cloudflare_resolve.py)"; then
      identity_origin="${resolved##*IDENTITY_ORIGIN=}"
      echo "  The token works; the Identity will be at ${identity_origin}"
      break
    fi
    echo '  Try again, or press Ctrl+C to stop.'
  done
  store CLOUDFLARE_API_TOKEN "$cloudflare_token"
  unset cloudflare_token
fi

# The deploy never needs the Supabase secret key; in GitHub it is only exposure.
if grep -qx SUPABASE_SECRET_KEY <<< "$repo_secrets" &&
    ask '  SUPABASE_SECRET_KEY is stored in GitHub but never used and grants full database access. Delete it?'; then
  gh secret delete SUPABASE_SECRET_KEY --repo "$repo" && echo '  Deleted SUPABASE_SECRET_KEY.'
fi

protect_main() {
  gh api -X PUT "repos/${repo}/branches/main/protection" --input - >/dev/null <<EOF
{"required_status_checks": {"strict": true, "contexts": ${REQUIRED_CHECKS}},
 "enforce_admins": false,
 "required_pull_request_reviews": {"required_approving_review_count": 0},
 "restrictions": null, "allow_force_pushes": false, "allow_deletions": false}
EOF
  echo "  main protected: pull requests only; required checks ${REQUIRED_CHECKS}."
}

step '3/5 Merge the deploy rails and run the first deploy'
if gh api "repos/${repo}/contents/.github/workflows/deploy.yml?ref=main" >/dev/null 2>&1; then
  echo '  The deploy workflow is already on main: every merge to main proposes a deploy.'
else
  head_pr="$(gh pr view --json number,baseRefName -q '"\(.number) \(.baseRefName)"' 2>/dev/null || true)"
  [[ -n "$head_pr" ]] || fail 'check out the pull request with the deploy rails first (gh pr checkout <number>)'
  read -r pr base <<< "$head_pr"
  prs=("$pr")
  if [[ "$base" != main ]]; then
    base_pr="$(gh pr list --head "$base" --state open --json number -q '.[0].number')"
    [[ -n "$base_pr" ]] || fail "pull request #${pr} is based on ${base}, which has no open pull request"
    prs=("$base_pr" "$pr")
  fi
  if ask "  Merge pull request(s) #${prs[*]} into main now? That starts the first deploy."; then
    for number in "${prs[@]}"; do
      gh pr edit "$number" --base main >/dev/null
      gh pr merge "$number" --merge
    done
    # Protect main right after the merges, so a failing first deploy cannot leave it open.
    protect_main
    protected=true
    sha="$(gh api "repos/${repo}/commits/main" -q .sha)"
    echo '  Waiting for the deploy run...'
    run_id=""
    for _ in {1..60}; do
      run_id="$(gh run list --workflow deploy.yml --branch main --json databaseId,headSha -q ".[] | select(.headSha == \"${sha}\") | .databaseId" | head -n 1)"
      [[ -n "$run_id" ]] && break
      sleep 5
    done
    [[ -n "$run_id" ]] || fail 'the deploy run did not start; open GitHub Actions to check'
    env_id=""
    for _ in {1..60}; do
      env_id="$(gh api "repos/${repo}/actions/runs/${run_id}/pending_deployments" -q '.[0].environment.id' 2>/dev/null || true)"
      [[ -n "$env_id" ]] && break
      sleep 5
    done
    if [[ -n "$env_id" ]] && ask '  Approve the production deploy now?'; then
      gh api -X POST "repos/${repo}/actions/runs/${run_id}/pending_deployments" \
        -F "environment_ids[]=${env_id}" -f state=approved -f comment='Approved from go-live.sh' >/dev/null
      gh run watch "$run_id" --exit-status || fail "the deploy failed: gh run view ${run_id} --log-failed"
      echo '  Deploy finished and verified.'
    else
      echo "  Approve it later in GitHub Actions (run ${run_id})."
    fi
  else
    echo '  Skipped. Merging the pull requests later starts the first deploy.'
  fi
fi

step '4/5 Branch protection on main'
if [[ "${protected:-}" == true ]]; then echo '  Already applied after the merges.'; else protect_main; fi

step '5/5 Workspace and MCP access for Claude and ChatGPT'
echo '  Creates your workspace and grants the OAuth apps access, waiting while you connect them.'
if ask '  Do it now?'; then
  python3 ops/deploy/bootstrap_access.py || echo '  Not finished. Run it again any time: python3 ops/deploy/bootstrap_access.py'
else
  echo '  Skipped. Run it any time: python3 ops/deploy/bootstrap_access.py'
fi

step 'Done'
echo "  Backend:  https://${ref}.supabase.co"
[[ -n "$identity_origin" ]] && echo "  Identity: ${identity_origin}"
echo '  From now on every merge to main proposes a deploy of what changed; approve it in Actions.'
