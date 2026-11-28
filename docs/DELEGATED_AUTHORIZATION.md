# Delegated authorization — native OAuth 2.1 MCP access

`supabase/migrations/20261126180000_oauth_delegation.sql` implements C01–C03 and the database part of C04. It is not deployed to any hosted project and needs independent auth review before merge (AGENTS.md).

## Model

- A native Supabase OAuth access token is identity only. It never becomes a direct Registry session: the restrictive `direct_registry_principal` policies and every domain RPC still reject tokens that carry `client_id`.
- Registry access through OAuth requires a **grant** in `private.oauth_application_grant`: one workspace, one member, one native OAuth client, an explicit operation list, an expiry (at most 90 days) and an optional active App entity.
- The native Custom Access Token Hook sets a single MCP audience when the OAuth client and user have a current workspace grant with usable operations. It derives the resource from the Auth issuer as `<project URL>/functions/v1/mcp`. A token issued before the workspace grant retains the generic audience. The client must refresh or obtain a new access token after the grant is issued.
- `public.mcp_oauth_dispatch` is the single OAuth entry point. Identity comes only from the JWT that PostgREST has verified (`sub`, `client_id`, `session_id`); no tool or caller supplies user, client or session identifiers. In the same transaction as the business operation it rechecks membership and current role, the grant (operation, expiry, revocation, App), the confirmed native account, the registered client, a live native session bound to that client and unrevoked native consent. It then calls the same fixed domain RPCs as `mcp_dispatch`. No generic RPC forwarding.
- Discovery and dispatch use the same native account, client, session and consent checks. Issuance, discovery and workspace selection share the current grant eligibility rules. A viewer sees only the reads included in the grant, an inactive linked App makes the grant ineligible, and a stale grant from a removed workspace membership does not count toward default workspace selection. The OAuth `get_context` reports tools from the effective grant.
- Mutations take the workspace write lock before the check (same order as `require_write`), so concurrent revocation or role change cannot interleave with a write.
- Admitted operations have a request ticket in `private.oauth_request`. The direct OAuth RPC and MCP share a limit of 60 admitted operations per grant in a rolling 60-second window. PostgreSQL locks the grant before sampling the admission timestamp, counting tickets and admitting another operation. Replayed request IDs are refused. A rate-limited operation emits `mcp.rate_limit` with the grant, effective user and OAuth client. Accepted operations record one durable audit row per request.
- Authenticated discovery has its own rolling allowance of 60 requests in 60 seconds per user and OAuth client. It is shared across native sessions and between MCP catalog requests and the `mcp_oauth_session` POST RPC. MCP returns 429 when this allowance is exhausted. Tool calls and resource reads use the operation budget. Public OAuth resource metadata remains available for authorization discovery.

## Grant lifecycle (policy defaults — owner may tighten)

| RPC (authenticated, direct sessions only) | Rule |
|---|---|
| `oauth_grant_issue(workspace, client, operations, expires_at, app?)` | A member delegates only their own access, only to a client they already consented to; viewers cannot delegate mutations; a new grant for the same workspace/member/client supersedes the active one; audited |
| `oauth_grant_revoke(workspace, grant)` | The grantee or a workspace owner/admin; audited |
| `oauth_grant_list(workspace)` | Own grants; owners/admins see all |

Delegable operations: the nine compatibility tools, the two resources, the seven read tools and `get_entity_history`. Template/predicate management (`manage` scope) is not delegable.

## MCP Edge Function

- `Authorization: Bearer egt_…` keeps the existing opaque-credential path unchanged.
- `Authorization: Bearer <JWT>` uses `auth.getClaims()` and requires the exact project issuer and MCP audience, `client_id` and `session_id`. The same token goes to PostgREST, where both OAuth RPCs verify the audience against the issuer in the authenticated claims. Optional `Mcp-Workspace` selects among the granted workspaces.
- `GET /functions/v1/mcp/.well-known/oauth-protected-resource` returns RFC 9728 metadata naming the project's Auth server; 401 responses carry `WWW-Authenticate: Bearer resource_metadata="…"`.
- A generic or mismatched audience gets HTTP 401. A resource-bound token with a live native session and consent whose workspace grant was revoked gets HTTP 403 `NO_REGISTRY_GRANT`.

## Evidence

