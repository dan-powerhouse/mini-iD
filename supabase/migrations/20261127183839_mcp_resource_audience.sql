-- Use the same canonical project resource for native issuance and Data API checks.
-- Token issuers and audiences are verified against the configured project in Edge.
create function private.mcp_resource_for_issuer(issuer text) returns text
language sql immutable strict set search_path='' as $$
 select case when issuer ~ '^https?://[^/?#@[:space:]]+/auth/v1$'
             then left(issuer,-8)||'/functions/v1/mcp' end
$$;

-- GoTrue runs this hook for both code exchange and refresh. The same direct
-- Registry grant approval controls who can obtain a resource-bound token.
create function private.mcp_access_token_hook(event jsonb) returns jsonb
language sql stable security definer set search_path='' as $$
 select case when resource.url is not null and exists (
   select 1
   from private.oauth_application_grant g
   join public.workspace_member m on m.workspace_id=g.workspace_id and m.user_id=g.user_id
   where g.user_id=nullif(event#>>'{claims,sub}','')::uuid
     and g.client_id=nullif(event#>>'{claims,client_id}','')::uuid
     and g.revoked_at is null and g.expires_at>statement_timestamp()
 ) then jsonb_set(event,'{claims,aud}',to_jsonb(resource.url))
 else event end
 from (select private.mcp_resource_for_issuer(event#>>'{claims,iss}') as url) resource
$$;

revoke all on function private.mcp_resource_for_issuer(text),private.mcp_access_token_hook(jsonb)
 from public,anon,authenticated,service_role;
grant usage on schema private to supabase_auth_admin;
grant execute on function private.mcp_access_token_hook(jsonb) to supabase_auth_admin;

-- The OAuth RPCs are callable through PostgREST as well as from Edge. Deny
-- generic and multi-resource tokens at this shared SQL principal boundary.
create or replace function private.oauth_principal(out u uuid,out c uuid,out s uuid) language plpgsql stable set search_path='' as $$
declare j jsonb:=coalesce(nullif(current_setting('request.jwt.claims',true),''),'{}')::jsonb;
 resource text:=private.mcp_resource_for_issuer(j->>'iss');
begin
 if j->>'role' is distinct from 'authenticated' or coalesce(j->>'is_anonymous','false')<>'false'
    or resource is null or j->'aud' is distinct from to_jsonb(resource) then return; end if;
 begin u:=(j->>'sub')::uuid; c:=(j->>'client_id')::uuid; s:=(j->>'session_id')::uuid;
 exception when invalid_text_representation then u:=null; c:=null; s:=null; end;
end $$;
