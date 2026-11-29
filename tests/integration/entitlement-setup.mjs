// Synthetic source provisioning on the guarded local Auth/PostgREST endpoints.
import assert from 'node:assert/strict';
import { randomBytes, randomUUID } from 'node:crypto';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { localFixture } from './commercial-local-fixture.mjs';
const [lane, fixture, reserve] = process.argv.slice(2);
const { db, auth, ok, rpc, post, admin, identity, q, origin, apikey } = localFixture(
  lane,
  fixture,
  reserve,
);
const { authorizeClient } = await import(pathToFileURL(resolve(reserve, 'local/onboarding-oauth.mjs')));
async function delegate(product, user) {
  const callback = origin + '/synthetic/c25-' + product;
  const client = await ok(
    await post(
      '/auth/v1/admin/oauth/clients',
      {
        client_name: 'Synthetic C25 ' + product,
        client_type: 'confidential',
        token_endpoint_auth_method: 'client_secret_basic',
        redirect_uris: [callback],
      },
      admin,
    ),
    'client',
  );
  const cid = q(client.client_id);
  db(
    `insert into ${product}_internal.oauth_clients values(${cid});insert into veni_account_routing.oauth_clients values(${cid},'${product === 'reserve' ? 'authenticated' : 'performance_api'}')`,
  );
  const ticket = await authorizeClient({ auth, ok, client, token: user.token, callback });
  return { token: ticket.access, client: client.client_id, session: ticket.claims.session_id };
}
const payer = await identity(),
  coach = await identity(),
  organiser = await identity(),
  outsider = await identity();
// Pre-existing product entrance is a separate test fixture for the three users, including the bursar.
for (const u of [coach, organiser, payer, outsider])
  db(
    `insert into public.entitlements(user_id,product_id) select ${q(u.id)},id from public.products where slug='veni-performance'`,
  );
const perf = await delegate('performance', coach),
  reserveSession = await delegate('reserve', coach),
  setupActor = await delegate('performance', organiser);
const bursar = await delegate('performance', payer),
  stranger = await delegate('performance', outsider);
const supplier = db(
  "insert into veni_billing.supplier(legal_name,jurisdiction) values('Synthetic Entitlement Supplier','ZA') returning id",
);
db(
  `insert into veni_billing.supplier_revision(supplier_id,effective_from,registered_name,tax_status,verification) values(${q(supplier)},'2000-01-01','Synthetic local supplier','unverified',gen_random_uuid())`,
);
async function school() {
  const org = db(
    'insert into veni_account_entitlements.organizations values(gen_random_uuid()) returning id',
  );
  const account = db(
    `select veni_billing.open_organisation(${q(supplier)},${q(org)},${q(payer.id)},gen_random_uuid())`,
  );
  const customer = db('select customer_id from veni_billing.account where id=' + q(account));
  const target = await ok(
    await rpc(
      'performance_create_organization',
      { p_name: 'Synthetic School ' + randomUUID(), p_kind: 'School' },
      setupActor.token,
    ),
    'school',
  );
  const sport = db(
    `insert into performance.sports(organization_id,name) values(${q(target)},'Synthetic sport') returning id`,
  );
  const squad = db(
    `insert into performance.squads(organization_id,sport_id,name,season_label) values(${q(target)},${q(sport)},'Synthetic squad','Fixture') returning id`,
  );
  db(`insert into performance.organization_users(organization_id,user_id) values(${q(target)},${q(coach.id)});
      insert into performance.role_assignments(organization_id,user_id,sport_id,squad_id,role) values(${q(target)},${q(coach.id)},${q(sport)},${q(squad)},'coach')`);
  const proof = randomUUID();
  const binding =
    db(`insert into veni_billing.environment(account_id,customer_id,organisation_id,performance_org,verification)
    values(${[account, customer, org, target, proof].map(q).join(',')}) returning id`);
  return { org, account, customer, target, binding, proof };
}
const A = await school(),
  B = await school();
const personal = await ok(
  await rpc('commercial_open_personal', { p_supplier: supplier }, payer.token),
  'personal',
);
const person = db('select customer_id from veni_billing.account where id=' + q(personal));
const practice = (
  await ok(
    await rpc('reserve_bootstrap_setup_tenant', { request_key: randomUUID() }, reserveSession.token),
    'business',
  )
).tenant_id;
db(`begin isolation level serializable;update reserve.tenants set status='ACTIVE' where id=${q(practice)};commit;
insert into veni_account_entitlements.reserve_businesses values(${q(practice)},${q(A.org)})`);
const reserveBinding =
  db(`insert into veni_billing.environment(account_id,customer_id,organisation_id,reserve_business,verification)
 values(${[A.account, A.customer, A.org, practice, randomUUID()].map(q).join(',')}) returning id`);
