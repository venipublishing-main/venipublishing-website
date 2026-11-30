begin;
set local role veni_pt_executor;

-- Each row is an open review case. Reported fields are claims in the retrieved
-- response; none is a foreign key to a customer or an authority to post money.
create table veni_provider_test.adverse_observation (
  id uuid primary key default gen_random_uuid(),
  integration text not null, book uuid not null,
  foreign key(integration,book) references veni_provider_test.integration(id,book),
  environment text not null default 'provider_test' check(environment='provider_test'),
  lookup_reference text not null check(lookup_reference ~ '^veni-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'),
  reported_integration text check(reported_integration ~ '^[1-9][0-9]{0,38}$'),
  reported_domain text check(reported_domain in ('test','live')),
  reported_reference text check(reported_reference ~ '^veni-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'),
  transaction_id text check(transaction_id ~ '^[1-9][0-9]{0,38}$'),
  reported_payer uuid, minor bigint check(minor between 1 and 1000000000000),
  currency text check(currency ~ '^[A-Z]{3}$'),
  status text not null default 'reversed' check(status='reversed'),
  protocol text not null default 'paystack_verify_offline_v1' check(protocol='paystack_verify_offline_v1'),
  digest text not null check(digest ~ '^[0-9a-f]{64}$'),
  observed_at timestamptz not null default clock_timestamp(), verifier name not null default session_user,
  unique(integration,lookup_reference,digest), unique(book,id)
);
create index adverse_economic_identity on veni_provider_test.adverse_observation(integration,transaction_id);
create index adverse_review_page on veni_provider_test.adverse_observation(book,id);

create table veni_provider_test.adverse_match (
  observation uuid primary key, book uuid not null, event uuid not null references veni_provider_test.effect,
  matched_at timestamptz not null default clock_timestamp(),
  foreign key(book,observation) references veni_provider_test.adverse_observation(book,id),
  foreign key(book,event) references veni_provider_test.collection(book,id)
);
create index adverse_collection on veni_provider_test.adverse_match(book,event);
alter table veni_provider_test.adverse_observation enable row level security;
alter table veni_provider_test.adverse_match enable row level security;
revoke all on veni_provider_test.adverse_observation,veni_provider_test.adverse_match from public,anon,authenticated,service_role,performance_api;
create trigger immutable before update or delete or truncate on veni_provider_test.adverse_observation
  for each statement execute function veni_billing.immutable_history();
create trigger immutable before update or delete or truncate on veni_provider_test.adverse_match
  for each statement execute function veni_billing.immutable_history();

-- Called only inside the verified write holding the book lock. Ordinary equality
-- deliberately excludes NULL in every identity, scope and monetary field.
create function veni_provider_test.match_adverse(m text,tx text) returns void
language sql set search_path='' as $$
  insert into veni_provider_test.adverse_match(observation,book,event)
  select a.id,c.book,c.id from veni_provider_test.adverse_observation a
  join veni_provider_test.collection c on (c.integration,c.book,c.transaction_id,c.reference,c.payer,c.minor,c.currency,c.protocol)=
    (a.integration,a.book,a.transaction_id,a.lookup_reference,a.reported_payer,a.minor,a.currency,a.protocol)
  join veni_provider_test.effect f on f.event=c.id
  where c.integration=m and c.transaction_id=tx and a.reported_reference=c.reference
    and a.reported_integration=m and a.reported_domain='test'
  on conflict(observation) do nothing
$$;
-- A complete reversal may arrive before the first successful verification.
create function veni_provider_test.match_after_effect() returns trigger language plpgsql set search_path='' as $$
declare c veni_provider_test.collection;
begin
  select * into strict c from veni_provider_test.collection where id=new.event;
  perform veni_provider_test.match_adverse(c.integration,c.transaction_id);
  return new;
end $$;
create trigger link_prior_adverse after insert on veni_provider_test.effect
  for each row execute function veni_provider_test.match_after_effect();

create function veni_provider_test.record_adverse(m text,r text,reported_m text,domain text,reported_r text,
  tx text,p uuid,cents bigint,cur text,h text) returns jsonb language plpgsql security definer set search_path='' as $$
declare b uuid:=veni_provider_test.authorize(m,'verify'); a veni_provider_test.adverse_observation; ev uuid;
begin
  perform veni_finance.require_authority(b,'fixtures');
  select * into a from veni_provider_test.adverse_observation where integration=m and lookup_reference=r and digest=h;
  if found then
    if (a.reported_integration,a.reported_domain,a.reported_reference,a.transaction_id,a.reported_payer,a.minor,a.currency)
      is distinct from (reported_m,domain,reported_r,tx,p,cents,cur) then raise exception 'adverse digest conflict'; end if;
  else
    insert into veni_provider_test.adverse_observation(integration,book,lookup_reference,reported_integration,reported_domain,
      reported_reference,transaction_id,reported_payer,minor,currency,digest)
    values(m,b,r,reported_m,domain,reported_r,tx,p,cents,cur,h) returning * into a;
    perform veni_provider_test.match_adverse(m,tx);
  end if;
  select event into ev from veni_provider_test.adverse_match where observation=a.id;
  return jsonb_build_object('observation',a.id,'event',ev,'reference',r,'reason','reversed','digest',h,
    'state',case when ev is null then 'unresolved_review' else 'adverse_review' end);
