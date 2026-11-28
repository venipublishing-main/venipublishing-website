begin;

-- An offline verifier checks the organisation's evidence and recipient identity.
-- No browser, API role or billing executor can issue or edit an attestation.
create role veni_mandate_verifier nologin noinherit;
create table veni_billing.transfer_mandate (
  id uuid primary key default gen_random_uuid(),
  account_id uuid not null,
  customer_id uuid not null,
  organisation_id uuid not null,
  revision bigint not null check (revision > 0),
  purpose text not null check (purpose in ('transfer','detached_recovery')),
  outgoing uuid not null references veni_billing.party,
  recipient uuid not null references veni_billing.party,
  recipient_login uuid not null, -- snapshot, not a cascading Auth FK
  reviewer uuid not null references veni_billing.party,
  evidence_sha256 bytea not null check (octet_length(evidence_sha256)=32),
  recorded_by name not null default session_user,
  verified_at timestamptz not null default clock_timestamp(),
  expires_at timestamptz not null,
  check (outgoing<>recipient and reviewer<>outgoing and reviewer<>recipient),
  check (isfinite(verified_at) and expires_at>verified_at and expires_at<=verified_at+interval '24 hours'),
  foreign key (account_id,customer_id) references veni_billing.account(id,customer_id),
  foreign key (customer_id,organisation_id) references veni_billing.party(id,organisation_id)
);
create table veni_billing.transfer_proposal (
  mandate_id uuid primary key references veni_billing.transfer_mandate,
  proposed_at timestamptz not null default clock_timestamp()
);
create table veni_billing.transfer_outcome (
  mandate_id uuid primary key references veni_billing.transfer_proposal,
  outcome text not null check (outcome in ('accepted','cancelled','rejected','expired','stale','unavailable')),
  actor_id uuid references veni_billing.party,
  recorded_at timestamptz not null default clock_timestamp(),
  account_revision bigint not null,
  check (outcome not in ('accepted','cancelled','rejected') or actor_id is not null)
);
-- One pending slot per account. Changing the slot also serializes snapshot-isolated writers.
alter table veni_billing.account add column pending_transfer uuid unique references veni_billing.transfer_proposal;
grant update (pending_transfer) on veni_billing.account to veni_billing_executor;

do $security$
declare t text;
begin
  foreach t in array array['transfer_mandate','transfer_proposal','transfer_outcome'] loop
    execute format('alter table veni_billing.%I enable row level security',t);
    execute format('create policy executor_access on veni_billing.%I to veni_billing_executor using (true) with check (true)',t);
    execute format('create trigger immutable_record before update or delete or truncate on veni_billing.%I for each statement execute function veni_billing.immutable_history()',t);
    execute format('revoke all on veni_billing.%I from public,anon,authenticated,service_role,performance_api',t);
  end loop;
end $security$;
grant usage on schema veni_billing to veni_mandate_verifier;
grant insert (id,account_id,customer_id,organisation_id,revision,purpose,outgoing,recipient,recipient_login,reviewer,evidence_sha256,expires_at)
  on veni_billing.transfer_mandate to veni_mandate_verifier;
create policy verifier_attests on veni_billing.transfer_mandate for insert to veni_mandate_verifier with check (true);
grant select on veni_billing.transfer_mandate, veni_billing.transfer_proposal, veni_billing.transfer_outcome to veni_billing_executor;
grant insert on veni_billing.transfer_proposal, veni_billing.transfer_outcome to veni_billing_executor;

create function veni_billing.fresh_person() returns uuid
language plpgsql volatile set search_path='' as $$
declare u uuid := veni_billing.direct_login(); person uuid;
begin
  select id into person from veni_billing.party where login_id=u;
  if person is null or not exists (
    select from jsonb_array_elements((select authentication_methods from veni_billing.session_claims)) m
    where m->>'method' in ('password','otp','totp','webauthn')
      and to_timestamp((m->>'timestamp')::double precision)
          between clock_timestamp()-interval '5 minutes' and clock_timestamp()
  ) then raise insufficient_privilege using message='fresh billing identity required'; end if;
  return person;
end $$;

