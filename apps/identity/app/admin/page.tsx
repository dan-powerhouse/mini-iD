import Link from "next/link";
import { redirect } from "next/navigation";
import { AuthCard } from "../../components/AuthCard";
import { when } from "../../lib/format";
import { getSupabaseServerClient } from "../../lib/supabase-server";
import { authConfigured } from "../../lib/ui-routes";

export const metadata = { title: "Admin" };

type Overview = {
  users: { id: string; email: string | null; created_at: string; last_sign_in_at: string | null; confirmed: boolean; admin: boolean; passkeys: number; apps: number }[];
  clients: { id: string; name: string | null; redirect_uris: string; audience: string | null; users: number }[];
};

/** Read-only, user-centric view. The database checks the admin mark on every call. */
export default async function Admin() {
  if (!authConfigured()) redirect("/login");
  const supabase = await getSupabaseServerClient();
  const { data: { user } } = await supabase.auth.getUser();
  if (!user || user.is_anonymous) redirect("/login");

  const { data, error } = await supabase.rpc("identity_admin_overview");
  const footer = <Link href="/account">Back to your account</Link>;
  if (error) {
    const forbidden = error.code === "42501";
    return (
      <AuthCard icon="alert" title={forbidden ? "Admins only" : "Admin unavailable"} footer={footer}
        description={forbidden ? "Your account isn’t a mini-ID admin." : "Try again shortly."}>
        <span />
      </AuthCard>
    );
  }
  const { users, clients } = data as Overview;

  return (
    <AuthCard icon="shield" title="mini-ID admin" description={`${users.length} people · ${clients.length} apps. Each app decides what people can do inside it.`} footer={footer}>
      <h2 className="section-title">People</h2>
      <ul className="scope-list connected-apps">
        {users.map((u) => (
          <li key={u.id}>
            <strong>{u.email ?? "No email"}{u.admin ? " · admin" : ""}{u.confirmed ? "" : " · unconfirmed"}</strong>
            <p><code className="uuid">{u.id}</code></p>
            <p>Joined {when(u.created_at)} · last sign-in {when(u.last_sign_in_at)} · {u.passkeys} passkey{u.passkeys === 1 ? "" : "s"} · {u.apps} app{u.apps === 1 ? "" : "s"}</p>
          </li>
        ))}
      </ul>

      <h2 className="section-title">Apps (OAuth clients)</h2>
      <ul className="scope-list connected-apps">
        {clients.map((c) => (
          <li key={c.id}>
            <strong>{c.name || "Unnamed app"}</strong>
            <p><code className="uuid">{c.id}</code></p>
            <p>{c.users} connected · tokens for {c.audience ?? "the default audience"}</p>
            <p className="subtle">Returns to {c.redirect_uris}</p>
          </li>
        ))}
      </ul>
    </AuthCard>
  );
}