const book = db(
  `insert into veni_finance.book(supplier,currency,policy) values(${q(supplier)},'ZAR','synthetic_accrual_v1') returning id`,
);
db(`insert into veni_finance.period(book,days) values(${q(book)},daterange(current_date,current_date+30));
insert into veni_finance.legal_revision(supplier,valid_from,legal_name,address,verification) values(${q(supplier)},current_date,'Synthetic Seller','Local',gen_random_uuid());
insert into veni_finance.authority select ${q(book)},'c24_billing_fixture',unnest(array['issue','credit','fixtures']);
insert into veni_finance.authority select ${q(book)},'c24_worker_fixture',unnest(array['fixtures','reconcile']);
insert into veni_finance.authority values(${q(book)},'c24_reviewer_fixture','reconcile')`);
for (const c of [A.customer, B.customer, person])
  db(
    `insert into veni_finance.legal_revision(customer,valid_from,legal_name,address,verification) values(${q(c)},current_date,'Synthetic customer','Local fixture',gen_random_uuid())`,
  );
const provider = db("insert into veni_payment.provider(code) values('sim_entitlement') returning id");
const webhook = randomBytes(32).toString('hex'),
  lookup = randomBytes(32).toString('hex');
const merchant = db(
  `insert into veni_payment.merchant(provider,book,environment,webhook_key,lookup_key) values(${q(provider)},${q(book)},'local_simulator',decode('${webhook}','hex'),decode('${lookup}','hex')) returning id`,
);
const prices = {};
for (const [product, cap, subject] of [
  ['reserve', 'workspace', 'environment'],
  ['performance', 'workspace', 'environment'],
  ['synthetic_fixture', 'personal_demo', 'self'],
]) {
  const offer = db(
    `insert into veni_orders.offer(supplier,product,capability,plan_code) values(${q(supplier)},'${product}','${cap}','demo-access') returning id`,
  );
  prices[product] =
    db(`insert into veni_orders.price_revision(offer,version,description,terms,cadence,subject,valid_during,currency,unit_minor,tax_rule,tax_bps)
 values(${q(offer)},1,'Synthetic R500','Synthetic access','once_off','${subject}',tstzrange('2000-01-01',null),'ZAR',50000,'synthetic_inclusive_v1',0) returning id`);
  db(`insert into veni_orders.release values(${q(offer)},clock_timestamp(),'published')`);
}
const docs = {};
for (const [label, account, beneficiary, product] of [
  ['schoolA', A.account, A.binding, 'performance'],
  ['schoolB', B.account, B.binding, 'performance'],
  ['reserve', A.account, reserveBinding, 'reserve'],
  ['personal', personal, person, 'synthetic_fixture'],
]) {
  const price = prices[product],
    available = await ok(
      await rpc(
        'commercial_available_prices',
        { p_account: account, p_beneficiary: beneficiary },
        payer.token,
      ),
      'eligible prices',
    );
  const order = await ok(
    await rpc(
      'commercial_place_order',
      {
        p_account: account,
        p_key: randomUUID(),
        p_supplier: supplier,
        p_currency: 'ZAR',
        p_lines: [
          {
            price,
            beneficiary,
            quantity: 1,
            scope_key: available.find((x) => x.price === price).scope_key,
          },
        ],
      },
      payer.token,
    ),
    'order',
  );
  const fact =
    db(`insert into veni_finance.evidence(book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256,unconditional_right)
 values(${q(book)},'issue',gen_random_uuid()::text,${q(order.id)},50000,current_date,'synthetic_accrual_v1','Synthetic',encode(sha256(uuid_send(gen_random_uuid())),'hex'),true) returning id`);
  const invoice = JSON.parse(
    db(
      `set session authorization c24_billing_fixture;select veni_finance.execute_fact(${q(book)},${q(fact)},gen_random_uuid())`,
    ),
  ).document;
  const intent = await ok(
    await rpc(
      'commercial_payment_intent',
      { p_account: account, p_invoice: invoice, p_merchant: merchant, p_key: randomUUID() },
      payer.token,
    ),
    'intent',
  );
  docs[label] = {
    account,
    order: order.id,
    invoice,
    intent,
    reference: db('select reference from veni_payment.attempt where intent=' + q(intent)),
  };
}
// Caller keeps these ephemeral synthetic credentials private and removes them during fixture teardown.
console.log(
  JSON.stringify({
    apikey,
    book,
    merchant,
    webhook,
    lookup,
    docs,
    prices,
    A,
    B,
    practice,
    reserveBinding,
    personal,
    person,
    payer,
    coach,
    perf,
    reserveSession,
    bursar,
    stranger,
    outsider,
  }),
);
