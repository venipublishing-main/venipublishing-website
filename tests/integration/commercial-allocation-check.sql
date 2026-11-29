-- Run after the accounting suite, the independent lock races, and logical restore.
do $audit$
begin
  if exists (
    select 1 from (
      select book,operation_key from veni_finance.operation union all
      select book,operation_key from veni_finance.period_close union all
      select book,operation_key from veni_finance.reconciliation
    ) keys group by book,operation_key having count(*)>1
  ) then raise exception 'duplicate cross-family financial key'; end if;

  if exists (
    select 1 from veni_finance.entry e join veni_finance.posting p on (p.book,p.entry)=(e.book,e.id)
    group by e.book,e.purchase,p.code
    having (p.code in ('receivable','clearing') and sum(p.signed_minor)<0)
        or (p.code in ('deferred','refund_due','unallocated') and sum(p.signed_minor)>0)
  ) then raise exception 'per-order allocation exceeded'; end if;
  if exists (select 1 from veni_finance.posting where code='bank' group by book having sum(signed_minor)<0)
    then raise exception 'book cash allocation exceeded'; end if;
  if exists (
    select 1 from veni_finance.entry e join veni_finance.posting p on p.entry=e.id
    where p.code in ('service_revenue','dispute_loss')
    group by e.book,e.purchase having sum(p.signed_minor)>0
  ) then raise exception 'dispute exceeds earned revenue'; end if;
  if exists (
    select 1 from veni_finance.entry e join veni_finance.evidence f on f.id=e.evidence
    join veni_finance.entry src on src.id=e.compensates
    join veni_finance.evidence basis on basis.id=src.evidence
    left join veni_finance.posting due on due.entry=src.id and due.code='refund_due'
    where e.kind in ('refund','chargeback','return_unallocated')
    group by e.kind,src.id,basis.amount,due.signed_minor
    having sum(f.amount)>case when e.kind='refund' then coalesce(-due.signed_minor,0) else basis.amount end
  ) then raise exception 'source-linked compensation exceeded'; end if;
  if exists (
    select 1 from veni_finance.document note
    join veni_finance.document_line credit on credit.document=note.id
    join veni_finance.document_line line on (line.document,line.position)=(note.original,credit.position)
    where note.kind='credit_note' group by line.document,line.position,line.total_minor,line.tax_minor
    having sum(credit.total_minor)>line.total_minor or sum(credit.tax_minor)>line.tax_minor
  ) then raise exception 'original invoice line credit exceeded'; end if;
end $audit$;
select 'PASS per-order allocation, book cash, source-linked compensation and cross-family key uniqueness';
