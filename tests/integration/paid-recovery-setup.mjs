// All purchases and payment intents enter through genuine, guarded loopback PostgREST.
import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { localFixture } from './commercial-local-fixture.mjs';
const [lane, fixture, reserve] = process.argv.slice(2);
const { db, ok, rpc, q } = localFixture(lane, fixture, reserve);
const seed = JSON.parse(readFileSync(0, 'utf8'));
const { A, book, merchant, payer, prices, reserveBinding } = seed;
const supplier = db('select supplier from veni_finance.book where id=' + q(book));
const priceFor = { reserve: prices.reserve, performance: prices.performance };
for (const code of ['missing', 'expiring']) {
  const offer = db(`insert into veni_orders.offer(supplier,product,capability,plan_code)
    values(${q(supplier)},'performance','workspace','r01-${code}') returning id`);
  priceFor[code] =
    db(`insert into veni_orders.price_revision(offer,version,description,terms,cadence,subject,valid_during,currency,unit_minor,tax_rule,tax_bps)
    values(${q(offer)},1,'Synthetic R500','Synthetic recovery','once_off','environment',tstzrange('2000-01-01',null),'ZAR',50000,'synthetic_inclusive_v1',0) returning id`);
  db(`insert into veni_orders.release values(${q(offer)},clock_timestamp(),'published')`);
}
const docs = {};
for (const [label, codes] of Object.entries({
  mixed: ['performance', 'reserve'],
  missing: ['missing'],
  expiring: ['expiring'],
  credit: ['performance'],
  dispute: ['performance'],
})) {
  const lines = [];
  for (const code of codes) {
    const beneficiary = code === 'reserve' ? reserveBinding : A.binding;
    const available = await ok(
      await rpc(
        'commercial_available_prices',
        { p_account: A.account, p_beneficiary: beneficiary },
        payer.token,
      ),
      'discovery',
    );
    lines.push({
      beneficiary,
      price: priceFor[code],
      quantity: 1,
      scope_key: available.find((x) => x.price === priceFor[code]).scope_key,
    });
  }
  const order = await ok(
    await rpc(
      'commercial_place_order',
      {
        p_account: A.account,
        p_key: randomUUID(),
        p_supplier: supplier,
        p_currency: 'ZAR',
        p_lines: lines,
      },
      payer.token,
    ),
    'recovery purchase',
  );
  const amount = 50000 * lines.length;
  const fact =
    db(`insert into veni_finance.evidence(book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256,unconditional_right)
    values(${q(book)},'issue',gen_random_uuid()::text,${q(order.id)},${amount},current_date,'synthetic_accrual_v1','Synthetic recovery invoice',encode(sha256(uuid_send(gen_random_uuid())),'hex'),true) returning id`);
  const invoice = JSON.parse(
    db(
      `set session authorization c24_billing_fixture;select veni_finance.execute_fact(${q(book)},${q(fact)},gen_random_uuid())`,
    ),
  ).document;
  const intent = await ok(
    await rpc(
      'commercial_payment_intent',
      { p_account: A.account, p_invoice: invoice, p_merchant: merchant, p_key: randomUUID() },
      payer.token,
    ),
    'recovery intent',
  );
  docs[label] = {
    account: A.account,
    order: order.id,
    invoice,
    amount,
    reference: db('select reference from veni_payment.attempt where intent=' + q(intent)),
  };
}
console.log(JSON.stringify({ docs, priceFor }));
