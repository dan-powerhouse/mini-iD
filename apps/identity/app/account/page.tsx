import Link from "next/link";
import { redirect } from "next/navigation";
import { AuthCard, Icon } from "../../components/AuthCard";
import { ConfirmActionForm } from "../../components/ConfirmActionForm";
import { isIdentityAdmin, when } from "../../lib/format";
import { getSupabaseServerClient } from "../../lib/supabase-server";
import { authConfigured } from "../../lib/ui-routes";

export const metadata = { title: "Your account" };
const path = "/account";

async function removePasskey(passkeyId: string, _state: null, _form: FormData): Promise<null> {
  "use server";

  if (!authConfigured()) redirect(path);
  const supabase = await getSupabaseServerClient();
  const { data: { user } } = await supabase.auth.getUser();
  if (!user) redirect("/login");
  const { error } = await supabase.auth.passkey.delete({ passkeyId });
  redirect(`${path}?result=${error ? "passkey-error" : "passkey-removed"}`);
}

export default async function Account({ searchParams }: { searchParams: Promise<{ result?: string | string[] }> }) {
  if (!authConfigured()) redirect("/login");
  const { result } = await searchParams;
  const supabase = await getSupabaseServerClient();
  const { data: { user } } = await supabase.auth.getUser();
  if (!user || user.is_anonymous) redirect("/login");

  const passkeys = await supabase.auth.passkey.list().then((r) => (r.error ? null : r.data ?? []), () => null);
  const admin = isIdentityAdmin(user.app_metadata);

  return (
    <AuthCard icon="shield" title="Your account" description="Your mini-ID is the same in every app that signs you in with it."
      footer={<Link href="/login">Back to mini-ID</Link>}>
      {result === "passkey-removed" && <p className="notice" role="status">Passkey removed.</p>}
      {result === "passkey-error" && <p className="notice error" role="alert">Couldn’t remove the passkey. Try again.</p>}

      <dl className="details">
        <div><dt>Email</dt><dd>{user.email ?? user.phone ?? "—"}</dd></div>
        <div><dt>Your mini-ID</dt><dd><code className="uuid">{user.id}</code></dd></div>
        <div><dt>Member since</dt><dd>{when(user.created_at)}</dd></div>
      </dl>
      <p className="subtle">Apps use this ID to recognise you. Share it with an app’s admin when they need to give you access.</p>

      <h2 className="section-title">Passkeys</h2>
      {passkeys === null ? (
        <p className="notice error" role="alert">Passkeys are unavailable right now.</p>
      ) : passkeys.length === 0 ? (
        <p className="notice">No passkeys yet. <Link href="/passkey/setup">Set one up</Link> to sign in without email links.</p>
      ) : (
        <ul className="scope-list connected-apps">
          {passkeys.map((p) => {
            const name = p.friendly_name || "Passkey";
            return (
              <li key={p.id}>
                <strong>{name}</strong>
                <p>Created {when(p.created_at)} · last used {when(p.last_used_at)}</p>
                <ConfirmActionForm summary={`Remove ${name}`} explanation="This device will no longer sign you in with this passkey."
                  label="Remove passkey" pendingLabel="Removing…" action={removePasskey.bind(null, p.id)} />
              </li>
            );
          })}
        </ul>
      )}

      <div className="controls">
        <Link className="button secondary" href="/account/connected-apps">Connected apps</Link>
        {admin && <Link className="button secondary" href="/admin"><Icon name="key" />Admin</Link>}
        <form className="controls" action="/sign-out/everywhere" method="post">
          <button className="button secondary" type="submit"><Icon name="exit" />Sign out on every device</button>
        </form>
      </div>
    </AuthCard>
  );
}