-- Called with the account row locked. Recheck live eligibility at the decision.
create function veni_billing.invalid_transfer(a veni_billing.account,m veni_billing.transfer_mandate)
returns text language plpgsql volatile set search_path='' as $$
begin
  if clock_timestamp()>=m.expires_at then return 'expired'; end if;
  if a.kind<>'organisation' or (a.id,a.revision,a.owner_id)<>(m.account_id,m.revision,m.outgoing) then return 'stale'; end if;
  if not exists(select from veni_billing.party p join veni_billing.verified_login v on v.id=p.login_id
      where p.id=m.recipient and p.login_id=m.recipient_login) then return 'unavailable'; end if;
  if m.purpose='detached_recovery' then
    if exists(select from veni_billing.party where id=m.outgoing and login_id is not null) then return 'unavailable'; end if;
  elsif not exists(select from veni_billing.party p join veni_billing.verified_login v on v.id=p.login_id
      where p.id=m.outgoing) then return 'unavailable'; end if;
  return null;
end $$;

create function veni_billing.open_transfer(p_account uuid,p_revision bigint,p_mandate uuid,p_actor uuid,p_purpose text)
returns uuid language plpgsql set search_path='' as $$
declare a veni_billing.account; m veni_billing.transfer_mandate; prior veni_billing.transfer_mandate; invalid text;
begin
  select * into a from veni_billing.account where id=p_account and kind='organisation' for update;
  if not found or a.owner_id is distinct from p_actor then
    raise insufficient_privilege using message='transfer unavailable';
  end if;
  if p_purpose='transfer' and p_actor is distinct from veni_billing.fresh_person() then
    raise insufficient_privilege using message='transfer unavailable';
  end if;
  select * into m from veni_billing.transfer_mandate where id=p_mandate and account_id=a.id and purpose=p_purpose;
  if not found or a.revision is distinct from p_revision or veni_billing.invalid_transfer(a,m) is not null then
    raise exception 'mandate unavailable' using errcode='22023';
  end if;
  if a.pending_transfer=m.id then return m.id; end if;
  if a.pending_transfer is not null then
    select * into strict prior from veni_billing.transfer_mandate where id=a.pending_transfer;
    invalid:=veni_billing.invalid_transfer(a,prior);
    if invalid is null then raise exception 'proposal already pending' using errcode='55000'; end if;
    insert into veni_billing.transfer_outcome(mandate_id,outcome,account_revision) values(prior.id,invalid,a.revision);
  end if;
  insert into veni_billing.transfer_proposal(mandate_id) values(m.id);
  update veni_billing.account set pending_transfer=m.id where id=a.id;
  return m.id;
end $$;

create function public.commercial_propose_transfer(p_account uuid,p_revision bigint,p_mandate uuid)
returns uuid language plpgsql security definer set search_path='' as $$
begin
  return veni_billing.open_transfer(p_account,p_revision,p_mandate,veni_billing.fresh_person(),'transfer');
end $$;

