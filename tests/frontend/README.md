# Identity and Registry preview acceptance

Start both applications from their package directories with Node.js 22, using the checked-in npm lockfiles. Keep the Supabase settings empty for this preview run. Use the production build for the browser run so dev tools do not affect the focus order or the screenshots.

| App directory | Install and build | Start |
|---|---|---|
| `apps/identity` | `npm ci && npm run build` | `npm run start -- -p 3000` |
| `apps/registry` | `npm ci && npm run build` | `npm run start -- -p 43127` |

Run the browser checks from the repository root with Playwright 1.62.1 and its pinned Chromium installed in the test environment. Set `NODE_PATH` if that environment places Playwright outside the checkout. `FRONTEND_CHROMIUM` optionally selects an installed Chromium binary.

```sh
node --test tests/frontend/preview.test.mjs
```

Set `FRONTEND_SCREENSHOTS` to a directory outside the checkout to save the screenshots from a successful run. The checks cover reflow at 320 and 1440 CSS pixels, browser errors, Identity’s signed-out routes and callback failure, Registry’s Harbor search and record navigation, theme switching, and key response headers. These checks collect the first screenshots for review. Pixel baselines, automated accessibility checks, and manual screen-reader review are separate acceptance steps.

Run the hosted authentication tests against the real Identity and Registry deployments. Test email and passkey ceremonies, consent approval and rejection, concurrent requests, deep-link return, and logout and revocation. Verify that a relying-app OAuth token stays within its approved grants, including when sent directly to the Data API. Exercise a second relying application against the same hosted Identity and test real iPhone and Mac passkeys. Track the hosting and approved grant requirements in [Production v0](../../docs/PRODUCTION_V0.md).

## Native Registry authorization boundary

This check uses real access tokens issued by a disposable local Supabase instance for
the same member. It proves the password session can read a seeded record and the
native OAuth session can neither pass `registry_direct_session` nor read that record
through the direct Data API. From the repository root with the disposable Supabase
stack running:

```sh
python3 tests/supabase/oauth_mcp.py --confirm-disposable --registry-boundary-only
```

The full MCP integration also verifies that granting delegated operations leaves the
direct-session gate closed to the OAuth token.

## Connected Apps revocation in Chromium

Use a disposable local Supabase stack with the migrations and OAuth hook enabled. Start the production Identity build on `http://127.0.0.1:3000` with these settings:

```sh
export NEXT_PUBLIC_SUPABASE_URL=http://127.0.0.1:54321
export NEXT_PUBLIC_IDENTITY_BASE_URL=http://127.0.0.1:3000
export NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="$(supabase status -o env | sed -n 's/^PUBLISHABLE_KEY="\(sb_publishable_[^"]*\)"$/\1/p')"
: "${NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY:?Missing local publishable key}"
npm ci --prefix apps/identity
npm --prefix apps/identity run build
npm --prefix apps/identity run start -- -H 127.0.0.1 -p 3000
```

From a second terminal with Node 22, Deno 2.9.6, Playwright 1.62.1 and Chromium available, run:

```sh
python3 tests/supabase/run_mcp_local.py --confirm-disposable --browser
```

Use `NODE_PATH` and `FRONTEND_CHROMIUM` as above if needed. The test creates synthetic accounts and verifies the signed-out redirect. It seeds a real direct session in the browser, submits the Connected Apps form and confirms the app is gone after revisiting the canonical page. The same run checks that the next MCP call returns 401 before token expiry, that OAuth refresh is refused and that the direct Registry session still reads the test record.
