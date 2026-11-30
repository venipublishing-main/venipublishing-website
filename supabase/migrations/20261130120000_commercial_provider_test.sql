begin;
create role veni_pt_executor nologin noinherit nobypassrls;
create role veni_pt_dispatch nologin;
create role veni_pt_ingress nologin;
create role veni_pt_verify nologin;
create role veni_pt_refund nologin;
grant veni_pt_executor to postgres;
create schema veni_provider_test authorization veni_pt_executor;
revoke all on schema veni_provider_test from public;
grant usage on schema veni_provider_test to veni_pt_dispatch,veni_pt_ingress,veni_pt_verify,veni_pt_refund,
  veni_billing_executor,veni_entitlement_executor,veni_entitlement_consumer,veni_entitlement_reviewer;
grant usage on schema veni_billing,veni_orders,veni_finance to veni_pt_executor;
grant execute on function veni_finance.lock_book(uuid),veni_finance.balance(uuid,uuid,text),
  veni_finance.require_authority(uuid,text),veni_billing.immutable_history() to veni_pt_executor;
do $acl$ declare t regclass; begin
  foreach t in array array['veni_finance.book'::regclass,'veni_finance.period','veni_finance.period_close',
    'veni_finance.document','veni_finance.entry','veni_finance.posting','veni_finance.authority','veni_finance.evidence','veni_orders.purchase'] loop
    execute format('grant select on %s to veni_pt_executor',t);
    execute format('create policy provider_test_read on %s for select to veni_pt_executor using(true)',t);
  end loop;
end $acl$;
set local role veni_pt_executor;
alter default privileges revoke execute on functions from public;
create table veni_provider_test.integration (
  id text primary key check(id ~ '^[1-9][0-9]{0,38}$'), book uuid not null unique,
  provider text not null default 'paystack' check(provider='paystack'),
  environment text not null default 'provider_test' check(environment='provider_test'), unique(id,book)
);
create table veni_provider_test.authority (
  integration text references veni_provider_test.integration,principal name not null,
  duty text not null check(duty in ('dispatch','ingress','verify','refund')),primary key(integration,principal)
);
create table veni_provider_test.stop_dispatch (integration text primary key references veni_provider_test.integration);
create table veni_provider_test.checkout (
  reference text primary key default 'veni-'||gen_random_uuid()::text, integration text not null, book uuid not null,
  invoice uuid not null unique,purchase uuid not null,payer uuid not null,request_key uuid not null,
  minor bigint not null check(minor between 1 and 1000000000000), currency text not null check(currency='ZAR'),
  expires_at timestamptz not null,unique(payer,request_key),foreign key(integration,book) references veni_provider_test.integration(id,book)
);
create table veni_provider_test.claim (
  reference text primary key references veni_provider_test.checkout,principal name not null default session_user,
  claimed_at timestamptz not null default clock_timestamp()
);
create table veni_provider_test.cancellation (
  reference text primary key references veni_provider_test.checkout, potentially_submitted boolean not null,
  recorded_at timestamptz not null default clock_timestamp()
);
create table veni_provider_test.inbox (
  integration text references veni_provider_test.integration, reference text not null,
  digest text not null check(digest ~ '^[0-9a-f]{64}$'),kid text not null check(kid ~ '^whk_[A-Za-z0-9]{1,64}$'),
  signing_time bigint not null,primary key(integration,digest)
);
create table veni_provider_test.collection (
  id uuid primary key default gen_random_uuid(),integration text not null,book uuid not null,
  transaction_id text not null check(transaction_id ~ '^[1-9][0-9]{0,38}$'),reference text not null,
  payer uuid,minor bigint not null check(minor between 1 and 1000000000000),currency text not null check(currency='ZAR'),
  protocol text not null default 'paystack_verify_offline_v1' check(protocol='paystack_verify_offline_v1'),
  paid_at timestamptz not null check(isfinite(paid_at)),verified_at timestamptz not null default clock_timestamp(),
  digest text not null check(digest ~ '^[0-9a-f]{64}$'),verifier name not null default session_user,
  unique(integration,transaction_id), unique(book,id), foreign key(integration,book) references veni_provider_test.integration(id,book)
);
create table veni_provider_test.notice_receipt (
  integration text not null,digest text not null,event uuid not null references veni_provider_test.collection,
  primary key(integration,digest),foreign key(integration,digest) references veni_provider_test.inbox
);
create table veni_provider_test.dispatch_result (
  reference text primary key references veni_provider_test.claim,
  outcome text not null check(outcome in ('initialized','unknown')), recorded_at timestamptz not null default clock_timestamp()
);
-- One original effect and durable activation job per collection.
create table veni_provider_test.effect (
  event uuid primary key references veni_provider_test.collection,journal uuid not null unique,
  invoice uuid,disposition text not null check(disposition in ('allocated','unapplied')),
  reason text not null, check((invoice is not null)=(disposition='allocated'))
);
create unique index one_funded_invoice on veni_provider_test.effect(invoice) where invoice is not null;
create table veni_provider_test.line_decision (
  event uuid references veni_provider_test.effect, position smallint not null,operation uuid not null,
  initial boolean not null,policy uuid,reviewer name not null default session_user,proof text,
  receipt jsonb not null,primary key(event,position,operation)
);
create unique index original_provider_decision on veni_provider_test.line_decision(event,position) where initial;
create table veni_provider_test.refund_reservation (
  reference text primary key, event uuid not null references veni_provider_test.effect, credit uuid not null,
  minor bigint not null check(minor between 1 and 1000000000000), op uuid not null unique
);
create function veni_provider_test.lock_integration(m text) returns uuid language plpgsql set search_path='' as $$
declare b uuid;
begin
  select book into strict b from veni_provider_test.integration where id=m;
  perform veni_finance.lock_book(b);
  return b;
