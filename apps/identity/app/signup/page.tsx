import { redirect } from "next/navigation";
import { pendingAuthorization, type AuthPageProps } from "../../lib/pending-request";
import { withAuthorization } from "../../lib/ui-routes";

// Accounts are created only by invitation (/admin). The old address explains that on the sign-in page.
export default async function Page({ searchParams }: AuthPageProps) {
  const query = await searchParams;
  redirect(withAuthorization("/login", await pendingAuthorization(query.authorization_id), { access: "invite-only" }));
}
