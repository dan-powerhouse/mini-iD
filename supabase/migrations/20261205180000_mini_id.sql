-- mini-ID: the only objects of mini-ID in the Supabase database, besides Supabase Auth itself.
--   private.oauth_client_audience   audience (aud) of each OAuth app
--   private.access_token_hook       Auth custom access token hook: aud per app
--   private.is_identity_admin()     the user is a mini-ID admin (app_metadata.mini_id_admin)
--   public.identity_admin_overview  read-only users and apps for the /admin page

create schema if not exists private;
revoke all on schema private from public, anon, authenticated, service_role;
grant usage on schema private to supabase_auth_admin;

-- Audience per OAuth app ------------------------------------------------------------------------
-- Filled by ops/deploy/oauth_clients.py from ops/deploy/config/oauth-clients.json.
create table private.oauth_client_audience (
  client_id  uuid primary key,
  audience   text not null check (audience ~ '^https://[a-z0-9.-]+(:[0-9]+)?(/[^?#[:space:]]*)?$'),
  note       text,
  created_at timestamptz not null default statement_timestamp()
);
alter table private.oauth_client_audience enable row level security;
revoke all on private.oauth_client_audience from public, anon, authenticated, service_role;

-- Token hook ----------------------------------------------------------------------------------
-- A token of an app listed above carries aud = its address. Every other token is unchanged.
create function private.access_token_hook(event jsonb) returns jsonb
language sql stable security definer set search_path = '' as $$
  select coalesce(
    (select jsonb_set(event, '{claims,aud}', to_jsonb(a.audience))
       from private.oauth_client_audience a
      where event #>> '{claims,client_id}' ~ '^[0-9a-fA-F-]{36}$'
        and a.client_id = (event #>> '{claims,client_id}')::uuid),
    event)
$$;
revoke all on function private.access_token_hook(jsonb) from public, anon, authenticated, service_role;
grant execute on function private.access_token_hook(jsonb) to supabase_auth_admin;

-- mini-ID admin -------------------------------------------------------------------------------
-- Only a direct mini-ID session (an app token has client_id) of a user with the admin mark,
-- checked on every call so removing the mark takes effect at once.
create function private.is_identity_admin() returns boolean
language sql stable security definer set search_path = '' as $$
  select auth.role() = 'authenticated'
     and auth.jwt()->>'client_id' is null
     and exists (select 1 from auth.users u
                  where u.id = auth.uid()
                    and not u.is_anonymous
                    and coalesce((u.raw_app_meta_data->>'mini_id_admin')::boolean, false))
$$;
revoke all on function private.is_identity_admin() from public, anon, authenticated, service_role;

create function public.identity_admin_overview() returns jsonb
language plpgsql stable security definer set search_path = '' as $$
begin
  if not private.is_identity_admin() then
    raise exception 'FORBIDDEN' using errcode = '42501';
  end if;
  return jsonb_build_object(
    'users', coalesce((
      select jsonb_agg(jsonb_build_object(
               'id', u.id,
               'email', u.email,
               'created_at', u.created_at,
               'last_sign_in_at', u.last_sign_in_at,
               'confirmed', u.email_confirmed_at is not null,
               'admin', coalesce((u.raw_app_meta_data->>'mini_id_admin')::boolean, false),
               'passkeys', (select count(*) from auth.webauthn_credentials w where w.user_id = u.id),
               'apps', (select count(*) from auth.oauth_consents c where c.user_id = u.id and c.revoked_at is null))
             order by u.created_at)
        from auth.users u where not u.is_anonymous), '[]'::jsonb),
    'clients', coalesce((
      select jsonb_agg(jsonb_build_object(
               'id', c.id,
               'name', c.client_name,
               'redirect_uris', c.redirect_uris,
               'audience', a.audience,
               'users', (select count(*) from auth.oauth_consents k where k.client_id = c.id and k.revoked_at is null))
             order by c.created_at)
        from auth.oauth_clients c
        left join private.oauth_client_audience a on a.client_id = c.id
       where c.deleted_at is null), '[]'::jsonb));
end $$;
revoke all on function public.identity_admin_overview() from public, anon, service_role;
grant execute on function public.identity_admin_overview() to authenticated;