end $$;
create function veni_provider_test.authorize(m text,d text) returns uuid language plpgsql set search_path='' as $$
declare b uuid:=veni_provider_test.lock_integration(m);
begin
  if not exists(select from veni_provider_test.authority where integration=m and principal=session_user and duty=d)
    then raise insufficient_privilege; end if;
  return b;
end $$;
create function veni_provider_test.fence_config() returns trigger language plpgsql set search_path='' as $$
begin
  if tg_op in ('TRUNCATE','UPDATE') then raise exception 'replace configuration under book lock'; end if;
  if tg_op='DELETE' then perform veni_provider_test.lock_integration(old.integration); return old; end if;
  perform veni_provider_test.lock_integration(new.integration); return new;
end $$;
create trigger authority_fence before insert or delete or update on veni_provider_test.authority for each row execute function veni_provider_test.fence_config();
create trigger stop_fence before insert or delete or update on veni_provider_test.stop_dispatch for each row execute function veni_provider_test.fence_config();
create trigger authority_truncate before truncate on veni_provider_test.authority execute function veni_provider_test.fence_config();
create trigger stop_truncate before truncate on veni_provider_test.stop_dispatch execute function veni_provider_test.fence_config();
reset role;
alter table veni_provider_test.integration add foreign key(book) references veni_finance.book;
alter table veni_provider_test.checkout add foreign key(invoice) references veni_finance.document, add foreign key(purchase) references veni_orders.purchase,
  add foreign key(payer) references veni_billing.account;
alter table veni_provider_test.effect add foreign key(journal) references veni_finance.entry, add foreign key(invoice) references veni_finance.document;
alter table veni_provider_test.refund_reservation add foreign key(credit) references veni_finance.document;
alter table veni_provider_test.line_decision add foreign key(policy) references veni_entitlement.policy;
-- Disjoint journal origin. Legacy rows and callers retain both of their original predicates.
alter table veni_finance.entry add column provider_test_origin uuid, add unique(provider_test_origin),
  add foreign key(book,provider_test_origin) references veni_provider_test.collection(book,id),
  drop constraint financial_origin,add constraint financial_origin check(
    (provider_test_origin is null and ((payment_origin is null and evidence is not null and purchase is not null) or
      (payment_origin is not null and evidence is null and purchase is null and kind in ('payment_unapplied','payment_reclass'))))
    or (provider_test_origin is not null and payment_origin is null and evidence is null and
      ((kind='collect' and purchase is not null) or (kind='provider_test_unapplied' and purchase is null))));
