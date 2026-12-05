import { buildCallbackUrl } from "./auth-flow.mjs";


// What to do when a passkey stops working: passkeys belong to the address (domain) where they were
// created, so after mini-ID moves to a new address the old ones are no longer offered or accepted.
const renewHint = "continue with email below, then create a new passkey";
const messages = {
  cancelled: "The passkey request was cancelled.",
  interrupted: "The passkey request didn’t complete. Try again.",
  unavailable: "Passkeys are unavailable on this device.",
  expired: "The request expired. Try again.",
  failure: "Identity could not be verified.",
};
const signInMessages = {
  ...messages,
  interrupted: `The passkey request didn’t complete. Try again. If no passkey appeared, it may belong to a previous address of mini-ID or have been removed: ${renewHint}.`,
  "not-recognized": `This passkey isn’t recognized at this address. Passkeys stop working when mini-ID moves to a new address or when they are removed: ${renewHint}.`,
  "wrong-address": "Passkeys can’t be used at this address yet. Continue with email below.",
  failure: `Your passkey couldn’t be verified. Try again, or ${renewHint}.`,
};
const registrationMessages = {
  ...messages,
  "already-registered": "This device already has a passkey for mini-ID at this address. Use it the next time you sign in.",
  "wrong-address": "Passkeys can’t be created at this address. You can keep signing in with email.",
};
// Sign-in failures where an email link followed by a new passkey is the way forward.
const renewable = new Set(["interrupted", "not-recognized", "wrong-address", "failure"]);

function isRateLimited(error) {
  return error?.status === 429 || error?.code === "over_request_rate_limit";
}

function magicLinkResult(error, requestFailed = false) {
  if (isRateLimited(error)) {
    return { ok: false, kind: "rate-limited", message: "Please try again shortly." };
  }
  if (
    requestFailed ||
    error?.name === "AuthRetryableFetchError" ||
    error?.status === 0 ||
    error?.status >= 500
  ) {
    return {
      ok: false,
      kind: "unavailable",
      message: "Sign-in links are temporarily unavailable. Try again shortly.",
    };
  }
  // Keep account-specific failures indistinguishable from an accepted request.
  return { ok: true, kind: "link-sent" };
}

/** @param {any} error @param {"sign-in" | "registration"} operation */
function passkeyFailure(error, operation = "sign-in") {
  const code = String(error?.code ?? "").toLowerCase();
  const message = String(error?.message ?? "").toLowerCase();
  const name = String(error?.name ?? "").toLowerCase();
  const cause = String(error?.originalError?.name ?? error?.cause?.name ?? "").toLowerCase();
  const named = (value) => name === value || cause === value;

  let kind = "failure";
  if (named("aborterror") || code.includes("cancel") || code.includes("abort")) {
    kind = "cancelled";
  } else if (
    code === "passkey_disabled" ||
    code.includes("not_supported") ||
    message.includes("does not support webauthn") ||
    message.includes("experimental and disabled")
  ) {
    kind = "unavailable";
  } else if (code.includes("expired") || message.includes("challenge expired")) {
    kind = "expired";
  } else if (named("securityerror")) {
    // The relying party ID does not match this page's domain (configuration, not the user).
    kind = "wrong-address";
  } else if (operation === "registration" && (named("invalidstateerror") || code.includes("already_registered") || code.includes("already_exists"))) {
    kind = "already-registered";
  } else if (operation === "sign-in" && (code.includes("not_found") || code.includes("unknown_credential") || code === "invalid_credentials")) {
    kind = "not-recognized";
  } else if (named("notallowederror")) {
    kind = "interrupted";
  }

  const text = operation === "registration" ? registrationMessages : signInMessages;
  return /** @type {const} */ ({
    ok: false,
    kind,
    message: text[kind] ?? messages.failure,
    renew: operation === "sign-in" && renewable.has(kind),
  });
}

/**
 * @param {{
 *   client: any;
 *   callbackUrl: string;
 *   authorizationId?: string;
 *   passkeyAvailable?: boolean;
 * }} options
 */
export function createIdentityAdapter({
  client,
  callbackUrl,
  authorizationId,
  passkeyAvailable = false,
}) {
  async function inspectSession() {
    const { data, error } = await client.auth.getUser();
    const user = error ? null : data?.user;
    if (!user) {
      return { authenticated: false, confirmed: false, anonymous: false, hasPasskey: false };
    }

    const anonymous = user.is_anonymous === true;
    const confirmed = !anonymous && Boolean(user.email_confirmed_at || user.phone_confirmed_at);
    if (!confirmed) {
      return { authenticated: true, confirmed: false, anonymous, hasPasskey: false };
    }

    const listed = await client.auth.passkey.list();
    return {
      authenticated: true,
      confirmed: true,
      anonymous: false,
      hasPasskey: !listed.error && Array.isArray(listed.data) && listed.data.length > 0,
    };
  }

  return {
    passkeyAvailable,

    /** Sign-in link for an existing account. Accounts are created only by invitation. */
    async requestMagicLink(email) {
      try {
        const { error } = await client.auth.signInWithOtp({
          email,
          options: {
            emailRedirectTo: buildCallbackUrl(callbackUrl, authorizationId),
            shouldCreateUser: false,
          },
        });
        return magicLinkResult(error);
      } catch (error) {
        return magicLinkResult(error, true);
      }
    },

    inspectSession,

    async signInWithPasskey() {
      if (!passkeyAvailable) return passkeyFailure({ code: "passkey_disabled" });
      try {
        const { error } = await client.auth.signInWithPasskey();
        if (error) return passkeyFailure(error);
        return /** @type {const} */ ({ ok: true, kind: "authenticated", hasPasskey: true });
      } catch (error) {
        return passkeyFailure(error);
      }
    },

    async registerPasskey() {
      if (!passkeyAvailable) return passkeyFailure({ code: "passkey_disabled" }, "registration");
      try {
        const session = await inspectSession();
        if (!session.authenticated || !session.confirmed || session.anonymous) {
          return /** @type {const} */ ({ ok: false, kind: "failure", message: messages.failure });
        }
        const { error } = await client.auth.registerPasskey();
        if (error) return passkeyFailure(error, "registration");
        return /** @type {const} */ ({ ok: true, kind: "passkey-registered", hasPasskey: true });
      } catch (error) {
        return passkeyFailure(error, "registration");
      }
    },
  };
}
