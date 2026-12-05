"use client";

import { useActionState } from "react";
import { Icon } from "./AuthCard";

export type InviteState = { ok: boolean; message: string } | null;

export function InviteForm({ action }: { action: (state: InviteState, form: FormData) => Promise<InviteState> }) {
  const [state, submit, pending] = useActionState(action, null);
  return (
    <form className="email-form" action={submit}>
      <div className="field">
        <label htmlFor="invite-email">Email address</label>
        <Icon name="mail" />
        <input id="invite-email" name="email" type="email" autoComplete="off" autoCapitalize="none" spellCheck={false}
          placeholder="person@example.com" required readOnly={pending} />
      </div>
      <button className="button primary" type="submit" disabled={pending}>
        {pending ? "Sending…" : "Send invitation"}<Icon name="arrow" />
      </button>
      {state && <p className={state.ok ? "notice" : "notice error"} role={state.ok ? "status" : "alert"}>{state.message}</p>}
    </form>
  );
}