grant insert(id,book,period,kind,effective_on,actor,purchase,provider_test_origin) on veni_finance.entry to veni_pt_executor;
grant insert(book,entry,code,signed_minor) on veni_finance.posting to veni_pt_executor;
create policy provider_test_entry on veni_finance.entry for insert to veni_pt_executor with check(provider_test_origin is not null);
create policy provider_test_posting on veni_finance.posting for insert to veni_pt_executor with check(code in ('clearing','receivable','unallocated')
  and exists(select from veni_finance.entry e where e.id=entry and e.provider_test_origin is not null and e.creation_xid=pg_current_xact_id()));
-- Only the custodian provisions merchants. The trigger reads both registries under the same book lock.
create function veni_provider_test.isolate_book() returns trigger language plpgsql security definer set search_path='' as $$
begin
  perform veni_finance.lock_book(new.book);
  if tg_table_schema='veni_payment' then
    if exists(select from veni_provider_test.integration where book=new.book) then raise exception 'provider-test book'; end if;
  elsif exists(select from veni_payment.merchant where book=new.book) then raise exception 'simulator book'; end if;
  return new;
end $$;
revoke all on function veni_provider_test.isolate_book() from public,anon,authenticated,service_role;
create trigger isolated_test_book before insert on veni_provider_test.integration for each row execute function veni_provider_test.isolate_book();
create trigger isolated_sim_book before insert on veni_payment.merchant for each row execute function veni_provider_test.isolate_book();

set local role veni_pt_executor;
create function veni_provider_test.admit(m text,a uuid,inv uuid,k uuid) returns text language plpgsql security definer set search_path='' as $$
declare b uuid:=veni_provider_test.lock_integration(m); d veni_finance.document; c veni_provider_test.checkout; due numeric;
begin
  select * into c from veni_provider_test.checkout where payer=a and request_key=k;
  if found then
    if (c.integration,c.invoice) is distinct from (m,inv) then raise exception 'checkout key conflict'; end if;
    return c.reference;
  end if;
  select * into strict d from veni_finance.document where id=inv and kind='invoice' and payer=a and book=b;
  due:=veni_finance.balance(b,d.purchase,'receivable');
  if due<>d.total_minor or due<=0 or exists(select from veni_provider_test.stop_dispatch where integration=m)
    then raise exception 'invoice unavailable'; end if;
  insert into veni_provider_test.checkout(integration,book,invoice,purchase,payer,minor,currency,request_key,expires_at)
    values(m,b,inv,d.purchase,a,due,d.currency,k,clock_timestamp()+interval '15 minutes') returning reference into c.reference;
  return c.reference;
end $$;
create function veni_provider_test.cancel(m text,a uuid,r text) returns boolean language plpgsql security definer set search_path='' as $$
declare result boolean;
begin
  perform veni_provider_test.lock_integration(m);
  if not exists(select from veni_provider_test.checkout where integration=m and payer=a and reference=r) then raise insufficient_privilege; end if;
  insert into veni_provider_test.cancellation values(r,exists(select from veni_provider_test.claim where reference=r),clock_timestamp()) on conflict do nothing;
  select potentially_submitted into strict result from veni_provider_test.cancellation where reference=r;
  return result;
end $$;
create function veni_provider_test.claim_checkout(m text,r text) returns jsonb language plpgsql security definer set search_path='' as $$
declare b uuid:=veni_provider_test.authorize(m,'dispatch'); c veni_provider_test.checkout;
begin
  select * into strict c from veni_provider_test.checkout where reference=r and integration=m;
  if exists(select from veni_provider_test.claim where reference=r) then return jsonb_build_object('mode','lookup'); end if;
  if c.expires_at<=clock_timestamp() or exists(select from veni_provider_test.cancellation where reference=r)
    or exists(select from veni_provider_test.stop_dispatch where integration=m)
    or veni_finance.balance(b,c.purchase,'receivable')<>c.minor then return jsonb_build_object('mode','stopped'); end if;
  insert into veni_provider_test.claim(reference) values(r);
  return jsonb_build_object('mode','submit','reference',r,'payer',c.payer,'minor',c.minor);
