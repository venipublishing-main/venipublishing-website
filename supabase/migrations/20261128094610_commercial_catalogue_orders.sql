begin;

create schema veni_orders;
revoke all on schema veni_orders from public, anon, authenticated, service_role, performance_api;
grant usage on schema veni_orders to veni_billing_executor;
create extension if not exists btree_gist with schema extensions;
set local search_path = pg_catalog, extensions;

-- Catalogue records are append-only and provisioned by the private migration/operator owner.
-- Product/capability eligibility is a reviewed contract. Unknown combinations fail closed.
create function veni_orders.permitted_subject(product text, capability text) returns text
language sql immutable strict set search_path='' as $$
  select case
    when product in ('performance','reserve') and capability='workspace' then 'environment'
    when product='synthetic_fixture' and capability='personal_demo' then 'self'
    when product='synthetic_fixture' and capability='dependent_demo' then 'dependent'
  end
$$;
create table veni_orders.product (
  code text primary key check (code in ('reserve','performance','arcana','synthetic_fixture'))
);
create table veni_orders.capability (
  product text references veni_orders.product,
  code text check (code ~ '^[a-z][a-z0-9_-]{0,63}$'),
  check (veni_orders.permitted_subject(product,code) is not null),
  primary key (product,code)
);
create table veni_orders.offer (
  id uuid primary key default gen_random_uuid(),
  supplier uuid not null references veni_billing.supplier,
  product text not null,
  capability text not null,
  plan_code text not null check (plan_code ~ '^[a-z][a-z0-9_-]{0,63}$'),
  allowed_subject text generated always as (veni_orders.permitted_subject(product,capability)) stored not null,
  unique (id,allowed_subject),
  unique (supplier,product,plan_code),
  foreign key (product,capability) references veni_orders.capability
);
create table veni_orders.price_revision (
  id uuid primary key default gen_random_uuid(),
  offer uuid not null references veni_orders.offer,
  version integer not null check (version > 0),
  description text not null check (length(trim(description)) between 1 and 300),
  terms text not null check (length(trim(terms)) between 1 and 4000),
  cadence text not null check (cadence in ('monthly','annual','once_off','complimentary')),
  subject text not null check (subject in ('self','dependent','environment')),
  valid_during tstzrange not null check (not isempty(valid_during) and lower_inc(valid_during)
    and not upper_inc(valid_during) and isfinite(lower(valid_during)) and
    (upper_inf(valid_during) or isfinite(upper(valid_during)))),
  currency text not null check (currency='ZAR'),
  unit_minor bigint not null check (unit_minor between 0 and 10000000000),
  tax_rule text not null check (tax_rule='synthetic_inclusive_v1'),
  tax_bps integer not null check (tax_bps between 0 and 10000),
  check ((cadence='complimentary')=(unit_minor=0)),
  foreign key (offer,subject) references veni_orders.offer(id,allowed_subject),
  unique (offer,version),
  exclude using gist (offer with =, valid_during with &&)
);
-- The latest effective entry controls visibility, independently of a price's effective period.
create table veni_orders.release (
  offer uuid references veni_orders.offer,
  effective_at timestamptz check (isfinite(effective_at)),
  status text not null check (status in ('hidden','published','retired')),
  primary key (offer,effective_at)
);
-- A bounded, single-payer, single-revision campaign. At most one redemption, including races.
create table veni_orders.promotion (
  id uuid primary key default gen_random_uuid(),
  price uuid not null references veni_orders.price_revision,
  account uuid not null references veni_billing.account,
  valid_during tstzrange not null check (not isempty(valid_during) and lower_inc(valid_during)
    and not upper_inc(valid_during) and isfinite(lower(valid_during)) and not upper_inf(valid_during) and isfinite(upper(valid_during))),
  discount_bps integer not null check (discount_bps between 1 and 9999)
);
create table veni_orders.purchase (
  id uuid primary key,
  account uuid not null,
  customer uuid not null,
  actor uuid not null references veni_billing.party,
  supplier uuid not null,
  supplier_from timestamptz not null,
  supplier_name text not null,
  operation_key uuid not null,
  request_digest bytea not null check (octet_length(request_digest)=32),
  ordered_at timestamptz not null,
  currency text not null check (currency='ZAR'),
  status text not null check (status in ('payable','no_charge')),
  gross_minor bigint not null check (gross_minor between 0 and 1000000000000),
  discount_minor bigint not null check (discount_minor between 0 and gross_minor),
  tax_minor bigint not null check (tax_minor >= 0),
  net_minor bigint not null check (net_minor >= 0),
  total_minor bigint not null check (total_minor=gross_minor-discount_minor and total_minor=net_minor+tax_minor),
  check ((status='no_charge')=(total_minor=0)),
  foreign key (account,customer) references veni_billing.account(id,customer_id),
  foreign key (supplier,supplier_from) references veni_billing.supplier_revision(supplier_id,effective_from),
  unique(account,operation_key)
);
-- Values captured together at purchase. The old order never joins mutable bindings to reconstruct its scope.
create type veni_orders.beneficiary_scope as (
  payer uuid, customer uuid, subject text, beneficiary uuid, organisation uuid,
  reserve_business uuid, performance_org uuid, verification uuid
);
create table veni_orders.order_line (
  purchase uuid references veni_orders.purchase,
  position smallint check (position between 1 and 20),
  price uuid not null references veni_orders.price_revision,
  offer uuid not null references veni_orders.offer,
  version integer not null,
  product text not null, capability text not null, plan_code text not null,
  description text not null, terms text not null, cadence text not null,
  subject text not null, beneficiary uuid not null,
  scope veni_orders.beneficiary_scope not null,
  scope_captured_at timestamptz not null check (isfinite(scope_captured_at)),
  check ((scope).payer is not null and (scope).customer is not null
    and (scope).subject is not distinct from subject and (scope).beneficiary is not distinct from beneficiary
    and case subject
      when 'environment' then (scope).organisation is not null and (scope).verification is not null
        and num_nonnulls((scope).reserve_business,(scope).performance_org)=1
        and ((product='reserve' and (scope).reserve_business is not null)
          or (product='performance' and (scope).performance_org is not null))
      when 'dependent' then num_nonnulls((scope).organisation,(scope).reserve_business,(scope).performance_org)=0
        and (scope).verification is not null
      when 'self' then num_nonnulls((scope).organisation,(scope).reserve_business,(scope).performance_org,(scope).verification)=0
        and beneficiary=(scope).customer
      else false end),
  quantity integer not null check (quantity between 1 and 1000),
  unit_minor bigint not null,
  currency text not null check (currency='ZAR'),
  promotion uuid unique references veni_orders.promotion,
  discount_bps integer not null check (discount_bps between 0 and 9999),
  tax_rule text not null, tax_bps integer not null,
  gross_minor bigint not null check (gross_minor=unit_minor*quantity),
  discount_minor bigint not null check (discount_minor between 0 and gross_minor),
  net_minor bigint not null check (net_minor>=0), tax_minor bigint not null check (tax_minor>=0),
  total_minor bigint not null check (total_minor=gross_minor-discount_minor and total_minor=net_minor+tax_minor),
  primary key (purchase,position)
);
create table veni_orders.order_event (
  purchase uuid primary key references veni_orders.purchase,
  actor uuid not null references veni_billing.party,
  occurred_at timestamptz not null,
  prior_state text not null check (prior_state='draft'),
  outcome text not null check (outcome in ('payable','no_charge'))
);

