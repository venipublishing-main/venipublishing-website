begin;
-- C2.4 installs no merchants, credentials, login roles or external destinations.
create role veni_payment_executor nologin noinherit;
create role veni_payment_worker nologin;
create role veni_payment_ingress nologin;
create role veni_payment_reviewer nologin;
grant veni_payment_executor to postgres;
create schema veni_payment authorization veni_payment_executor;
revoke all on schema veni_payment from public;
grant usage on schema veni_payment to veni_payment_worker,veni_payment_ingress,veni_payment_reviewer,veni_billing_executor;
grant usage on schema veni_finance,extensions to veni_payment_executor;
grant execute on function veni_finance.lock_book(uuid),veni_finance.require_authority(uuid,text),
  veni_finance.balance(uuid,uuid,text),veni_finance.execute_fact(uuid,uuid,uuid) to veni_payment_executor;
do $acl$ declare t text; begin
  foreach t in array array['book','document','entry','evidence','period','period_close','posting','operation'] loop
    execute format('grant select on veni_finance.%I to veni_payment_executor',t);
    execute format('create policy payment_read on veni_finance.%I for select to veni_payment_executor using(true)',t);
  end loop;
end $acl$;
grant select on veni_finance.authority to veni_payment_executor;
create policy payment_authority_read on veni_finance.authority for select to veni_payment_executor using(principal=session_user or (capability='reconcile' and pg_has_role(principal,'veni_payment_reviewer','member')));
grant insert on veni_finance.evidence to veni_payment_executor;
create policy payment_evidence on veni_finance.evidence for insert to veni_payment_executor
  with check(kind in ('collect','fee','settle','chargeback','refund') and source_environment='local_fixture');

grant references on veni_finance.book,veni_finance.entry,veni_finance.document to veni_payment_executor;
grant usage on schema veni_billing to veni_payment_executor;
grant execute on function veni_billing.immutable_history() to veni_payment_executor;
set local role veni_payment_executor;
alter default privileges in schema veni_payment revoke execute on functions from public;
-- Also revoke explicitly below, including installations with customised default privileges.
create table veni_payment.provider (
  id uuid primary key default gen_random_uuid(), code text not null unique check(code ~ '^sim_[a-z0-9_]{1,40}$')
);
create table veni_payment.merchant (
  id uuid primary key default gen_random_uuid(), provider uuid not null references veni_payment.provider,
  book uuid not null references veni_finance.book, environment text not null check(environment='local_simulator'),
  webhook_key bytea not null check(octet_length(webhook_key)=32),
  lookup_key bytea not null check(octet_length(lookup_key)=32 and lookup_key<>webhook_key),
  unique(id,book), unique(provider,book,environment)
);
create table veni_payment.intent (
  id uuid primary key default gen_random_uuid(), merchant uuid not null references veni_payment.merchant,
  invoice uuid not null references veni_finance.document, payer uuid not null, purchase uuid not null,
  request_key uuid not null, amount bigint not null check(amount between 1 and 1000000000000),
  currency text not null check(currency='ZAR'), expires_at timestamptz not null,
  state text not null default 'open' check(state in ('open','cancelled','expired','declined','confirmed','held','cancel_requested')),
  unique(payer,request_key)
);
create unique index one_open_payment on veni_payment.intent(invoice) where state in ('open','held','cancel_requested');
create table veni_payment.attempt (
  reference uuid primary key default gen_random_uuid(), intent uuid not null unique references veni_payment.intent
);
create table veni_payment.inbox (
  merchant uuid not null references veni_payment.merchant, delivery uuid not null, event_id uuid not null,
  raw_digest bytea not null, recorded_at timestamptz not null default clock_timestamp(),
  status text not null default 'pending' check(status in ('pending','completed','quarantined')),
  retries integer not null default 0,next_try timestamptz not null default clock_timestamp(),
  receipt jsonb, primary key(merchant,delivery)
);
create index inbox_pending on veni_payment.inbox(recorded_at) where status='pending';
create table veni_payment.decline (
  merchant uuid not null, delivery uuid not null, reference uuid not null, lookup_digest bytea not null,
  evidence jsonb not null, primary key(merchant,delivery), foreign key(merchant,delivery) references veni_payment.inbox
);
create table veni_payment.event (
  id uuid primary key default gen_random_uuid(), merchant uuid not null references veni_payment.merchant,
  book uuid not null, foreign key(merchant,book) references veni_payment.merchant(id,book), unique(book,id),
  economic_id uuid not null, source uuid, reference uuid not null, payer uuid, kind text not null
    check(kind in ('capture','fee','settlement','refund','dispute')), amount bigint not null check(amount between 1 and 1000000000000),
  currency text not null check(currency='ZAR'), lookup_digest bytea not null, verified jsonb not null,
  unique(merchant,economic_id)
);
create table veni_payment.effect (
  event uuid primary key references veni_payment.event, intent uuid references veni_payment.intent,
  classification text not null check(classification in ('allocated','unapplied','fee','settlement','refund','dispute')),
  journal uuid not null unique references veni_finance.entry
);
create table veni_payment.refund (
  reference uuid primary key default gen_random_uuid(), capture uuid not null references veni_payment.event,
  credit uuid not null references veni_finance.document, request_key uuid not null, amount bigint not null check(amount between 1 and 1000000000000),
  state text not null default 'reserved' check(state in ('reserved','declined','confirmed')), evidence uuid unique,
  unique(capture,request_key)
);
create table veni_payment.outbox (
  id uuid primary key default gen_random_uuid(), merchant uuid not null references veni_payment.merchant,
  topic text not null check(topic in ('initiate','refund','payment_recorded','unapplied_allocated')), reference uuid not null,
  retries integer not null default 0,next_try timestamptz not null default clock_timestamp(),
  lease_holder uuid, lease_until timestamptz, acknowledged_at timestamptz, unique(topic,reference)
);
create table veni_payment.ingress_failure (
  merchant uuid not null, raw_digest bytea not null, recorded_at timestamptz not null default clock_timestamp(),
  primary key(merchant,raw_digest)
);
create table veni_payment.exception (
  id uuid primary key default gen_random_uuid(), merchant uuid not null references veni_payment.merchant,
  delivery uuid not null, reason text not null, lookup_digest bytea, unique(merchant,delivery,reason),
  foreign key(merchant,delivery) references veni_payment.inbox
);
create table veni_payment.resolution (
  event uuid primary key references veni_payment.event, invoice uuid not null references veni_finance.document,
  decision uuid not null unique, actor name not null, reclass_entry uuid not null unique references veni_finance.entry,
  collection uuid not null unique references veni_finance.entry, outcome jsonb not null
);
reset role;
-- Known-book ZAR cash without a supported purchase has its own typed origin in the existing journal.
-- The original non-null evidence and purchase contract remains mandatory for every C2.3 entry.
alter table veni_finance.entry alter column evidence drop not null, alter column purchase drop not null,
  add column payment_origin uuid, add foreign key(book,payment_origin) references veni_payment.event(book,id),
  add constraint financial_origin check(
    (payment_origin is null and evidence is not null and purchase is not null) or
    (payment_origin is not null and evidence is null and purchase is null and kind in ('payment_unapplied','payment_reclass'))),
  add unique(payment_origin,kind);