end $$;
create function veni_provider_test.notify(m text,r text,h text,k text,t bigint) returns void language plpgsql security definer set search_path='' as $$
begin
  perform veni_provider_test.authorize(m,'ingress');
  if r is null or r !~ '^veni-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' or abs(extract(epoch from clock_timestamp())-t)>301
    then raise exception 'invalid notification'; end if;
  insert into veni_provider_test.inbox values(m,r,h,k,t) on conflict do nothing;
end $$;
create function veni_provider_test.ack_notice(m text,r text,h text,ev uuid) returns void language plpgsql security definer set search_path='' as $$
begin
  perform veni_provider_test.authorize(m,'verify');
  if not exists(select from veni_provider_test.collection e join veni_provider_test.inbox n
    on n.integration=e.integration and n.reference=e.reference where e.integration=m and e.id=ev and e.reference=r and n.digest=h)
    then raise exception 'unverified notice'; end if;
  insert into veni_provider_test.notice_receipt values(m,h,ev) on conflict do nothing;
  if not exists(select from veni_provider_test.notice_receipt where integration=m and digest=h and event=ev) then raise exception 'notice conflict'; end if;
end $$;
create function veni_provider_test.notices(m text,r text) returns setof text language plpgsql security definer set search_path='' as $$
begin
  perform veni_provider_test.authorize(m,'verify');
  return query select n.digest from veni_provider_test.inbox n where n.integration=m and n.reference=r
    and not exists(select from veni_provider_test.notice_receipt a where a.integration=m and a.digest=n.digest) order by n.digest;
