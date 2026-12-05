import Link from "next/link";
import { AuthCard, Icon } from "../../../components/AuthCard";
import { confirmableInvite } from "../../../lib/invite.mjs";
import type { AuthPageProps } from "../../../lib/pending-request";

export const metadata = { title: "Accept invitation" };

// The invitation email links here. Nothing is used until the person presses the button, so email
// scanners that open links can't spend the one-time invitation.
export default async function Page({ searchParams }: AuthPageProps) {
  const query = await searchParams;
  const token = confirmableInvite(query.token_hash, query.type);
  if (!token) {
    return (
      <AuthCard icon="alert" title="Invitation link isn’t valid" description="Ask the person who invited you for a new invitation.">
        <Link className="button primary" href="/login">Back to sign in <Icon name="arrow" /></Link>
      </AuthCard>
    );
  }
  return (
    <AuthCard icon="key" title="You’re invited to mini-ID" description="Accept to create your account. Next you’ll set up a passkey for signing in.">
      <form className="controls" action="/auth/confirm/accept" method="post">
        <input type="hidden" name="token_hash" value={token} />
        <button className="button primary" type="submit">Accept invitation <Icon name="arrow" /></button>
      </form>
    </AuthCard>
  );
}
