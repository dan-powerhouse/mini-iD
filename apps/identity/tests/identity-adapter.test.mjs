import assert from "node:assert/strict";
import test from "node:test";
import {
  authorizationRoute,
  buildCallbackUrl,
} from "../lib/auth-flow.mjs";
import { createIdentityAdapter } from "../lib/identity-adapter.mjs";

function fakeClient(overrides = {}) {
  const calls = { otp: [], signInPasskey: 0, registerPasskey: 0, listPasskeys: 0 };
  const auth = {
    async signInWithOtp(input) {
      calls.otp.push(input);
      return { data: {}, error: null };
    },
    async getUser() {
      return {
        data: {
          user: {
            id: "user_1",
            email_confirmed_at: "2026-08-28T12:00:00Z",
            is_anonymous: false,
          },
        },
        error: null,
      };
    },
    async signInWithPasskey() {
      calls.signInPasskey += 1;
      return { data: {}, error: null };
    },
    async registerPasskey() {
      calls.registerPasskey += 1;
      return { data: {}, error: null };
    },
    passkey: {
      async list() {
        calls.listPasskeys += 1;
        return { data: [{ id: "key_1" }], error: null };
      },
    },
    ...overrides,
  };
  return { client: { auth }, calls };
}

test("magic links preserve intent and only carry the opaque authorization id", async () => {
  const { client, calls } = fakeClient();
  const adapter = createIdentityAdapter({
    client,
    callbackUrl: "https://id.example",
    authorizationId: "auth_123",
    passkeyAvailable: true,
  });

  await adapter.requestMagicLink("known@example.com", "sign-in");
  await adapter.requestMagicLink("new@example.com", "sign-up");

  assert.equal(calls.otp[0].options.shouldCreateUser, false);
  assert.equal(calls.otp[1].options.shouldCreateUser, true);
  assert.equal(
    calls.otp[0].options.emailRedirectTo,
    "https://id.example/auth/callback?authorization_id=auth_123",
  );
});

test("an unknown email receives the same neutral response as an accepted request", async () => {
  const { client } = fakeClient({
    async signInWithOtp() {
      return { data: null, error: { status: 422, code: "otp_disabled", message: "Signups not allowed for otp" } };
    },
  });
  const adapter = createIdentityAdapter({ client, callbackUrl: "https://id.example" });
  assert.deepEqual(
    await adapter.requestMagicLink("unknown@example.com", "sign-in"),
    { ok: true, kind: "link-sent" },
  );
});

test("general email delivery outages give a retryable message", async () => {
  const outages = [
    async () => ({ data: null, error: { status: 503, code: "unexpected_failure" } }),
    async () => ({ data: null, error: { status: 0, name: "AuthRetryableFetchError" } }),
    async () => { throw new Error("network unavailable"); },
  ];
  for (const signInWithOtp of outages) {
    const { client } = fakeClient({ signInWithOtp });
    const adapter = createIdentityAdapter({ client, callbackUrl: "https://id.example" });
    assert.deepEqual(await adapter.requestMagicLink("person@example.com", "sign-in"), {
      ok: false,
      kind: "unavailable",
      message: "Sign-in links are temporarily unavailable. Try again shortly.",
    });
  }
});

test("HTTP 429 is classified without exposing provider text", async () => {
  const { client } = fakeClient({
    async signInWithOtp() {
      return { data: null, error: { status: 429, message: "provider secret detail" } };
    },
  });
  const adapter = createIdentityAdapter({ client, callbackUrl: "https://id.example" });
  assert.deepEqual(
    await adapter.requestMagicLink("person@example.com", "sign-in"),
    {
      ok: false,
      kind: "rate-limited",
      message: "Please try again shortly.",
    },
  );
});

test("full passkey sign-in ceremony maps success", async () => {
  const { client, calls } = fakeClient();
  const adapter = createIdentityAdapter({ client, callbackUrl: "https://id.example", passkeyAvailable: true });
  assert.deepEqual(
    await adapter.signInWithPasskey(),
    { ok: true, kind: "authenticated", hasPasskey: true },
  );
  assert.equal(calls.signInPasskey, 1);
});

test("passkey failures classify cancellation and unavailable configuration", async () => {
  const cancellation = new Error("cancelled");
  cancellation.name = "AbortError";
  const cancelledClient = fakeClient({
    async signInWithPasskey() { throw cancellation; },
  }).client;
  const disabledClient = fakeClient({
    async signInWithPasskey() {
      return { data: null, error: { code: "passkey_disabled", message: "disabled" } };
    },
  }).client;

  assert.equal(
    (await createIdentityAdapter({ client: cancelledClient, callbackUrl: "https://id.example", passkeyAvailable: true }).signInWithPasskey()).kind,
    "cancelled",
  );
  assert.equal(
    (await createIdentityAdapter({ client: disabledClient, callbackUrl: "https://id.example", passkeyAvailable: true }).signInWithPasskey()).kind,
    "unavailable",
  );
});

test("session inspection lists passkeys only for confirmed non-anonymous users", async () => {
  const eligible = fakeClient();
  const adapter = createIdentityAdapter({ client: eligible.client, callbackUrl: "https://id.example" });
  assert.deepEqual(await adapter.inspectSession(), {
    authenticated: true,
    confirmed: true,
    anonymous: false,
    hasPasskey: true,
  });
  assert.equal(eligible.calls.listPasskeys, 1);

  const anonymous = fakeClient({
    async getUser() {
      return { data: { user: { id: "anon", is_anonymous: true } }, error: null };
    },
  });
  assert.deepEqual(
    await createIdentityAdapter({ client: anonymous.client, callbackUrl: "https://id.example" }).inspectSession(),
    { authenticated: true, confirmed: false, anonymous: true, hasPasskey: false },
  );
  assert.equal(anonymous.calls.listPasskeys, 0);
});

