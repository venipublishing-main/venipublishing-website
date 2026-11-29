begin;
-- Private, synthetic policies only. No registrations, application grants, payment mutations or product writes.
create role veni_entitlement_executor nologin noinherit nobypassrls;
create role veni_entitlement_consumer nologin;
create role veni_entitlement_reviewer nologin;
create role veni_entitlement_adapter nologin;
grant veni_entitlement_executor to postgres;
create schema veni_entitlement authorization veni_entitlement_executor;
revoke all on schema veni_entitlement from public;
grant usage on schema veni_entitlement to veni_entitlement_consumer,veni_entitlement_reviewer,veni_entitlement_adapter;
grant usage on schema veni_billing,veni_orders,veni_payment,veni_finance,performance_internal,reserve_internal to veni_entitlement_executor;
grant execute on function veni_finance.lock_book(uuid),veni_billing.immutable_history(),
  veni_orders.scopes(veni_billing.account,text,uuid,text,text),veni_orders.lock_binding(uuid,text,uuid),
  performance_internal.verified_actor_id(),performance_internal.has_access(),reserve_internal.authenticated_session_user() to veni_entitlement_executor;
grant select on veni_billing.sponsored_user to veni_entitlement_executor;
do $acl$ declare t regclass; begin
  foreach t in array array['veni_finance.book'::regclass,'veni_finance.document','veni_finance.document_line',
    'veni_finance.entry','veni_finance.evidence','veni_finance.posting','veni_orders.purchase','veni_orders.order_line',
    'veni_orders.capability','veni_orders.price_revision','veni_orders.offer','veni_billing.account','veni_billing.environment',
    'veni_billing.dependent_beneficiary','veni_payment.outbox','veni_payment.event','veni_payment.effect',
    'veni_payment.intent','veni_payment.attempt','veni_payment.resolution','veni_payment.allocation_instruction'] loop
    execute format('grant select on %s to veni_entitlement_executor',t);
    execute format('create policy entitlement_read on %s for select to veni_entitlement_executor using(true)',t);
  end loop;
end $acl$;
grant select(id,book,environment) on veni_payment.merchant to veni_entitlement_executor;
create policy entitlement_read on veni_payment.merchant for select to veni_entitlement_executor using(true);
grant references on veni_finance.book,veni_finance.document,veni_finance.entry,veni_orders.order_line,veni_orders.price_revision,
  veni_orders.capability,veni_payment.event,veni_payment.outbox to veni_entitlement_executor;
set local role veni_entitlement_executor;
alter default privileges revoke execute on functions from public;
create table veni_entitlement.authority (
  book uuid references veni_finance.book, principal name, duty text check(duty in ('consume','review','manage')),
  primary key(book,principal,duty)
);
create function veni_entitlement.authority_fence() returns trigger language plpgsql set search_path='' as $$
begin
  if tg_op in ('UPDATE','TRUNCATE') then raise exception 'replace authority with scoped revoke and appointment'; end if;
  if tg_op='DELETE' then perform veni_finance.lock_book(old.book); return old; end if;
  perform veni_finance.lock_book(new.book); return new;
end $$;
create trigger authority_fence before insert or update or delete on veni_entitlement.authority for each row execute function veni_entitlement.authority_fence();
create trigger authority_truncate before truncate on veni_entitlement.authority for each statement execute function veni_entitlement.authority_fence();
create function veni_entitlement.authorize(b uuid,d text) returns void language plpgsql set search_path='' as $$
begin
  perform veni_finance.lock_book(b);
  if not exists(select from veni_entitlement.authority where book=b and principal=session_user and duty=d)
    then raise insufficient_privilege; end if;
end $$;

