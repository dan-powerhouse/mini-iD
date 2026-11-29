# Deploy

One script deploys production, locally or from GitHub Actions, with the same settings and tool versions.

| Part | What `scripts/deploy.sh` does |
|---|---|
| `backend` | `supabase link` and `db push` (no reset, no seed), exchange-cleanup secret in Edge secrets and Vault, five Edge Functions, MCP access-token hook, Auth URLs, OAuth server and passkeys for the Identity origin |
| `identity` | Builds `apps/identity` for Cloudflare Workers (OpenNext) and publishes it on the Identity custom domain |
| `verify` | Read-only: hook, OAuth server, OIDC, JWKS, MCP discovery, Auth settings and the live sign-in page |
| `all` | `backend`, then `identity`, then `verify` |

## Settings and secrets

Public settings live in [`deploy/production.env`](../deploy/production.env): project ref, publishable key, Identity origin, passkeys switch and Cloudflare account ID. The file is committed and read as data, never executed.

| Secret | Used by | GitHub (environment `production`) | Local |
|---|---|---|---|
| `SUPABASE_ACCESS_TOKEN` | backend, verify | environment secret | environment variable or hidden prompt |
| `SUPABASE_DB_PASSWORD` | backend, verify | environment secret | environment variable or hidden prompt |
| `CLOUDFLARE_API_TOKEN` | identity | environment secret | not needed: `npx wrangler login` |

Secrets are never written to the repository, printed or passed on a command line. In GitHub Actions each secret reaches only the step that needs it. The generated exchange-cleanup secret is masked in logs and rotated on every backend deploy.

## Run

From GitHub: **Actions → Deploy → Run workflow** on `main`, choose the part, then approve the `production` environment.

Locally, from a clean `main` that matches GitHub:

```sh
bash scripts/deploy.sh all --dry-run   # list the steps
bash scripts/deploy.sh all             # deploy
```

If the access-token hook stops sign-in from issuing tokens: `python3 scripts/configure_mcp_auth.py disable --project-ref <ref>`.
