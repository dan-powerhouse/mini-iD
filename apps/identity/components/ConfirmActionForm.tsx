"use client";

import { useActionState } from "react";

/** Same pattern as RevokeAppForm: the action stays behind an explicit second step. */
export function ConfirmActionForm({
  summary,
  explanation,
  label,
  pendingLabel,
  action,
}: {
  summary: string;
  explanation: string;
  label: string;
  pendingLabel: string;
  action: (state: null, form: FormData) => Promise<null>;
}) {
  const [, submit, pending] = useActionState(action, null);
  return (
    <details className="revoke-app">
      <summary>{summary}</summary>
      <form className="controls" action={submit}>
        <p>{explanation}</p>
        <button className="button secondary" type="submit" disabled={pending}>
          {pending ? pendingLabel : label}
        </button>
      </form>
    </details>
  );
}
