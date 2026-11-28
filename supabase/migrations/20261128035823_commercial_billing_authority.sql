begin;

-- No login, inherited application roles, product permissions or RLS bypass.
create role veni_billing_executor nologin noinherit;
grant veni_billing_executor to postgres;
create schema veni_billing;
revoke all on schema veni_billing from public, anon, authenticated, service_role, performance_api;
grant usage on schema veni_billing to veni_billing_executor;
grant usage on schema veni_account_session to veni_billing_executor;
grant execute on function veni_account_session.is_direct() to veni_billing_executor;

create table veni_billing.supplier (
  id uuid primary key default gen_random_uuid(),
  legal_name text not null check (btrim(legal_name) <> ''),
  jurisdiction text not null check (jurisdiction ~ '^[A-Z]{2}$'),
  active boolean not null default true
);

create table veni_billing.supplier_revision (
  supplier_id uuid not null references veni_billing.supplier,
  effective_from timestamptz not null check (isfinite(effective_from)),
  registered_name text not null check (btrim(registered_name)<>''),
  tax_status text not null check (tax_status in ('unverified','registered','unregistered')),
  tax_registration text,
  verification uuid not null unique,
  check ((tax_status='registered') = (tax_registration is not null)),
  primary key(supplier_id,effective_from)
);

-- Removing Auth detaches the login only. Authority and audit reference party IDs.
create table veni_billing.party (
  id uuid primary key default gen_random_uuid(),
  kind text not null check (kind in ('person','organisation')),
  login_id uuid unique references auth.users(id) on delete set null,
  organisation_id uuid unique references veni_account_entitlements.organizations(id),
  check ((kind = 'organisation') = (organisation_id is not null)),
  check (login_id is null or kind = 'person'),
  unique (id, kind), unique (id, organisation_id)
);

create table veni_billing.account (
  id uuid primary key default gen_random_uuid(),
  supplier_id uuid not null references veni_billing.supplier,
  customer_id uuid not null,
  kind text not null,
  owner_id uuid not null,
  person_kind text generated always as ('person'::text) stored,
  currency text not null default 'ZAR' check (currency = 'ZAR'),
  billing_reference text check (length(billing_reference) between 1 and 80),
  revision bigint not null default 1 check (revision > 0),
  foreign key (owner_id, person_kind) references veni_billing.party(id,kind),
  foreign key (customer_id, kind) references veni_billing.party(id,kind),
  check (kind <> 'person' or customer_id = owner_id),
  unique (supplier_id,customer_id), unique (id,customer_id), unique (id,kind)
);
create unique index billing_primary_organisation on veni_billing.account(customer_id) where kind='organisation';

create table veni_billing.actor_grant (
  account_id uuid not null references veni_billing.account,
  person_id uuid not null,
  person_kind text generated always as ('person'::text) stored,
  role text not null check (role in ('manager','viewer')),
  starts_at timestamptz not null default statement_timestamp(),
  ends_at timestamptz,
  check (ends_at is null or (isfinite(ends_at) and ends_at > starts_at)),
  foreign key (person_id,person_kind) references veni_billing.party(id,kind),
  primary key (account_id,person_id)
);

create table veni_billing.authority_event (
  account_id uuid not null references veni_billing.account,
  revision bigint not null,
  occurred_at timestamptz not null default clock_timestamp(),
  action text not null check (action in ('open','manager','viewer','revoke','transfer','recover','reference')),
  actor_id uuid references veni_billing.party,
  target_id uuid not null references veni_billing.party,
  prior_owner_id uuid references veni_billing.party,
  expires_at timestamptz,
  evidence uuid,
  primary key(account_id,revision)
);
create function veni_billing.immutable_history() returns trigger
language plpgsql set search_path = '' as $$
begin
  raise exception 'immutable billing history' using errcode='55000';
end $$;
create trigger immutable_authority_history before update or delete or truncate
on veni_billing.authority_event for each statement execute function veni_billing.immutable_history();
create trigger immutable_supplier_revision before update or delete or truncate
on veni_billing.supplier_revision for each statement execute function veni_billing.immutable_history();

