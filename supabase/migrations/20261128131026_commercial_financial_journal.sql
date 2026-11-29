begin;
-- Empty private foundation. No operational memberships, books, prices or real policy are installed.
create schema veni_finance;
create role veni_finance_executor nologin noinherit;
create role veni_finance_operator nologin;
grant veni_finance_executor to postgres;
revoke all on schema veni_finance from public, anon, authenticated, service_role, performance_api;
grant usage on schema veni_finance to veni_finance_executor, veni_finance_operator;
set local search_path=pg_catalog,extensions;

create table veni_finance.book (
  id uuid primary key default gen_random_uuid(),
  supplier uuid not null references veni_billing.supplier,
  currency text not null check(currency='ZAR'),
  policy text not null check(policy='synthetic_accrual_v1'),
  unique(supplier,currency)
);
create table veni_finance.authority (
  book uuid references veni_finance.book, principal name, capability text
    check(capability in ('issue','credit','fixtures','reconcile','close')),
  primary key(book,principal,capability)
);
create table veni_finance.account (
  book uuid references veni_finance.book, code text, class text not null
    check(class in ('asset','liability','revenue','expense')), primary key(book,code)
);
create function veni_finance.open_chart() returns trigger language plpgsql set search_path='' as $$
begin
  insert into veni_finance.account select new.id,code,class from (values
    ('receivable','asset'),('clearing','asset'),('bank','asset'),('deferred','liability'),
    ('tax','liability'),('refund_due','liability'),('unallocated','liability'),
    ('service_revenue','revenue'),('fee_expense','expense'),('dispute_loss','expense')) a(code,class);
  return new;
end $$;
create trigger open_chart after insert on veni_finance.book for each row execute function veni_finance.open_chart();

