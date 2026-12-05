// Server only. The Supabase secret key (Worker secret SUPABASE_SECRET_KEY) is used for invitations,
// blocking and deleting accounts, and only after the signed-in person is confirmed as a mini-ID admin.
import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { isIdentityAdmin } from "./format";
import { serverKey } from "./invite.mjs";
import { getSupabaseServerClient } from "./supabase-server";

/** Admin API client, or null when the server key isn't configured. */
export function supabaseAdmin(): SupabaseClient | null {
  const key = serverKey(process.env.SUPABASE_SECRET_KEY);
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  if (!key || !url) return null;
  return createClient(url, key, { auth: { persistSession: false, autoRefreshToken: false, detectSessionInUrl: false } });
}

/**
 * The person signed in to mini-ID itself, if they are an admin. getUser() asks the Auth server, and
 * app_metadata can only be written with the secret key, never by the person.
 */
export async function currentAdmin() {
  const supabase = await getSupabaseServerClient();
  const { data: { user } } = await supabase.auth.getUser();
  if (!user || user.is_anonymous || !isIdentityAdmin(user.app_metadata)) return null;
  return user;
}