do $acl$
declare t name;
begin
  for t in select tablename from pg_tables where schemaname='veni_orders' loop
    execute format('alter table veni_orders.%I enable row level security',t);
    execute format('create trigger immutable_record before update or delete or truncate on veni_orders.%I
      for each statement execute function veni_billing.immutable_history()',t);
    execute format('create policy executor_read on veni_orders.%I for select to veni_billing_executor using (true)',t);
  end loop;
  foreach t in array array['purchase','order_line','order_event'] loop
    execute format('create policy executor_insert on veni_orders.%I for insert to veni_billing_executor with check (true)',t);
  end loop;
end $acl$;
revoke all on all tables in schema veni_orders from public, anon, authenticated, service_role, performance_api;
grant select on all tables in schema veni_orders to veni_billing_executor;
grant insert on veni_orders.purchase, veni_orders.order_line, veni_orders.order_event to veni_billing_executor;
grant select on veni_billing.supplier_revision, veni_billing.environment, veni_billing.dependent_beneficiary to veni_billing_executor;

-- One resolver for both discovery and purchase. Only verified institutional bindings have a product target.
create function veni_orders.scopes(a veni_billing.account, subject_kind text, target uuid, product text, capability text)
returns setof veni_orders.beneficiary_scope language sql stable set search_path='' as $$
  select a.id,a.customer_id,subject_kind,target,b.org,b.business,b.school,b.proof
  from (
    select e.organisation_id as org,e.reserve_business as business,e.performance_org as school,e.verification as proof
    from veni_billing.environment e
    where subject_kind='environment' and a.kind='organisation' and e.id=target and e.account_id=a.id
      and e.customer_id=a.customer_id and e.active and ((product='performance' and e.performance_org is not null)
        or (product='reserve' and e.reserve_business is not null))
    union all
    select null,null,null,d.verification from veni_billing.dependent_beneficiary d
    where subject_kind='dependent' and a.kind='person' and d.account_id=a.id and d.person_id=target and d.active
    union all
    select null,null,null,null where subject_kind='self' and a.kind='person' and a.customer_id=target
  ) b where subject_kind=veni_orders.permitted_subject(product,capability)
$$;
create function veni_orders.scope_key(s veni_orders.beneficiary_scope) returns text
language sql stable strict set search_path='' as $$
  select encode(sha256(convert_to(to_jsonb(s)::text,'UTF8')),'hex')
$$;

-- FOR SHARE needs an UPDATE privilege in PostgreSQL. Keep the narrow lock operation private
-- so the API executor never gains write access to either verification registry.
create function veni_orders.lock_binding(payer uuid, subject_kind text, target uuid) returns boolean
language plpgsql security definer set search_path='' as $$
begin
  if subject_kind='environment' then
    perform from veni_billing.environment e where e.id=target and e.account_id=payer and e.active for share;
  elsif subject_kind='dependent' then
    perform from veni_billing.dependent_beneficiary d where d.account_id=payer and d.person_id=target and d.active for share;
  else
    return subject_kind='self'; -- the containing transaction already holds the payer account lock
  end if;
  return found;
end $$;
-- Retirement is terminal even when an operator previously scheduled a later publication.
create function veni_orders.published(plan_id uuid, at_time timestamptz) returns boolean
language sql stable set search_path='' as $$
  select not exists (select from veni_orders.release r where r.offer=plan_id
    and r.effective_at<=at_time and r.status='retired')
    and coalesce((select r.status='published' from veni_orders.release r where r.offer=plan_id
      and r.effective_at<=at_time order by r.effective_at desc limit 1),false)
$$;
create function veni_orders.receipt(p_id uuid) returns jsonb language sql stable set search_path='' as $$
  select (to_jsonb(h) - 'request_digest' - 'operation_key') || jsonb_build_object('lines',
    (select jsonb_agg(to_jsonb(l)-'purchase' order by position) from veni_orders.order_line l where l.purchase=h.id))
    from veni_orders.purchase h where h.id=p_id
$$;

create function public.commercial_order_receipt(p_account uuid,p_order uuid) returns jsonb
language sql stable security definer set search_path='' as $$
  select veni_orders.receipt(h.id) from public.commercial_accounts(p_account) a
  join veni_orders.purchase h on h.account=a.account_id where h.id=p_order and h.account=p_account
$$;
create function public.commercial_available_prices(p_account uuid,p_beneficiary uuid) returns table
  (price uuid, offer uuid, version integer, product text, capability text, plan_code text, description text,
   terms text, cadence text, subject text, currency text, unit_minor bigint, tax_rule text, tax_bps integer, scope_key text)
language sql stable security definer set search_path='' as $$
  select r.id,o.id,r.version,o.product,o.capability,o.plan_code,r.description,r.terms,r.cadence,r.subject,
    r.currency,r.unit_minor,r.tax_rule,r.tax_bps,veni_orders.scope_key(binding)
  from public.commercial_accounts(p_account) access
  join veni_billing.account a on a.id=access.account_id
  join veni_billing.supplier s on s.id=a.supplier_id and s.active
  join veni_orders.offer o on o.supplier=s.id
  join veni_orders.price_revision r on r.offer=o.id and r.valid_during @> statement_timestamp()
  cross join lateral veni_orders.scopes(a,r.subject,p_beneficiary,o.product,o.capability) binding
  where a.id=p_account
    and veni_orders.published(o.id,statement_timestamp())
    and exists(select from veni_billing.supplier_revision v where v.supplier_id=s.id and v.effective_from<=statement_timestamp())
$$;

-- One database transaction converts the submitted draft into an immutable commercial receipt.
create function public.commercial_place_order(p_account uuid,p_key uuid,p_supplier uuid,p_currency text,p_lines jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  a veni_billing.account;
  actor_id uuid;
  supplier_version veni_billing.supplier_revision;
  instant timestamptz;
  digest bytea;
  prior veni_orders.purchase;
  order_id uuid := gen_random_uuid();
  item jsonb;
  price_row veni_orders.price_revision;
  plan veni_orders.offer;
  pinned veni_orders.beneficiary_scope;
  line veni_orders.order_line;
  lines veni_orders.order_line[] := '{}';
  gross bigint := 0;
  discount bigint := 0;
  tax bigint := 0;
  total bigint;
  outcome text;
begin
  perform veni_billing.direct_login();
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager')) then
    raise insufficient_privilege using message='billing unavailable';
  end if;
  select * into strict a from veni_billing.account where id=p_account for update;
  instant := clock_timestamp();
  select id into strict actor_id from veni_billing.party where login_id=veni_billing.direct_login();
  if a.owner_id<>actor_id and not exists(select from veni_billing.actor_grant g
      where g.account_id=a.id and g.person_id=actor_id and g.role='manager' and g.starts_at<=instant
        and (g.ends_at is null or instant<g.ends_at)) then
    raise insufficient_privilege using message='billing unavailable';
  end if;
  if p_key is null or p_supplier is distinct from a.supplier_id or p_currency is distinct from a.currency
      or jsonb_typeof(p_lines) is distinct from 'array' then
    raise exception 'invalid order' using errcode='22023';
  end if;
  if jsonb_array_length(p_lines) not between 1 and 20 or octet_length(p_lines::text)>12000 then
    raise exception 'invalid basket size' using errcode='22023';
  end if;
  digest := sha256(convert_to(jsonb_build_array(p_account,p_supplier,p_currency,p_lines)::text,'UTF8'));
  select * into prior from veni_orders.purchase where account=a.id and operation_key=p_key;
  if found then
    if prior.request_digest<>digest then raise exception 'operation key conflict' using errcode='23505'; end if;
    return veni_orders.receipt(prior.id);
  end if;
  select v.* into supplier_version from veni_billing.supplier_revision v join veni_billing.supplier s on s.id=v.supplier_id
    where s.id=a.supplier_id and s.active and v.effective_from<=instant order by v.effective_from desc limit 1;
  if not found then raise exception 'supplier unavailable' using errcode='22023'; end if;

  for item in select value from jsonb_array_elements(p_lines) loop
    if jsonb_typeof(item)<>'object' or not (item ?& array['scope_key','price','beneficiary','quantity'])
      or item-array['scope_key','price','beneficiary','quantity','promotion']<>'{}'::jsonb
      or jsonb_typeof(item->'scope_key')<>'string' or (item->>'scope_key') !~ '^[0-9a-f]{64}$'
      or jsonb_typeof(item->'quantity')<>'number' or (item->>'quantity') !~ '^[1-9][0-9]{0,3}$'
      or jsonb_typeof(item->'price')<>'string' or jsonb_typeof(item->'beneficiary')<>'string'
      or (item ? 'promotion' and jsonb_typeof(item->'promotion')<>'string') then
      raise exception 'invalid order line' using errcode='22023';
    end if;
    line.quantity := (item->>'quantity')::integer;
    line.beneficiary := (item->>'beneficiary')::uuid;
    line.price := (item->>'price')::uuid;
    line.promotion := (item->>'promotion')::uuid;
    if item->>'price' <> line.price::text or item->>'beneficiary' <> line.beneficiary::text
       or item->>'promotion' <> line.promotion::text then
      raise exception 'canonical UUID required' using errcode='22023';
    end if;
    if line.quantity>1000 then raise exception 'quantity out of bounds' using errcode='22023'; end if;
    select * into price_row from veni_orders.price_revision where id=line.price and valid_during @> instant;
    if not found then raise exception 'price unavailable' using errcode='22023'; end if;
    select o.* into plan from veni_orders.offer o where o.id=price_row.offer and o.supplier=a.supplier_id
      and veni_orders.published(o.id,instant);
    if not found or not veni_orders.lock_binding(a.id,price_row.subject,line.beneficiary) then
      raise exception 'offer unavailable' using errcode='22023';
    end if;
    select * into pinned from veni_orders.scopes(a,price_row.subject,line.beneficiary,plan.product,plan.capability);
    if not found or veni_orders.scope_key(pinned) is distinct from item->>'scope_key' then
      raise exception 'beneficiary scope unavailable or changed' using errcode='22023';
    end if;
    line.scope := pinned;
    line.scope_captured_at := clock_timestamp();
    line.purchase := order_id;
    line.position := cardinality(lines)+1;
    line.offer := plan.id;
    line.version := price_row.version;
    line.product := plan.product;
    line.capability := plan.capability;
    line.plan_code := plan.plan_code;
    line.description := price_row.description;
    line.terms := price_row.terms;
    line.cadence := price_row.cadence;
    line.subject := price_row.subject;
    line.currency := price_row.currency;
    line.unit_minor := price_row.unit_minor;
    line.tax_rule := price_row.tax_rule;
    line.tax_bps := price_row.tax_bps;
    line.discount_bps := 0;
    if line.promotion is not null then
      select p.discount_bps into line.discount_bps from veni_orders.promotion p where p.id=line.promotion
        and p.account=a.id and p.price=line.price and p.valid_during @> instant and line.unit_minor>0;
      if not found then raise exception 'promotion unavailable' using errcode='22023'; end if;
    end if;
    line.gross_minor := line.unit_minor*line.quantity;
    -- All inputs are nonnegative. Half ties round up per line, before basket aggregation.
    line.discount_minor := (line.gross_minor*line.discount_bps+5000)/10000;
    line.total_minor := line.gross_minor-line.discount_minor;
    line.tax_minor := (line.total_minor*line.tax_bps+(10000+line.tax_bps)/2)/(10000+line.tax_bps);
    line.net_minor := line.total_minor-line.tax_minor;
    gross := gross+line.gross_minor;
    discount := discount+line.discount_minor;
    tax := tax+line.tax_minor;
    if gross>1000000000000 then raise exception 'order amount out of bounds' using errcode='22003'; end if;
    lines := array_append(lines,line);
  end loop;
  total := gross-discount;
  outcome := case when total=0 then 'no_charge' else 'payable' end;
  insert into veni_orders.purchase(id,account,customer,actor,supplier,supplier_from,supplier_name,operation_key,
    request_digest,ordered_at,currency,status,gross_minor,discount_minor,tax_minor,net_minor,total_minor)
    values(order_id,a.id,a.customer_id,actor_id,a.supplier_id,supplier_version.effective_from,supplier_version.registered_name,
      p_key,digest,instant,a.currency,outcome,gross,discount,tax,total-tax,total);
  insert into veni_orders.order_line select * from unnest(lines);
  insert into veni_orders.order_event values(order_id,actor_id,instant,'draft',outcome);
  return veni_orders.receipt(order_id);
end $$;

revoke all on all functions in schema veni_orders from public, anon, authenticated, service_role, performance_api;
grant execute on all functions in schema veni_orders to veni_billing_executor;
grant create on schema public to veni_billing_executor;
do $api$
declare f regprocedure;
begin
  foreach f in array array['public.commercial_available_prices(uuid,uuid)'::regprocedure,
    'public.commercial_order_receipt(uuid,uuid)'::regprocedure,
    'public.commercial_place_order(uuid,uuid,uuid,text,jsonb)'::regprocedure] loop
    execute format('alter function %s owner to veni_billing_executor',f);
    execute format('revoke all on function %s from public, anon, authenticated, service_role, performance_api',f);
    execute format('grant execute on function %s to authenticated',f);
  end loop;
end $api$;
revoke create on schema public from veni_billing_executor;
notify pgrst,'reload schema';
commit;