test("registration rechecks session eligibility before creating a passkey", async () => {
  const eligible = fakeClient();
  const adapter = createIdentityAdapter({ client: eligible.client, callbackUrl: "https://id.example", passkeyAvailable: true });
  assert.deepEqual(await adapter.registerPasskey(), { ok: true, kind: "passkey-registered", hasPasskey: true });
  assert.equal(eligible.calls.registerPasskey, 1);

  const missing = fakeClient({
    async getUser() { return { data: { user: null }, error: null }; },
  });
  const blocked = await createIdentityAdapter({ client: missing.client, callbackUrl: "https://id.example", passkeyAvailable: true }).registerPasskey();
  assert.equal(blocked.ok, false);
  assert.equal(blocked.kind, "failure");
  assert.equal(missing.calls.registerPasskey, 0);
});

test("callback and authorization routes are reconstructed locally", () => {
  assert.equal(buildCallbackUrl("https://id.example/base", "auth /?"), "https://id.example/auth/callback?authorization_id=auth+%2F%3F");
  assert.equal(buildCallbackUrl("https://id.example", undefined), "https://id.example/auth/callback");
  assert.equal(authorizationRoute("auth /?"), "/oauth/consent?authorization_id=auth+%2F%3F");
  assert.equal(authorizationRoute(undefined), "/");
});

test("ambiguous WebAuthn interruption gets neutral retry guidance", async () => {
  const interruption = new DOMException("Internal browser detail", "NotAllowedError");
  const signIn = fakeClient({ async signInWithPasskey() { throw interruption; } });
  const setup = fakeClient({ async registerPasskey() { throw interruption; } });
  const options = { callbackUrl: "https://id.example", passkeyAvailable: true };

  for (const result of [
    await createIdentityAdapter({ ...options, client: signIn.client }).signInWithPasskey(),
    await createIdentityAdapter({ ...options, client: setup.client }).registerPasskey(),
  ]) {
    assert.equal(result.ok, false);
    assert.equal(result.kind, "interrupted");
    assert.doesNotMatch(result.message, /Internal browser detail|cancelled/i);
    assert.match(result.message, /try again/i);
  }
});

test("a passkey from a previous address points to email and a new passkey", async () => {
  const options = { callbackUrl: "https://id.example", passkeyAvailable: true };
  const unknown = fakeClient({
    async signInWithPasskey() { return { data: null, error: { code: "passkey_not_found", message: "internal detail" } }; },
  });
  const noneOffered = fakeClient({
    async signInWithPasskey() { throw new DOMException("Internal browser detail", "NotAllowedError"); },
  });
  const notRecognized = await createIdentityAdapter({ ...options, client: unknown.client }).signInWithPasskey();
  assert.equal(notRecognized.kind, "not-recognized");
  assert.equal(notRecognized.renew, true);
  assert.match(notRecognized.message, /new address/);
  assert.match(notRecognized.message, /continue with email below, then create a new passkey/);
  assert.doesNotMatch(notRecognized.message, /internal detail/);

  const interrupted = await createIdentityAdapter({ ...options, client: noneOffered.client }).signInWithPasskey();
  assert.equal(interrupted.renew, true);
  assert.match(interrupted.message, /previous address/);
});

test("a relying party that does not match the page is explained, not reported as a user error", async () => {
  const mismatch = new DOMException("The RP ID is invalid for this domain", "SecurityError");
  const options = { callbackUrl: "https://id.example", passkeyAvailable: true };
  const signIn = await createIdentityAdapter({ ...options, client: fakeClient({ async signInWithPasskey() { throw mismatch; } }).client }).signInWithPasskey();
  const setup = await createIdentityAdapter({ ...options, client: fakeClient({ async registerPasskey() { throw mismatch; } }).client }).registerPasskey();
  assert.equal(signIn.kind, "wrong-address");
  assert.match(signIn.message, /Continue with email/);
  assert.equal(setup.kind, "wrong-address");
  assert.equal(setup.renew, false);
  assert.match(setup.message, /keep signing in with email/);
  for (const result of [signIn, setup]) assert.doesNotMatch(result.message, /RP ID is invalid/);
});

test("creating a passkey that already exists on this device is not an error", async () => {
  const exists = new DOMException("Credential already registered", "InvalidStateError");
  const result = await createIdentityAdapter({
    client: fakeClient({ async registerPasskey() { throw exists; } }).client,
    callbackUrl: "https://id.example",
    passkeyAvailable: true,
  }).registerPasskey();
  assert.equal(result.kind, "already-registered");
  assert.equal(result.renew, false);
  assert.match(result.message, /already has a passkey/);
});

test("cancellation and unavailable devices never suggest renewing the passkey", async () => {
  const abort = new DOMException("aborted", "AbortError");
  const options = { callbackUrl: "https://id.example", passkeyAvailable: true };
  const cancelled = await createIdentityAdapter({ ...options, client: fakeClient({ async signInWithPasskey() { throw abort; } }).client }).signInWithPasskey();
  const unavailable = await createIdentityAdapter({ ...options, passkeyAvailable: false, client: fakeClient().client }).signInWithPasskey();
  assert.equal(cancelled.renew, false);
  assert.equal(unavailable.renew, false);
});
