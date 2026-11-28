-- One administrative switch for Data API transactions and application adapters.
-- The hook schema stays outside the Data API's configured public schemas.
create schema api_hooks;
revoke all on schema api_hooks from public;
grant usage on schema api_hooks to anon,authenticated,service_role;

create table private.application_maintenance (
  singleton boolean primary key check (singleton),
  enabled boolean not null,
  changed_at timestamptz not null default clock_timestamp()
);
insert into private.application_maintenance(singleton,enabled) values(true,false);

create table private.application_maintenance_events (
  id bigint generated always as identity primary key,
  enabled boolean not null,
  changed_at timestamptz not null,
  actor name not null
);
alter table private.application_maintenance enable row level security;
alter table private.application_maintenance_events enable row level security;
revoke all on private.application_maintenance,private.application_maintenance_events
  from public,anon,authenticated,service_role;

create function private.set_application_maintenance(p_enabled boolean) returns boolean
language plpgsql set search_path='' as $$
declare
  changed timestamptz;
begin
  update private.application_maintenance
    set enabled=p_enabled,changed_at=clock_timestamp()
    where singleton and enabled is distinct from p_enabled
    returning changed_at into changed;
  if found then
    insert into private.application_maintenance_events(enabled,changed_at,actor)
    values(p_enabled,changed,session_user);
  end if;
  return (select enabled from private.application_maintenance where singleton);
end $$;
revoke all on function private.set_application_maintenance(boolean)
  from public,anon,authenticated,service_role;

create function api_hooks.require_application_available() returns void
language plpgsql stable security definer set search_path='' as $$
begin
  if (select enabled from private.application_maintenance where singleton) is distinct from false then
    raise exception 'APPLICATION_MAINTENANCE' using errcode='PT503';
  end if;
end $$;
revoke all on function api_hooks.require_application_available() from public;
grant execute on function api_hooks.require_application_available() to anon,authenticated,service_role;

-- Refuse to replace a hook configured in PostgreSQL. Scope the setting to this database.
do $$
begin
  if exists (
    select 1 from pg_catalog.pg_db_role_setting s
    cross join lateral unnest(s.setconfig) as config(setting)
    where s.setrole in (0,'authenticator'::regrole::oid)
      and (s.setdatabase=0 or s.setdatabase=(select oid from pg_catalog.pg_database where datname=current_database()))
      and config.setting like 'pgrst.db_pre_request=%'
      and config.setting not in ('pgrst.db_pre_request=', 'pgrst.db_pre_request=api_hooks.require_application_available')
  ) then
    raise exception 'An existing PostgREST pre-request hook requires review';
  end if;
  execute format('alter role authenticator in database %I set pgrst.db_pre_request = %L',
                 current_database(),'api_hooks.require_application_available');
end $$;

notify pgrst, 'reload config';
