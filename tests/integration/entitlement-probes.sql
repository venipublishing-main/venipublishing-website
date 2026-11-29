-- Local fixture only. Narrow product routes for the genuine PostgREST acceptance tests.
begin;
grant create on schema public to veni_entitlement_adapter;
set local role veni_entitlement_adapter;
create function public.c25_demo_reserve(target_id uuid) returns jsonb language sql volatile security definer set search_path='' as $$
 select veni_entitlement.decide('reserve','workspace',target_id) $$;
create function public.c25_demo_performance(target_id uuid) returns jsonb language sql volatile security definer set search_path='' as $$
 select veni_entitlement.decide('performance','workspace',target_id) $$;
create function public.c25_demo_personal(target_id uuid) returns jsonb language sql volatile security definer set search_path='' as $$
 select veni_entitlement.decide('synthetic_fixture','personal_demo',target_id) $$;
revoke all on function public.c25_demo_reserve(uuid),public.c25_demo_personal(uuid),public.c25_demo_performance(uuid) from public,anon,authenticated,performance_api,service_role;
grant execute on function public.c25_demo_reserve(uuid),public.c25_demo_personal(uuid) to authenticated;
grant execute on function public.c25_demo_performance(uuid) to performance_api;
reset role;
revoke create on schema public from veni_entitlement_adapter;
notify pgrst,'reload schema';
commit;