-- Only an independently verified operator may establish a target binding.
-- The composite keys bind the billed party and the canonical Reserve organisation.
create table veni_billing.environment (
  id uuid primary key default gen_random_uuid(),
  account_id uuid not null,
  customer_id uuid not null,
  organisation_id uuid not null,
  reserve_business uuid unique,
  performance_org uuid unique references performance.organizations(id),
  verification uuid not null unique,
  active boolean not null default true,
  check (num_nonnulls(reserve_business,performance_org)=1),
  foreign key (account_id,customer_id) references veni_billing.account(id,customer_id),
  foreign key (customer_id,organisation_id) references veni_billing.party(id,organisation_id),
  foreign key (reserve_business,organisation_id)
    references veni_account_entitlements.reserve_businesses(business_id,organization_id)
);

-- An attested dependent is a beneficiary, never a guardian permission or product membership.
create table veni_billing.dependent_beneficiary (
  account_id uuid not null,
  person_id uuid not null,
  person_kind text generated always as ('person'::text) stored,
  verification uuid not null unique,
  active boolean not null default true,
  primary key(account_id,person_id),
  foreign key (account_id, person_kind) references veni_billing.account(id,kind),
  foreign key (person_id, person_kind) references veni_billing.party(id,kind)
);

-- These private views expose only the fields the service needs. No client grants.
create view veni_billing.session_claims as
select auth.uid() as login_id, auth.jwt()->'amr' as authentication_methods;

create view veni_billing.verified_login as
select id from auth.users where email_confirmed_at is not null and not is_anonymous
  and deleted_at is null and (banned_until is null or banned_until <= statement_timestamp());

-- A commercial sponsorship relationship requires an existing active operational role.
-- This private read model is not consumed by either product's entitlement machinery.
create view veni_billing.sponsored_user as
select e.account_id,e.id as environment_id,m.user_id
from veni_billing.environment e join performance.organization_users m on m.organization_id=e.performance_org
join veni_billing.verified_login v on v.id=m.user_id
where e.active and m.status='active' and exists (
  select from performance.role_assignments r where (r.organization_id,r.user_id)=(m.organization_id,m.user_id))
union all
select e.account_id,e.id,m.user_id
from veni_billing.environment e join reserve.memberships m on m.tenant_id=e.reserve_business
join reserve.tenants t on t.id=m.tenant_id
join veni_billing.verified_login v on v.id=m.user_id
where e.active and m.status='ACTIVE' and t.status='ACTIVE' and exists (
  select from reserve.membership_roles r where r.membership_id=m.id
);

-- Browser ACLs are empty even on installations with broad default privileges.
do $rls$
declare t name;
begin
  foreach t in array array['supplier','supplier_revision','party','account','actor_grant','authority_event','environment','dependent_beneficiary'] loop
    execute format('alter table veni_billing.%I enable row level security',t);
    execute format('create policy billing_executor on veni_billing.%I to veni_billing_executor using (true) with check (true)',t);
  end loop;
end $rls$;
revoke all on all tables in schema veni_billing from public, anon, authenticated, service_role, performance_api;
grant select on veni_billing.session_claims, veni_billing.verified_login, veni_billing.supplier, veni_billing.party,
  veni_billing.account, veni_billing.actor_grant, veni_billing.authority_event to veni_billing_executor;
grant insert on veni_billing.party, veni_billing.account, veni_billing.actor_grant, veni_billing.authority_event to veni_billing_executor;
grant update (revision, owner_id, billing_reference) on veni_billing.account to veni_billing_executor;
grant update (role, starts_at, ends_at), delete on veni_billing.actor_grant to veni_billing_executor;

create function veni_billing.direct_login() returns uuid
language plpgsql stable set search_path='' as $$
declare u uuid := (select login_id from veni_billing.session_claims);
begin
  if not veni_account_session.is_direct() or not exists(select from veni_billing.verified_login where id=u) then
    raise insufficient_privilege using message='billing unavailable';
  end if;
  return u;
end $$;

create function veni_billing.ensure_person(u uuid) returns uuid
language plpgsql set search_path='' as $$
declare person uuid;
begin
  if not exists(select from veni_billing.verified_login where id=u) then
    raise exception 'verified person required' using errcode='22023';
  end if;
  insert into veni_billing.party(kind,login_id) values ('person',u) on conflict(login_id) do nothing;
  select id into strict person from veni_billing.party where login_id=u;
  return person;
end $$;

