/** Short UTC timestamp for account and admin pages. */
export function when(value?: string | null) {
  if (!value) return "never";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" })} UTC`;
}

export function isIdentityAdmin(appMetadata: unknown) {
  return Boolean(appMetadata && typeof appMetadata === "object" && (appMetadata as Record<string, unknown>).mini_id_admin === true);
}
