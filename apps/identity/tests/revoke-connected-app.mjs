// Subprocess for the disposable OAuth/MCP acceptance test. Local API only.
import { readFileSync } from "node:fs";
import { createClient } from "@supabase/supabase-js";
import { readConnectedApps, revokeConnectedApp } from "../lib/connected-apps.ts";

function requireCondition(condition, message) {
  if (!condition) throw new Error(message);
}

const { publishableKey, clientId, accessToken, refreshToken } = JSON.parse(readFileSync(0, "utf8"));
const client = createClient("http://127.0.0.1:54321", publishableKey, {
  auth: { autoRefreshToken: false, persistSession: false, detectSessionInUrl: false },
});
const { data, error } = await client.auth.setSession({
  access_token: accessToken,
  refresh_token: refreshToken,
});
requireCondition(!error && data.session, "Could not initialize the direct test session");

const before = await readConnectedApps(client);
requireCondition(before.status === "ready" && before.grants.some(grant => grant.client.id === clientId),
  "Connected Apps did not list the native consent before revocation");
requireCondition(await revokeConnectedApp(client, clientId) === "revoked",
  "Connected Apps could not revoke the native consent");
const after = await readConnectedApps(client);
requireCondition(after.status === "ready" && !after.grants.some(grant => grant.client.id === clientId),
  "Connected Apps did not remove the revoked consent");
