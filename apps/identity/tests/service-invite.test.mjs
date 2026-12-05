import assert from "node:assert/strict";
import test from "node:test";
import { invitationRecord, inviteRequest, serviceFor } from "../lib/service-invite.mjs";

const TOKEN = "t".repeat(48);

test("only the configured service token is accepted", () => {
  assert.equal(serviceFor(`Bearer ${TOKEN}`, { LAB_INVITE_TOKEN: TOKEN }), "powerhouse-lab");
  for (const header of [undefined, "", TOKEN, `Bearer ${"x".repeat(48)}`, `Basic ${TOKEN}`, `Bearer ${TOKEN} extra`, "Bearer short"]) {
    assert.equal(serviceFor(header, { LAB_INVITE_TOKEN: TOKEN }), null, String(header));
  }
});

test("a missing or short secret never matches", () => {
  assert.equal(serviceFor(`Bearer ${TOKEN}`, {}), null);
  assert.equal(serviceFor("Bearer " + "a".repeat(32), { LAB_INVITE_TOKEN: "" }), null);
  assert.equal(serviceFor("Bearer " + "a".repeat(32), { LAB_INVITE_TOKEN: "a".repeat(16) }), null);
});

test("invite request needs a plain email; invited_by must be a UUID", () => {
  assert.deepEqual(inviteRequest({ email: " Ana@X.pt ", invited_by: "CE691ECD-CE03-4006-9D79-292D047EF647" }),
    { email: "ana@x.pt", invitedBy: "ce691ecd-ce03-4006-9d79-292d047ef647" });
  assert.deepEqual(inviteRequest({ email: "ana@x.pt", invited_by: "admin" }), { email: "ana@x.pt", invitedBy: null });
  for (const body of [null, "ana@x.pt", {}, { email: "nope" }]) assert.equal(inviteRequest(body), null);
});

test("the invitation record says who invited and through which service", () => {
  assert.deepEqual(invitationRecord("powerhouse-lab", "u1", "2026-12-05T00:00:00.000Z"),
    { invitation: { via: "powerhouse-lab", by: "u1", at: "2026-12-05T00:00:00.000Z" } });
});
