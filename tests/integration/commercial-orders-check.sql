-- Read-only checks on the populated local C2.2 acceptance fixtures.
do $check$
declare
  r name;
  t regclass;
  f regprocedure;
begin
  if (select count(*) from pg_tables where schemaname='veni_orders')<>9 or exists (
    select from pg_class where relnamespace='veni_orders'::regnamespace and relkind='r' and not relrowsecurity
  ) then raise exception 'unexpected commercial schema or missing RLS'; end if;
  for t in select oid from pg_class where relnamespace='veni_orders'::regnamespace and relkind='r' loop
    if not exists (select from pg_trigger where tgrelid=t and tgname='immutable_record' and tgenabled='O') then
      raise exception 'missing immutable trigger on %',t; end if;
    foreach r in array array['anon','authenticated','service_role','performance_api'] loop
      if has_schema_privilege(r,'veni_orders','usage,create') or has_table_privilege(r,t,'select,insert,update,delete,truncate,references,trigger')
          or has_any_column_privilege(r,t,'select,insert,update,references') or pg_has_role(r,'veni_billing_executor','MEMBER') then
        raise exception 'private privileges for % on %',r,t; end if;
    end loop;
    if has_table_privilege('veni_billing_executor',t,'update,delete,truncate') then raise exception 'mutable executor'; end if;
    if has_table_privilege('veni_billing_executor',t,'insert') <>
       (t in ('veni_orders.purchase'::regclass,'veni_orders.order_line'::regclass,'veni_orders.order_event'::regclass)) then
      raise exception 'incorrect executor insert privileges'; end if;
  end loop;
  foreach f in array array['public.commercial_available_prices(uuid,uuid)'::regprocedure,
    'public.commercial_order_receipt(uuid,uuid)'::regprocedure,
    'public.commercial_place_order(uuid,uuid,uuid,text,jsonb)'::regprocedure] loop
    if not has_function_privilege('authenticated',f,'execute') or not exists(select from pg_proc p
      join pg_roles r on r.oid=p.proowner where p.oid=f and p.prosecdef and r.rolname='veni_billing_executor'
      and not r.rolcanlogin and not r.rolsuper and not r.rolbypassrls and p.proconfig @> array['search_path=""']) then
      raise exception 'incorrect API owner, search path or grant for %',f; end if;
    foreach r in array array['anon','performance_api','service_role'] loop
      if has_function_privilege(r,f,'execute') then raise exception 'unexpected RPC grant for %',r; end if;
    end loop;
  end loop;
  if not exists(select from veni_orders.purchase) or exists (
    select from veni_orders.purchase h left join veni_orders.order_event e on e.purchase=h.id
    left join lateral (select count(*) n,sum(gross_minor) gross,sum(discount_minor) discount,
      sum(tax_minor) tax,sum(net_minor) net,sum(total_minor) total from veni_orders.order_line where purchase=h.id) l on true
    where l.n=0 or (h.gross_minor,h.discount_minor,h.tax_minor,h.net_minor,h.total_minor)
      is distinct from (l.gross,l.discount,l.tax,l.net,l.total) or e.actor is distinct from h.actor
      or e.outcome is distinct from h.status or e.occurred_at is distinct from h.ordered_at
  ) then raise exception 'order reconciliation failed'; end if;
end $check$;
select 'PASS nine private RLS relations and immutable triggers, three authenticated-only RPCs, executor privileges and full order reconciliation';
