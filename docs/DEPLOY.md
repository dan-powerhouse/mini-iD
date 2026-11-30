# Deploy

Production deploys run automatically: every push to `main` deploys the parts that changed, after one approval in GitHub. The same script runs locally with the same settings and tool versions.

## Go live (one time)

Works on a new computer (macOS or Debian/Ubuntu): the script installs what is missing (Homebrew on macOS, Git, GitHub CLI, Python 3.11+), asking first, then clones the repository to `~/mini-system`.

```sh
curl -fsSLo go-live.sh https://raw.githubusercontent.com/dan-powerhouse/mini-system/main/ops/deploy/go-live.sh && bash go-live.sh
```

Inside a checkout, `bash ops/deploy/go-live.sh` does the same.

Secrets already in GitHub (environment or repository level) are kept. For a missing one it asks for the [Supabase access token](https://supabase.com/dashboard/account/tokens) or the [Cloudflare API token](https://dash.cloudflare.com/profile/api-tokens) (**Edit Cloudflare Workers** template, your account only), checks it against its API, and sets a new random database password on Supabase without showing it. It creates the `production` environment (you as required reviewer, `main` only), creates the `workers.dev` subdomain if needed, offers to delete an unused `SUPABASE_SECRET_KEY`, offers to merge the open deploy pull requests and approve the first deploy, and finally protects `main` (pull requests, required checks `database`, `postgres-regression`, `mcp-typecheck`, `identity`, `gitleaks`).

### Workspace and MCP access (go-live step 5/5)

`python3 ops/deploy/bootstrap_access.py` (also offered as the last go-live step) gets the MCP working for Claude and ChatGPT. Run it on your own computer, not in CI: it asks for your account email, which must not appear in the public Actions logs. It asks for the Supabase access token, hidden, when `SUPABASE_ACCESS_TOKEN` is not set.

1. Makes the OAuth apps match `ops/deploy/config/oauth-clients.json`.
2. Opens a short-lived session as you: a sign-in link from the Auth admin API is exchanged at once for a session (no email). The session is kept in memory and signed out at the end.
3. Through the public Data API with that session, the same calls the Registry makes: `workspace_create` (or reuse of your only workspace; `--slug` picks one), then the platform procedures from [`registry/process-kinds`](../registry/README.md) (owner or admin only; see the ownership rules there), then `oauth_grant_issue` for each app: all 19 delegable operations (reads only for a viewer), valid 89 days.
4. A grant needs your consent to the app first (until C05 moves this into the consent screen). The script prints the MCP URL and each Client ID with where to paste them, waits up to 10 minutes (`--wait`) while you connect and approve, and grants each app as soon as you do. Then reconnect the app once: its first token was issued before the grant.

Run it again to add an app, renew the grants or update the platform procedures after a package version change. Exit code 3 means some app was not approved yet.

## What runs

| Change on `main` | Deployed |
|---|---|
| `supabase/**` | backend |
| `apps/identity/**` | Identity |
| `ops/deploy/**` (settings, deploy scripts), the deploy workflow | both |
| anything else | nothing |

Every deploy starts by resolving the Cloudflare account and the Identity origin from the token, and ends with `verify`. The run page shows a summary. **Actions → Deploy → Run workflow** deploys on demand (`all`, `backend`, `identity` or `verify`).

| Part | What `ops/deploy/deploy.sh` does |
|---|---|
| `resolve` | Cloudflare account and `https://mini-identity.<subdomain>.workers.dev`, unless set in the settings file |
| `backend` | `supabase link` and `db push` (no reset, no seed), exchange-cleanup secret in Edge secrets and Vault, five Edge Functions, MCP access-token hook, Auth URLs, OAuth server and passkeys for the Identity origin, and the OAuth apps in [`ops/deploy/config/oauth-clients.json`](../ops/deploy/config/oauth-clients.json) (public clients with PKCE; their client IDs appear in the run summary) |
| `identity` | Builds `apps/identity` for Cloudflare Workers (OpenNext) and publishes it on `workers.dev` or a custom domain |
| `verify` | Read-only: hook, OAuth server, OIDC, JWKS, MCP discovery, Auth settings and the live sign-in page |
| `all` | All of the above, in order |

## Settings and secrets

Public settings live in [`ops/deploy/config/production.env`](../ops/deploy/config/production.env) and are read as data, never executed. To move the Identity to a custom domain, set `IDENTITY_ORIGIN` there and merge; users whose passkey stops working are asked to sign in by email and create a new one.

| Secret | Steps | GitHub (environment `production`) | Local run |
|---|---|---|---|
| `SUPABASE_ACCESS_TOKEN` | backend, verify | environment secret | environment variable or hidden prompt |
| `SUPABASE_DB_PASSWORD` | backend, verify | environment secret | environment variable or hidden prompt |
| `CLOUDFLARE_API_TOKEN` | resolve, identity | environment secret | environment variable or hidden prompt |

Secrets are never written to the repository, printed or passed on a command line, and each reaches only the step that needs it. The generated exchange-cleanup secret is masked in logs and rotated on every backend deploy.

## Local run

From a clean `main` that matches GitHub (missing tools are installed first, asking):

```sh
bash ops/deploy/deploy.sh all --dry-run   # list the steps
bash ops/deploy/deploy.sh all             # deploy
```

If the access-token hook stops sign-in from issuing tokens: `python3 ops/deploy/configure_mcp_auth.py disable --project-ref <ref>`.
