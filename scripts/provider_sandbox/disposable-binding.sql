-- Local custodian only. One fresh, run-specific disposable database.
begin;
do $guard$ begin
  if current_database() !~ '^veni_c32b_[0-9a-f]{32}$' or
     not exists(select from pg_roles where rolname='veni_c32b_dispatch' and rolcanlogin
                and not rolsuper and not rolbypassrls) then
    raise exception 'dedicated disposable database and login required';
  end if;
end $guard$;
create schema veni_c32b_local authorization veni_pt_executor;
set local role veni_pt_executor;
create view veni_c32b_local.dispatch_binding with (security_barrier=true) as
  select i.id as integration,i.book
    from veni_provider_test.integration i join veni_provider_test.authority a on a.integration=i.id
   where i.provider='paystack' and i.environment='provider_test'
     and a.principal=session_user and a.duty='dispatch';
revoke all on schema veni_c32b_local from public;
revoke all on veni_c32b_local.dispatch_binding from public;
grant usage on schema veni_c32b_local to veni_c32b_dispatch;
grant select on veni_c32b_local.dispatch_binding to veni_c32b_dispatch;
commit;
