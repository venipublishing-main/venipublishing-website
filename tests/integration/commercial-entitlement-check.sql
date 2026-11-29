-- Run as the disposable custodian after removing the local-only PostgREST probes.
do $check$
declare r text; t regclass; f regprocedure;
begin
  foreach r in array array['anon','authenticated','performance_api','service_role','authenticator',
    'veni_billing_executor','veni_finance_executor','veni_payment_executor','veni_finance_operator','veni_payment_worker','veni_payment_reviewer'] loop
    if has_schema_privilege(r,'veni_entitlement','usage,create') or
       pg_has_role(r,'veni_entitlement_executor','member') or pg_has_role(r,'veni_entitlement_consumer','member')
       or pg_has_role(r,'veni_entitlement_reviewer','member') or pg_has_role(r,'veni_entitlement_adapter','member')
      then raise exception 'entitlement schema or role exposed to %',r; end if;
  end loop;
  if exists(select from pg_roles where rolname in ('veni_entitlement_executor','veni_entitlement_consumer',
    'veni_entitlement_reviewer','veni_entitlement_adapter') and (rolcanlogin or rolbypassrls or rolsuper))
    then raise exception 'unexpected login or elevated role'; end if;
  for t in select oid from pg_class where relnamespace='veni_entitlement'::regnamespace and relkind='r' loop
    if not (select relrowsecurity from pg_class where oid=t) then raise exception 'missing RLS on %',t; end if;
    foreach r in array array['anon','authenticated','performance_api','service_role','veni_entitlement_reviewer','veni_entitlement_consumer','veni_entitlement_adapter'] loop
      if has_table_privilege(r,t,'select,insert,update,delete,truncate,references,trigger') then raise exception '% has table access on %',r,t; end if;
    end loop;
  end loop;
  for t in select c.oid from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname in
    ('veni_finance','veni_payment','veni_billing','veni_orders','performance','reserve') and c.relkind='r' loop
    if has_any_column_privilege('veni_entitlement_executor',t,'insert,update') or
      has_table_privilege('veni_entitlement_executor',t,'delete,truncate') then raise exception 'commercial executor can mutate %',t; end if;
  end loop;
  if has_column_privilege('veni_entitlement_executor','veni_payment.merchant','lookup_key','select') or
    has_column_privilege('veni_entitlement_executor','veni_payment.merchant','webhook_key','select')
    then raise exception 'provider authentication material exposed'; end if;
  for f in select oid from pg_proc where pronamespace='veni_entitlement'::regnamespace loop
    if has_function_privilege('anon',f,'execute') or has_function_privilege('authenticated',f,'execute')
      or has_function_privilege('service_role',f,'execute') or has_function_privilege('performance_api',f,'execute')
      then raise exception 'unexpected function grant on %',f; end if;
  end loop;
  foreach r in array array['veni_entitlement_adapter','veni_entitlement_consumer','veni_entitlement_reviewer'] loop
    if has_function_privilege(r,'veni_entitlement.activate_paid_line(veni_finance.document,veni_orders.order_line,uuid,uuid[])','execute')
      or (r<>'veni_entitlement_reviewer' and has_function_privilege(r,'veni_entitlement.recover_paid(uuid,uuid,uuid,text,text)','execute'))
      then raise exception 'unexpected paid recovery privilege for %',r; end if;
  end loop;
  if exists(select from veni_entitlement.contribution c join veni_finance.document d on d.id=c.invoice
    join veni_orders.order_line l on l.purchase=d.purchase and l.total_minor>0
    left join veni_entitlement.paid_line_outcome x on x.job=c.job and x.position=l.position
    where x.id is null or (x.invoice,x.purchase,x.scope) is distinct from (c.invoice,d.purchase,l.scope))
    then raise exception 'missing original positive line disposition'; end if;
  if exists(select from veni_entitlement.paid_recovery r join veni_entitlement.paid_line_outcome x on x.id=r.original
    left join veni_entitlement.entitlement_grant g on g.id=(r.receipt->>'grant')::uuid
    where r.book<>x.book or r.receipt->>'disposition'='activated' and (g.id is null or g.instruction is not null or
      (g.sources,g.scope,g.purchase,g.position,g.invoice,g.policy) is distinct from (x.sources,x.scope,x.purchase,x.position,x.invoice,x.policy)))
    then raise exception 'reviewed activation diverged from original funding or scope'; end if;

  if exists(select from pg_proc where pronamespace='public'::regnamespace and proname like 'c25_demo_%')
    then raise exception 'fixture route remains installed'; end if;
end $check$;
select 'PASS private RLS and role grants, immutable operational and financial boundaries, merchant keys private, disposable adapters removed';
