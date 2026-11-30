# Deploy

Production deploys run automatically: every push to `main` deploys the parts that changed, after one approval in GitHub. The same script runs locally with the same settings and tool versions.

## Go live (one time)

Create two tokens, then run one command in the mini-system checkout with the [GitHub CLI](https://cli.github.com):

1. [Supabase access token](https://supabase.com/dashboard/account/tokens).
2. [Cloudflare API token](https://dash.cloudflare.com/profile/api-tokens) from the **Edit Cloudflare Workers** template, limited to your account.
3. `bash scripts/go-live.sh`

The script creates the `production` environment (you as required reviewer, `main` only), checks both tokens against their APIs, sets a new random database password on Supabase and stores it without showing it, creates the `workers.dev` subdomain if the account has none, offers to merge the open deploy pull requests and approve the first deploy, and finally protects `main` (pull requests, required checks `database`, `postgres-regression`, `mcp-typecheck`, `identity`, `gitleaks`). Rerun it to rotate a token.

## What runs

| Change on `main` | Deployed |
|---|---|
| `supabase/**` | backend |
| `apps/identity/**` | Identity |
| `deploy/**`, deploy scripts, the deploy workflow | both |
| anything else | nothing |

Every deploy starts by resolving the Cloudflare account and the Identity origin from the token, and ends with `verify`. The run page shows a summary. **Actions → Deploy → Run workflow** deploys on demand (`all`, `backend`, `identity` or `verify`).

| Part | What `scripts/deploy.sh` does |
|---|---|
| `resolve` | Cloudflare account and `https://mini-identity.<subdomain>.workers.dev`, unless set in the settings file |
| `backend` | `supabase link` and `db push` (no reset, no seed), exchange-cleanup secret in Edge secrets and Vault, five Edge Functions, MCP access-token hook, Auth URLs, OAuth server and passkeys for the Identity origin |
| `identity` | Builds `apps/identity` for Cloudflare Workers (OpenNext) and publishes it on `workers.dev` or a custom domain |
| `verify` | Read-only: hook, OAuth server, OIDC, JWKS, MCP discovery, Auth settings and the live sign-in page |
| `all` | All of the above, in order |

## Settings and secrets

Public settings live in [`deploy/production.env`](../deploy/production.env) and are read as data, never executed. To move the Identity to a custom domain, set `IDENTITY_ORIGIN` there and merge; users whose passkey stops working are asked to sign in by email and create a new one.

| Secret | Steps | GitHub (environment `production`) | Local run |
|---|---|---|---|
| `SUPABASE_ACCESS_TOKEN` | backend, verify | environment secret | environment variable or hidden prompt |
| `SUPABASE_DB_PASSWORD` | backend, verify | environment secret | environment variable or hidden prompt |
| `CLOUDFLARE_API_TOKEN` | resolve, identity | environment secret | environment variable or hidden prompt |

Secrets are never written to the repository, printed or passed on a command line, and each reaches only the step that needs it. The generated exchange-cleanup secret is masked in logs and rotated on every backend deploy.

## Local run

From a clean `main` that matches GitHub:

```sh
bash scripts/deploy.sh all --dry-run   # list the steps
bash scripts/deploy.sh all             # deploy
```

If the access-token hook stops sign-in from issuing tokens: `python3 scripts/configure_mcp_auth.py disable --project-ref <ref>`.
