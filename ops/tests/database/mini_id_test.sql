-- Checks of supabase/migrations on plain PostgreSQL after ops/tests/database/auth_stub.sql.
-- Every failure raises an exception (psql -v ON_ERROR_STOP=1 stops with a non-zero exit).
insert into auth.users (id, email, raw_app_meta_data) values
  ('11111111-1111-1111-1111-111111111111', 'admin@example.test', '{"mini_id_admin": true}'),
  ('22222222-2222-2222-2222-222222222222', 'user@example.test', '{}');
insert into private.oauth_client_audience (client_id, audience)
  values ('16d633b2-19ac-4e27-94ea-c3f576e74be5', 'https://lab.example.test/mcp');

-- The token hook: aud of a listed app becomes its address; any other token is unchanged.
set role supabase_auth_admin;
do $$ begin
  if private.access_token_hook('{"claims":{"client_id":"16d633b2-19ac-4e27-94ea-c3f576e74be5","aud":"authenticated"}}')
       #>> '{claims,aud}' <> 'https://lab.example.test/mcp' then raise exception 'app token did not get its audience'; end if;
  if private.access_token_hook('{"claims":{"aud":"authenticated"}}') #>> '{claims,aud}' <> 'authenticated'
    then raise exception 'direct token changed'; end if;
  if private.access_token_hook('{"claims":{"client_id":"not-a-uuid","aud":"authenticated"}}') #>> '{claims,aud}' <> 'authenticated'
    then raise exception 'invalid client_id changed the token'; end if;
end $$;
reset role;

-- A bad audience is refused.
do $$ begin
  insert into private.oauth_client_audience (client_id, audience) values (gen_random_uuid(), 'http://plain.example.test');
  raise exception 'non-https audience accepted';
exception when check_violation then null; end $$;

-- The admin overview: only a direct session of a user with the admin mark.
set role authenticated;
set request.jwt.claims = '{"role":"authenticated","sub":"11111111-1111-1111-1111-111111111111"}';
do $$ begin
  if jsonb_array_length(public.identity_admin_overview()->'users') <> 2 then raise exception 'admin overview incomplete'; end if;
end $$;
set request.jwt.claims = '{"role":"authenticated","sub":"11111111-1111-1111-1111-111111111111","client_id":"16d633b2-19ac-4e27-94ea-c3f576e74be5"}';
do $$ begin
  perform public.identity_admin_overview(); raise exception 'app token opened the admin overview';
exception when insufficient_privilege then null; end $$;
set request.jwt.claims = '{"role":"authenticated","sub":"22222222-2222-2222-2222-222222222222"}';
do $$ begin
  perform public.identity_admin_overview(); raise exception 'non-admin opened the admin overview';
exception when insufficient_privilege then null; end $$;
do $$ begin
  perform private.access_token_hook('{}'); raise exception 'a signed-in user can call the token hook';
exception when insufficient_privilege then null; end $$;
do $$ begin
  perform count(*) from private.oauth_client_audience; raise exception 'a signed-in user can read the audience table';
exception when insufficient_privilege then null; end $$;
reset role;

-- Notices to the Lab (lab_eventos): nothing without the secret; with it, only ids and the type.
insert into auth.users (id, email) values ('33333333-3333-3333-3333-333333333333', 'quiet@example.test');
do $$ begin
  if exists (select 1 from net.sent) then raise exception 'sent a notice without the secret'; end if;
end $$;
insert into vault.decrypted_secrets (name, decrypted_secret) values ('lab_hook_secret', 'test-secret');
insert into auth.users (id, email) values ('44444444-4444-4444-4444-444444444444', 'new@example.test');
update auth.users set raw_user_meta_data = '{"name":"Nova"}' where id = '44444444-4444-4444-4444-444444444444';
update auth.users set last_sign_in_at = now() where id = '44444444-4444-4444-4444-444444444444';
update auth.users set banned_until = now() + interval '1 day' where id = '44444444-4444-4444-4444-444444444444';
insert into auth.sessions (id, user_id, oauth_client_id)
  values ('55555555-5555-5555-5555-555555555555', '44444444-4444-4444-4444-444444444444', '16d633b2-19ac-4e27-94ea-c3f576e74be5');
update auth.sessions set refreshed_at = now() where id = '55555555-5555-5555-5555-555555555555';
delete from auth.sessions where id = '55555555-5555-5555-5555-555555555555';
delete from auth.users where id = '44444444-4444-4444-4444-444444444444';
do $$
declare got text;
begin
  select string_agg(body ->> 'type', ',' order by id) into got from net.sent;
  if got <> 'identity.created,identity.updated,identity.updated,session.started,session.refreshed,session.ended,identity.deleted'
    then raise exception 'unexpected notices: %', got; end if;
  if exists (select 1 from net.sent where url <> 'https://lab.danpowerhouse.com/hooks/mini-id'
             or headers ->> 'authorization' <> 'Bearer test-secret' or body ? 'email' or body ->> 'at' is null)
    then raise exception 'notice with wrong address, secret, an email or no time'; end if;
  if (select body ->> 'banned' from net.sent where body ->> 'type' = 'identity.updated' order by id desc limit 1) <> 'true'
    then raise exception 'ban not reported'; end if;
  if (select body ->> 'client_id' from net.sent where body ->> 'type' = 'session.started') <> '16d633b2-19ac-4e27-94ea-c3f576e74be5'
    then raise exception 'session notice without the OAuth app'; end if;
end $$;
set role authenticated;
do $$ begin
  perform private.notify_lab(); raise exception 'a signed-in user can call notify_lab';
exception when insufficient_privilege or feature_not_supported or undefined_function then null; end $$;
reset role;

select 'PASS: mini-ID database checks';
