-- Minimal stand-in for the Supabase roles and auth schema, so the mini-ID migration can be tested
-- on plain PostgreSQL (CI job "database"). Only what the migration and its test use.
do $$ declare r text; begin
  foreach r in array array['anon', 'authenticated', 'service_role', 'supabase_auth_admin'] loop
    if not exists (select 1 from pg_roles where rolname = r) then execute format('create role %I', r); end if;
  end loop;
end $$;
create schema auth;
create table auth.users (id uuid primary key, email text, created_at timestamptz, last_sign_in_at timestamptz, email_confirmed_at timestamptz, raw_app_meta_data jsonb default '{}', raw_user_meta_data jsonb default '{}', banned_until timestamptz, is_anonymous boolean default false);
create table auth.sessions (id uuid primary key, user_id uuid, created_at timestamptz default now(), refreshed_at timestamp, oauth_client_id uuid);
create table auth.webauthn_credentials (id uuid, user_id uuid);
create table auth.oauth_consents (id uuid, user_id uuid, client_id uuid, revoked_at timestamptz);
create table auth.oauth_clients (id uuid, client_name text, redirect_uris text, created_at timestamptz, deleted_at timestamptz);
create function auth.role() returns text language sql stable as $$ select coalesce(current_setting('request.jwt.claims', true)::jsonb->>'role','') $$;
create function auth.jwt() returns jsonb language sql stable as $$ select coalesce(current_setting('request.jwt.claims', true)::jsonb,'{}') $$;
create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('request.jwt.claims', true)::jsonb->>'sub','')::uuid $$;
grant usage on schema auth to authenticated;

-- Stand-ins for Supabase Vault and pg_net (lab_eventos migration): secrets by name, and every
-- net.http_post call recorded in net.sent so the test can read what would have been sent.
create schema vault;
create table vault.decrypted_secrets (name text primary key, decrypted_secret text);
create schema net;
create table net.sent (id bigserial primary key, url text, body jsonb, headers jsonb);
create function net.http_post(url text, body jsonb, params jsonb default '{}', headers jsonb default '{}', timeout_milliseconds int default 5000)
returns bigint language sql as $$ insert into net.sent (url, body, headers) values (url, body, headers) returning id $$;
