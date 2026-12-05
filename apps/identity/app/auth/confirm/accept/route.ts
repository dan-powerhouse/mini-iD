import { NextResponse, type NextRequest } from "next/server";
import { confirmableInvite } from "../../../../lib/invite.mjs";
import { getSupabaseServerClient } from "../../../../lib/supabase-server";
import { authConfigured } from "../../../../lib/ui-routes";

/** Uses the one-time invitation, signs the person in and sends them to set up a passkey. */
export async function POST(request: NextRequest) {
  const site = process.env.NEXT_PUBLIC_IDENTITY_BASE_URL || request.nextUrl.origin;
  const go = (path: string) => NextResponse.redirect(new URL(path, site), 303);
  if (!authConfigured()) return go("/auth/error?reason=configuration");
  // Only the form on our own page may post here (no sign-in into someone else's invitation).
  if (request.headers.get("origin") !== new URL(site).origin) return go("/auth/error?reason=link");
  const form = await request.formData().catch(() => null);
  const token = confirmableInvite(form?.get("token_hash"), "invite");
  if (!token) return go("/auth/error?reason=link");
  try {
    const supabase = await getSupabaseServerClient();
    const { error } = await supabase.auth.verifyOtp({ type: "invite", token_hash: token });
    if (error) return go("/auth/error?reason=link");
  } catch {
    return go("/auth/error?reason=link");
  }
  return go("/passkey/setup");
}
