-- Share live OAuth identity and grant eligibility between discovery and dispatch.
-- The public RPCs keep their existing signatures and grants.
create function private.oauth_session_active(p_user uuid,p_client uuid,p_session uuid,p_now timestamptz)
returns boolean language sql stable set search_path='' as $$
 select exists (
  select 1 from auth.sessions s
  join auth.users u on u.id=s.user_id
  join auth.oauth_clients c on c.id=s.oauth_client_id
  join auth.oauth_consents consent on consent.user_id=u.id and consent.client_id=c.id
  where s.id=p_session and u.id=p_user and c.id=p_client
    and (s.not_after is null or s.not_after>p_now)
    and not u.is_anonymous and u.deleted_at is null
    and (u.banned_until is null or u.banned_until<=p_now)
    and (u.email_confirmed_at is not null or u.phone_confirmed_at is not null)
    and c.deleted_at is null and consent.revoked_at is null
 )
$$;

create function private.oauth_effective_grants(p_user uuid,p_client uuid,p_now timestamptz)
returns table(grant_id uuid,workspace_id uuid,operations text[],expires_at timestamptz)
language sql stable set search_path='' as $$
 select g.id,g.workspace_id,effective.operations,g.expires_at
 from private.oauth_application_grant g
 join public.workspace_member m on m.workspace_id=g.workspace_id and m.user_id=g.user_id
 cross join lateral (
  select array(
   select a.operation from unnest(g.operations) with ordinality a(operation,position)
   where m.role<>'viewer' or not private.oauth_mutation(a.operation)
   order by a.position
  ) as operations
 ) effective
 where g.user_id=p_user and g.client_id=p_client and g.revoked_at is null and g.expires_at>p_now
   and cardinality(effective.operations)>0
   and (g.app_id is null or exists (
    select 1 from public.entity e
    where e.workspace_id=g.workspace_id and e.id=g.app_id and e.kind='app' and e.status='active'
   ))
$$;

revoke all on function private.oauth_session_active(uuid,uuid,uuid,timestamptz),
 private.oauth_effective_grants(uuid,uuid,timestamptz) from public,anon,authenticated,service_role;

