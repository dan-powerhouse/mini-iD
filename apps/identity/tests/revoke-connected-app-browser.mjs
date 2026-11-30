// Run by the disposable OAuth/MCP harness with synthetic credentials on stdin.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createServerClient } from "@supabase/ssr";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const origin = "http://127.0.0.1:3000";
const connectedApps = `${origin}/account/connected-apps`;
const { publishableKey, clientName, accessToken, refreshToken } = JSON.parse(readFileSync(0, "utf8"));

const cookies = new Map();
const auth = createServerClient("http://127.0.0.1:54321", publishableKey, {
  cookies: {
    getAll: () => [...cookies.values()],
    setAll: (items) => {
      for (const { name, value } of items) cookies.set(name, { name, value });
    },
  },
});
const { data, error } = await auth.auth.setSession({ access_token: accessToken, refresh_token: refreshToken });
if (error || !data.session || !cookies.size) throw new Error("The disposable direct session could not be prepared");

const browser = await chromium.launch({ executablePath: process.env.FRONTEND_CHROMIUM, timeout: 15_000 });
try {
  const page = await browser.newPage();
  page.setDefaultTimeout(8_000);
  await page.goto(connectedApps, { timeout: 10_000 });
  await page.waitForURL(`${origin}/login`);

  await page.context().addCookies([...cookies.values()].map(cookie => ({ ...cookie, url: origin })));
  await page.goto(connectedApps, { timeout: 10_000 });
  await page.getByRole("heading", { name: "Connected apps" }).waitFor();
  await page.getByText(clientName, { exact: true }).waitFor();
  await page.getByText(`Manage access for ${clientName}`, { exact: true }).click();
  await page.getByRole("button", { name: "Revoke access", exact: true }).click();
  await page.getByText("App access revoked.", { exact: true }).waitFor();
  await page.getByText(clientName, { exact: true }).waitFor({ state: "hidden" });

  // Reload the canonical route to verify the app is gone without relying on
  // the server action's result query parameter or the current document.
  await page.goto(connectedApps, { timeout: 10_000 });
  await page.getByText("You don’t have any connected apps.", { exact: true }).waitFor();
  console.log("PASS: Chromium redirected a signed-out visitor and revoked the app from the signed-in form");
} finally {
  await browser.close();
}
