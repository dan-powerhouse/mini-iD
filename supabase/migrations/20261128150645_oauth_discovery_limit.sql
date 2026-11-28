-- Discovery has no single workspace. Share a rolling allowance across sessions
-- for the same user and OAuth client while leaving operation quotas per grant.
create table private.oauth_discovery_window (
  user_id uuid not null references auth.users(id) on delete cascade,
  client_id uuid not null,
  admitted_at timestamptz[] not null default '{}' check (cardinality(admitted_at)<=60),
  primary key(user_id,client_id)
);
alter table private.oauth_discovery_window enable row level security;
revoke all on private.oauth_discovery_window from public,anon,authenticated,service_role;

-- Operations use this preflight for transport-level auth errors. The dispatcher
-- still authorizes and accounts for the operation under the grant lock.
create function public.mcp_oauth_access() returns jsonb
language plpgsql stable security definer set search_path='' as $$
declare p record; n timestamptz:=clock_timestamp();
begin
  select * into p from private.oauth_principal();
  if not private.oauth_session_active(p.u,p.c,p.s,n) then
    return jsonb_build_object('ok',false,'code','UNAUTHENTICATED');
  end if;
  return jsonb_build_object('ok',true,'hasGrant',exists(
    select 1 from private.oauth_effective_grants(p.u,p.c,n)
  ));
end $$;
revoke all on function public.mcp_oauth_access() from public,anon,authenticated,service_role;
grant execute on function public.mcp_oauth_access() to authenticated;

create or replace function public.mcp_oauth_session() returns jsonb
language plpgsql volatile security definer set search_path='' as $$
declare
  p record;
  n timestamptz:=clock_timestamp();
  recent timestamptz[];
  workspaces jsonb;
begin
  select * into p from private.oauth_principal();
  if not private.oauth_session_active(p.u,p.c,p.s,n) then
    return jsonb_build_object('ok',false,'code','UNAUTHENTICATED');
  end if;
  if not exists(select 1 from private.oauth_effective_grants(p.u,p.c,n)) then
    return jsonb_build_object('ok',true,'workspaces','[]'::jsonb);
  end if;

  insert into private.oauth_discovery_window(user_id,client_id) values(p.u,p.c)
  on conflict (user_id,client_id) do nothing;
  select admitted_at into recent from private.oauth_discovery_window
    where user_id=p.u and client_id=p.c for update;
  n:=clock_timestamp();
  if not private.oauth_session_active(p.u,p.c,p.s,n) then
    return jsonb_build_object('ok',false,'code','UNAUTHENTICATED');
  end if;
  select coalesce(jsonb_agg(jsonb_build_object('workspaceId',g.workspace_id,'operations',g.operations,
                                 'expiresAt',g.expires_at) order by g.workspace_id),'[]')
    into workspaces from private.oauth_effective_grants(p.u,p.c,n) g;
  if jsonb_array_length(workspaces)=0 then return jsonb_build_object('ok',true,'workspaces',workspaces); end if;

  recent:=array(select t from unnest(recent) t where t>n-interval '60 seconds');
  if cardinality(recent)>=60 then return jsonb_build_object('ok',false,'code','RATE_LIMITED'); end if;
  update private.oauth_discovery_window set admitted_at=array_append(recent,n)
    where user_id=p.u and client_id=p.c;
  return jsonb_build_object('ok',true,'workspaces',workspaces);
end $$;
