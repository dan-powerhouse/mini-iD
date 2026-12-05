import Link from "next/link";
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { AuthCard } from "../../components/AuthCard";
import { ConfirmActionForm } from "../../components/ConfirmActionForm";
import { InviteForm, type InviteState } from "../../components/InviteForm";
import { when } from "../../lib/format";
import { BLOCK_DURATION, canManage, inviteEmail, isBlocked } from "../../lib/invite.mjs";
import { invitationRecord } from "../../lib/service-invite.mjs";
import { currentAdmin, supabaseAdmin } from "../../lib/supabase-admin";
import { getSupabaseServerClient } from "../../lib/supabase-server";
import { authConfigured } from "../../lib/ui-routes";

export const metadata = { title: "Admin" };
const path = "/admin";

type Overview = {
  users: { id: string; email: string | null; created_at: string; last_sign_in_at: string | null; confirmed: boolean; admin: boolean; passkeys: number; apps: number }[];
  clients: { id: string; name: string | null; redirect_uris: string; audience: string | null; users: number }[];
};

const RESULTS: Record<string, { text: string; error?: boolean }> = {
  blocked: { text: "Account blocked. It can’t sign in or renew its tokens." },
  unblocked: { text: "Account unblocked." },
  deleted: { text: "Account deleted." },
  failed: { text: "That didn’t work. Try again.", error: true },
  "not-allowed": { text: "You can’t change your own account here.", error: true },
  "no-key": { text: "Invitations and blocking are off: the server key isn’t configured.", error: true },
};

async function invite(_state: InviteState, form: FormData): Promise<InviteState> {
  "use server";
  const admin = authConfigured() ? await currentAdmin() : null;
  if (!admin) redirect("/login");
  const api = supabaseAdmin();
  if (!api) return { ok: false, message: RESULTS["no-key"]!.text };
  const email = inviteEmail(form.get("email"));
  if (!email) return { ok: false, message: "Enter a valid email address." };
  const { data, error } = await api.auth.admin.inviteUserByEmail(email);
  if (!error) await api.auth.admin.updateUserById(data.user.id, { app_metadata: invitationRecord("mini-id-admin", admin.id) });
  if (error) {
    const exists = error.status === 422 || /already/i.test(error.message);
    return { ok: false, message: exists ? "This email already has an account." : "Couldn’t send the invitation. Try again." };
  }
  revalidatePath(path);
  return { ok: true, message: `Invitation sent to ${email}. The link in the email lets them in once.` };
}

async function setBlocked(userId: string, blocked: boolean, _state: null, _form: FormData): Promise<null> {
  "use server";
  const admin = authConfigured() ? await currentAdmin() : null;
  if (!admin) redirect("/login");
  if (!canManage(admin.id, userId)) redirect(`${path}?result=not-allowed`);
  const api = supabaseAdmin();
  if (!api) redirect(`${path}?result=no-key`);
  const { error } = await api.auth.admin.updateUserById(userId, { ban_duration: blocked ? BLOCK_DURATION : "none" });
  redirect(`${path}?result=${error ? "failed" : blocked ? "blocked" : "unblocked"}`);
}

async function removeAccount(userId: string, _state: null, _form: FormData): Promise<null> {
  "use server";
  const admin = authConfigured() ? await currentAdmin() : null;
  if (!admin) redirect("/login");
  if (!canManage(admin.id, userId)) redirect(`${path}?result=not-allowed`);
  const api = supabaseAdmin();
  if (!api) redirect(`${path}?result=no-key`);
  const { error } = await api.auth.admin.deleteUser(userId);
  redirect(`${path}?result=${error ? "failed" : "deleted"}`);
}

/** Only for mini-ID admins. The database checks the admin mark on every read; actions check it again. */
export default async function Admin({ searchParams }: { searchParams: Promise<{ result?: string | string[] }> }) {
  if (!authConfigured()) redirect("/login");
  const { result } = await searchParams;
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

  const api = supabaseAdmin();
  const banned = new Map<string, string | null>();
  if (api) {
    const list = await api.auth.admin.listUsers({ perPage: 1000 }).catch(() => null);
    for (const u of list?.data?.users ?? []) banned.set(u.id, (u as { banned_until?: string | null }).banned_until ?? null);
  }
  const notice = typeof result === "string" ? RESULTS[result] : undefined;

  return (
    <AuthCard icon="shield" title="mini-ID admin" description={`${users.length} people · ${clients.length} apps. Accounts are by invitation only. Each app decides what people can do inside it.`} footer={footer}>
      {notice && <p className={notice.error ? "notice error" : "notice"} role={notice.error ? "alert" : "status"}>{notice.text}</p>}

      <h2 className="section-title">Invite someone</h2>
      {api ? <InviteForm action={invite} /> : <p className="notice error" role="alert">{RESULTS["no-key"]!.text}</p>}

      <h2 className="section-title">People</h2>
      <ul className="scope-list connected-apps">
        {users.map((u) => {
          const blocked = isBlocked(banned.get(u.id) ?? null);
          const name = u.email ?? "this account";
          return (
            <li key={u.id}>
              <strong>{u.email ?? "No email"}{u.admin ? " · admin" : ""}{u.confirmed ? "" : " · invited, not accepted yet"}{blocked ? " · blocked" : ""}</strong>
              <p><code className="uuid">{u.id}</code></p>
              <p>Joined {when(u.created_at)} · last sign-in {when(u.last_sign_in_at)} · {u.passkeys} passkey{u.passkeys === 1 ? "" : "s"} · {u.apps} app{u.apps === 1 ? "" : "s"}</p>
              {api && canManage(user.id, u.id) && (
                <>
                  <ConfirmActionForm summary={blocked ? `Unblock ${name}` : `Block ${name}`}
                    explanation={blocked ? "They can sign in again." : "They can’t sign in or renew tokens. Tokens already issued expire within an hour."}
                    label={blocked ? "Unblock" : "Block"} pendingLabel="Saving…" action={setBlocked.bind(null, u.id, !blocked)} />
                  <ConfirmActionForm summary={`Delete ${name}`}
                    explanation="The account, its passkeys and its app authorizations are removed. They would need a new invitation."
                    label="Delete account" pendingLabel="Deleting…" action={removeAccount.bind(null, u.id)} />
                </>
              )}
            </li>
          );
        })}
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
