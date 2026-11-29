-- Independent conservation and privilege checks for the populated payment database and its restore.
do $checks$
declare t regclass; r name; fn regprocedure;
begin
  for t in select oid from pg_class where relnamespace='veni_payment'::regnamespace and relkind='r' loop
    if not (select relrowsecurity from pg_class where oid=t) then raise exception 'missing payment RLS %',t; end if;
    foreach r in array array['anon','authenticated','service_role','performance_api','authenticator','veni_payment_ingress','veni_payment_worker'] loop
      if has_table_privilege(r,t,'select,insert,update,delete,truncate,references,trigger')
         or has_any_column_privilege(r,t,'select,insert,update,references') then raise exception 'private table grant % %',r,t; end if;
    end loop;
  end loop;
  foreach r in array array['anon','authenticated','service_role','performance_api','authenticator'] loop
    if has_schema_privilege(r,'veni_payment','usage,create') or pg_has_role(r,'veni_payment_executor','member') then
      raise exception 'private role or schema exposed'; end if;
    for fn in select oid from pg_proc where pronamespace='veni_payment'::regnamespace loop
      if has_function_privilege(r,fn,'execute') then raise exception 'private function exposed % %',r,fn; end if;
    end loop;
  end loop;
  foreach fn in array array['public.commercial_payment_intent(uuid,uuid,uuid,uuid)'::regprocedure,
      'public.commercial_cancel_payment(uuid,uuid)'::regprocedure] loop
    if not has_function_privilege('authenticated',fn,'execute') or exists(
      select from unnest(array['anon','service_role','performance_api']) as x(principal) where has_function_privilege(x.principal,fn,'execute'))
      then raise exception 'incorrect public payment RPC privilege %',fn; end if;
  end loop;
  if has_function_privilege('veni_payment_worker','veni_payment.ingest(uuid,bytea,bytea)','execute') or
     has_function_privilege('veni_payment_ingress','veni_payment.apply_lookup(uuid,uuid,bytea,bytea)','execute') or
     has_function_privilege('veni_payment_worker','veni_finance.execute_fact(uuid,uuid,uuid)','execute') or
     pg_has_role('veni_payment_worker','veni_finance_executor','member') then raise exception 'worker/ingress separation'; end if;

  if exists(select from veni_payment.event e join veni_payment.merchant m on m.id=e.merchant
    left join veni_payment.effect f on f.event=e.id left join veni_finance.entry j on j.id=f.journal
    where j.id is null or j.book<>m.book or (f.classification='unapplied' and
      (j.purchase is not null or f.intent is not null or j.payment_origin is distinct from e.id)))
    then raise exception 'orphan or wrongly attributed cash'; end if;
  if exists(select from veni_finance.entry j left join veni_finance.posting p on p.entry=j.id
    group by j.id having count(p.entry)<2 or sum(p.signed_minor)<>0) then raise exception 'unbalanced journal'; end if;
  if exists(select from veni_payment.intent i join veni_finance.document d on d.id=i.invoice join veni_payment.merchant m on m.id=i.merchant
    where (i.purchase,i.payer,i.currency,m.book) is distinct from (d.purchase,d.payer,d.currency,d.book) or i.amount>d.total_minor)
    then raise exception 'invalid payment admission scope'; end if;
  if exists(select from veni_payment.event e join veni_payment.refund r on r.capture=e.id where r.state<>'declined'
    group by e.id having sum(r.amount)>e.amount) then raise exception 'refund reservations exceed capture'; end if;
  if exists(select from veni_payment.refund r left join veni_finance.entry j on j.evidence=r.evidence
    where (r.state='confirmed') is distinct from (j.kind='refund' and j.id is not null))
    then raise exception 'unverified refund accounting'; end if;
  if exists(select from veni_payment.effect f left join veni_payment.outbox o on o.reference=f.event and o.topic='payment_recorded'
    where o.id is null) then raise exception 'missing transactional event'; end if;
end $checks$;
select 'PASS payment RLS, restricted grants, merchant/intent scope, gross conservation, refund headroom and outbox completeness';
