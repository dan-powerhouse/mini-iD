import assert from "node:assert/strict";
import test from "node:test";
import { BLOCK_DURATION, canManage, confirmableInvite, inviteEmail, isBlocked, serverKey } from "../lib/invite.mjs";

test("invite email is trimmed, lower-cased and must be a plain address", () => {
  assert.equal(inviteEmail("  Ana@Exemplo.PT "), "ana@exemplo.pt");
  for (const bad of ["", "ana", "ana@", "@x.pt", "a b@x.pt", "ana@x", "ana@-x.pt", null, 42, `${"a".repeat(250)}@x.pt`]) {
    assert.equal(inviteEmail(bad), null, String(bad));
  }
});

test("an admin cannot block or delete their own account", () => {
  const me = "ce691ecd-ce03-4006-9d79-292d047ef647";
  assert.equal(canManage(me, me), false);
  assert.equal(canManage(me, "11111111-2222-3333-4444-555555555555"), true);
  assert.equal(canManage(me, "not-an-id"), false);
  assert.equal(canManage(me, undefined), false);
});

test("blocked means banned until a future date", () => {
  const now = Date.parse("2026-12-05T00:00:00Z");
  assert.equal(isBlocked(null, now), false);
  assert.equal(isBlocked("2026-12-04T00:00:00Z", now), false);
  assert.equal(isBlocked("2126-12-05T00:00:00Z", now), true);
  assert.equal(isBlocked("garbage", now), false);
  assert.equal(BLOCK_DURATION, "876000h");
});

test("only invitation links with an opaque token are confirmed", () => {
  assert.equal(confirmableInvite("pkce_0123456789abcdef", "invite"), "pkce_0123456789abcdef");
  for (const [hash, type] of [["pkce_0123456789abcdef", "signup"], ["pkce_0123456789abcdef", "magiclink"], ["x", "invite"], ["a&b=c0123456", "invite"], [undefined, "invite"]]) {
    assert.equal(confirmableInvite(hash, type), null);
  }
});

test("the server key must be a Supabase secret key", () => {
  assert.equal(serverKey("sb_secret_0123456789abcdef"), "sb_secret_0123456789abcdef");
  for (const bad of ["sb_publishable_0123456789", "eyJhbGciOiJIUzI1NiJ9.x.y", "", undefined]) assert.equal(serverKey(bad), null);
});
