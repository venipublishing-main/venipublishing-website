-- Local custodian only, inside the isolated S01 successor. No commercial schema changes.
begin;
set local role veni_pt_executor;
create view veni_c32b_local.successor_checkout with (security_barrier=true) as
select c.reference,c.book,c.integration,c.invoice,c.payer,c.minor,c.currency,c.expires_at
from veni_provider_test.checkout c join veni_c32b_local.dispatch_binding b
on b.integration=c.integration and b.book=c.book
where c.invoice in ('{success_invoice}'::uuid, '{decline_invoice}'::uuid);
revoke all on veni_c32b_local.successor_checkout from public;
grant select on veni_c32b_local.successor_checkout to veni_c32b_dispatch;
commit;