create table veni_finance.period (
  book uuid references veni_finance.book, id uuid default gen_random_uuid(), days daterange not null
    check(not isempty(days) and isfinite(lower(days)) and isfinite(upper(days)) and not lower_inf(days) and not upper_inf(days)),
  primary key(book,id), exclude using gist(book with =,days with &&)
);
create table veni_finance.period_close (
  book uuid, period uuid, operation_key uuid not null, actor name not null, closed_at timestamptz not null default clock_timestamp(),
  primary key(book,period),unique(book,operation_key),foreign key(book,period) references veni_finance.period
);
create table veni_finance.legal_revision (
  id uuid primary key default gen_random_uuid(), supplier uuid references veni_billing.supplier,
  customer uuid references veni_billing.party, valid_from date not null check(isfinite(valid_from)),
  legal_name text not null check(length(trim(legal_name)) between 1 and 200),
  address text not null check(length(trim(address)) between 1 and 500), verification uuid not null unique,
  check(num_nonnulls(supplier,customer)=1), unique(supplier,valid_from),unique(customer,valid_from)
);
-- Offline verified facts, segregated from command execution. One reference per economic fact and book.
create table veni_finance.evidence (
  id uuid primary key default gen_random_uuid(), book uuid not null references veni_finance.book,
  kind text not null check(kind in ('issue','credit','collect','fee','settle','deliver','refund','expired_receipt','return_unallocated','pilot','chargeback')),
  external_ref text not null check(length(trim(external_ref)) between 1 and 160),
  purchase uuid not null references veni_orders.purchase, position smallint, amount bigint not null check(amount between 0 and 1000000000000),
  effective_on date not null check(isfinite(effective_on)), valid_until date,
  policy text not null check(policy='synthetic_accrual_v1'), reason text not null check(length(trim(reason)) between 1 and 400),
  source_environment text not null default 'local_fixture' check(source_environment='local_fixture'),
  related_fact uuid, foreign key(book,related_fact) references veni_finance.evidence(book,id),
  check((kind in ('refund','return_unallocated','chargeback'))=(related_fact is not null)),
  unique(book,kind,proof_sha256),
  unconditional_right boolean not null default false check(unconditional_right=(kind='issue')),
  proof_sha256 text not null check(proof_sha256 ~ '^[0-9a-f]{64}$'),
  check((kind='credit')=(position is not null)), check((kind='pilot')=(amount=0)),
  check((kind='pilot')=(valid_until is not null)),check(valid_until is null or (isfinite(valid_until) and valid_until>effective_on)),
  unique(book,external_ref),unique(book,id),unique(book,id,purchase,kind,effective_on)
);
create table veni_finance.entry (
  id uuid primary key default gen_random_uuid(), book uuid not null, period uuid not null, evidence uuid not null,
  purchase uuid not null, kind text not null, effective_on date not null, actor name not null,
  posted_at timestamptz not null default clock_timestamp(), creation_xid xid8 not null default pg_current_xact_id(),
  compensates uuid, unique(book,id),unique(book,evidence),
  foreign key(book,period) references veni_finance.period,
  foreign key(book,compensates) references veni_finance.entry(book,id),
  foreign key(book,evidence,purchase,kind,effective_on) references veni_finance.evidence(book,id,purchase,kind,effective_on)
);
create index entry_purchase on veni_finance.entry(book,purchase);
create table veni_finance.posting (
  book uuid not null, entry uuid not null, code text not null,
  -- Positive = debit, negative = credit. A posting has exactly one side.
  signed_minor bigint not null check(signed_minor<>0 and signed_minor between -1000000000000 and 1000000000000),
  primary key(entry,code),foreign key(book,entry) references veni_finance.entry(book,id),
  foreign key(book,code) references veni_finance.account
);
create table veni_finance.document (
  id uuid primary key default gen_random_uuid(),book uuid not null,entry uuid not null unique,
  kind text not null check(kind in ('invoice','credit_note')),serial bigint not null check(serial>0),
  original uuid references veni_finance.document, purchase uuid not null references veni_orders.purchase,
  payer uuid not null references veni_billing.account,issued_on date not null,due_on date,
  supplier_snapshot jsonb not null, customer_snapshot jsonb not null, order_snapshot jsonb not null,
  policy text not null check(policy='synthetic_accrual_v1'), reason text not null,currency text not null check(currency='ZAR'),
  net_minor bigint not null check(net_minor>=0),tax_minor bigint not null check(tax_minor>=0),
  total_minor bigint not null check(total_minor between 1 and 1000000000000 and total_minor=net_minor+tax_minor),
  unique(book,kind,serial), check((kind='credit_note')=(original is not null)),check((kind='invoice')=(due_on is not null)),
  foreign key(book,entry) references veni_finance.entry(book,id)
);
create unique index one_invoice_per_order on veni_finance.document(purchase) where kind='invoice';
create index document_payer on veni_finance.document(payer,id);
create index credit_original on veni_finance.document(original) where original is not null;
create table veni_finance.document_line (
  document uuid references veni_finance.document,position smallint, source_line jsonb not null,
  net_minor bigint not null check(net_minor>=0), tax_minor bigint not null check(tax_minor>=0),
  total_minor bigint not null check(total_minor=net_minor+tax_minor and total_minor between 0 and 1000000000000),
  primary key(document,position)
);
create table veni_finance.operation (
  book uuid not null, operation_key uuid not null,evidence uuid not null,actor name not null,
  recorded_at timestamptz not null default clock_timestamp(),receipt jsonb not null,
  primary key(book,operation_key),unique(book,evidence),foreign key(book,evidence) references veni_finance.evidence(book,id)
);
create table veni_finance.statement_batch (
  id uuid primary key default gen_random_uuid(),book uuid not null references veni_finance.book,
  days daterange not null check(not isempty(days) and not lower_inf(days) and not upper_inf(days)),
  digest text not null check(digest ~ '^[0-9a-f]{64}$'),unique(book,digest),unique(book,id)
);
create table veni_finance.statement_line (
  batch uuid references veni_finance.statement_batch,position integer check(position>0),
  external_ref text not null,kind text not null,currency text not null,amount bigint not null check(amount between 1 and 1000000000000),
  primary key(batch,position)
);
create table veni_finance.reconciliation (
  id uuid primary key default gen_random_uuid(), book uuid not null,batch uuid not null unique,
  operation_key uuid not null,actor name not null,recorded_at timestamptz not null default clock_timestamp(),
  unique(book,operation_key),foreign key(book,batch) references veni_finance.statement_batch(book,id)
);
create table veni_finance.reconciliation_item (
  id uuid primary key default gen_random_uuid(),reconciliation uuid not null references veni_finance.reconciliation,
  position integer, entry uuid references veni_finance.entry, external_ref text not null,
  expected_minor bigint, observed_minor bigint,
  result text not null check(result in ('matched','duplicate','mismatch','missing_statement','missing_journal'))
);
create table veni_finance.exception (
  id uuid primary key default gen_random_uuid(),entry uuid references veni_finance.entry,
  item uuid unique references veni_finance.reconciliation_item,classification text not null,
  recorded_at timestamptz not null default clock_timestamp(),check(num_nonnulls(entry,item)=1)
);