grant insert on veni_finance.entry,veni_finance.posting to veni_payment_executor;
create policy payment_origin on veni_finance.entry for insert to veni_payment_executor
  with check(payment_origin is not null and kind in ('payment_unapplied','payment_reclass'));
create policy payment_post on veni_finance.posting for insert to veni_payment_executor with check(
  code in ('clearing','unallocated') and exists(select from veni_finance.entry e
    where e.id=entry and e.payment_origin is not null and e.creation_xid=pg_current_xact_id()));
set local role veni_payment_executor;

create function veni_payment.lock_merchant(m uuid, worker boolean default true) returns uuid
language plpgsql volatile set search_path='' as $$
declare b uuid;
begin
  select book into strict b from veni_payment.merchant where id=m and environment='local_simulator';
  perform veni_finance.lock_book(b);
  if worker then perform veni_finance.require_authority(b,'fixtures'); end if;
  return b;
end $$;

create function veni_payment.admit(a uuid, inv uuid, m uuid, k uuid) returns uuid
language plpgsql security definer set search_path='' as $$
declare b uuid; d veni_finance.document; prior veni_payment.intent; i uuid; r uuid; due numeric;
begin
  b:=veni_payment.lock_merchant(m,false);
  select * into prior from veni_payment.intent where payer=a and request_key=k;
  if found then
    if (prior.invoice,prior.merchant) is distinct from (inv,m) then raise exception 'initiation key conflict'; end if;
    return prior.id;
  end if;
  select * into strict d from veni_finance.document where id=inv and book=b and payer=a and kind='invoice';
  due:=veni_finance.balance(b,d.purchase,'receivable');
  if due<=0 then raise exception 'no payable receivable'; end if;
  update veni_payment.intent set state='expired' where invoice=inv and state='open' and expires_at<=clock_timestamp()
    and not exists(select from veni_payment.dispatch_claim c join veni_payment.attempt t using(reference) where t.intent=veni_payment.intent.id);
  insert into veni_payment.intent(merchant,invoice,payer,purchase,request_key,amount,currency,expires_at)
    values(m,inv,a,d.purchase,k,due,d.currency,clock_timestamp()+interval '15 minutes') returning id into i;
  insert into veni_payment.attempt(intent) values(i) returning reference into r;
  insert into veni_payment.outbox(merchant,topic,reference) values(m,'initiate',r);
  return i;
end $$;
create function veni_payment.cancel(a uuid,i uuid) returns text language plpgsql security definer set search_path='' as $$
declare m uuid; s text;
begin
  select merchant into strict m from veni_payment.intent where id=i and payer=a;
  perform veni_payment.lock_merchant(m,false);
  update veni_payment.intent set state=case when exists(select from veni_payment.dispatch_claim c join veni_payment.attempt t using(reference) where t.intent=i) then 'cancel_requested' else 'cancelled' end where id=i and state='open';
  select state into s from veni_payment.intent where id=i;
  return s;
end $$;
reset role;
-- Use the same direct-session membership check and account-row fence as order creation.
create function public.commercial_payment_intent(p_account uuid,p_invoice uuid,p_merchant uuid,p_key uuid)
returns uuid language plpgsql security definer set search_path='' as $$
begin
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager'))
    then raise insufficient_privilege; end if;
  perform 1 from veni_billing.account where id=p_account for update;
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager'))
    then raise insufficient_privilege; end if;
  return veni_payment.admit(p_account,p_invoice,p_merchant,p_key);
end $$;
create function public.commercial_cancel_payment(p_account uuid,p_intent uuid)
returns text language plpgsql security definer set search_path='' as $$
begin
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager'))
    then raise insufficient_privilege; end if;
  perform 1 from veni_billing.account where id=p_account for update;
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager'))
    then raise insufficient_privilege; end if;
  return veni_payment.cancel(p_account,p_intent);