end $$;
grant execute on function veni_provider_test.record_adverse(text,text,text,text,text,text,uuid,bigint,text,text) to veni_pt_verify;

-- Explicit, bounded re-verification of collected references, including acknowledged ones.
create function veni_provider_test.poll_collections(m text,after_reference text,page_size integer) returns setof text
language plpgsql security definer set search_path='' as $$
begin
  perform veni_finance.require_authority(veni_provider_test.authorize(m,'verify'),'fixtures');
  if page_size is null or page_size not between 1 and 200 then raise invalid_parameter_value; end if;
  return query select distinct c.reference from veni_provider_test.collection c where c.integration=m
    and c.reference>coalesce(after_reference,'') order by c.reference limit page_size;
end $$;
grant execute on function veni_provider_test.poll_collections(text,text,integer) to veni_pt_verify;
grant select on veni_provider_test.adverse_observation,veni_provider_test.adverse_match to veni_entitlement_executor;
create policy entitlement_read on veni_provider_test.adverse_observation for select to veni_entitlement_executor using(true);
create policy entitlement_read on veni_provider_test.adverse_match for select to veni_entitlement_executor using(true);
reset role;
set local role veni_entitlement_executor;
create function veni_entitlement.provider_adverse_cases(b uuid,after_id uuid,page_size integer) returns setof jsonb
language plpgsql security definer set search_path='' as $$
begin
  perform veni_entitlement.authorize(b,'review');
  if page_size is null or page_size not between 1 and 200 then raise invalid_parameter_value; end if;
  return query select to_jsonb(a)||jsonb_build_object('event',l.event,'matched_at',l.matched_at,
    'state',case when l.event is null then 'unresolved_review' else 'adverse_review' end)
    from veni_provider_test.adverse_observation a left join veni_provider_test.adverse_match l on l.observation=a.id
    where a.book=b and (after_id is null or a.id>after_id) order by a.id limit page_size;
end $$;
revoke all on function veni_entitlement.provider_adverse_cases(uuid,uuid,integer) from public,anon,authenticated,service_role,performance_api;
grant execute on function veni_entitlement.provider_adverse_cases(uuid,uuid,integer) to veni_entitlement_reviewer;

create function veni_entitlement.provider_adverse_hold(b uuid,inv uuid,sources uuid[]) returns boolean
language sql stable set search_path='' as $$
  select exists(select from veni_provider_test.adverse_match l join veni_provider_test.effect f on f.event=l.event
    where l.book=b and l.event=any(sources) and f.invoice=inv and f.disposition='allocated')
$$;

create or replace function veni_entitlement.apply_provider_test(b uuid,ev uuid,review_key uuid default null,review_proof text default null)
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
    elsif veni_entitlement.provider_adverse_hold(b,d.id,array[ev]) then outcome:='provider_adverse_review';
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

create or replace function veni_entitlement.decide(prod text,cap text,target_id uuid) returns jsonb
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
      veni_entitlement.adjustments(p.book,g.purchase) adverse,
      (p.basis='paid' and veni_entitlement.provider_adverse_hold(p.book,g.invoice,g.sources)) provider_hold
    from veni_entitlement.entitlement_grant g join veni_entitlement.policy p on p.id=g.policy
    where p.product=prod and p.capability=cap and target_id=coalesce((g.scope).reserve_business,(g.scope).performance_org,(g.scope).beneficiary)
      and p.book=any(locked_books) and actor is not null and case when (g.scope).subject='environment' then exists(select from veni_billing.sponsored_user u
        where u.environment_id=(g.scope).beneficiary and u.account_id=(g.scope).payer and u.user_id=actor)
      else exists(select from veni_billing.party a join veni_billing.verified_login v on v.id=a.login_id
        where a.id=(g.scope).beneficiary and v.id=actor) end
  ), evaluated_sources as (
    select id,adverse,case when not validity @> t then 'outside_validity'
      when action in ('suspend','revoke') then action when cardinality(adverse)>0 then 'financial_review'
      when provider_hold then 'provider_adverse_review'
      when not veni_entitlement.current_scope(scope,prod,cap) then 'changed_scope' else 'eligible' end as state from candidates
  ) select coalesce(array_agg(id order by id) filter(where state='eligible'),'{}'),
    coalesce(jsonb_agg(to_jsonb(e) order by id),'[]') into permitted,evaluated from evaluated_sources e;
  status:=case when cardinality(permitted)>0 then 'ALLOWED' else 'DENIED' end;
  insert into veni_entitlement.access_decision(checked_at,subject_id,product,capability,target,eligible,result,evaluations)
    values(t,actor,prod,cap,target_id,permitted,status,evaluated) returning id into decision_id;
  return jsonb_build_object('decision',decision_id,'product',prod,'capability',cap,'target',target_id,'status',status);
end $$;
reset role;
commit;
