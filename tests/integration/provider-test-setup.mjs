// Synthetic identities are supplied by the genuine C2 regression lane over stdin.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { localFixture } from './commercial-local-fixture.mjs';

const [lane, fixture, reserve] = process.argv.slice(2);
const { db, rpc, ok, q } = localFixture(lane, fixture, reserve);
const s = JSON.parse(readFileSync(0, 'utf8'));
const supplier = db(
  "insert into veni_billing.supplier(legal_name,jurisdiction) values('Offline Provider Supplier','ZA') returning id",
);
db(`insert into veni_billing.supplier_revision(supplier_id,effective_from,registered_name,tax_status,verification)
 values(${q(supplier)},'2000-01-01','Offline Supplier','unverified',gen_random_uuid())`);
const book = db(
  `insert into veni_finance.book(supplier,currency,policy) values(${q(supplier)},'ZAR','synthetic_accrual_v1') returning id`,
);
const integration = BigInt('0x' + randomUUID().replaceAll('-', '')).toString();
db(`insert into veni_provider_test.integration(id,book) values('${integration}',${q(book)});
 insert into veni_finance.period(book,days) values(${q(book)},daterange(current_date,current_date+30));
 insert into veni_finance.legal_revision(supplier,valid_from,legal_name,address,verification) values(${q(supplier)},current_date,'Synthetic Seller','Local',gen_random_uuid());
 insert into veni_finance.authority select ${q(book)},'c24_billing_fixture',unnest(array['issue','credit','fixtures']);
 insert into veni_entitlement.authority values(${q(book)},'c25_worker_fixture','consume'),(${q(book)},'c25_reviewer_fixture','review'),(${q(book)},'c25_reviewer_fixture','manage');`);
for (const duty of ['verify', 'dispatch', 'refund', 'ingress']) {
  if (!db(`select 1 from pg_roles where rolname='c31_${duty}'`))
    db(`create role c31_${duty} nologin`);
  db(`grant veni_pt_${duty} to c31_${duty};
   insert into veni_provider_test.authority values('${integration}','c31_${duty}','${duty}')`);
  if (['verify', 'refund'].includes(duty))
    db(`insert into veni_finance.authority values(${q(book)},'c31_${duty}','fixtures')`);
}
const org = db(
  'insert into veni_account_entitlements.organizations values(gen_random_uuid()) returning id',
);
const account = db(
  `select veni_billing.open_organisation(${q(supplier)},${q(org)},${q(s.payer.id)},gen_random_uuid())`,
);
const customer = db('select customer_id from veni_billing.account where id=' + q(account));
const target = await ok(
  await rpc(
    'performance_create_organization',
    { p_name: 'Offline C31 School ' + randomUUID(), p_kind: 'School' },
    s.perf.token,
  ),
  'school',
);
const binding =
  db(`insert into veni_billing.environment(account_id,customer_id,organisation_id,performance_org,verification)
 values(${q(account)},${q(customer)},${q(org)},${q(target)},gen_random_uuid()) returning id`);
db(
  `insert into veni_finance.legal_revision(customer,valid_from,legal_name,address,verification) values(${q(customer)},current_date,'Synthetic school','Local',gen_random_uuid())`,
);
const personal = await ok(
  await rpc('commercial_open_personal', { p_supplier: supplier }, s.payer.token),
  'personal',
);
const offer = db(
  `insert into veni_orders.offer(supplier,product,capability,plan_code) values(${q(supplier)},'performance','workspace','offline-school') returning id`,
);
const price =
  db(`insert into veni_orders.price_revision(offer,version,description,terms,cadence,subject,valid_during,currency,unit_minor,tax_rule,tax_bps)
 values(${q(offer)},1,'Synthetic R500','Local fixture only','once_off','environment',tstzrange('2000-01-01',null),'ZAR',50000,'synthetic_inclusive_v1',0) returning id`);
db(`insert into veni_orders.release values(${q(offer)},clock_timestamp(),'published');
 insert into veni_entitlement.policy(book,product,capability,version,basis,price,validity,proof,rule)
 values(${q(book)},'performance','workspace',1,'paid',${q(price)},tstzrange(clock_timestamp()-interval '1 hour',clock_timestamp()+interval '1 day'),repeat('1',64),'synthetic_full_invoice_hold_on_any_adjustment_v1')`);
const available = await ok(
  await rpc(
    'commercial_available_prices',
    { p_account: account, p_beneficiary: binding },
    s.payer.token,
  ),
  'price',
);
const line = {
  price,
  beneficiary: binding,
  quantity: 1,
  scope_key: available.find((x) => x.price === price).scope_key,
};
const docs = {};
for (const name of ['paid', 'cancelled', 'late', 'wrong', 'lost', 'amount', 'rollback']) {
  const order = await ok(
    await rpc(
      'commercial_place_order',
      {
        p_account: account,
        p_key: randomUUID(),
        p_supplier: supplier,
        p_currency: 'ZAR',
        p_lines: [line],
      },
      s.payer.token,
    ),
    'order',
  );
  const fact =
    db(`insert into veni_finance.evidence(book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256,unconditional_right)
   values(${q(book)},'issue',gen_random_uuid()::text,${q(order.id)},50000,current_date,'synthetic_accrual_v1','C31 synthetic invoice',encode(sha256(uuid_send(gen_random_uuid())),'hex'),true) returning id`);
  const invoice = JSON.parse(
    db(
      `set session authorization c24_billing_fixture;select veni_finance.execute_fact(${q(book)},${q(fact)},gen_random_uuid())`,
    ),
  ).document;
  const args = {
    p_integration: integration,
    p_account: account,
    p_invoice: invoice,
    p_key: randomUUID(),
  };
  const reference = await ok(
    await rpc('commercial_test_checkout', args, s.payer.token),
    'direct checkout',
  );
  assert.equal(
    await ok(await rpc('commercial_test_checkout', args, s.payer.token), 'retry'),
    reference,
  );
  for (const actor of [s.outsider, s.perf, s.reserveSession])
    assert.equal((await rpc('commercial_test_checkout', args, actor.token)).ok, false);
  assert.equal(
    (
      await rpc(
        'commercial_test_checkout',
        { ...args, p_account: personal, p_key: randomUUID() },
        s.payer.token,
      )
    ).ok,
    false,
  );
  assert.equal(
    (await rpc('commercial_test_checkout', { ...args, p_amount: 1 }, s.payer.token)).ok,
    false,
  );
  docs[name] = { account, order: order.id, invoice, reference };
}
console.log(JSON.stringify({ book, integration, target, binding, account, price, docs }));