-- Commands and writers of mutable book inputs share a transaction-scoped mutex.
-- Under READ COMMITTED, subsequent statements in VOLATILE routines see the lock holder's commit.
create function veni_finance.lock_book(b uuid) returns void language plpgsql volatile set search_path='' as $$
begin
  if current_setting('transaction_isolation') <> 'read committed' then
    raise exception 'financial writes require READ COMMITTED' using errcode='25000';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('veni_finance:'||b::text,0));
end $$;

create function veni_finance.lock_authority_change() returns trigger language plpgsql set search_path='' as $$
begin
  if tg_op='DELETE' then
    perform veni_finance.lock_book(old.book);
    return old;
  end if;
  if tg_op='UPDATE' and old.book<>new.book then
    perform veni_finance.lock_book(least(old.book,new.book));
    perform veni_finance.lock_book(greatest(old.book,new.book));
  else
    perform veni_finance.lock_book(new.book);
  end if;
  return new;
end $$;
create trigger serialize_authority before insert or update or delete on veni_finance.authority
  for each row execute function veni_finance.lock_authority_change();
create trigger prevent_authority_truncate before truncate on veni_finance.authority
  for each statement execute function veni_billing.immutable_history();

create function veni_finance.require_authority(b uuid,cap text) returns void language plpgsql set search_path='' as $$
begin
  if not exists(select from veni_finance.authority where book=b and principal=session_user and capability=cap)
    then raise insufficient_privilege using message='finance authority required'; end if;
end $$;
-- All command families share one key namespace within the locked book.
create function veni_finance.check_operation_key(b uuid,k uuid,family text) returns void
language plpgsql stable set search_path='' as $$
begin
  if k is null or (family<>'fact' and exists(select from veni_finance.operation where (book,operation_key)=(b,k)))
    or (family<>'close' and exists(select from veni_finance.period_close where (book,operation_key)=(b,k)))
    or (family<>'reconcile' and exists(select from veni_finance.reconciliation where (book,operation_key)=(b,k))) then
    raise exception 'operation key conflict' using errcode='23505';
  end if;
end $$;
create function veni_finance.guard_entry() returns trigger language plpgsql set search_path='' as $$
begin
  perform veni_finance.lock_book(new.book);
  if new.creation_xid<>pg_current_xact_id() or not exists(select from veni_finance.period p
    where (p.book,p.id)=(new.book,new.period) and p.days @> new.effective_on and not exists(
      select from veni_finance.period_close c where (c.book,c.period)=(p.book,p.id))) then raise exception 'period unavailable'; end if;
  return new;
end $$;
create trigger verify_period before insert on veni_finance.entry for each row execute function veni_finance.guard_entry();
create function veni_finance.guard_posting() returns trigger language plpgsql set search_path='' as $$
begin
  if not exists(select from veni_finance.entry where (book,id)=(new.book,new.entry) and creation_xid=pg_current_xact_id()
    and xmin=pg_current_xact_id()::xid)
    then raise exception 'entry is sealed or unavailable'; end if;
  return new;