-- A reviewed price revision can have one activation contract. Later price revisions can select new versions.
create table veni_entitlement.policy (
  id uuid primary key default gen_random_uuid(),book uuid not null references veni_finance.book,
  product text not null, capability text not null, version integer not null check(version>0),
  basis text not null check(basis in ('paid','complimentary','pilot','manual')), price uuid references veni_orders.price_revision,
  validity tstzrange not null, proof text not null check(proof ~ '^[0-9a-f]{64}$'),
  rule text not null check(rule='synthetic_full_invoice_hold_on_any_adjustment_v1'),
  check((basis='paid')=(price is not null)),check(not isempty(validity) and lower_inc(validity) and not upper_inc(validity)
    and not lower_inf(validity) and not upper_inf(validity) and isfinite(lower(validity)) and isfinite(upper(validity))),
  foreign key(product,capability) references veni_orders.capability,
  unique(book,product,capability,basis,version),unique(book,price)
);
create function veni_entitlement.check_policy() returns trigger language plpgsql set search_path='' as $$
begin
  perform veni_finance.lock_book(new.book);
  if new.basis='paid' and not exists(select from veni_orders.price_revision r join veni_orders.offer o on o.id=r.offer
    join veni_finance.book b on b.supplier=o.supplier where r.id=new.price and b.id=new.book and
    r.unit_minor>0 and (o.product,o.capability,r.currency)=(new.product,new.capability,b.currency))
    then raise exception 'policy price and capability do not match'; end if;
  return new;
end $$;
create trigger check_policy before insert on veni_entitlement.policy for each row execute function veni_entitlement.check_policy();
create table veni_entitlement.instruction (
  id uuid primary key default gen_random_uuid(),policy uuid not null references veni_entitlement.policy,
  scope veni_orders.beneficiary_scope not null, proof text not null check(proof ~ '^[0-9a-f]{64}$'),
  reason text not null check(length(btrim(reason)) between 1 and 512), reviewer name not null,
  recorded_at timestamptz not null default clock_timestamp(), unique(policy,proof)
);
create table veni_entitlement.contribution (
  event uuid primary key references veni_payment.event, job uuid not null unique references veni_payment.outbox,
  merchant uuid not null,economic uuid not null, journal uuid not null unique references veni_finance.entry,
  invoice uuid not null references veni_finance.document,amount bigint not null check(amount>0),
  allocation_instruction uuid, unique(merchant,economic)
);
create index contribution_invoice on veni_entitlement.contribution(invoice);
create table veni_entitlement.entitlement_grant (
  id uuid primary key default gen_random_uuid(),policy uuid not null references veni_entitlement.policy,
  scope veni_orders.beneficiary_scope not null, invoice uuid references veni_finance.document,
  purchase uuid,position smallint, sources uuid[],instruction uuid unique references veni_entitlement.instruction,
  created_at timestamptz not null default clock_timestamp(),
  check((instruction is not null and num_nonnulls(invoice,purchase,position,sources)=0) or
        (instruction is null and num_nonnulls(invoice,purchase,position,sources)=4 and cardinality(sources)>0)),
  foreign key(purchase,position) references veni_orders.order_line,unique(purchase,position)
);
create index grant_target on veni_entitlement.entitlement_grant(((scope).beneficiary),policy);
create table veni_entitlement.lifecycle (
  grant_id uuid references veni_entitlement.entitlement_grant, revision integer check(revision>0),
  action text not null check(action in ('suspend','resume','revoke')),op uuid unique not null,
  reason text not null check(length(btrim(reason)) between 1 and 512),proof text not null check(proof ~ '^[0-9a-f]{64}$'),
  actor name not null, recorded_at timestamptz not null default clock_timestamp(), primary key(grant_id,revision)
);
create table veni_entitlement.consumption (
  job uuid primary key references veni_payment.outbox, receipt jsonb not null, actor name not null default session_user,
  recorded_at timestamptz not null default clock_timestamp()
);
create table veni_entitlement.access_decision (
  id uuid primary key default gen_random_uuid(), checked_at timestamptz not null, subject_id uuid,
  product text not null,capability text not null,target uuid not null,eligible uuid[] not null, result text not null, evaluations jsonb not null
);
-- A wake-up from C2.4 is eligible only through one of these two independently verifiable paths.
create view veni_entitlement.allocated_source with (security_invoker=true) as
with paths as (
  select o.id job,e.id event,i.invoice,f.journal,null::uuid instruction
  from veni_payment.outbox o join veni_payment.event e on (e.merchant,e.id)=(o.merchant,o.reference)
  join veni_payment.effect f on f.event=e.id and f.classification='allocated'
  join veni_payment.intent i on (i.id,i.merchant,i.payer,i.currency,i.amount)=(f.intent,e.merchant,e.payer,e.currency,e.amount)
  join veni_payment.attempt a on (a.intent,a.reference)=(i.id,e.reference)
  join veni_finance.document d on (d.id,d.purchase,d.payer)=(i.invoice,i.purchase,i.payer)
  where o.topic='payment_recorded'
  union all
  select o.id,e.id,r.invoice,r.collection,i.id
  from veni_payment.outbox o join veni_payment.allocation_instruction i on (i.merchant,i.id)=(o.merchant,o.reference)
  join veni_payment.resolution r on (r.decision,r.event,r.invoice)=(i.id,i.event,i.invoice)
  join veni_payment.event e on (e.id,e.book,e.merchant,e.economic_id,e.amount,e.currency)=(i.event,i.book,i.merchant,i.economic,i.amount,i.currency)
    and e.payer is not distinct from i.original_payer
  join veni_payment.effect f on f.event=e.id and f.classification='unapplied' and f.intent is null
  join veni_finance.entry s on (s.id,s.book,s.payment_origin,s.kind)=(f.journal,e.book,e.id,'payment_unapplied'::text)
  join veni_finance.entry x on (x.id,x.book,x.payment_origin,x.kind)=(r.reclass_entry,e.book,e.id,'payment_reclass'::text)
  join veni_finance.document d on (d.id,d.book,d.payer,(d.customer_snapshot->>'customer')::uuid)=(r.invoice,i.book,i.verified_payer,i.customer)
  where o.topic='unapplied_allocated' and r.outcome @> jsonb_build_object('type','unapplied_allocated','instruction',i.id,
    'event',e.id,'economic',e.economic_id,'book',e.book,'merchant',e.merchant,'environment',i.environment,'payer',d.payer,
    'customer',i.customer,'invoice',d.id,'order',d.purchase,'amount',e.amount,'currency',e.currency,'journal',r.collection,'reclassification',x.id)
)
select p.job,e.id event,e.merchant,e.economic_id economic,e.book,e.amount,p.journal,p.instruction,d.id invoice
from paths p join veni_payment.event e on e.id=p.event and e.kind='capture' and e.currency='ZAR'
join veni_payment.merchant m on (m.id,m.book)=(e.merchant,e.book) and m.environment='local_simulator'
join veni_finance.document d on (d.id,d.book,d.currency)=(p.invoice,e.book,e.currency) and d.kind='invoice'
join veni_finance.book b on b.id=e.book and b.currency=d.currency
join veni_orders.purchase h on (h.id,h.account,h.supplier,h.customer,h.total_minor,h.currency)=
  (d.purchase,d.payer,b.supplier,(d.customer_snapshot->>'customer')::uuid,d.total_minor,d.currency) and h.status='payable'