end $$;
grant create on schema public to veni_billing_executor;
alter function public.commercial_payment_intent(uuid,uuid,uuid,uuid) owner to veni_billing_executor;
alter function public.commercial_cancel_payment(uuid,uuid) owner to veni_billing_executor;
revoke create on schema public from veni_billing_executor;
set local role veni_payment_executor;
-- Raw messages are bounded, domain-separated HMAC-SHA256. Only typed fields and digests persist.
create function veni_payment.signed_object(m uuid, raw bytea, signature bytea, purpose text) returns jsonb
language plpgsql set search_path='' as $$
declare secret bytea; expected bytea; j jsonb;
begin
  if raw is null or octet_length(raw) not between 2 and 4096 or octet_length(signature) is distinct from 32
    then raise exception 'invalid provider message'; end if;
  select case purpose when 'notify' then webhook_key when 'lookup' then lookup_key when 'statement' then lookup_key end into strict secret
    from veni_payment.merchant where id=m;
  expected:=extensions.hmac(convert_to(purpose||':','UTF8')||raw,secret,'sha256');
  if extensions.hmac(signature,secret,'sha256') is distinct from extensions.hmac(expected,secret,'sha256')
    then raise exception 'invalid provider signature'; end if;
  if not (convert_from(raw,'UTF8') is json object with unique keys) then raise exception 'invalid signed object'; end if;
  j:=convert_from(raw,'UTF8')::jsonb;
  if (j->>'merchant',j->>'environment') is distinct from (m::text,'local_simulator')
    then raise exception 'invalid merchant binding'; end if;
  return j;
end $$;

create function veni_payment.ingest(m uuid,raw bytea,signature bytea) returns uuid
language plpgsql security definer set search_path='' as $$
declare j jsonb; d uuid; e uuid; digest bytea:=sha256(raw); prior bytea;
begin
  if current_setting('transaction_isolation')<>'read committed' then raise exception 'READ COMMITTED required' using errcode='25000'; end if;
  if raw is null or octet_length(raw)>4096 or m is null then raise exception 'invalid envelope'; end if;
  begin
  j:=veni_payment.signed_object(m,raw,signature,'notify');
  if j-array['merchant','environment','delivery','event'] <> '{}' then raise exception 'invalid notification fields'; end if;
  d:=(j->>'delivery')::uuid; e:=(j->>'event')::uuid;
  if d is null or e is null then raise exception 'missing notification identity'; end if;
  exception when raise_exception or invalid_text_representation or character_not_in_repertoire or no_data_found then
    insert into veni_payment.ingress_failure(merchant,raw_digest) values(m,digest) on conflict do nothing;
    return null;
  end;
  perform veni_payment.lock_merchant(m,false);
  select raw_digest into prior from veni_payment.inbox where merchant=m and delivery=d;
  if found then
    if prior<>digest then raise exception 'delivery identity conflict'; end if;
    -- A re-delivery of a decline can carry a signal to recheck the authoritative source.
    update veni_payment.inbox set status='pending',next_try=clock_timestamp() where merchant=m and delivery=d
      and status='completed' and receipt->>'status'='declined';
  else
    insert into veni_payment.inbox(merchant,delivery,event_id,raw_digest) values(m,d,e,digest);
  end if;
  return d;
end $$;

-- A source collection and an issued credit are both required. Reservations stay active across unknown outcomes.
create function veni_payment.reserve_refund(m uuid, capture_id uuid, credit_id uuid, amount_minor bigint, k uuid)
returns uuid language plpgsql security definer set search_path='' as $$
declare b uuid; prior veni_payment.refund; cap veni_payment.event; i veni_payment.intent; note veni_finance.document;
  cap_remaining numeric; note_remaining numeric; order_remaining numeric; r uuid;
begin
  b:=veni_payment.lock_merchant(m);
  select * into prior from veni_payment.refund where capture=capture_id and request_key=k;
  if found then
    if (prior.credit,prior.amount) is distinct from (credit_id,amount_minor) then raise exception 'refund key conflict'; end if;
    if not exists(select from veni_payment.event where id=capture_id and merchant=m) then raise insufficient_privilege; end if;
    return prior.reference;
  end if;
  select * into strict cap from veni_payment.event where id=capture_id and merchant=m and kind='capture';
  select p.* into strict i from veni_payment.intent p join veni_payment.effect f on f.intent=p.id
    where f.event=cap.id and f.classification='allocated';
  select * into strict note from veni_finance.document where id=credit_id and book=b and original=i.invoice and kind='credit_note';
  select cap.amount-coalesce(sum(amount),0) into cap_remaining from veni_payment.refund where capture=cap.id and state<>'declined';
  cap_remaining:=cap_remaining-coalesce((select sum(e.amount) from veni_payment.event e join veni_payment.effect f on f.event=e.id
    where e.merchant=m and e.source=cap.economic_id and f.classification='dispute'),0);
  select -coalesce(sum(signed_minor),0) into note_remaining from veni_finance.posting where entry=note.entry and code='refund_due';
  note_remaining:=note_remaining-coalesce((select sum(e.amount) from veni_finance.entry j join veni_finance.evidence e on e.id=j.evidence
    where j.compensates=note.entry and j.kind='refund'),0)-coalesce((select sum(amount) from veni_payment.refund where credit=credit_id and state='reserved'),0);
  order_remaining:=-veni_finance.balance(b,i.purchase,'refund_due')-coalesce((select sum(rf.amount) from veni_payment.refund rf
    join veni_finance.document n on n.id=rf.credit where n.purchase=i.purchase and rf.state='reserved'),0);
  if amount_minor is null or amount_minor not between 1 and least(cap_remaining,note_remaining,order_remaining) then raise exception 'refund headroom exceeded'; end if;
  insert into veni_payment.refund(capture,credit,request_key,amount) values(cap.id,credit_id,k,amount_minor) returning reference into r;
  insert into veni_payment.outbox(merchant,topic,reference) values(m,'refund',r);
  return r;
end $$;