end $$;
grant execute on function veni_provider_test.ack_notice(text,text,text,uuid),veni_provider_test.notices(text,text) to veni_pt_verify;
create function veni_provider_test.verify_collection(m text,r text,tx text,p uuid,cents bigint,cur text,domain text,paid timestamptz,h text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare b uuid:=veni_provider_test.authorize(m,'verify'); c veni_provider_test.checkout; e veni_provider_test.collection;
  f veni_provider_test.effect; j uuid:=gen_random_uuid(); period_id uuid; reason text;
begin
  perform veni_finance.require_authority(b,'fixtures');
  if domain is distinct from 'test' or cur is distinct from 'ZAR' or r is null or r !~ '^veni-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
    or h is null or h !~ '^[0-9a-f]{64}$' then raise exception 'invalid verified scope'; end if;
  select * into e from veni_provider_test.collection where integration=m and transaction_id=tx;
  if found then
    if (e.reference,e.payer,e.minor,e.currency,e.paid_at) is distinct from (r,p,cents,cur,paid) then raise exception 'economic identity conflict'; end if;
    select * into strict f from veni_provider_test.effect where event=e.id;
    return to_jsonb(f);
  end if;
  insert into veni_provider_test.collection(integration,book,transaction_id,reference,payer,minor,currency,paid_at,digest)
    values(m,b,tx,r,p,cents,cur,paid,h) returning * into e;
  select * into c from veni_provider_test.checkout where reference=r and integration=m;
  reason:=case when c.reference is null then 'unmatched_reference'
    when not exists(select from veni_provider_test.claim where reference=r) then 'unclaimed'
    when exists(select from veni_provider_test.cancellation where reference=r) or c.expires_at<=clock_timestamp() then 'late'
    when p is distinct from c.payer then 'payer_review'
    when cents<>c.minor or veni_finance.balance(b,c.purchase,'receivable')<>cents then 'amount_review' else 'exact' end;
  select id into strict period_id from veni_finance.period where book=b and days @> current_date and not exists
    (select from veni_finance.period_close pc where pc.book=b and pc.period=veni_finance.period.id);
  insert into veni_finance.entry(id,book,period,kind,effective_on,actor,purchase,provider_test_origin)
    values(j,b,period_id,case when reason='exact' then 'collect' else 'provider_test_unapplied' end,current_date,session_user,
      case when reason='exact' then c.purchase end,e.id);
  insert into veni_finance.posting(book,entry,code,signed_minor) values(b,j,'clearing',cents),
    (b,j,case when reason='exact' then 'receivable' else 'unallocated' end,-cents);
  insert into veni_provider_test.effect values(e.id,j,case when reason='exact' then c.invoice end,
    case when reason='exact' then 'allocated' else 'unapplied' end,reason) returning * into f;
  return to_jsonb(f);
end $$;
create function veni_provider_test.reserve_refund(m text,ev uuid,credit_id uuid,cents bigint,k uuid) returns text
language plpgsql security definer set search_path='' as $$
declare b uuid:=veni_provider_test.authorize(m,'refund'); prior veni_provider_test.refund_reservation;
  original veni_provider_test.collection; note veni_finance.document; cap numeric;
begin
  perform veni_finance.require_authority(b,'fixtures');
  select * into prior from veni_provider_test.refund_reservation where op=k;
  if found then
    if (prior.event,prior.credit,prior.minor) is distinct from (ev,credit_id,cents)
      or not exists(select from veni_provider_test.collection where id=ev and integration=m) then raise exception 'refund key conflict'; end if;
    return prior.reference;
  end if;
  select * into strict original from veni_provider_test.collection where id=ev and integration=m;
  select n.* into strict note from veni_finance.document n join veni_provider_test.effect f on n.original=f.invoice
    where n.id=credit_id and n.kind='credit_note' and f.event=ev and n.book=b;
  select -sum(signed_minor) into cap from veni_finance.posting where entry=note.entry and code='refund_due';
  cap:=cap-(select coalesce(sum(e.amount),0) from veni_finance.entry j join veni_finance.evidence e on e.id=j.evidence
    where j.book=b and j.kind='refund' and j.compensates=note.entry);
  if cents is null or cents<=0 or cents>least(coalesce(cap,0)-(select coalesce(sum(minor),0) from veni_provider_test.refund_reservation where credit=credit_id),
      original.minor-(select coalesce(sum(minor),0) from veni_provider_test.refund_reservation where event=ev),
      -veni_finance.balance(b,note.purchase,'refund_due')-(select coalesce(sum(r.minor),0) from veni_provider_test.refund_reservation r join veni_finance.document n on n.id=r.credit where n.purchase=note.purchase)) then raise exception 'refund exceeds headroom'; end if;
  insert into veni_provider_test.refund_reservation values('refund-'||gen_random_uuid(),ev,credit_id,cents,k) returning reference into prior.reference;
  return prior.reference;
end $$;
reset role;

-- A pending reservation remains protected even from unrelated financial fixture commands.
create function veni_provider_test.protect_refund() returns trigger language plpgsql security definer set search_path='' as $$
declare held numeric; requested bigint; available numeric;
begin
  if new.kind='refund' and exists(select from veni_provider_test.integration where book=new.book) then
    perform veni_finance.lock_book(new.book);
    select coalesce(sum(r.minor),0) into held from veni_provider_test.refund_reservation r
      join veni_finance.document d on d.id=r.credit where d.entry=new.compensates;
    select amount into strict requested from veni_finance.evidence where id=new.evidence;
    select -coalesce(sum(signed_minor),0) into available from veni_finance.posting where entry=new.compensates and code='refund_due';
    if requested+held+(select coalesce(sum(e.amount),0) from veni_finance.entry j join veni_finance.evidence e on e.id=j.evidence
       where j.compensates=new.compensates and j.kind='refund')>available then raise exception 'reserved provider-test refund'; end if;
  end if;
  return new;
end $$;
revoke all on function veni_provider_test.protect_refund() from public,anon,authenticated,service_role;
create trigger provider_refund_headroom before insert on veni_finance.entry for each row execute function veni_provider_test.protect_refund();
-- Direct billing entry points acquire the same account fence used by existing billing operations.
create function public.commercial_test_checkout(p_integration text,p_account uuid,p_invoice uuid,p_key uuid)
returns text language plpgsql security definer set search_path='' as $$
begin
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager')) then raise insufficient_privilege; end if;
  perform 1 from veni_billing.account where id=p_account for update;
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager')) then raise insufficient_privilege; end if;
  return veni_provider_test.admit(p_integration,p_account,p_invoice,p_key);
end $$;
create function public.commercial_cancel_test_checkout(p_integration text,p_account uuid,p_reference text)
returns boolean language plpgsql security definer set search_path='' as $$
begin
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager')) then raise insufficient_privilege; end if;
  perform 1 from veni_billing.account where id=p_account for update;
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager')) then raise insufficient_privilege; end if;
  return veni_provider_test.cancel(p_integration,p_account,p_reference);
end $$;
grant create on schema public to veni_billing_executor;
alter function public.commercial_test_checkout(text,uuid,uuid,uuid) owner to veni_billing_executor;
alter function public.commercial_cancel_test_checkout(text,uuid,text) owner to veni_billing_executor;
revoke create on schema public from veni_billing_executor;
revoke all on function public.commercial_test_checkout(text,uuid,uuid,uuid),public.commercial_cancel_test_checkout(text,uuid,text)
  from public,anon,authenticated,performance_api,service_role;
grant execute on function public.commercial_test_checkout(text,uuid,uuid,uuid),public.commercial_cancel_test_checkout(text,uuid,text) to authenticated;

set local role veni_pt_executor;
create function veni_provider_test.record_dispatch(m text,r text,v text) returns void language plpgsql security definer set search_path='' as $$
begin
  perform veni_provider_test.authorize(m,'dispatch');
  if not exists(select from veni_provider_test.checkout where integration=m and reference=r) then raise insufficient_privilege; end if;
  insert into veni_provider_test.dispatch_result(reference,outcome) values(r,v) on conflict do nothing;
  if not exists(select from veni_provider_test.dispatch_result where reference=r and outcome=v) then raise exception 'dispatch outcome conflict'; end if;
end $$;
grant execute on function veni_provider_test.record_dispatch(text,text,text) to veni_pt_dispatch;
create function veni_provider_test.dispatch_work(m text) returns setof text language plpgsql security definer set search_path='' as $$
begin
  perform veni_provider_test.authorize(m,'dispatch');
  return query select c.reference from veni_provider_test.checkout c where c.integration=m and c.expires_at>clock_timestamp()
    and not exists(select from veni_provider_test.claim j where j.reference=c.reference)
    and not exists(select from veni_provider_test.cancellation x where x.reference=c.reference)
    and not exists(select from veni_provider_test.stop_dispatch where integration=m) order by c.reference;
end $$;
grant execute on function veni_provider_test.dispatch_work(text) to veni_pt_dispatch;
create function veni_provider_test.pending(m text) returns table(reference text) language plpgsql security definer set search_path='' as $$
begin
  perform veni_provider_test.authorize(m,'verify');
  return query select c.reference from veni_provider_test.claim c join veni_provider_test.checkout i using(reference) where i.integration=m
    and not exists(select from veni_provider_test.collection e where e.integration=m and e.reference=c.reference)
    union select n.reference from veni_provider_test.inbox n where n.integration=m
    and not exists(select from veni_provider_test.notice_receipt a where a.integration=m and a.digest=n.digest) order by 1;
end $$;
do $acl$ declare t text; begin
  for t in select tablename from pg_tables where schemaname='veni_provider_test' loop
    execute format('alter table veni_provider_test.%I enable row level security',t);
    execute format('revoke all on veni_provider_test.%I from public,anon,authenticated,service_role,performance_api',t);
    if t not in ('stop_dispatch','authority') then execute format('create trigger immutable before update or delete or truncate on veni_provider_test.%I
       for each statement execute function veni_billing.immutable_history()',t); end if;
  end loop;
end $acl$;
grant select on veni_provider_test.collection,veni_provider_test.integration,veni_provider_test.effect,veni_provider_test.checkout,
  veni_provider_test.line_decision,veni_provider_test.claim to veni_entitlement_executor;
grant insert on veni_provider_test.line_decision to veni_entitlement_executor;
do $acl$ declare t text; begin
  foreach t in array array['collection','integration','effect','checkout','line_decision','claim'] loop
    execute format('create policy entitlement_read on veni_provider_test.%I for select to veni_entitlement_executor using(true)',t);
  end loop;
end $acl$;
create policy record_line on veni_provider_test.line_decision for insert to veni_entitlement_executor with check(true);
grant execute on function veni_provider_test.admit(text,uuid,uuid,uuid),veni_provider_test.cancel(text,uuid,text) to veni_billing_executor;
grant execute on function veni_provider_test.notify(text,text,text,text,bigint) to veni_pt_ingress;
grant execute on function veni_provider_test.claim_checkout(text,text) to veni_pt_dispatch;
grant execute on function veni_provider_test.verify_collection(text,text,text,uuid,bigint,text,text,timestamptz,text),veni_provider_test.pending(text) to veni_pt_verify;
grant execute on function veni_provider_test.reserve_refund(text,uuid,uuid,bigint,uuid) to veni_pt_refund;
reset role;

-- Only this provider-specific consumer can turn a typed offline test collection into a C2 paid grant.
set local role veni_entitlement_executor;
create function veni_entitlement.provider_test_work(b uuid) returns setof uuid language plpgsql security definer set search_path='' as $$
begin
  perform veni_entitlement.authorize(b,'consume');
  return query select f.event from veni_provider_test.effect f join veni_provider_test.collection c on c.id=f.event
   where c.book=b and f.disposition='allocated' and not exists(select from veni_provider_test.line_decision l where l.event=f.event and l.initial) order by f.event;
end $$;
revoke all on function veni_entitlement.provider_test_work(uuid) from public,anon,authenticated,service_role,performance_api;
grant execute on function veni_entitlement.provider_test_work(uuid) to veni_entitlement_consumer;
create function veni_entitlement.apply_provider_test(b uuid,ev uuid,review_key uuid default null,review_proof text default null)
returns jsonb language plpgsql security definer set search_path='' as $$
declare d veni_finance.document; l veni_orders.order_line; p veni_entitlement.policy; g veni_entitlement.entitlement_grant;
  src veni_provider_test.collection; old veni_provider_test.line_decision; orig veni_provider_test.line_decision;
  k uuid:=coalesce(review_key,ev); outcome text; result jsonb:='[]'; line jsonb; lifecycle text; scope_ok boolean;
begin
  if review_key is null then
    perform veni_entitlement.authorize(b,'consume');
    if review_proof is not null then raise invalid_parameter_value; end if;
  else
    perform veni_entitlement.authorize(b,'review');
    if review_proof is null or review_proof !~ '^[0-9a-f]{64}$' or pg_has_role(session_user,'veni_entitlement_consumer','member')
      then raise insufficient_privilege; end if;
  end if;
  select * into strict src from veni_provider_test.collection where id=ev and book=b;
  select doc.* into strict d from veni_provider_test.effect f
    join veni_provider_test.integration m on m.id=src.integration and m.book=b and m.environment='provider_test'
    join veni_provider_test.checkout c on c.reference=src.reference and (c.integration,c.payer,c.minor,c.currency)=(m.id,src.payer,src.minor,src.currency)
    join veni_provider_test.claim claim on claim.reference=c.reference
    join veni_finance.document doc on (doc.id,doc.book,doc.purchase,doc.payer,doc.currency,doc.total_minor,doc.kind)=(f.invoice,b,c.purchase,c.payer,c.currency,c.minor,'invoice')
    join veni_orders.purchase h on (h.id,h.account,h.currency,h.total_minor)=(doc.purchase,doc.payer,doc.currency,doc.total_minor)
    join veni_finance.entry j on (j.id,j.book,j.purchase,j.kind,j.provider_test_origin)=(f.journal,b,h.id,'collect',ev)
    join veni_finance.posting cash on cash.entry=j.id and cash.code='clearing' and cash.signed_minor=src.minor
    join veni_finance.posting ar on ar.entry=j.id and ar.code='receivable' and ar.signed_minor=-src.minor
    where f.event=ev and f.disposition='allocated' and doc.order_snapshot=to_jsonb(h)-'request_digest'-'operation_key';
  for l in select * from veni_orders.order_line where purchase=d.purchase and total_minor>0 order by position loop
    select * into old from veni_provider_test.line_decision where event=ev and position=l.position and operation=k;
    if found then
      if (old.initial,old.proof) is distinct from (review_key is null,review_proof) or (review_key is not null and old.reviewer<>session_user)
        then raise exception 'activation operation conflict'; end if;
      result:=result||jsonb_build_array(old.receipt); continue;
    end if;
    if review_key is null then
      select * into p from veni_entitlement.policy where (book,basis,price,product,capability)=(b,'paid',l.price,l.product,l.capability);
    else
      select * into strict orig from veni_provider_test.line_decision where event=ev and position=l.position and initial;
      if orig.reviewer=session_user then raise insufficient_privilege; end if;
      select * into p from veni_entitlement.policy where id=orig.policy;
    end if;
    if not exists(select from veni_finance.document_line dl where dl.document=d.id and dl.position=l.position and dl.source_line=to_jsonb(l))
      or (l.scope).payer<>d.payer or (l.scope).customer<>(d.customer_snapshot->>'customer')::uuid then raise exception 'invalid original line'; end if;
    select * into g from veni_entitlement.entitlement_grant where purchase=d.purchase and position=l.position;
    select action into lifecycle from veni_entitlement.lifecycle where grant_id=g.id order by revision desc limit 1;
    if g.id is not null and (g.sources is distinct from array[ev] or g.policy is distinct from p.id) then raise exception 'grant source conflict'; end if;
    scope_ok:=veni_orders.lock_binding(d.payer,l.subject,l.beneficiary);
    scope_ok:=scope_ok and veni_entitlement.current_scope(l.scope,l.product,l.capability);
    if lifecycle in ('revoke','suspend') then outcome:=lifecycle;
    elsif cardinality(veni_entitlement.adjustments(b,d.purchase))>0 then outcome:='financial_review';
    elsif (select sum(signed_minor) from veni_finance.posting t join veni_finance.entry j on j.id=t.entry
      where j.book=b and j.purchase=d.purchase and t.code='receivable') is distinct from 0::numeric then outcome:='financial_review';
    elsif p.id is null then outcome:='missing_policy';
    elsif not p.validity @> clock_timestamp() then outcome:='outside_validity';
    elsif not scope_ok then outcome:='scope_review';
    elsif g.id is not null then outcome:='already_granted';
    else
      insert into veni_entitlement.entitlement_grant(policy,scope,invoice,purchase,position,sources)
         values(p.id,l.scope,d.id,d.purchase,l.position,array[ev]) returning * into g;
      outcome:='activated';
    end if;
    line:=jsonb_build_object('provider','paystack','environment','provider_test','integration',src.integration,
      'transaction',src.transaction_id,'event',ev,'invoice',d.id,'order',d.purchase,'line',l.position,
      'scope',to_jsonb(l.scope),'policy',p.id,'grant',g.id,'disposition',outcome);
    insert into veni_provider_test.line_decision values(ev,l.position,k,review_key is null,p.id,session_user,review_proof,line);
    result:=result||jsonb_build_array(line);
  end loop;
  return result;
end $$;
revoke all on function veni_entitlement.apply_provider_test(uuid,uuid,uuid,text) from public,anon,authenticated,service_role,performance_api;
grant execute on function veni_entitlement.apply_provider_test(uuid,uuid,uuid,text) to veni_entitlement_consumer,veni_entitlement_reviewer;
reset role;
notify pgrst,'reload schema';
commit;