create function public.commercial_resolve_transfer(p_account uuid,p_proposal uuid,p_decision text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare a veni_billing.account; m veni_billing.transfer_mandate; actor uuid; result text;
  receipt veni_billing.transfer_outcome;
begin
  -- Pre-authorize before taking the account lock and recheck freshness after waiting.
  actor:=veni_billing.fresh_person();
  select m0.* into m from veni_billing.transfer_mandate m0 join veni_billing.transfer_proposal p on p.mandate_id=m0.id
    where m0.id=p_proposal and m0.account_id=p_account and actor in (m0.outgoing,m0.recipient);
  if not found or p_decision is null or p_decision not in ('accept','reject','cancel','expire')
     or (p_decision in ('accept','reject') and actor<>m.recipient)
     or (p_decision='cancel' and actor<>m.outgoing) then
    raise insufficient_privilege using message='transfer unavailable';
  end if;
  select * into strict a from veni_billing.account where id=p_account for update;
  if actor is distinct from veni_billing.fresh_person() then raise insufficient_privilege; end if;
  select * into receipt from veni_billing.transfer_outcome where mandate_id=m.id;
  if found then
    -- A lost success response is retrievable only by the same accepting identity.
    if p_decision<>'accept' or receipt.outcome<>'accepted' or receipt.actor_id<>actor
       or m.recipient_login is distinct from veni_billing.direct_login() then
      raise exception 'proposal closed' using errcode='55000';
    end if;
  else
    if a.pending_transfer is distinct from m.id then raise exception 'proposal unavailable'; end if;
    result:=veni_billing.invalid_transfer(a,m);
    if result is null then
      case p_decision
        when 'expire' then raise exception 'proposal is still valid' using errcode='22023';
        when 'cancel' then result:='cancelled';
        when 'reject' then result:='rejected';
        when 'accept' then
          result:='accepted';
          delete from veni_billing.actor_grant where account_id=a.id and person_id=m.recipient;
          update veni_billing.account set owner_id=m.recipient,revision=revision+1 where id=a.id returning revision into a.revision;
          insert into veni_billing.authority_event(account_id,revision,action,actor_id,target_id,prior_owner_id,evidence)
            values(a.id,a.revision,case m.purpose when 'transfer' then 'transfer' else 'recover' end,actor,m.recipient,m.outgoing,m.id);
      end case;
    end if;
    update veni_billing.account set pending_transfer=null where id=a.id;
    insert into veni_billing.transfer_outcome(mandate_id,outcome,actor_id,account_revision)
      values(m.id,result,actor,a.revision) returning * into receipt;
  end if;
  return jsonb_build_object('proposal',m.id,'outcome',receipt.outcome,'revision',receipt.account_revision,'recorded_at',receipt.recorded_at);
end $$;

-- Existing offline signature now opens a proposal only for an already detached owner.
-- Banned, suspended, absent and unreachable linked owners require a separate release gate.
create or replace function veni_billing.recover_owner(p_account uuid,p_revision bigint,new_login uuid,proof uuid)
returns void language plpgsql set search_path='' as $$
declare m veni_billing.transfer_mandate;
begin
  select * into m from veni_billing.transfer_mandate where id=proof and account_id=p_account
    and purpose='detached_recovery' and recipient_login=new_login;
  if not found then raise exception 'verified recovery mandate required' using errcode='22023'; end if;
  perform veni_billing.open_transfer(p_account,p_revision,proof,m.outgoing,'detached_recovery');
end $$;

create or replace function public.commercial_change_authority(p_account uuid,p_revision bigint,p_action text,p_person uuid,p_ends_at timestamptz default null)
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
  if p_action is null or p_action not in ('manager','viewer','revoke') or p_person is null or p_person=actor or
    (p_ends_at is not null and (p_action not in ('manager','viewer') or not isfinite(p_ends_at) or p_ends_at<=clock_timestamp()))
    then raise exception 'invalid authority change' using errcode='22023'; end if;
  if p_action='revoke' then
    delete from veni_billing.actor_grant where account_id=a.id and person_id=p_person;
    if not found then raise exception 'grant unavailable' using errcode='22023'; end if;
  else
    if not exists(select from veni_billing.party p join veni_billing.verified_login v on v.id=p.login_id where p.id=p_person) then
      raise exception 'target unavailable' using errcode='22023'; end if;
    insert into veni_billing.actor_grant(account_id,person_id,role,ends_at) values(a.id,p_person,p_action,p_ends_at)
    on conflict(account_id,person_id) do update set role=excluded.role, starts_at=statement_timestamp(), ends_at=excluded.ends_at;
  end if;
  update veni_billing.account set revision=revision+1 where id=a.id;
  insert into veni_billing.authority_event(account_id,revision,action,actor_id,target_id,prior_owner_id,expires_at)
    values(a.id,a.revision+1,p_action,actor,p_person,a.owner_id,p_ends_at);
  return a.revision+1;
end $$;

revoke all on function veni_billing.fresh_person(),veni_billing.invalid_transfer(veni_billing.account,veni_billing.transfer_mandate),
  veni_billing.open_transfer(uuid,bigint,uuid,uuid,text) from public,anon,authenticated,service_role,performance_api;
grant execute on function veni_billing.fresh_person(),veni_billing.invalid_transfer(veni_billing.account,veni_billing.transfer_mandate),
  veni_billing.open_transfer(uuid,bigint,uuid,uuid,text) to veni_billing_executor;
grant create on schema public to veni_billing_executor;
alter function public.commercial_propose_transfer(uuid,bigint,uuid) owner to veni_billing_executor;
alter function public.commercial_resolve_transfer(uuid,uuid,text) owner to veni_billing_executor;
revoke create on schema public from veni_billing_executor;
revoke all on function public.commercial_propose_transfer(uuid,bigint,uuid),public.commercial_resolve_transfer(uuid,uuid,text)
  from public,anon,authenticated,service_role,performance_api;
grant execute on function public.commercial_propose_transfer(uuid,bigint,uuid),public.commercial_resolve_transfer(uuid,uuid,text) to authenticated;
notify pgrst,'reload schema';
commit;