join veni_finance.entry j on (j.id,j.book,j.purchase,j.kind)=(p.journal,e.book,h.id,'collect'::text)
join veni_finance.evidence v on (v.id,v.book,v.purchase,v.kind,v.amount)=(j.evidence,j.book,j.purchase,j.kind,e.amount)
  and v.external_ref='sim:'||e.id::text
join veni_finance.posting ar on ar.entry=j.id and ar.code='receivable' and ar.signed_minor=-e.amount
join veni_finance.posting cash on cash.entry=j.id and cash.code='clearing' and cash.signed_minor=e.amount
where e.verified @> jsonb_build_object('status','confirmed','kind','capture','merchant',e.merchant,'environment',m.environment,
  'economic',e.economic_id,'currency',e.currency,'amount',e.amount,'reference',e.reference)
  and d.order_snapshot=to_jsonb(h)-'request_digest'-'operation_key';

create function veni_entitlement.current_scope(s veni_orders.beneficiary_scope,prod text,cap text)
returns boolean language sql stable set search_path='' as $$
  select exists(select from veni_billing.account a cross join lateral veni_orders.scopes(a,s.subject,s.beneficiary,prod,cap) x
    where a.id=s.payer and x is not distinct from s)
$$;
create function veni_entitlement.adjustments(b uuid,p uuid) returns uuid[] language sql stable set search_path='' as $$
  select coalesce(array_agg(id order by id),array[]::uuid[]) from veni_finance.entry
    where book=b and purchase=p and kind in ('credit','refund','chargeback','return_unallocated')