- `tests/identity/oauth_grants.sql` and `tests/identity/oauth_dispatch.sql` cover authorization, audience rejection and hook privileges against the native Auth schema.
- `tests/supabase/oauth_mcp.py` uses real Supabase Auth authorization-code + PKCE, checks the callback and state, then exercises the MCP adapter. It checks direct Registry isolation, scoped reads and writes, audit attribution, and workspace grant revocation.
- `tests/supabase/oauth_rate_limit.py --confirm-disposable` holds one accepted operation's transaction open while a second client calls the dispatcher using a native JWT. It verifies the last available slot, enforcement over MCP, audit attribution and renewed capacity after the window expires. It also verifies shared discovery quota and independent operation capacity. The application CI runner invokes this test on its disposable stack.
- The same test restores the workspace grant, refreshes the client's token and confirms MCP access. It then runs the Connected Apps server-side helpers on the user's own direct session with the pinned Identity SDK. The first subsequent MCP tool call must return 401 before the access token expires. The native OAuth endpoint must deny the latest refresh token, and the same direct Registry session must still read the test row. The test reports the elapsed time from invoking the Identity helper to the first MCP rejection, including subprocess startup and native consent verification.
- The [official MCP client test](../tests/README.md#official-mcp-client-and-oidc) verifies native ES256 ID-token issuance and rejection, discovery at revision `2026-07-28`, and tool and resource access with the audience-bound access token.

### Reproduce on a disposable local stack

Use Supabase CLI 2.76.8, Deno 2.9.6, Node 22, Python 3 and Docker, as in the Database gates workflow. From the repository root, use a fresh local project:

```sh
npm ci --prefix apps/identity
supabase start
supabase db reset --local
bash scripts/provision-native-local.sh --confirm-local
python3 tests/supabase/run_mcp_local.py --confirm-disposable
```

The runner uses the exact MCP adapter under Deno, the local Supabase API on port 54321 and synthetic accounts. CI invokes it through `run_application_local.py`. Restarting from the migrations reproduces the test environment. A restore drill with backed-up data, Storage and external configuration remains a separate release gate.

### Configure and verify a hosted project

Use Python 3.11 or later, an explicitly selected Supabase project and a Management API token supplied as `SUPABASE_ACCESS_TOKEN` by the approved secret store. Use the canonical `https://<project-ref>.supabase.co` origin for Auth and MCP in this procedure.

```sh
python3 scripts/configure_mcp_auth.py plan --project-ref "$SUPABASE_PROJECT_REF"
python3 scripts/configure_mcp_auth.py apply --project-ref "$SUPABASE_PROJECT_REF"
python3 scripts/configure_mcp_auth.py verify --project-ref "$SUPABASE_PROJECT_REF"
```

1. Run `plan` to see the hook settings that would change. Apply the reviewed migrations to the selected project before enabling the hook.
2. Run `apply`. The script checks the installed PostgreSQL function and its privileges through the read-only SQL endpoint. It changes the hook's enabled flag and URI, then reads back the state. An existing hook with a different URI requires separate review.
3. With native OAuth configured and MCP deployed, run `verify`. It checks the configured consent path and registration policy, the database privileges, the public Auth issuer and JWKS, and the advertised MCP resource. Use a fresh access token for grants that predate hook activation.
4. Run the hosted OAuth flow with a synthetic account and an approved pre-registered client. Confirm direct Registry access, delegated token issuance and resource access, ID-token rejection, and Connected Apps revocation. Repeat the authenticated checks through the planned signing-key rotation, then record the results from the intended MCP clients.

If the hook prevents Auth from issuing tokens, run `python3 scripts/configure_mcp_auth.py disable --project-ref "$SUPABASE_PROJECT_REF"` from the administrative recovery environment. This disables the configured MCP hook and preserves its URI. Verify that direct sign-in and access-token issuance recover. Delegated clients cannot obtain new resource-bound tokens until the hook is restored. For containment of existing access, use native consent revocation and workspace grant revocation. Re-run `plan` to determine the actual state after an interrupted request.

[Auth configuration API](https://supabase.com/docs/reference/api/v1-update-auth-service-config) · [Read-only SQL endpoint](https://supabase.com/docs/reference/api/v1-read-only-query)

## Remaining gates

- **C05 consent host:** `apps/identity` approves OAuth consent but does not yet ask which workspace/operations to grant; until then a member issues the grant with `oauth_grant_issue` from a direct session.
- **Browser and reconnect:** The local [Chromium acceptance](../tests/frontend/README.md#connected-apps-revocation-in-chromium) covers the Connected Apps form and subsequent MCP rejection. The workspace grant lifecycle after a new consent still needs acceptance.
- **Hosted audience binding:** run the versioned configuration and hosted verification procedure above before activating delegated clients.
- **Client registration:** dynamic client registration stays off (`config.toml`); clients are registered by an admin. Most MCP clients expect DCR or a pre-registered client ID — decide per client.
- **Hosted OIDC and rotation:** local ES256 issuance and ID-token rejection have passed. Verify hosted issuer and signing key rotation before activation.
- Protocol-level methods (`tools/list`, `initialize`) are not audited on the OAuth path; operations are.
- Real LLM-client interoperability and hosted validation remain open.

Official source: https://supabase.com/docs/guides/auth/oauth-server/token-security