create function veni_payment.protect_reservations() returns trigger language plpgsql security definer set search_path='' as $$
declare protected numeric; requested bigint; due numeric;
begin
  if new.kind<>'refund' then return new; end if;
  perform veni_finance.lock_book(new.book);
  select amount into strict requested from veni_finance.evidence where id=new.evidence;
  select coalesce(sum(r.amount),0) into protected from veni_payment.refund r join veni_finance.document d on d.id=r.credit
    where r.state='reserved' and d.entry=new.compensates and r.evidence is distinct from new.evidence;
  select -coalesce(sum(signed_minor),0) into due from veni_finance.posting where entry=new.compensates and code='refund_due';
  if requested+protected+coalesce((select sum(e.amount) from veni_finance.entry j join veni_finance.evidence e on e.id=j.evidence
    where j.compensates=new.compensates and j.kind='refund'),0)>due then raise exception 'refund payable reserved'; end if;
  return new;
end $$;
reset role;
create trigger protect_payment_reservations before insert on veni_finance.entry for each row execute function veni_payment.protect_reservations();

-- A private bridge into the existing balanced, period-guarded finance journal. No invented order or payer.
create function veni_finance.payment_suspense(b uuid, source_event uuid, cents bigint, reclass boolean) returns uuid
language plpgsql security definer set search_path='' as $$
declare j uuid; p uuid;
begin
  perform veni_finance.lock_book(b);
  perform veni_finance.require_authority(b,'fixtures');
  if cents is null or cents not between 1 and 1000000000000 then raise exception 'invalid amount'; end if;
  select id into strict p from veni_finance.period where book=b and days @> current_date and not exists
    (select from veni_finance.period_close c where (c.book,c.period)=(b,veni_finance.period.id));
  insert into veni_finance.entry(book,period,payment_origin,kind,effective_on,actor) values(b,p,source_event,
    case when reclass then 'payment_reclass' else 'payment_unapplied' end,current_date,session_user) returning id into j;
  perform veni_finance.post(b,j,'clearing',case when reclass then -cents else cents end);
  perform veni_finance.post(b,j,'unallocated',case when reclass then cents else -cents end);
  return j;
end $$;
grant create on schema veni_finance to veni_finance_executor;
alter function veni_finance.payment_suspense(uuid,uuid,bigint,boolean) owner to veni_finance_executor;
revoke create on schema veni_finance from veni_finance_executor;
revoke all on function veni_finance.payment_suspense(uuid,uuid,bigint,boolean) from public,anon,authenticated,service_role,veni_finance_operator,performance_api;
grant execute on function veni_finance.payment_suspense(uuid,uuid,bigint,boolean) to veni_payment_executor;
set local role veni_payment_executor;

create function veni_payment.post_fact(b uuid,purchase_id uuid,kind_code text,cents bigint,event uuid,basis uuid default null,fact_id uuid default gen_random_uuid())
returns uuid language plpgsql set search_path='' as $$
declare receipt jsonb;
begin
  insert into veni_finance.evidence(id,book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256,related_fact)
    values(fact_id,b,kind_code,'sim:'||event::text,purchase_id,cents,current_date,'synthetic_accrual_v1','Verified local simulator event',
    encode(sha256(uuid_send(event)),'hex'),basis);
  receipt:=veni_finance.execute_fact(b,fact_id,gen_random_uuid());
  return (receipt->>'entry')::uuid;
end $$;

create function veni_payment.quarantine(m uuid,d uuid,reason text,proof bytea) returns jsonb language plpgsql set search_path='' as $$
declare result jsonb:=jsonb_build_object('status','quarantined','reason',reason);
begin
  insert into veni_payment.exception(merchant,delivery,reason,lookup_digest) values(m,d,reason,proof) on conflict do nothing;
  update veni_payment.inbox set status='quarantined',receipt=result where merchant=m and delivery=d;
  return result;
end $$;

create function veni_payment.apply_lookup(m uuid,d uuid,raw bytea,signature bytea) returns jsonb
language plpgsql security definer set search_path='' as $$
declare b uuid; msg jsonb; n veni_payment.inbox; prior veni_payment.event; i veni_payment.intent; cap veni_payment.event;
  rf veni_payment.refund; credit veni_finance.document; econ uuid; ref uuid; payer_id uuid; src uuid; kind_code text;
  status_code text; cents bigint; ev uuid; j uuid; basis uuid; fid uuid; result jsonb; classification text; used numeric;