create function public.commercial_open_personal(p_supplier uuid) returns uuid
language plpgsql security definer set search_path='' as $$
declare person uuid := veni_billing.ensure_person(veni_billing.direct_login()); result uuid;
begin
  if not exists(select from veni_billing.supplier where id=p_supplier and active) then
    raise exception 'supplier unavailable' using errcode='22023';
  end if;
  insert into veni_billing.account(supplier_id,customer_id,kind,owner_id)
    values(p_supplier,person,'person',person) on conflict(supplier_id,customer_id) do nothing returning id into result;
  if found then
    insert into veni_billing.authority_event(account_id,revision,action,actor_id,target_id)
      values(result,1,'open',person,person);
  else
    select id into strict result from veni_billing.account where supplier_id=p_supplier and customer_id=person;
  end if;
  return result;
end $$;

-- Trusted offline provisioning, with verified organisation and mandate evidence.
-- No application role can call this function or choose its initial owner.
create function veni_billing.open_organisation(supplier uuid, organisation uuid, owner_login uuid, evidence uuid)
returns uuid language plpgsql set search_path='' as $$
declare owner_party uuid := veni_billing.ensure_person(owner_login); customer uuid; result uuid;
begin
  if evidence is null or not exists(select from veni_billing.supplier where id=open_organisation.supplier and active) then
    raise exception 'verified mandate and active supplier required';
  end if;
  insert into veni_billing.party(kind,organisation_id) values('organisation',organisation) returning id into customer;
  insert into veni_billing.account(supplier_id,customer_id,kind,owner_id) values(supplier,customer,'organisation',owner_party) returning id into result;
  insert into veni_billing.authority_event(account_id,revision,action,target_id,evidence) values(result,1,'open',owner_party,evidence);
  return result;
end $$;

create function public.commercial_accounts(p_account uuid default null)
returns table(account_id uuid,supplier_id uuid,customer_id uuid,account_kind text,currency text,billing_reference text,billing_role text,revision bigint)
language plpgsql stable security definer set search_path='' as $$
declare u uuid := veni_billing.direct_login();
begin
  return query select a.id,a.supplier_id,a.customer_id,a.kind,a.currency,a.billing_reference,
    case when a.owner_id=p.id then 'owner' else g.role end,a.revision
    from veni_billing.party p cross join veni_billing.account a
    left join veni_billing.actor_grant g on g.account_id=a.id and g.person_id=p.id
      and g.starts_at<=statement_timestamp() and (g.ends_at is null or statement_timestamp()<g.ends_at)
    where p.login_id=u and (a.owner_id=p.id or g.person_id is not null) and (p_account is null or a.id=p_account);
end $$;

-- Each change locks the same account row, then rechecks authority and revision.
-- The owner is one non-null durable person; transfer never opens an ownerless interval.
create function public.commercial_change_authority(p_account uuid,p_revision bigint,p_action text,p_person uuid,p_ends_at timestamptz default null)
returns bigint language plpgsql security definer set search_path='' as $$
declare u uuid := veni_billing.direct_login(); actor uuid; a veni_billing.account; fresh boolean;
begin
  select id into actor from veni_billing.party where login_id=u;
  select * into a from veni_billing.account where id=p_account and owner_id=actor for update;
  if not found then raise insufficient_privilege using message='billing unavailable'; end if;
  select exists(select from jsonb_array_elements((select authentication_methods from veni_billing.session_claims)) m
    where m->>'method' in ('password','otp','totp','webauthn') and
      to_timestamp((m->>'timestamp')::double precision) between clock_timestamp()-interval '5 minutes' and clock_timestamp()) into fresh;
  if not fresh then raise insufficient_privilege using message='fresh authentication required'; end if;
  if a.revision is distinct from p_revision then raise exception 'stale billing revision' using errcode='40001'; end if;
  if p_action is null or p_action not in ('manager','viewer','revoke','transfer') or p_person is null or p_person=actor or
    (p_ends_at is not null and (p_action not in ('manager','viewer') or not isfinite(p_ends_at) or p_ends_at<=clock_timestamp()))
    then raise exception 'invalid authority change' using errcode='22023'; end if;
  if p_action='revoke' then
    delete from veni_billing.actor_grant where account_id=a.id and person_id=p_person;
    if not found then raise exception 'grant unavailable' using errcode='22023'; end if;
  else
    if not exists(select from veni_billing.party p join veni_billing.verified_login v on v.id=p.login_id where p.id=p_person) then
      raise exception 'target unavailable' using errcode='22023'; end if;
    if p_action='transfer' then
      if a.kind<>'organisation' then raise exception 'personal ownership is fixed' using errcode='22023'; end if;
      delete from veni_billing.actor_grant where account_id=a.id and person_id=p_person;
      update veni_billing.account set owner_id=p_person where id=a.id;
    else
      insert into veni_billing.actor_grant(account_id,person_id,role,ends_at) values(a.id,p_person,p_action,p_ends_at)
      on conflict(account_id,person_id) do update set role=excluded.role, starts_at=statement_timestamp(), ends_at=excluded.ends_at;
    end if;
  end if;
  update veni_billing.account set revision=revision+1 where id=a.id;
  insert into veni_billing.authority_event(account_id,revision,action,actor_id,target_id,prior_owner_id,expires_at)
    values(a.id,a.revision+1,p_action,actor,p_person,a.owner_id,p_ends_at);
  return a.revision+1;