end $$;
create trigger seal_postings before insert on veni_finance.posting for each row execute function veni_finance.guard_posting();
create function veni_finance.check_balance() returns trigger language plpgsql set search_path='' as $$
begin
  if (select count(*)<2 or sum(signed_minor)<>0 from veni_finance.posting where entry=new.id) then
    raise exception 'empty or unbalanced financial entry' using errcode='23514';
  end if;
  return null;
end $$;
create constraint trigger balanced_entry after insert on veni_finance.entry deferrable initially deferred
  for each row execute function veni_finance.check_balance();
-- Also protect callers which switch the entry's deferred check to immediate mid-transaction.
create function veni_finance.check_posting_balance() returns trigger language plpgsql set search_path='' as $$
begin
  if (select sum(signed_minor)<>0 from veni_finance.posting where entry=new.entry) then
    raise exception 'unbalanced financial postings' using errcode='23514'; end if;
  return null;
end $$;
create constraint trigger balanced_postings after insert on veni_finance.posting deferrable initially deferred
  for each row execute function veni_finance.check_posting_balance();

create function veni_finance.guard_line() returns trigger language plpgsql set search_path='' as $$
begin
  if not exists(select from veni_finance.document d join veni_finance.entry j on j.id=d.entry
    where d.id=new.document and j.creation_xid=pg_current_xact_id() and j.xmin=pg_current_xact_id()::xid) then raise exception 'document is sealed'; end if;
  return new;
end $$;
create trigger seal_document_lines before insert on veni_finance.document_line for each row execute function veni_finance.guard_line();
create function veni_finance.check_document() returns trigger language plpgsql security definer set search_path='' as $$
begin
  if (select count(*)=0 or (sum(net_minor),sum(tax_minor),sum(total_minor))
    is distinct from (new.net_minor,new.tax_minor,new.total_minor) from veni_finance.document_line where document=new.id)
    then raise exception 'document lines do not reconcile'; end if;
  return null;
end $$;
create constraint trigger reconcile_document after insert on veni_finance.document deferrable initially deferred
  for each row execute function veni_finance.check_document();

create function veni_finance.balance(b uuid,o uuid,acct text) returns numeric language sql stable set search_path='' as $$
  select coalesce(sum(p.signed_minor),0) from veni_finance.posting p join veni_finance.entry e on e.id=p.entry
    where p.book=b and (o is null or e.purchase=o) and p.code=acct
$$;
create function veni_finance.post(b uuid,j uuid,acct text,amount bigint) returns void language sql set search_path='' as $$
  insert into veni_finance.posting select b,j,acct,amount where amount<>0
