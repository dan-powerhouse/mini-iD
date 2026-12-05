import { NextResponse, type NextRequest } from "next/server";
import { invitationRecord, inviteRequest, serviceFor } from "../../../lib/service-invite.mjs";
import { supabaseAdmin } from "../../../lib/supabase-admin";

const reply = (body: unknown, status: number) =>
  NextResponse.json(body, { status, headers: { "Cache-Control": "no-store" } });

/**
 * Invitation entry for other services (today: the Powerhouse Lab). The caller proves itself with its
 * own token (Worker secret LAB_INVITE_TOKEN). Same invitation as /admin; answers with the account id.
 */
export async function POST(request: NextRequest) {
  const service = serviceFor(request.headers.get("authorization"), process.env);
  if (!service) return reply({ error: "UNAUTHORIZED" }, 401);
  const api = supabaseAdmin();
  if (!api) return reply({ error: "INVITES_DISABLED" }, 503);
  const input = inviteRequest(await request.json().catch(() => null));
  if (!input) return reply({ error: "INVALID_EMAIL" }, 400);

  const { data, error } = await api.auth.admin.inviteUserByEmail(input.email);
  if (error) {
    if (error.status === 422 || /already/i.test(error.message)) {
      const { data: page } = await api.auth.admin.listUsers({ perPage: 1000 });
      const existing = page?.users.find((u) => u.email?.toLowerCase() === input.email);
      return reply({ error: "ALREADY_EXISTS", user_id: existing?.id ?? null, email: input.email }, 409);
    }
    return reply({ error: "INVITE_FAILED" }, 502);
  }
  const id = data.user.id;
  await api.auth.admin.updateUserById(id, { app_metadata: invitationRecord(service, input.invitedBy) });
  return reply({ user_id: id, email: input.email, status: "invited" }, 201);
}