begin
  b:=veni_payment.lock_merchant(m);
  select * into strict n from veni_payment.inbox where merchant=m and delivery=d;
  if n.status<>'pending' and n.receipt->>'status'<>'declined' then return n.receipt; end if;
  msg:=veni_payment.signed_object(m,raw,signature,'lookup');
  if msg-array['merchant','environment','event','economic','reference','payer','source','kind','amount','currency','status'] <> '{}'
     or (msg->>'event')::uuid is distinct from n.event_id then raise exception 'invalid lookup binding'; end if;
  econ:=(msg->>'economic')::uuid; ref:=(msg->>'reference')::uuid; payer_id:=(msg->>'payer')::uuid; src:=(msg->>'source')::uuid;
  kind_code:=msg->>'kind'; status_code:=msg->>'status';
  if econ is null or ref is null or msg->>'currency' is distinct from 'ZAR' or jsonb_typeof(msg->'amount') is distinct from 'number'
     or (msg->>'amount') !~ '^[1-9][0-9]{0,12}$' or (msg->>'amount')::bigint>1000000000000
     or kind_code is null or kind_code not in ('capture','fee','settlement','refund','dispute')
     or status_code is null or status_code not in ('pending','declined','confirmed') then
    return veni_payment.quarantine(m,d,'invalid verified currency or fields',sha256(raw)); end if;
  cents:=(msg->>'amount')::bigint;
  select p.* into i from veni_payment.attempt a join veni_payment.intent p on p.id=a.intent where a.reference=ref and p.merchant=m;
  if kind_code='refund' then
    select r.* into rf from veni_payment.refund r join veni_payment.event e on e.id=r.capture where r.reference=ref and e.merchant=m;
    select p.* into i from veni_payment.effect f join veni_payment.intent p on p.id=f.intent where f.event=rf.capture;
  end if;
  select * into prior from veni_payment.event where merchant=m and economic_id=econ;
  if found then
    if (prior.reference,prior.payer,prior.source,prior.kind,prior.amount) is distinct from (ref,payer_id,src,kind_code,cents) then
      return veni_payment.quarantine(m,d,'conflicting economic identity',sha256(raw)); end if;
    select jsonb_build_object('status',f.classification,'event',f.event,'journal',f.journal)
      into strict result from veni_payment.effect f where f.event=prior.id;
    update veni_payment.inbox set status='completed',receipt=result where merchant=m and delivery=d;
    return result;
  end if;
  if n.receipt->>'status'='declined' and status_code<>'confirmed' then
    update veni_payment.inbox set status='completed' where merchant=m and delivery=d and status<>'completed';
    return n.receipt; end if;
  if status_code='pending' then return jsonb_build_object('status','pending'); end if;
  if status_code='declined' then
    if i.payer=payer_id and kind_code='capture' and i.amount=cents then
      update veni_payment.intent set state='declined' where id=i.id and state in ('open','cancel_requested');
    elsif rf.reference is not null and i.payer=payer_id and cents=rf.amount and src=(select economic_id from veni_payment.event where id=rf.capture) then
      update veni_payment.refund set state='declined' where reference=ref and state='reserved';
    else return veni_payment.quarantine(m,d,'decline binding mismatch',sha256(raw));
    end if;
    insert into veni_payment.decline values(m,d,ref,sha256(raw),msg);
    result:=jsonb_build_object('status','declined');
  else
    if kind_code<>'capture' then
      select * into cap from veni_payment.event where merchant=m and economic_id=src and kind='capture';
      if cap.id is null then return jsonb_build_object('status','pending source'); end if;
      if not exists(select from veni_payment.effect f where f.event=cap.id and f.intent=i.id and f.classification='allocated')
        or i.payer is distinct from payer_id or (kind_code='refund' and (rf.capture is distinct from cap.id or rf.state<>'reserved' or rf.amount<>cents))
        then return veni_payment.quarantine(m,d,'source or reservation mismatch',sha256(raw)); end if;
      if kind_code in ('fee','settlement') then
        select coalesce(sum(e.amount),0) into used from veni_payment.event e where e.merchant=m and e.source=src and e.kind in ('fee','settlement');
        if cents+used>cap.amount then return veni_payment.quarantine(m,d,'gross clearing exceeded',sha256(raw)); end if;
      elsif kind_code='dispute' then
        select coalesce(sum(amount),0) into used from veni_payment.refund where capture=cap.id and state<>'declined';
        if cents+used+coalesce((select sum(e.amount) from veni_payment.event e where e.merchant=m and e.source=src and e.kind='dispute'),0)>cap.amount then
          return veni_payment.quarantine(m,d,'capture compensation exceeded',sha256(raw)); end if;
      end if;
    end if;
    insert into veni_payment.event(book,merchant,economic_id,reference,payer,source,kind,currency,amount,lookup_digest,verified)
      values(b,m,econ,ref,payer_id,src,kind_code,'ZAR',cents,sha256(raw),msg) returning id into ev;
    if kind_code='capture' then
      if not exists(select from veni_payment.decline where merchant=m and reference=ref) and i.id is not null and i.state='open' and i.expires_at>clock_timestamp() and i.payer=payer_id and i.amount=cents
          and veni_finance.balance(b,i.purchase,'receivable')>=cents then
        j:=veni_payment.post_fact(b,i.purchase,'collect',cents,ev); classification:='allocated';
        update veni_payment.intent set state='confirmed' where id=i.id;
      else
        j:=veni_finance.payment_suspense(b,ev,cents,false); classification:='unapplied';
        update veni_payment.intent set state=case when expires_at<=clock_timestamp() then 'expired' else 'held' end
          where id=i.id and state in ('open','cancel_requested');
        insert into veni_payment.exception(merchant,delivery,reason,lookup_digest) values(m,d,'verified unapplied collection',sha256(raw));
      end if;
    elsif kind_code='refund' then
      select * into strict credit from veni_finance.document where id=rf.credit;
      select evidence into strict basis from veni_finance.entry where id=credit.entry;
      fid:=gen_random_uuid();
      update veni_payment.refund set evidence=fid where reference=rf.reference;
      j:=veni_payment.post_fact(b,i.purchase,'refund',cents,ev,basis,fid); classification:='refund';
      update veni_payment.refund set state='confirmed' where reference=rf.reference;
    else
      if kind_code='dispute' then select entry.evidence into strict basis from veni_payment.effect f join veni_finance.entry entry on entry.id=f.journal where f.event=cap.id; end if;
      j:=veni_payment.post_fact(b,i.purchase,case kind_code when 'fee' then 'fee' when 'settlement' then 'settle' else 'chargeback' end,cents,ev,basis);
      classification:=kind_code;
    end if;
    insert into veni_payment.effect values(ev,case when classification='unapplied' then null else i.id end,classification,j);
    insert into veni_payment.outbox(merchant,topic,reference) values(m,'payment_recorded',ev);
    result:=jsonb_build_object('status',classification,'event',ev,'journal',j);
  end if;
  if kind_code in ('capture','refund') and i.payer=payer_id and
     ((kind_code='capture' and i.amount=cents) or (kind_code='refund' and rf.amount=cents)) then
    update veni_payment.outbox set acknowledged_at=clock_timestamp() where merchant=m and reference=ref
      and topic=case kind_code when 'refund' then 'refund' else 'initiate' end and acknowledged_at is null;
  end if;
  update veni_payment.inbox set status='completed',receipt=result where merchant=m and delivery=d;
  return result;
