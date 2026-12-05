// Pure rules for POST /api/invite, the invitation entry for other services (tested in tests/service-invite.test.mjs).
import { createHash, timingSafeEqual } from "node:crypto";
import { inviteEmail } from "./invite.mjs";

/** Services allowed to invite, and the Worker secret that holds each one's token. */
export const SERVICES = { "powerhouse-lab": "LAB_INVITE_TOKEN" };

const digest = (value) => createHash("sha256").update(value).digest();

/** Which service sent this bearer token, or null. Compared in constant time; empty secrets never match. */
export function serviceFor(authorization, env) {
  const match = /^Bearer ([A-Za-z0-9_-]{32,256})$/.exec(authorization ?? "");
  if (!match) return null;
  for (const [service, secret] of Object.entries(SERVICES)) {
    const expected = env[secret];
    if (typeof expected === "string" && expected.length >= 32 && timingSafeEqual(digest(match[1]), digest(expected))) return service;
  }
  return null;
}

/** { email, invited_by? } → normalized request, or null. invited_by is the person in the calling service. */
export function inviteRequest(body) {
  if (!body || typeof body !== "object") return null;
  const email = inviteEmail(body.email);
  if (!email) return null;
  const by = body.invited_by;
  const invitedBy = typeof by === "string" && /^[0-9a-f-]{36}$/i.test(by) ? by.toLowerCase() : null;
  return { email, invitedBy };
}

/** What mini-ID records on the new account (app_metadata: only the server can write it). */
export function invitationRecord(service, invitedBy, at = new Date().toISOString()) {
  return { invitation: { via: service, by: invitedBy, at } };
}
