-- Read-only assertions for both populated lanes and their logical restore.
do $verify$
declare t regclass; r name; f regprocedure;
begin
  foreach r in array array['anon','authenticated','service_role','performance_api','authenticator','veni_billing_executor'] loop
    if has_schema_privilege(r,'veni_finance','usage,create') or pg_has_role(r,'veni_finance_operator','member')
       or pg_has_role(r,'veni_finance_executor','member') then raise exception 'unexpected finance authority %',r; end if;
    for f in select oid from pg_proc where pronamespace='veni_finance'::regnamespace loop
      if has_function_privilege(r,f,'execute') then raise exception 'private function grant % %',r,f; end if;
    end loop;
  end loop;
  for t in select oid from pg_class where relnamespace='veni_finance'::regnamespace and relkind='r' loop
    if not (select relrowsecurity from pg_class where oid=t) then raise exception 'missing RLS %',t; end if;
    if t<>'veni_finance.authority'::regclass and not exists(select from pg_trigger where tgrelid=t
       and tgname='immutable_finance' and tgenabled='O') then raise exception 'missing immutable guard %',t; end if;
    foreach r in array array['anon','authenticated','service_role','performance_api','authenticator','veni_billing_executor','veni_finance_operator'] loop
      if has_table_privilege(r,t,'select,insert,update,delete,truncate,references,trigger') or
         has_any_column_privilege(r,t,'select,insert,update,references') then raise exception 'unexpected relation ACL % %',r,t; end if;
    end loop;
    if has_table_privilege('veni_finance_executor',t,'update,delete,truncate') then raise exception 'mutable financial executor'; end if;
  end loop;
  if (select count(*) from pg_proc where pronamespace='veni_finance'::regnamespace and
       has_function_privilege('veni_finance_operator',oid,'execute'))<>3 then raise exception 'operator surface mismatch'; end if;
  if exists(select from pg_roles where rolname='veni_finance_executor' and (rolsuper or rolcanlogin or rolbypassrls)) then
    raise exception 'privileged executor'; end if;
  f:='public.commercial_financial_documents(uuid,uuid)'::regprocedure;
  if not has_function_privilege('authenticated',f,'execute') or has_function_privilege('anon',f,'execute') or
    has_function_privilege('performance_api',f,'execute') or has_function_privilege('service_role',f,'execute') then
    raise exception 'invalid document read grant'; end if;

  if exists(select from veni_finance.entry j left join veni_finance.posting p on (p.book,p.entry)=(j.book,j.id)
     group by j.id having count(p.entry)<2 or sum(p.signed_minor)<>0) then raise exception 'unbalanced entry'; end if;
  if exists(select from veni_finance.posting p join veni_finance.book b on b.id=p.book
     group by b.supplier,b.id,b.currency having sum(p.signed_minor)<>0) then raise exception 'book imbalance'; end if;
  if exists(select from veni_finance.document d left join veni_finance.document_line l on l.document=d.id
     group by d.id having count(l.document)=0 or (sum(l.net_minor),sum(l.tax_minor),sum(l.total_minor))
     is distinct from (d.net_minor,d.tax_minor,d.total_minor)) then raise exception 'document totals mismatch'; end if;
  if exists(select from veni_finance.document d join veni_finance.document_line l on l.document=d.id
    join veni_orders.order_line o on (o.purchase,o.position)=(d.purchase,l.position)
    where l.source_line<>to_jsonb(o)) then raise exception 'immutable scope mismatch'; end if;
  if exists(select from veni_finance.document group by book,kind having min(serial)<>1 or max(serial)<>count(*))
    then raise exception 'fixture serial gap'; end if;
  if exists(select from veni_finance.entry j left join veni_finance.operation o on (o.book,o.evidence)=(j.book,j.evidence)
    where to_jsonb(j)->>'payment_origin' is null and o.receipt->>'entry' is distinct from j.id::text) then raise exception 'missing operation receipt'; end if;
  if exists(select from veni_finance.reconciliation_item i left join veni_finance.exception x on x.item=i.id
    where (i.result='matched')<>(x.id is null)) then raise exception 'exception classification mismatch'; end if;
  if not exists(select from veni_finance.document d join veni_billing.party p on p.id=(d.customer_snapshot->>'customer')::uuid
    where p.login_id is null) then raise exception 'detached financial document missing'; end if;
end $verify$;
select 'PASS private ACLs, RLS, financial authority, immutable source scope, legal-entity/book/currency conservation, document totals, serials, exception classifications and detached financial identity';