end $$;

create function public.commercial_update_reference(p_account uuid,p_revision bigint,p_reference text)
returns bigint language plpgsql security definer set search_path='' as $$
declare u uuid := veni_billing.direct_login(); a veni_billing.account; actor uuid;
begin
  select id into actor from veni_billing.party where login_id=u;
  if not exists(select from public.commercial_accounts(p_account) where billing_role in ('owner','manager')) then
    raise insufficient_privilege using message='billing unavailable'; end if;
  select * into strict a from veni_billing.account where id=p_account for update;
  if a.owner_id<>actor and not exists(select from veni_billing.actor_grant where account_id=a.id and person_id=actor
    and role='manager' and starts_at<=clock_timestamp() and (ends_at is null or ends_at>clock_timestamp())) then
    raise insufficient_privilege using message='billing unavailable'; end if;
  if a.revision is distinct from p_revision then raise exception 'stale billing revision' using errcode='40001'; end if;
  update veni_billing.account set revision=revision+1,billing_reference=p_reference where id=a.id;
  insert into veni_billing.authority_event(account_id,revision,action,actor_id,target_id)
    values(a.id,a.revision+1,'reference',actor,actor);
  return a.revision+1;
end $$;

-- Offline recovery after Auth deletion requires reverified organisational mandate.
create function veni_billing.recover_owner(p_account uuid,p_revision bigint,new_login uuid,proof uuid)
returns void language plpgsql set search_path='' as $$
declare a veni_billing.account; successor uuid;
begin
  select * into strict a from veni_billing.account where id=p_account for update;
  if a.kind<>'organisation' or proof is null or a.revision is distinct from p_revision or
     exists(select from veni_billing.party where id=a.owner_id and login_id is not null) then
    raise exception 'recovery unavailable'; end if;
  successor:=veni_billing.ensure_person(new_login);
  delete from veni_billing.actor_grant where account_id=a.id and person_id=successor;
  update veni_billing.account set owner_id=successor,revision=revision+1 where id=a.id;
  insert into veni_billing.authority_event(account_id,revision,action,target_id,prior_owner_id,evidence)
    values(a.id,a.revision+1,'recover',successor,a.owner_id,proof);
end $$;

revoke all on all functions in schema veni_billing from public, anon, authenticated, service_role, performance_api;
grant execute on function veni_billing.direct_login(), veni_billing.ensure_person(uuid) to veni_billing_executor;
-- PostgreSQL requires CREATE while assigning function ownership.
grant create on schema public to veni_billing_executor;
do $acl$
declare f regprocedure;
begin
  foreach f in array array[
    'public.commercial_open_personal(uuid)'::regprocedure,
    'public.commercial_accounts(uuid)'::regprocedure,
    'public.commercial_change_authority(uuid,bigint,text,uuid,timestamptz)'::regprocedure,
    'public.commercial_update_reference(uuid,bigint,text)'::regprocedure] loop
    execute format('alter function %s owner to veni_billing_executor',f);
    execute format('revoke all on function %s from public, anon, authenticated, service_role, performance_api',f);
    execute format('grant execute on function %s to authenticated',f);
  end loop;
end $acl$;
revoke create on schema public from veni_billing_executor;
notify pgrst,'reload schema';
commit;