$$;
create function veni_entitlement.consume(b uuid,job_id uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare src veni_entitlement.allocated_source; d veni_finance.document; item record; grants uuid[]:='{}'; g uuid;
  total numeric; funding uuid[]; reason text; receipt_value jsonb; adverse uuid[];
begin
  perform veni_entitlement.authorize(b,'consume');
  if not exists(select from veni_payment.outbox o join veni_payment.merchant m on m.id=o.merchant where o.id=job_id and m.book=b)
    then raise insufficient_privilege; end if;
  select receipt into receipt_value from veni_entitlement.consumption where job=job_id;
  if found then return receipt_value; end if;
  select * into src from veni_entitlement.allocated_source where job=job_id and book=b;
  if not found then reason:='not_verified_allocation';
  else
    select * into strict d from veni_finance.document where id=src.invoice;
    insert into veni_entitlement.contribution values(src.event,src.job,src.merchant,src.economic,src.journal,src.invoice,src.amount,src.instruction);
    select sum(amount),array_agg(event order by event) into total,funding from veni_entitlement.contribution where invoice=d.id;
    adverse:=veni_entitlement.adjustments(b,d.purchase);
    if cardinality(adverse)>0 then reason:='financial_review';
    elsif total<>d.total_minor or exists(select from veni_finance.posting p join veni_finance.entry j on j.id=p.entry
      where j.book=b and j.purchase=d.purchase and p.code='receivable' group by j.purchase having sum(p.signed_minor)<>0)
      then reason:='insufficient_coverage';
    else
      reason:='no_applicable_policy_or_scope';
      for item in select l.*,p.id policy from veni_orders.order_line l
        join veni_finance.document_line dl on dl.document=d.id and dl.position=l.position and dl.source_line=to_jsonb(l)
        join veni_entitlement.policy p on (p.book,p.price,p.product,p.capability)=(b,l.price,l.product,l.capability)
        where l.purchase=d.purchase and l.total_minor>0 and p.basis='paid' and upper(p.validity)>clock_timestamp()
          and (l.scope).payer=d.payer and (l.scope).customer=(d.customer_snapshot->>'customer')::uuid order by l.position loop
        if veni_orders.lock_binding(d.payer,item.subject,item.beneficiary)
          and veni_entitlement.current_scope(item.scope,item.product,item.capability) then
          insert into veni_entitlement.entitlement_grant(policy,scope,invoice,purchase,position,sources)
            values(item.policy,item.scope,d.id,d.purchase,item.position,funding) returning id into g;
          grants:=array_append(grants,g);
        end if;
      end loop;
      if cardinality(grants)>0 then reason:='activated'; end if;
    end if;
  end if;
  receipt_value:=jsonb_build_object('job',job_id,'decision',reason,'grants',grants,'invoice',src.invoice,
    'event',src.event,'coverage_minor',total,'adjustments',adverse);
  insert into veni_entitlement.consumption(job,receipt) values(job_id,receipt_value);
  return receipt_value;
end $$;

-- The payment worker may already have acknowledged delivery. Each consumer keeps its own receipts.
create function veni_entitlement.pending(b uuid) returns table(job uuid) language plpgsql security definer set search_path='' as $$
begin
  perform veni_entitlement.authorize(b,'consume');
  return query select o.id from veni_payment.outbox o join veni_payment.merchant m on m.id=o.merchant
    where m.book=b and o.topic in ('payment_recorded','unapplied_allocated')
      and not exists(select from veni_entitlement.consumption c where c.job=o.id)
    order by o.id limit 100;
end $$;
create function veni_entitlement.review(b uuid,policy_id uuid,payer uuid,target uuid,proof_digest text,why text)
returns uuid language plpgsql security definer set search_path='' as $$
declare p veni_entitlement.policy; s veni_orders.beneficiary_scope; k uuid; subj text;
begin
  perform veni_entitlement.authorize(b,'review');
  if pg_has_role(session_user,'veni_entitlement_consumer','member') then raise insufficient_privilege; end if;
  select * into strict p from veni_entitlement.policy where id=policy_id and book=b and basis<>'paid' and upper(validity)>clock_timestamp();
  subj:=veni_orders.permitted_subject(p.product,p.capability);
  perform veni_orders.lock_binding(payer,subj,target);
  select x.* into strict s from veni_billing.account a join veni_finance.book bk on bk.supplier=a.supplier_id
    cross join lateral veni_orders.scopes(a,subj,target,p.product,p.capability) x where a.id=$3 and bk.id=b;
  select id into k from veni_entitlement.instruction i where i.policy=p.id and i.proof=proof_digest
    and i.reviewer=session_user and i.reason=why and i.scope is not distinct from s;
  if found then return k; end if;
  insert into veni_entitlement.instruction(policy,scope,proof,reason,reviewer) values(p.id,s,proof_digest,why,session_user) returning id into k;
  return k;
end $$;
create function veni_entitlement.apply_instruction(b uuid,k uuid) returns uuid language plpgsql security definer set search_path='' as $$
declare i veni_entitlement.instruction; p veni_entitlement.policy; g uuid;
begin
  perform veni_entitlement.authorize(b,'consume');
  select * into strict i from veni_entitlement.instruction where id=k;
  select * into strict p from veni_entitlement.policy where id=i.policy and book=b and basis<>'paid';
  if i.reviewer=session_user then raise insufficient_privilege; end if;
  select id into g from veni_entitlement.entitlement_grant where instruction=k;
  if found then return g; end if;
  if not exists(select from veni_entitlement.authority where book=b and principal=i.reviewer and duty='review')
    or not pg_has_role(i.reviewer,'veni_entitlement_reviewer','member') or upper(p.validity)<=clock_timestamp()
    or not veni_orders.lock_binding((i.scope).payer,(i.scope).subject,(i.scope).beneficiary)
    or not veni_entitlement.current_scope(i.scope,p.product,p.capability) then raise exception 'instruction unavailable'; end if;
  insert into veni_entitlement.entitlement_grant(policy,scope,instruction) values(p.id,i.scope,k) returning id into g;
  return g;
end $$;
create function veni_entitlement.change_state(b uuid,g uuid,expected integer,action_code text,k uuid,why text,digest text)
returns integer language plpgsql security definer set search_path='' as $$
declare prior veni_entitlement.lifecycle; last_state veni_entitlement.lifecycle;
begin
  perform veni_entitlement.authorize(b,'manage');
  if not exists(select from veni_entitlement.entitlement_grant x join veni_entitlement.policy p on p.id=x.policy where x.id=g and p.book=b)
    then raise insufficient_privilege; end if;
  select * into prior from veni_entitlement.lifecycle where op=k;
  if found then
    if (prior.grant_id,prior.revision,prior.action,prior.reason,prior.proof,prior.actor) is distinct from
      (g,expected+1,action_code,why,digest,session_user) then raise exception 'decision key conflict'; end if;
    return prior.revision;
  end if;
  select * into last_state from veni_entitlement.lifecycle where grant_id=g order by revision desc limit 1;
  if expected is distinct from coalesce(last_state.revision,0) or last_state.action='revoke'
    or (action_code='resume' and last_state.action is distinct from 'suspend') or (action_code='suspend' and last_state.action='suspend')
    then raise exception 'invalid grant transition'; end if;
  insert into veni_entitlement.lifecycle(grant_id,revision,action,op,reason,proof,actor) values(g,expected+1,action_code,k,why,digest,session_user);
  return expected+1;
end $$;
-- These private adapters derive the caller from the product's own accepted session contract.
-- They return a synthetic commercial decision only. No existing product calls these functions.
create function veni_entitlement.decide(prod text,cap text,target_id uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare actor uuid; b uuid; locked_books uuid[] := '{}'; t timestamptz; permitted uuid[]; evaluated jsonb; decision_id uuid; status text;
begin
  if current_setting('transaction_isolation')<>'read committed' then raise exception 'READ COMMITTED required' using errcode='25000'; end if;
  if target_id is null or veni_orders.permitted_subject(prod,cap) is null then raise invalid_parameter_value; end if;
  -- An overlapping lifecycle command and decision use the same book mutex. Lock in UUID order.
  for b in select distinct p.book from veni_entitlement.entitlement_grant g join veni_entitlement.policy p on p.id=g.policy
    where p.product=prod and p.capability=cap and target_id=coalesce((g.scope).reserve_business,(g.scope).performance_org,(g.scope).beneficiary)
    order by p.book loop
    perform veni_finance.lock_book(b);
    locked_books:=array_append(locked_books,b);
  end loop;
  if prod='reserve' then actor:=reserve_internal.authenticated_session_user();
  elsif prod='performance' then
    if performance_internal.has_access() then actor:=performance_internal.verified_actor_id(); end if;
  elsif prod='synthetic_fixture' and public.veni_account_is_direct_session() then select login_id into actor from veni_billing.session_claims;
  end if;
  t:=clock_timestamp();
  with candidates as (
    select g.id, p.validity,g.scope, g.purchase,p.book,
      (select l.action from veni_entitlement.lifecycle l where l.grant_id=g.id order by revision desc limit 1) action,
      veni_entitlement.adjustments(p.book,g.purchase) adverse
    from veni_entitlement.entitlement_grant g join veni_entitlement.policy p on p.id=g.policy
    where p.product=prod and p.capability=cap and target_id=coalesce((g.scope).reserve_business,(g.scope).performance_org,(g.scope).beneficiary)
      and p.book=any(locked_books) and actor is not null and case when (g.scope).subject='environment' then exists(select from veni_billing.sponsored_user u
        where u.environment_id=(g.scope).beneficiary and u.account_id=(g.scope).payer and u.user_id=actor)
      else exists(select from veni_billing.party a join veni_billing.verified_login v on v.id=a.login_id
        where a.id=(g.scope).beneficiary and v.id=actor) end
  ), evaluated_sources as (
    select id,adverse,case when not validity @> t then 'outside_validity'
      when action in ('suspend','revoke') then action when cardinality(adverse)>0 then 'financial_review'
      when not veni_entitlement.current_scope(scope,prod,cap) then 'changed_scope' else 'eligible' end as state from candidates
  ) select coalesce(array_agg(id order by id) filter(where state='eligible'),'{}'),
    coalesce(jsonb_agg(to_jsonb(e) order by id),'[]') into permitted,evaluated from evaluated_sources e;
  status:=case when cardinality(permitted)>0 then 'ALLOWED' else 'DENIED' end;
  insert into veni_entitlement.access_decision(checked_at,subject_id,product,capability,target,eligible,result,evaluations)
    values(t,actor,prod,cap,target_id,permitted,status,evaluated) returning id into decision_id;
  return jsonb_build_object('decision',decision_id,'product',prod,'capability',cap,'target',target_id,'status',status);
end $$;
do $acl$ declare t name; begin
  for t in select tablename from pg_tables where schemaname='veni_entitlement' loop
    execute format('alter table veni_entitlement.%I enable row level security',t);
    if t<>'authority' then execute format('create trigger immutable_record before update or delete or truncate on veni_entitlement.%I
      for each statement execute function veni_billing.immutable_history()',t); end if;
  end loop;
end $acl$;
revoke all on all tables in schema veni_entitlement from public,anon,authenticated,service_role,performance_api,veni_entitlement_consumer,veni_entitlement_reviewer,veni_entitlement_adapter;
revoke all on all functions in schema veni_entitlement from public,anon,authenticated,service_role,performance_api;
grant execute on function veni_entitlement.pending(uuid),veni_entitlement.consume(uuid,uuid),veni_entitlement.apply_instruction(uuid,uuid) to veni_entitlement_consumer;
grant execute on function veni_entitlement.change_state(uuid,uuid,integer,text,uuid,text,text),veni_entitlement.review(uuid,uuid,uuid,uuid,text,text) to veni_entitlement_reviewer;
grant execute on function veni_entitlement.decide(text,text,uuid) to veni_entitlement_adapter;
reset role;
grant usage on schema veni_account_session to veni_entitlement_executor;
grant execute on function veni_account_session.is_direct() to veni_entitlement_executor;
grant execute on function public.veni_account_is_direct_session(),veni_orders.permitted_subject(text,text) to veni_entitlement_executor;
grant select(login_id) on veni_billing.session_claims to veni_entitlement_executor;
grant select on veni_billing.party,veni_billing.verified_login to veni_entitlement_executor;
create policy entitlement_read on veni_billing.party for select to veni_entitlement_executor using(true);
commit;
