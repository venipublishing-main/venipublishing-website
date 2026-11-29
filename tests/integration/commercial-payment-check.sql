-- Independent conservation and privilege checks for the populated payment database and its restore.
do $checks$
declare t regclass; r name; fn regprocedure;
begin
  for t in select oid from pg_class where relnamespace='veni_payment'::regnamespace and relkind='r' loop
    if not (select relrowsecurity from pg_class where oid=t) then raise exception 'missing payment RLS %',t; end if;
    foreach r in array array['anon','authenticated','service_role','performance_api','authenticator','veni_payment_ingress','veni_payment_worker','veni_payment_reviewer'] loop
      if has_table_privilege(r,t,'select,insert,update,delete,truncate,references,trigger')
         or has_any_column_privilege(r,t,'select,insert,update,references') then raise exception 'private table grant % %',r,t; end if;
    end loop;
  end loop;
  foreach r in array array['anon','authenticated','service_role','performance_api','authenticator'] loop
    if has_schema_privilege(r,'veni_payment','usage,create') or pg_has_role(r,'veni_payment_executor','member')
        or pg_has_role(r,'veni_payment_reviewer','member') or pg_has_role(r,'veni_payment_worker','member') then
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

  if to_regprocedure('veni_payment.allocate_unapplied(uuid,uuid,uuid,uuid)') is not null then
    raise exception 'obsolete allocation command still available'; end if;
  if has_function_privilege('veni_payment_worker','veni_payment.attest_allocation(uuid,uuid,uuid,uuid,uuid,uuid,uuid,bigint,text,text,timestamptz,timestamptz)','execute')
    or has_function_privilege('veni_payment_reviewer','veni_payment.allocate_unapplied(uuid,uuid)','execute') then
    raise exception 'allocation duties overlap'; end if;
  if exists(select from veni_payment.resolution r join veni_payment.allocation_instruction i on i.id=r.decision
    join veni_payment.event e on e.id=r.event join veni_finance.document d on d.id=r.invoice
    left join veni_payment.outbox o on o.reference=i.id and o.topic='unapplied_allocated'
    where o.id is null or i.reviewer=r.actor or (i.merchant,i.book,i.economic,i.amount,i.original_payer,i.currency)
     is distinct from (e.merchant,e.book,e.economic_id,e.amount,e.payer,e.currency) or
     (i.invoice,i.verified_payer,i.customer) is distinct from (d.id,d.payer,(d.customer_snapshot->>'customer')::uuid)
     or r.outcome->>'journal' is distinct from r.collection::text)
    then raise exception 'invalid allocation provenance'; end if;
  if exists(select from veni_payment.dispatch_claim c join veni_payment.outbox o on o.id=c.job
    where (c.request->>'merchant',c.request->>'reference',c.request->>'environment') is distinct from
      (o.merchant::text,o.reference::text,'local_simulator'::text) or
      (o.acknowledged_at is not null and not exists(select from veni_payment.event e where e.merchant=o.merchant and e.reference=o.reference)
       and not exists(select from veni_payment.decline n where n.merchant=o.merchant and n.reference=o.reference)))
    then raise exception 'unverified submission completion'; end if;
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
