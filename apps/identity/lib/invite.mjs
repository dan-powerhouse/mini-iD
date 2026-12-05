// Pure rules for invitations and account blocking (tested in tests/invite.test.mjs).

/** Supabase has no "forever": a ban of 100 years. */
export const BLOCK_DURATION = "876000h";

const EMAIL = /^[^\s@]{1,64}@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;

/** Trimmed, lower-case address, or null if it isn't a plain email address. */
export function inviteEmail(value) {
  if (typeof value !== "string") return null;
  const email = value.trim().toLowerCase();
  return email.length <= 254 && EMAIL.test(email) ? email : null;
}

/** An admin never blocks or deletes their own account (that would lock mini-ID). */
export function canManage(adminId, targetId) {
  return typeof targetId === "string" && /^[0-9a-f-]{36}$/i.test(targetId) && targetId !== adminId;
}

/** Banned until a future date = blocked. */
export function isBlocked(bannedUntil, now = Date.now()) {
  if (!bannedUntil) return false;
  const until = Date.parse(bannedUntil);
  return Number.isFinite(until) && until > now;
}

/** Only invitation links are accepted on /auth/confirm, with a bounded opaque token. */
export function confirmableInvite(tokenHash, type) {
  return type === "invite" && typeof tokenHash === "string" && /^[A-Za-z0-9_-]{8,512}$/.test(tokenHash) ? tokenHash : null;
}

/** The server key must be a Supabase secret key, never the publishable one or a JWT. */
export function serverKey(value) {
  return typeof value === "string" && /^sb_secret_[A-Za-z0-9_-]{10,}$/.test(value) ? value : null;
}
