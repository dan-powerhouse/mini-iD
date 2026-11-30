-- mini-ID como ID guarda-chuva (centrado no usuário, sem tenant).
-- 1) Audiência por cliente OAuth: cada app recebe tokens com o próprio endereço.
--    O mini-ID conhece os apps apenas como clientes OAuth; o que cada um pode
--    fazer é decidido dentro do próprio app.
-- 2) Admin do mini-ID como marca do usuário (app_metadata.mini_id_admin) e uma
--    visão só de leitura de usuários e clientes, sem chave secreta no frontend.

-- 1) Audiência por cliente ---------------------------------------------------
create table private.oauth_client_audience (
  client_id  uuid primary key,
  audience   text not null check (audience ~ '^https://[a-z0-9.-]+(:[0-9]+)?(/[^?#[:space:]]*)?$'),
  note       text,
  created_at timestamptz not null default statement_timestamp()
);
alter table private.oauth_client_audience enable row level security;
revoke all on private.oauth_client_audience from public, anon, authenticated;

-- O hook antigo (audiência do mini-registry por grant) continua igual, com outro nome.
alter function private.mcp_access_token_hook(jsonb) rename to registry_access_token_hook;

-- Mesmo nome que o Auth já chama: nenhuma configuração do Supabase muda.
create function private.mcp_access_token_hook(event jsonb) returns jsonb
language sql stable security definer set search_path = '' as $$
  select coalesce(
    (select jsonb_set(event, '{claims,aud}', to_jsonb(a.audience))
       from private.oauth_client_audience a
      where event#>>'{claims,client_id}' ~ '^[0-9a-fA-F-]{36}$'
        and a.client_id = (event#>>'{claims,client_id}')::uuid),
    private.registry_access_token_hook(event))
$$;
revoke all on function private.mcp_access_token_hook(jsonb) from public, anon, authenticated, service_role;
grant execute on function private.mcp_access_token_hook(jsonb) to supabase_auth_admin;

-- 2) Admin centrado no usuário -------------------------------------------------
-- Só sessão direta no mini-ID (token de app tem client_id e nunca vale aqui) e
-- a marca é conferida no banco a cada chamada, para revogar na hora.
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
