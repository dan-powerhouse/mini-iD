import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";

export async function getSupabaseServerClient() {
  const store = await cookies();
  return createServerClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY!,
    {
      auth: { experimental: { passkey: true } },
      cookies: {
        getAll: () => store.getAll(),
        setAll: (items) => {
          try { for (const { name, value, options } of items) store.set(name, value, options); } catch { /* Middleware refreshes cookies during render. */ }
        },
      },
    },
  );
}