end $$;
-- Independently reviewed whole-event instructions. Payer and customer are distinct durable identities.
create table veni_payment.allocation_instruction (
  id uuid primary key default gen_random_uuid(), merchant uuid not null, book uuid not null,
  environment text not null check(environment='local_simulator'), event uuid not null, economic uuid not null,
  original_payer uuid, verified_payer uuid not null, invoice uuid not null references veni_finance.document,
  customer uuid not null, currency text not null check(currency='ZAR'), amount bigint not null check(amount>0),
  evidence_sha256 text not null check(evidence_sha256 ~ '^[0-9a-f]{64}$'),
  reason text not null check(length(btrim(reason)) between 1 and 512), reviewer name not null,
  valid_from timestamptz not null, valid_to timestamptz not null,
  check(isfinite(valid_from) and isfinite(valid_to) and valid_from<valid_to),
  check(original_payer is null or original_payer=verified_payer),
  foreign key(merchant,book) references veni_payment.merchant(id,book),
  foreign key(book,event) references veni_payment.event(book,id)
);

create function veni_payment.attest_allocation(m uuid,e uuid,economic_id uuid,expected_payer uuid,
    verified uuid,inv uuid,customer_id uuid,cents bigint,proof text,why text,
    starts timestamptz,ends timestamptz) returns uuid
language plpgsql security definer set search_path='' as $$
declare b uuid; cash veni_payment.event; doc veni_finance.document; instruction uuid;
begin
  b:=veni_payment.lock_merchant(m,false);
  perform veni_finance.require_authority(b,'reconcile');
  if pg_has_role(session_user,'veni_payment_worker','member') then raise insufficient_privilege; end if;
  select * into strict cash from veni_payment.event where id=e and merchant=m and book=b;
  select * into strict doc from veni_finance.document where id=inv and book=b and kind='invoice';
  if not exists(select from veni_payment.effect where event=e and classification='unapplied')
    or (economic_id,expected_payer,cents) is distinct from (cash.economic_id,cash.payer,cash.amount)
    or (cash.payer is not null and cash.payer is distinct from verified)
    or (verified,customer_id) is distinct from (doc.payer,(doc.customer_snapshot->>'customer')::uuid)
    or cash.currency<>doc.currency or ends<=clock_timestamp() then
    raise exception 'allocation evidence does not match'; end if;
  insert into veni_payment.allocation_instruction(merchant,book,environment,event,economic,original_payer,
    verified_payer,invoice,customer,currency,amount,evidence_sha256,reason,reviewer,valid_from,valid_to)
    values(m,b,'local_simulator',e,economic_id,expected_payer,verified,inv,customer_id,cash.currency,
      cents,proof,why,session_user,starts,ends) returning id into instruction;
  return instruction;
