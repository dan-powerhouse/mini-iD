-- mini-ID notifies the Powerhouse Lab of identity events (the company's "sympathetic" side):
--   identity.created | identity.updated  | identity.deleted   (auth.users)
--   session.started  | session.refreshed | session.ended      (auth.sessions; refreshed = token exchange)
-- Sent with pg_net (asynchronous: never delays or breaks a sign-in) to
-- https://lab.danpowerhouse.com/hooks/mini-id with Authorization: Bearer <secret>.
-- The secret lives in Vault (name lab_hook_secret) and, with the same value, in the Lab Worker
-- (MINI_ID_HOOK_SECRET). Without the secret in Vault nothing is sent. Only ids and the type; never email.

do $$ begin
  if exists (select 1 from pg_available_extensions where name = 'pg_net') then
    create extension if not exists pg_net with schema extensions;
  end if;
end $$;

create function private.notify_lab() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  secret text;
  row_new jsonb := case when tg_op = 'DELETE' then null else to_jsonb(new) end;
  row_old jsonb := case when tg_op = 'INSERT' then null else to_jsonb(old) end;
  r jsonb := coalesce(row_new, row_old);
  aviso jsonb;
begin
  select s.decrypted_secret into secret from vault.decrypted_secrets s where s.name = 'lab_hook_secret';
  if secret is null or secret = '' then return null; end if;

  if tg_table_name = 'users' then
    if coalesce((r ->> 'is_anonymous')::boolean, false) then return null; end if;
    aviso := jsonb_build_object(
      'type', case tg_op when 'INSERT' then 'identity.created' when 'DELETE' then 'identity.deleted' else 'identity.updated' end,
      'user_id', r ->> 'id');
    if tg_op = 'UPDATE' then
      aviso := aviso || jsonb_build_object('banned', coalesce((row_new ->> 'banned_until')::timestamptz > now(), false));
    end if;
  else
    aviso := jsonb_build_object(
      'type', case tg_op when 'INSERT' then 'session.started' when 'DELETE' then 'session.ended' else 'session.refreshed' end,
      'user_id', r ->> 'user_id',
      'session_id', r ->> 'id',
      'client_id', r ->> 'oauth_client_id');
  end if;

  perform net.http_post(
    url := 'https://lab.danpowerhouse.com/hooks/mini-id',
    body := jsonb_strip_nulls(aviso || jsonb_build_object('at', to_char(statement_timestamp() at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'))),
    headers := jsonb_build_object('content-type', 'application/json', 'authorization', 'Bearer ' || secret),
    timeout_milliseconds := 5000);
  return null;
end
$$;
revoke all on function private.notify_lab() from public, anon, authenticated, service_role;

create trigger lab_identity_created after insert on auth.users
  for each row execute function private.notify_lab();
create trigger lab_identity_updated after update of email, raw_user_meta_data, banned_until on auth.users
  for each row when (old.email is distinct from new.email
                     or old.raw_user_meta_data is distinct from new.raw_user_meta_data
                     or old.banned_until is distinct from new.banned_until)
  execute function private.notify_lab();
create trigger lab_identity_deleted after delete on auth.users
  for each row execute function private.notify_lab();

create trigger lab_session_started after insert on auth.sessions
  for each row execute function private.notify_lab();
create trigger lab_session_refreshed after update of refreshed_at on auth.sessions
  for each row when (old.refreshed_at is distinct from new.refreshed_at)
  execute function private.notify_lab();
create trigger lab_session_ended after delete on auth.sessions
  for each row execute function private.notify_lab();
