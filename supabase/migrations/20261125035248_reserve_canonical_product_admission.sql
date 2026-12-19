-- Forward from the complete Website #35 ledger. No executor role membership is needed.
begin;
create or replace function reserve_internal.schedule_client_approved(client uuid) returns boolean
language sql stable security invoker set search_path='' as $$
  select exists (select from reserve_internal.oauth_clients where client_id = client)
$$;
revoke all on function reserve_internal.schedule_client_approved(uuid) from public,anon,authenticated,service_role;

-- Account owns registration, live session validation and consent for Reserve.
create or replace function reserve_internal.authenticated_session_user() returns uuid
language sql stable security definer set search_path = '' as $$
  select u.id from auth.users u
  join auth.sessions s on s.user_id = u.id
  join auth.oauth_clients c on c.id = s.oauth_client_id and c.deleted_at is null and c.client_type = 'confidential'
  where reserve_internal.schedule_client_approved(c.id)
    and u.id = auth.uid() and auth.jwt()->>'role' = 'authenticated'
    and auth.jwt()->'is_anonymous' = 'false'::jsonb and not u.is_anonymous
    and s.id::text = auth.jwt()->>'session_id' and c.id::text = auth.jwt()->>'client_id'
    and (s.not_after is null or s.not_after > statement_timestamp())
    and (u.banned_until is null or u.banned_until <= statement_timestamp()) and u.deleted_at is null
    and exists (select from auth.oauth_consents g where g.user_id = u.id
      and g.client_id = c.id and g.revoked_at is null)
$$;

-- The M3 entry point has the same subject and cutoff as M1, M2 and onboarding.
create or replace function reserve_internal.schedule_actor() returns uuid
language sql stable security definer set search_path='' as $$
  select reserve_internal.authenticated_session_user()
$$;
revoke all on function reserve_internal.schedule_actor() from public,anon,authenticated,service_role;

-- Keep the M2 legacy-claim agreement checks on both direct settings delegates.
grant execute on function reserve_internal.authenticated_session_user() to reserve_settings_executor;
create or replace function reserve_internal.settings_actor() returns uuid
language plpgsql stable security invoker set search_path='' as $$
declare
  claims jsonb;
  legacy jsonb;
  old_claim text := nullif(pg_catalog.current_setting('request.jwt.claim',true),'');
  old_sub text := nullif(pg_catalog.current_setting('request.jwt.claim.sub',true),'');
  old_role text := nullif(pg_catalog.current_setting('request.jwt.claim.role',true),'');
  old_anon text := nullif(pg_catalog.current_setting('request.jwt.claim.is_anonymous',true),'');
begin
  claims := nullif(pg_catalog.current_setting('request.jwt.claims',true),'')::jsonb;
  if pg_catalog.jsonb_typeof(claims) is distinct from 'object'
    or pg_catalog.jsonb_typeof(claims->'sub') is distinct from 'string'
    or (claims->>'sub') !~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
    or claims->'role' is distinct from '"authenticated"'::jsonb
    or claims->'is_anonymous' is distinct from 'false'::jsonb then return null; end if;
  if old_claim is not null then
    legacy := old_claim::jsonb;
    if legacy->'sub' is distinct from claims->'sub' or legacy->'role' is distinct from claims->'role'
      or legacy->'is_anonymous' is distinct from claims->'is_anonymous' then
      raise log 'M2.1 identity context mismatch'; return null;
    end if;
  end if;
  if (old_sub is not null and old_sub <> claims->>'sub')
    or (old_role is not null and old_role <> 'authenticated')
    or (old_anon is not null and old_anon <> 'false') then
    raise log 'M2.1 identity context mismatch'; return null;
  end if;
  return reserve_internal.authenticated_session_user();
exception when invalid_text_representation or untranslatable_character or numeric_value_out_of_range then
  raise log 'M2.1 invalid identity context'; return null;
end $$;
notify pgrst,'reload schema';
commit;