create or replace function private.mcp_access_token_hook(event jsonb) returns jsonb
language sql stable security definer set search_path='' as $$
 select case when resource.url is not null and exists(
  select 1 from private.oauth_effective_grants(
   nullif(event#>>'{claims,sub}','')::uuid,
   nullif(event#>>'{claims,client_id}','')::uuid,
   statement_timestamp()
  )
 ) then jsonb_set(event,'{claims,aud}',to_jsonb(resource.url))
 else event end
 from (select private.mcp_resource_for_issuer(event#>>'{claims,iss}') as url) resource
$$;

create or replace function private.oauth_grant_check(w uuid,u uuid,c uuid,s uuid,op text) returns uuid
language plpgsql security definer set search_path='' as $$
declare selected uuid; n timestamptz;
begin
 if w is null or u is null or c is null or s is null or op is null then
  raise exception 'FORBIDDEN' using errcode='42501';
 end if;
 perform 1 from public.workspace where id=w for share;
 perform 1 from public.workspace_member where workspace_id=w and user_id=u for share;
 select id into selected from private.oauth_application_grant
  where workspace_id=w and user_id=u and client_id=c and revoked_at is null for share;
 n:=clock_timestamp();
 if selected is null or not private.oauth_session_active(u,c,s,n) or not exists(
  select 1 from private.oauth_effective_grants(u,c,n) g
  where g.grant_id=selected and op=any(g.operations)
 ) then raise exception 'FORBIDDEN' using errcode='42501'; end if;
 return selected;
end $$;

create or replace function public.mcp_oauth_session() returns jsonb
language plpgsql stable security definer set search_path='' as $$
declare p record; n timestamptz:=clock_timestamp();
begin
 select * into p from private.oauth_principal();
 if not private.oauth_session_active(p.u,p.c,p.s,n) then
  return jsonb_build_object('ok',false,'code','UNAUTHENTICATED');
 end if;
 return jsonb_build_object('ok',true,'workspaces',coalesce((
  select jsonb_agg(jsonb_build_object('workspaceId',g.workspace_id,'operations',to_jsonb(g.operations),
                                     'expiresAt',g.expires_at) order by g.workspace_id)
  from private.oauth_effective_grants(p.u,p.c,n) g
 ),'[]'));
end $$;

create or replace function public.mcp_oauth_dispatch(p_request_id uuid,p_operation text,p_args jsonb,p_workspace_id uuid default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare p record; w uuid:=p_workspace_id; g private.oauth_application_grant; r public.workspace_role; result jsonb; code text; mut boolean; scopes text[]; k int;
 prior_sub text; prior_claims text; prior_req text; prior_grant text; n timestamptz:=clock_timestamp();
begin
 select * into p from private.oauth_principal();
 if p.u is null or p.c is null or p.s is null or p_request_id is null then return jsonb_build_object('ok',false,'code','UNAUTHENTICATED'); end if;
 if p_operation is null or jsonb_typeof(p_args) is distinct from 'object' then return jsonb_build_object('ok',false,'code','VALIDATION_ERROR'); end if;
 if w is null then
  if not private.oauth_session_active(p.u,p.c,p.s,n) then
   return jsonb_build_object('ok',false,'code','FORBIDDEN');
  end if;
  select count(*),min(effective.workspace_id::text)::uuid into k,w
  from private.oauth_effective_grants(p.u,p.c,n) effective;
  if k>1 then return jsonb_build_object('ok',false,'code','WORKSPACE_REQUIRED'); end if;
  if w is null then return jsonb_build_object('ok',false,'code','FORBIDDEN'); end if;
 end if;
 mut:=private.oauth_mutation(p_operation);
 -- Mutations take the workspace write lock first (same order as require_write).
 if mut then perform 1 from public.workspace where id=w for update; else perform 1 from public.workspace where id=w for share; end if;
 begin
  select * into g from private.oauth_application_grant where id=private.oauth_grant_check(w,p.u,p.c,p.s,p_operation);
 exception when insufficient_privilege then
  -- Audit the refusal against the member's active grant when one exists;
  -- otherwise record it as a security event (no workspace actor to attribute).
  select * into g from private.oauth_application_grant where workspace_id=w and user_id=p.u and client_id=p.c and revoked_at is null;
  if found then perform private.oauth_audit(g,p_request_id,'mcp.'||left(p_operation,64),false,jsonb_build_object('code','FORBIDDEN'));
  else insert into private.security_event_log(request_id,event,metadata) values(p_request_id,'oauth_grant_denied',jsonb_build_object('operation',left(p_operation,64)));
  end if;
  return jsonb_build_object('ok',false,'code','FORBIDDEN');
 end;
 delete from private.oauth_request where grant_id=g.id and at<n-interval '1 day';
 if (select count(*) from private.oauth_request where grant_id=g.id and at>n-interval '60 seconds')>=60 then
  perform private.oauth_audit(g,p_request_id,'mcp.rate_limit',false,jsonb_build_object('code','RATE_LIMITED'));
  return jsonb_build_object('ok',false,'code','RATE_LIMITED');
 end if;
 begin
  insert into private.oauth_request(grant_id,request_id,at) values(g.id,p_request_id,n);
 exception when unique_violation then return jsonb_build_object('ok',false,'code','INVALID_REQUEST'); end;
 select role into r from public.workspace_member where workspace_id=w and user_id=p.u;
 scopes:=case when r<>'viewer' and exists(select 1 from unnest(g.operations) x where private.oauth_mutation(x)) then array['read','write'] else array['read'] end;
 prior_sub:=current_setting('request.jwt.claim.sub',true); prior_claims:=current_setting('request.jwt.claims',true); prior_req:=current_setting('entitygraph.mcp_request',true); prior_grant:=current_setting('entitygraph.oauth_grant',true);
 begin
  -- Run the domain RPCs as the member's direct principal for this statement only.
  perform set_config('request.jwt.claim.sub',p.u::text,true);
  perform set_config('request.jwt.claims',jsonb_build_object('sub',p.u,'role','authenticated')::text,true);
  perform set_config('entitygraph.mcp_request',p_request_id::text,true);
  perform set_config('entitygraph.oauth_grant',g.id::text,true);
  case p_operation
   when 'search_entities' then result:=public.entity_search(w,p_args);
   when 'get_entity' then result:=public.entity_get(w,(p_args->>'id')::uuid);
   when 'create_entity' then result:=jsonb_build_object('entity',to_jsonb(public.entity_create(w,p_args))-'search_vector');
   when 'update_entity' then result:=jsonb_build_object('entity',to_jsonb(public.entity_update(w,(p_args->>'id')::uuid,(p_args->>'expectedVersion')::int,p_args-'id'-'expectedVersion'))-'search_vector');
   when 'archive_entity' then result:=jsonb_build_object('entity',to_jsonb(public.entity_archive(w,(p_args->>'id')::uuid,(p_args->>'expectedVersion')::int))-'search_vector');
   when 'create_relation' then result:=jsonb_build_object('relation',to_jsonb(public.relation_create(w,(p_args->>'fromId')::uuid,(p_args->>'toId')::uuid,p_args->>'predicate',coalesce(p_args->'attributes','{}'),(p_args->>'validFrom')::timestamptz,(p_args->>'validTo')::timestamptz)));
   when 'update_relation' then result:=jsonb_build_object('relation',to_jsonb(public.relation_update(w,(p_args->>'id')::uuid,(p_args->>'expectedVersion')::int,p_args-'id'-'expectedVersion')));
   when 'delete_relation' then perform public.relation_delete(w,(p_args->>'id')::uuid); result:='{"success":true}';
   when 'traverse' then result:=public.registry_traverse(w,(p_args->>'startId')::uuid,(p_args->>'depth')::int,coalesce(p_args->>'direction','both'),case when p_args?'predicates' then array(select jsonb_array_elements_text(p_args->'predicates')) end,coalesce((p_args->>'maxNodes')::int,500));
   when 'resource_predicates' then select coalesce(jsonb_agg(to_jsonb(x) order by name),'[]') into result from public.predicate_registry x where workspace_id=w;
   when 'resource_template' then select to_jsonb(x) into result from public.type_templates x where workspace_id=w and kind::text=p_args->>'kind' and type=p_args->>'type'; if result is null then raise exception 'NOT_FOUND'; end if;
   when 'get_context','list_templates','get_template','list_predicates','get_dashboard','run_path_report','list_saved_views' then result:=private.mcp_read_tool(w,p.u,r,scopes,p_operation,p_args);
   when 'get_entity_history' then result:=private.mcp_golden_tool(w,p.u,r,scopes,p_operation,p_args);
   else raise exception 'VALIDATION_ERROR';
  end case;
  if p_operation='get_context' then
   result:=jsonb_set(result,'{allowedTools}',to_jsonb(array(
    select allowed.operation
    from private.oauth_effective_grants(p.u,p.c,n) effective
    cross join unnest(effective.operations) with ordinality allowed(operation,position)
    where effective.grant_id=g.id and allowed.operation not in ('resource_predicates','resource_template')
    order by allowed.position
   )));
  end if;
  if octet_length(result::text)>1000000 then raise exception 'RESULT_TOO_LARGE'; end if;
  if mut and not exists(select 1 from public.audit_log where request_id=p_request_id::text and source='mcp' and actor_id=g.id) then raise exception 'AUDIT_REQUIRED'; end if;
 exception when others then
  code:=case when sqlerrm like 'VALIDATION_ERROR%' or sqlstate in ('22P02','22007','22008','23514','23502') then 'VALIDATION_ERROR' when sqlstate='23505' then 'CONFLICT' when sqlerrm in ('NOT_FOUND','UNAUTHENTICATED','FORBIDDEN','VERSION_CONFLICT','TEMPLATE_NOT_FOUND','PREDICATE_NOT_FOUND','RELATION_KIND_MISMATCH','ARCHIVED_ENTITY','RESULT_TOO_LARGE','PATH_NOT_CONFIGURED') then sqlerrm when sqlerrm like 'CONFLICT:%' then 'CONFLICT' else 'INTERNAL_ERROR' end;
 end;
 perform set_config('request.jwt.claim.sub',coalesce(prior_sub,''),true); perform set_config('request.jwt.claims',coalesce(prior_claims,''),true); perform set_config('entitygraph.mcp_request',coalesce(prior_req,''),true); perform set_config('entitygraph.oauth_grant',coalesce(prior_grant,''),true);
 if code is not null then perform private.oauth_audit(g,p_request_id,'mcp.'||p_operation,false,jsonb_build_object('code',code)); elsif not mut then perform private.oauth_audit(g,p_request_id,'mcp.'||p_operation,true); end if;
 update private.oauth_request set completed_at=clock_timestamp() where request_id=p_request_id;
 if code is not null then return jsonb_build_object('ok',false,'code',code); end if;
 return jsonb_build_object('ok',true,'workspaceId',w,'result',result);
end $$;