$$;
create function veni_finance.execute_fact(b uuid,fact uuid,op_key uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare
  e veni_finance.evidence; h veni_orders.purchase; inv veni_finance.document; src veni_finance.document_line;
  prior veni_finance.operation; book_row veni_finance.book; period_id uuid; j uuid; doc uuid; seq bigint;
  supplier_json jsonb; customer_json jsonb; net bigint; tax bigint; credited bigint; prior_tax bigint;
  original_entry uuid; original_amount bigint; used_amount numeric;
  ar_part bigint; result jsonb; capability text;
begin
  perform veni_finance.lock_book(b);
  select * into e from veni_finance.evidence where (book,id)=(b,fact);
  capability := case e.kind when 'issue' then 'issue' when 'credit' then 'credit' else 'fixtures' end;
  perform veni_finance.require_authority(b,capability);
  perform veni_finance.check_operation_key(b,op_key,'fact');
  if e.id is null or op_key is null then raise exception 'invalid financial operation'; end if;
  select * into prior from veni_finance.operation where (book,operation_key)=(b,op_key);
  if found then
    if prior.evidence<>fact then raise exception 'operation key conflict' using errcode='23505'; end if;
    return prior.receipt;
  end if;
  if exists(select from veni_finance.operation where (book,evidence)=(b,fact)) then
    raise exception 'economic event already recorded' using errcode='23505'; end if;
  select * into strict book_row from veni_finance.book where id=b;
  select * into strict h from veni_orders.purchase where id=e.purchase;
  if (h.supplier,h.currency) is distinct from (book_row.supplier,book_row.currency)
     or e.effective_on < (h.ordered_at at time zone 'UTC')::date
     or exists(select from veni_finance.entry where book=b and purchase=h.id and effective_on>e.effective_on)
     then raise exception 'source scope or effective date mismatch'; end if;
  select p.id into period_id from veni_finance.period p where p.book=b and p.days @> e.effective_on
    and not exists(select from veni_finance.period_close c where (c.book,c.period)=(p.book,p.id));
  if not found then raise exception 'financial period unavailable'; end if;
  select * into inv from veni_finance.document where purchase=h.id and kind='invoice';
  if e.kind='pilot' then
    if h.status<>'no_charge' then raise exception 'complimentary order required'; end if;
  else
    if h.status<>'payable' then raise exception 'positive consideration required'; end if;
    if e.kind not in ('issue','expired_receipt','return_unallocated') and inv.id is null then
      raise exception 'issued document required'; end if;
    if e.related_fact is not null then
      select j0.id,basis.amount into original_entry,original_amount from veni_finance.entry j0
        join veni_finance.evidence basis on basis.id=j0.evidence
        where (j0.book,j0.evidence,j0.purchase)=(b,e.related_fact,h.id) and j0.kind=case e.kind
          when 'refund' then 'credit' when 'chargeback' then 'collect' when 'return_unallocated' then 'expired_receipt' end;
      if not found then raise exception 'compensation source unavailable'; end if;
      select coalesce(sum(used.amount),0) into used_amount from veni_finance.entry previous
        join veni_finance.evidence used on used.id=previous.evidence where previous.book=b and previous.compensates=original_entry;
      if e.kind='refund' then
        select coalesce(-sum(signed_minor),0) into original_amount from veni_finance.posting
          where entry=original_entry and code='refund_due';
      end if;
      if used_amount+e.amount>original_amount then raise exception 'compensation source exceeded'; end if;
    end if;
    insert into veni_finance.entry(book,period,evidence,purchase,kind,effective_on,actor,compensates)
      values(b,period_id,fact,h.id,e.kind,e.effective_on,session_user,
        case when e.kind='credit' then inv.entry else original_entry end) returning id into j;
  end if;
  if e.kind='issue' then
    if inv.id is not null or e.amount<>h.total_minor or exists(select from veni_finance.entry where book=b and purchase=h.id and kind='expired_receipt')
        or not exists(select from veni_orders.order_event where purchase=h.id and actor=h.actor and outcome=h.status and occurred_at=h.ordered_at)
        or exists(select from veni_orders.order_line l where l.purchase=h.id and
          (l.tax_rule<>'synthetic_inclusive_v1' or l.tax_bps not in (0,2000) or (l.currency,(l.scope).payer,(l.scope).customer)
            is distinct from (h.currency,h.account,h.customer)))
        or (select row(sum(gross_minor),sum(discount_minor),sum(net_minor),sum(tax_minor),sum(total_minor))
            is distinct from row(h.gross_minor,h.discount_minor,h.net_minor,h.tax_minor,h.total_minor)
            from veni_orders.order_line where purchase=h.id) then raise exception 'order cannot be invoiced'; end if;
    select to_jsonb(r) into strict supplier_json from veni_finance.legal_revision r where supplier=h.supplier
      and valid_from<=e.effective_on order by valid_from desc limit 1;
    select to_jsonb(r) into strict customer_json from veni_finance.legal_revision r where customer=h.customer
      and valid_from<=e.effective_on order by valid_from desc limit 1;
    select coalesce(max(serial),0)+1 into seq from veni_finance.document where book=b and kind='invoice';
    insert into veni_finance.document(book,entry,kind,serial,purchase,payer,issued_on,due_on,supplier_snapshot,
      customer_snapshot,order_snapshot,policy,reason,currency,net_minor,tax_minor,total_minor)
      values(b,j,'invoice',seq,h.id,h.account,e.effective_on,e.effective_on+30,supplier_json,customer_json,
        to_jsonb(h)-'request_digest'-'operation_key',e.policy,e.reason,h.currency,h.net_minor,h.tax_minor,h.total_minor)
      returning id into doc;
    insert into veni_finance.document_line select doc,l.position,to_jsonb(l),l.net_minor,l.tax_minor,l.total_minor
      from veni_orders.order_line l where purchase=h.id;
    perform veni_finance.post(b,j,'receivable',e.amount);
    perform veni_finance.post(b,j,'deferred',-h.net_minor);
    perform veni_finance.post(b,j,'tax',-h.tax_minor);
  elsif e.kind='credit' then
    -- Synthetic pre-service policy. Allocate cumulative included tax to avoid penny drift on split credits.
    if exists(select from veni_finance.entry where book=b and purchase=h.id and kind='deliver') then
      raise exception 'pre-service credit only'; end if;
    select * into strict src from veni_finance.document_line where document=inv.id and position=e.position;
    select coalesce(sum(l.total_minor),0),coalesce(sum(l.tax_minor),0) into credited,prior_tax
      from veni_finance.document d join veni_finance.document_line l on l.document=d.id
      where d.original=inv.id and l.position=e.position;
    if credited+e.amount>src.total_minor then raise exception 'credit exceeds remaining line amount'; end if;
    tax:=div(2::numeric*src.tax_minor*(credited+e.amount)+src.total_minor,2::numeric*src.total_minor)-prior_tax;
    net:=e.amount-tax;
    ar_part:=least(e.amount,veni_finance.balance(b,h.id,'receivable'));
    select coalesce(max(serial),0)+1 into seq from veni_finance.document where book=b and kind='credit_note';
    insert into veni_finance.document(book,entry,kind,serial,original,purchase,payer,issued_on,supplier_snapshot,
      customer_snapshot,order_snapshot,policy,reason,currency,net_minor,tax_minor,total_minor)
      values(b,j,'credit_note',seq,inv.id,h.id,h.account,e.effective_on,inv.supplier_snapshot,inv.customer_snapshot,
        inv.order_snapshot,e.policy,e.reason,h.currency,net,tax,e.amount) returning id into doc;
    insert into veni_finance.document_line values(doc,src.position,src.source_line,net,tax,e.amount);
    perform veni_finance.post(b,j,'deferred',net); perform veni_finance.post(b,j,'tax',tax);
    perform veni_finance.post(b,j,'receivable',-ar_part); perform veni_finance.post(b,j,'refund_due',ar_part-e.amount);
  elsif e.kind='collect' then
    if e.amount>veni_finance.balance(b,h.id,'receivable') then raise exception 'collection exceeds receivable'; end if;
    perform veni_finance.post(b,j,'clearing',e.amount); perform veni_finance.post(b,j,'receivable',-e.amount);
  elsif e.kind in ('fee','settle') then
    if e.amount>veni_finance.balance(b,h.id,'clearing') then raise exception 'clearing allocation exceeded'; end if;
    perform veni_finance.post(b,j,case when e.kind='fee' then 'fee_expense' else 'bank' end,e.amount);
    perform veni_finance.post(b,j,'clearing',-e.amount);
  elsif e.kind='deliver' then
    if e.amount > -veni_finance.balance(b,h.id,'deferred') then raise exception 'unearned obligation exceeded'; end if;
    perform veni_finance.post(b,j,'deferred',e.amount); perform veni_finance.post(b,j,'service_revenue',-e.amount);
  elsif e.kind='refund' then
    if e.amount > -veni_finance.balance(b,h.id,'refund_due') or e.amount>veni_finance.balance(b,null,'bank')
      then raise exception 'verified refund allocation exceeded'; end if;
    perform veni_finance.post(b,j,'refund_due',e.amount); perform veni_finance.post(b,j,'bank',-e.amount);
  elsif e.kind='expired_receipt' then
    if inv.id is not null then raise exception 'expired unallocated order required'; end if;
    perform veni_finance.post(b,j,'clearing',e.amount); perform veni_finance.post(b,j,'unallocated',-e.amount);
    insert into veni_finance.exception(entry,classification) values(j,'expired_order_receipt');
  elsif e.kind='return_unallocated' then
    if e.amount > -veni_finance.balance(b,h.id,'unallocated') or e.amount>veni_finance.balance(b,h.id,'clearing') then
      raise exception 'unallocated return exceeded'; end if;
    perform veni_finance.post(b,j,'unallocated',e.amount); perform veni_finance.post(b,j,'clearing',-e.amount);
  elsif e.kind='chargeback' then
    if not exists(select from veni_finance.entry where book=b and purchase=h.id and kind='settle')
       or e.amount > -veni_finance.balance(b,h.id,'service_revenue')-veni_finance.balance(b,h.id,'dispute_loss')
       or e.amount>veni_finance.balance(b,null,'bank') then raise exception 'settled dispute allocation exceeded'; end if;
    perform veni_finance.post(b,j,'dispute_loss',e.amount); perform veni_finance.post(b,j,'bank',-e.amount);
    insert into veni_finance.exception(entry,classification) values(j,'synthetic_dispute_loss');
  end if;
  result:=jsonb_build_object('book',b,'evidence',fact,'kind',e.kind,'entry',j,'document',doc,'amount_minor',e.amount);
  insert into veni_finance.operation(book,operation_key,evidence,actor,receipt) values(b,op_key,fact,session_user,result);
  return result;
end $$;

create function veni_finance.close_period(b uuid,p uuid,op_key uuid) returns uuid
language plpgsql security definer set search_path='' as $$
declare prior uuid;
begin
  perform veni_finance.lock_book(b);
  perform veni_finance.require_authority(b,'close');
  perform veni_finance.check_operation_key(b,op_key,'close');
  select period into prior from veni_finance.period_close where (book,operation_key)=(b,op_key);
  if found then
    if prior<>p or p is null then raise exception 'period closure key conflict'; end if;
    return prior;
  end if;
  insert into veni_finance.period_close(book,period,operation_key,actor) values(b,p,op_key,session_user);
  return p;
end $$;
create function veni_finance.seal_statement() returns trigger language plpgsql set search_path='' as $$
begin
  perform veni_finance.lock_book((select book from veni_finance.statement_batch where id=new.batch));
  if exists(select from veni_finance.reconciliation where batch=new.batch) then raise exception 'statement batch sealed'; end if;
  return new;
end $$;
create trigger seal_statement before insert on veni_finance.statement_line for each row execute function veni_finance.seal_statement();

create function veni_finance.reconcile(b uuid,batch_id uuid,op_key uuid) returns uuid
language plpgsql security definer set search_path='' as $$
declare report veni_finance.reconciliation; window_days daterange;
begin
  perform veni_finance.lock_book(b);
  perform veni_finance.require_authority(b,'reconcile');
  perform veni_finance.check_operation_key(b,op_key,'reconcile');
  select * into report from veni_finance.reconciliation where (book,operation_key)=(b,op_key);
  if found then
    if report.batch is distinct from batch_id then raise exception 'reconciliation key conflict'; end if;
    return report.id;
  end if;
  select days into strict window_days from veni_finance.statement_batch where (book,id)=(b,batch_id);
  insert into veni_finance.reconciliation(book,batch,operation_key,actor) values(b,batch_id,op_key,session_user) returning * into report;
  with expected as (
    select j.id,e.external_ref,e.kind,abs(p.signed_minor) as amount,k.currency from veni_finance.entry j
      join veni_finance.evidence e on e.id=j.evidence join veni_finance.book k on k.id=j.book
      join veni_finance.posting p on p.entry=j.id and p.code=case
        when e.kind in ('settle','refund','chargeback') then 'bank' else 'clearing' end
      where j.book=b and window_days @> j.effective_on and j.kind in
      ('collect','fee','settle','refund','expired_receipt','return_unallocated','chargeback')
  ), observed as (
    select l.*,count(*) over(partition by external_ref) as occurrences from veni_finance.statement_line l where batch=batch_id
  )
  insert into veni_finance.reconciliation_item(reconciliation,position,entry,external_ref,expected_minor,observed_minor,result)
    select report.id,o.position,x.id,coalesce(x.external_ref,o.external_ref),x.amount,o.amount,
      case when o.occurrences>1 then 'duplicate' when x.id is null then 'missing_journal' when o.position is null then 'missing_statement'
        when (x.amount,x.kind,x.currency) is distinct from (o.amount,o.kind,o.currency) then 'mismatch' else 'matched' end
    from expected x full join observed o using(external_ref);
  insert into veni_finance.exception(item,classification) select id,result from veni_finance.reconciliation_item
    where reconciliation=report.id and result<>'matched';
  return report.id;
end $$;

create function public.commercial_financial_documents(p_account uuid,p_document uuid default null) returns setof jsonb
language sql stable security definer set search_path='' as $$
  select (to_jsonb(d)-'entry')||jsonb_build_object('lines',(
    select jsonb_agg(to_jsonb(l)-'document' order by position) from veni_finance.document_line l where l.document=d.id))
  from public.commercial_accounts(p_account) a join veni_finance.document d on d.payer=a.account_id
  where d.payer=p_account and (p_document is null or d.id=p_document) order by d.issued_on,d.kind,d.serial
$$;

do $acl$
declare t name;
begin
  for t in select tablename from pg_tables where schemaname='veni_finance' loop
    execute format('alter table veni_finance.%I enable row level security',t);
    execute format('create policy finance_read on veni_finance.%I for select to veni_finance_executor using(true)',t);
    if t<>'authority' then
      execute format('create trigger immutable_finance before update or delete or truncate on veni_finance.%I
        for each statement execute function veni_billing.immutable_history()',t);
    end if;
  end loop;
  foreach t in array array['entry','posting','document','document_line','operation','period_close','reconciliation','reconciliation_item','exception'] loop
    execute format('create policy finance_insert on veni_finance.%I for insert to veni_finance_executor with check(true)',t);
    execute format('grant insert on veni_finance.%I to veni_finance_executor',t);
  end loop;
end $acl$;
revoke all on all tables in schema veni_finance from public,anon,authenticated,service_role,performance_api,veni_finance_operator;
grant select on all tables in schema veni_finance to veni_finance_executor;
grant usage on schema veni_orders to veni_finance_executor;
grant select on veni_orders.purchase,veni_orders.order_line,veni_orders.order_event to veni_finance_executor;
create policy finance_read on veni_orders.purchase for select to veni_finance_executor using(true);
create policy finance_read on veni_orders.order_line for select to veni_finance_executor using(true);
create policy finance_read on veni_orders.order_event for select to veni_finance_executor using(true);
grant execute on function public.commercial_accounts(uuid) to veni_finance_executor;
grant create on schema public,veni_finance to veni_finance_executor;
alter function public.commercial_financial_documents(uuid,uuid) owner to veni_finance_executor;
alter function veni_finance.execute_fact(uuid,uuid,uuid) owner to veni_finance_executor;
alter function veni_finance.close_period(uuid,uuid,uuid) owner to veni_finance_executor;
alter function veni_finance.reconcile(uuid,uuid,uuid) owner to veni_finance_executor;
-- Deferred checks can run after the operator command has returned.
alter function veni_finance.check_balance() security definer;
alter function veni_finance.check_document() owner to veni_finance_executor;
alter function veni_finance.check_balance() owner to veni_finance_executor;
alter function veni_finance.check_posting_balance() security definer;
alter function veni_finance.check_posting_balance() owner to veni_finance_executor;
revoke create on schema public,veni_finance from veni_finance_executor;
revoke all on all functions in schema veni_finance from public,anon,authenticated,service_role,performance_api;
grant execute on all functions in schema veni_finance to veni_finance_executor;
grant execute on function veni_finance.execute_fact(uuid,uuid,uuid),veni_finance.close_period(uuid,uuid,uuid),
  veni_finance.reconcile(uuid,uuid,uuid) to veni_finance_operator;
revoke all on function public.commercial_financial_documents(uuid,uuid) from public,anon,authenticated,service_role,performance_api;
grant execute on function public.commercial_financial_documents(uuid,uuid) to authenticated;
notify pgrst,'reload schema';
commit;