end $$;
create function veni_payment.allocate_unapplied(m uuid,instruction uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare b uuid; a veni_payment.allocation_instruction; cash veni_payment.event; d veni_finance.document;
  prior veni_payment.resolution; reversal uuid; posted uuid; result jsonb;
begin
  b:=veni_payment.lock_merchant(m);
  perform veni_finance.require_authority(b,'reconcile');
  select * into strict a from veni_payment.allocation_instruction where id=instruction and merchant=m and book=b;
  if a.reviewer=session_user then raise insufficient_privilege; end if;
  select * into prior from veni_payment.resolution where event=a.event;
  if found then
    if prior.decision<>a.id then raise exception 'collection already resolved'; end if;
    return prior.outcome;
  end if;
  select * into strict cash from veni_payment.event where id=a.event and merchant=m and book=b;
  select * into strict d from veni_finance.document where id=a.invoice and book=b and kind='invoice';
  if not exists(select from veni_payment.effect where event=cash.id and classification='unapplied')
    or not exists(select from veni_finance.authority where book=b and principal=a.reviewer and capability='reconcile')
    or not pg_has_role(a.reviewer,'veni_payment_reviewer','member')
    or not (clock_timestamp()>=a.valid_from and clock_timestamp()<a.valid_to)
    or (a.environment,a.economic,a.amount,a.currency,a.original_payer) is distinct from
       ('local_simulator'::text,cash.economic_id,cash.amount,cash.currency,cash.payer)
    or (cash.payer is not null and cash.payer is distinct from d.payer)
    or (a.verified_payer,a.customer,a.currency) is distinct from (d.payer,(d.customer_snapshot->>'customer')::uuid,d.currency)
    or veni_finance.balance(b,d.purchase,'receivable')<a.amount then raise exception 'allocation unavailable'; end if;
  reversal:=veni_finance.payment_suspense(b,cash.id,a.amount,true);
  posted:=veni_payment.post_fact(b,d.purchase,'collect',a.amount,cash.id);
  result:=jsonb_build_object('type','unapplied_allocated','instruction',a.id,'event',cash.id,'economic',a.economic,
    'merchant',m,'environment',a.environment,'book',b,'payer',a.verified_payer,'customer',a.customer,
    'invoice',d.id,'order',d.purchase,'amount',a.amount,'currency',a.currency,'journal',posted,'reclassification',reversal);
  insert into veni_payment.resolution values(cash.id,d.id,a.id,session_user,reversal,posted,result);
  insert into veni_payment.outbox(merchant,topic,reference) values(m,'unapplied_allocated',a.id);
  return result;
end $$;

alter table veni_payment.resolution add foreign key(decision) references veni_payment.allocation_instruction(id);
-- Listing a job conveys no submission authority. Only a committed claim can expose a provider request.
create table veni_payment.dispatch_claim (
  job uuid primary key references veni_payment.outbox, reference uuid not null unique, request jsonb not null,
  first_worker name not null, claimed_at timestamptz not null default clock_timestamp()
);
create function veni_payment.work(m uuid) returns setof jsonb language plpgsql security definer set search_path='' as $$
begin
  perform veni_payment.lock_merchant(m);
  return query select jsonb_build_object('id',o.id,'topic',o.topic,'reference',o.reference,'outcome',r.outcome)
    from veni_payment.outbox o left join veni_payment.resolution r on o.topic='unapplied_allocated' and o.reference=r.decision
    where o.merchant=m and o.acknowledged_at is null and o.next_try<=clock_timestamp() order by o.next_try,o.id limit 100;
end $$;
create function veni_payment.claim_dispatch(m uuid,job_id uuid,lease uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare b uuid; o veni_payment.outbox; prior veni_payment.dispatch_claim; i veni_payment.intent; d veni_finance.document;
  rf veni_payment.refund; capture veni_payment.event; credit veni_finance.document; allowed boolean; payload jsonb;
begin
  b:=veni_payment.lock_merchant(m);
  select * into strict o from veni_payment.outbox where id=job_id and merchant=m and topic in ('initiate','refund');
  if lease is null then raise exception 'lease required'; end if;
  if o.acknowledged_at is not null then return jsonb_build_object('mode','done'); end if;
  select * into prior from veni_payment.dispatch_claim where job=job_id;
  if o.topic='initiate' then
    select p.* into strict i from veni_payment.attempt t join veni_payment.intent p on p.id=t.intent
      where t.reference=o.reference and p.merchant=m;
    select * into strict d from veni_finance.document where id=i.invoice and kind='invoice' and book=b;
    allowed:=i.state='open' and i.expires_at>clock_timestamp() and
      (d.payer,d.purchase,d.currency)=(i.payer,i.purchase,i.currency) and i.amount=veni_finance.balance(b,i.purchase,'receivable');
    payload:=jsonb_build_object('kind','capture','payer',i.payer,'amount',i.amount,'currency',d.currency,'source',null);
  else
    select * into strict rf from veni_payment.refund where reference=o.reference;
    select * into strict capture from veni_payment.event where id=rf.capture and merchant=m and book=b;
    select p.* into strict i from veni_payment.effect f join veni_payment.intent p on p.id=f.intent
      where f.event=capture.id and f.classification='allocated' and p.merchant=m;
    select * into strict credit from veni_finance.document where id=rf.credit and book=b and original=i.invoice;
    allowed:=rf.state='reserved' and credit.payer=i.payer and rf.amount<=-veni_finance.balance(b,i.purchase,'refund_due');
    payload:=jsonb_build_object('kind','refund','payer',i.payer,'amount',rf.amount,'currency',credit.currency,'source',capture.economic_id);
  end if;
  payload:=payload||jsonb_build_object('reference',o.reference,'merchant',m,'environment','local_simulator');
  if prior.job is not null and prior.request<>payload then raise exception 'dispatch binding changed'; end if;
  if not allowed and prior.job is null then
    if o.topic='initiate' then
      update veni_payment.intent set state=case when expires_at<=clock_timestamp() then 'expired' else 'cancelled' end
        where id=i.id and state='open';
    end if;
    -- A reserved refund remains recoverable even if its payable temporarily cannot be verified.
    if o.topic='refund' and rf.state='reserved' then return jsonb_build_object('mode','wait'); end if;
    update veni_payment.outbox set acknowledged_at=clock_timestamp() where id=job_id;
    return jsonb_build_object('mode','done');
  end if;
  if not allowed or o.lease_until>clock_timestamp() then
    return jsonb_build_object('mode','lookup','reference',o.reference);
  end if;
  if prior.job is null then insert into veni_payment.dispatch_claim(job,reference,request,first_worker)
    values(job_id,o.reference,payload,session_user); end if;
  update veni_payment.outbox set lease_holder=lease,lease_until=clock_timestamp()+interval '15 seconds' where id=job_id;
  return jsonb_build_object('mode','submit','reference',o.reference,'request',payload);
end $$;

create function veni_payment.pending(m uuid) returns table(delivery uuid,event_id uuid)
language plpgsql security definer set search_path='' as $$
begin
  perform veni_payment.lock_merchant(m);
  return query select i.delivery,i.event_id from veni_payment.inbox i where i.merchant=m and i.status='pending' and i.next_try<=clock_timestamp() order by i.next_try,i.recorded_at limit 100;
end $$;
create function veni_payment.ack(m uuid,job uuid) returns void language plpgsql security definer set search_path='' as $$
begin
  perform veni_payment.lock_merchant(m);
  if not exists(select from veni_payment.outbox where merchant=m and id=job and topic in ('payment_recorded','unapplied_allocated'))
    then raise exception 'submission requires verified terminal evidence'; end if;
  update veni_payment.outbox set acknowledged_at=clock_timestamp() where merchant=m and id=job and acknowledged_at is null;
end $$;

-- Reconcile authoritative economic amounts with actual gross, fee, bank and liability postings.
create function veni_payment.reconcile(m uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare b uuid; result jsonb;
begin
  b:=veni_payment.lock_merchant(m);
  perform veni_finance.require_authority(b,'reconcile');
  with events as (
    select e.id,e.kind,e.amount,f.journal,f.classification,
      (select abs(p.signed_minor) from veni_finance.posting p where p.entry=f.journal and p.book=b and p.code=
        case e.kind when 'capture' then 'clearing' when 'fee' then 'fee_expense' else 'bank' end) posted
    from veni_payment.event e left join veni_payment.effect f on f.event=e.id where e.merchant=m
  ) select jsonb_build_object('gross',coalesce(sum(amount) filter(where kind='capture'),0),
    'allocated',coalesce(sum(amount) filter(where classification='allocated'),0),
    'unapplied_at_capture',coalesce(sum(amount) filter(where classification='unapplied'),0),
    'fee',coalesce(sum(amount) filter(where kind='fee'),0),'settlement',coalesce(sum(amount) filter(where kind='settlement'),0),
    'refund',coalesce(sum(amount) filter(where kind='refund'),0),'dispute',coalesce(sum(amount) filter(where kind='dispute'),0),
    'journal_mismatches',count(*) filter(where amount is distinct from posted),
    'exceptions',(select count(*) from veni_payment.exception where merchant=m),
    'reviewed_allocation',(select coalesce(sum(e.amount),0) from veni_payment.resolution r join veni_payment.event e on e.id=r.event where e.merchant=m))
    into result from events;
  return result;
end $$;

create table veni_payment.statement (
  merchant uuid not null references veni_payment.merchant, id uuid not null, digest bytea not null,
  report jsonb not null, primary key(merchant,id)
);
create function veni_payment.statement(m uuid,raw bytea,signature bytea) returns jsonb
language plpgsql security definer set search_path='' as $$
declare b uuid; snapshot jsonb; k uuid; prev veni_payment.statement; result jsonb;
begin
  b:=veni_payment.lock_merchant(m);
  perform veni_finance.require_authority(b,'reconcile');
  snapshot:=veni_payment.signed_object(m,raw,signature,'statement');
  k:=(snapshot->>'statement')::uuid;
  if k is null or jsonb_typeof(snapshot->'lines') is distinct from 'array' or
     snapshot-array['merchant','environment','statement','lines'] <> '{}' then raise exception 'invalid statement'; end if;
  select * into prev from veni_payment.statement where merchant=m and id=k;
  if found then
    if prev.digest<>sha256(raw) then raise exception 'statement identity conflict'; end if;
    return prev.report;
  end if;
  with observed as (
    select l.*, count(*) over(partition by economic) as occurrences from jsonb_to_recordset(snapshot->'lines')
      as l(economic uuid,kind text,amount bigint,currency text)
  ), expected as (
    select e.economic_id,e.kind,e.currency,e.amount from veni_payment.event e where merchant=m
  ), comparison as (
    select case when o.occurrences>1 then 'duplicate' when o.economic is null then 'missing_statement'
      when e.economic_id is null then 'missing_book' when (e.kind,e.currency,e.amount) is distinct from (o.kind,o.currency,o.amount)
      then 'mismatch' else 'matched' end as outcome,coalesce(o.economic,e.economic_id) as economic
    from expected e full join observed o on o.economic=e.economic_id
  ) select jsonb_build_object('counts',coalesce((select jsonb_object_agg(outcome,n) from
    (select outcome,count(*) n from comparison group by outcome) t),'{}'),
    'exceptions',coalesce((select jsonb_agg(to_jsonb(c) order by economic) from comparison c where outcome<>'matched'),'[]'),
    'journal',veni_payment.reconcile(m)) into result;
  insert into veni_payment.statement values(m,k,sha256(raw),result);
  return result;
end $$;
-- Durable retry pacing. A stalled item moves behind other due work; its reference and reservation survive.
create function veni_payment.defer(m uuid, item uuid, inbox_item boolean) returns void
language plpgsql security definer set search_path='' as $$
begin
  perform veni_payment.lock_merchant(m);
  if inbox_item then
    update veni_payment.inbox set retries=least(30,retries+1),next_try=clock_timestamp()+make_interval(secs=>least(60,1<<least(6,retries)))
      where merchant=m and delivery=item and status='pending';
  else
    update veni_payment.outbox set retries=least(30,retries+1),next_try=clock_timestamp()+make_interval(secs=>least(60,1<<least(6,retries)))
      where merchant=m and id=item and acknowledged_at is null;
  end if;
end $$;


do $acl$ declare t text; begin
  for t in select tablename from pg_tables where schemaname='veni_payment' loop
    execute format('alter table veni_payment.%I enable row level security',t);
    execute format('revoke all on veni_payment.%I from public,anon,authenticated,service_role,performance_api,veni_payment_worker,veni_payment_ingress',t);
    if t not in ('inbox','outbox','intent','refund') then
      execute format('create trigger immutable_payment before update or delete or truncate on veni_payment.%I for each statement execute function veni_billing.immutable_history()',t);
    end if;
  end loop;
end $acl$;
revoke all on all functions in schema veni_payment from public,anon,authenticated,service_role,performance_api;
grant execute on function veni_payment.admit(uuid,uuid,uuid,uuid),veni_payment.cancel(uuid,uuid) to veni_billing_executor;
grant execute on function veni_payment.ingest(uuid,bytea,bytea) to veni_payment_ingress;
grant execute on function veni_payment.apply_lookup(uuid,uuid,bytea,bytea),veni_payment.work(uuid),
  veni_payment.pending(uuid),veni_payment.ack(uuid,uuid),veni_payment.reserve_refund(uuid,uuid,uuid,bigint,uuid),
  veni_payment.statement(uuid,bytea,bytea),veni_payment.defer(uuid,uuid,boolean),
  veni_payment.claim_dispatch(uuid,uuid,uuid),veni_payment.allocate_unapplied(uuid,uuid),veni_payment.reconcile(uuid) to veni_payment_worker;
grant execute on function veni_payment.attest_allocation(uuid,uuid,uuid,uuid,uuid,uuid,uuid,bigint,text,text,timestamptz,timestamptz) to veni_payment_reviewer;
reset role;
revoke all on function public.commercial_payment_intent(uuid,uuid,uuid,uuid),public.commercial_cancel_payment(uuid,uuid)
  from public,anon,service_role,performance_api;
grant execute on function public.commercial_payment_intent(uuid,uuid,uuid,uuid),public.commercial_cancel_payment(uuid,uuid) to authenticated;
commit;
