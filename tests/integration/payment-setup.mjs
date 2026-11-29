// Local synthetic fixture for the payment acceptance runner. Keys arrive on stdin.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { readFileSync, existsSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [lane, fixture, reserve] = process.argv.slice(2);
assert.ok(['clean', 'upgrade'].includes(lane));
const project = 'veni_c23_' + lane;
const origin = 'http://127.0.0.1:' + (lane === 'clean' ? 59021 : 58921);
assert.ok(
  readFileSync(join(fixture, 'supabase/config.toml'), 'utf8').includes('project_id = "' + project + '"'),
);
assert.ok(
  !existsSync(join(fixture, 'supabase/.temp/project-ref')) &&
    !process.env.DOCKER_HOST &&
    !process.env.DOCKER_CONTEXT,
);
const cmd = (exe, args, input) =>
  execFileSync(exe, args, { input, encoding: 'utf8', stdio: ['pipe', 'pipe', 'pipe'] }).trim();
assert.match(
  cmd('docker', ['context', 'inspect', '--format', '{{.Endpoints.docker.Host}}']),
  /^(npipe:\/\/\/\/\.\/pipe\/|unix:\/\/\/)/,
);
const db = (q) =>
  cmd(
    'docker',
    [
      'exec',
      '-i',
      'supabase_db_' + project,
      'psql',
      '-XqAt',
      '-v',
      'ON_ERROR_STOP=1',
      '-U',
      'supabase_admin',
      '-d',
      'postgres',
    ],
    q,
  );
const state = JSON.parse(
  cmd(process.execPath, [
    join(reserve, 'node_modules/supabase/dist/supabase.js'),
    'status',
    '-o',
    'json',
    '--workdir',
    fixture,
  ]),
);
assert.equal(state.API_URL, origin);
const keys = JSON.parse(readFileSync(0, 'utf8'));
for (const k of [keys.webhook, keys.lookup]) assert.match(k, /^[a-f0-9]{64}$/);
const auth = (path, init = {}) => {
  const url = new URL(path, origin);
  assert.equal(url.origin, origin);
  return fetch(url, {
    ...init,
    redirect: 'manual',
    headers: { apikey: state.PUBLISHABLE_KEY, ...init.headers },
  });
};
const bearer = (t) => ({ Authorization: 'Bearer ' + t });
const admin = { apikey: state.SERVICE_ROLE_KEY, ...bearer(state.SERVICE_ROLE_KEY) };
const post = (path, body, headers) =>
  auth(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...headers },
    body: JSON.stringify(body),
  });
const ok = async (r, label) => {
  if (!r.ok) throw Error(label + ' ' + r.status + ' ' + (await r.json()).code);
  return r.json();
};
const rpc = (name, body, token) => post('/rest/v1/rpc/' + name, body, bearer(token));
async function identity() {
  const credentials = { email: randomUUID() + '@example.invalid', password: randomUUID() + 'aA!' };
  const u = await ok(
    await post('/auth/v1/admin/users', { ...credentials, email_confirm: true }, admin),
    'create',
  );
  const sign = await ok(await post('/auth/v1/token?grant_type=password', credentials), 'sign in');
  return { id: u.id, token: sign.access_token };
}
const q = (id) => {
  assert.match(id, /^[0-9a-f-]{36}$/);
  return "'" + id + "'";
};
const owner = await identity(),
  other = await identity();
const supplier = db(
  "insert into veni_billing.supplier(legal_name,jurisdiction) values('Synthetic Payment Supplier','ZA') returning id",
);
db(`insert into veni_billing.supplier_revision(supplier_id,effective_from,registered_name,tax_status,verification)
 values(${q(supplier)},'2000-01-01','Synthetic Payment Supplier','unverified',gen_random_uuid())`);
const open = async (u) =>
  ok(await rpc('commercial_open_personal', { p_supplier: supplier }, u.token), 'account');
const account = await open(owner);
const otherAccount = await open(other);
const party = db('select owner_id from veni_billing.account where id=' + q(account));
const person = db('select id from veni_billing.party where login_id=' + q(other.id));
const offer = db(
  `insert into veni_orders.offer(supplier,product,capability,plan_code) values(${q(supplier)},'synthetic_fixture','personal_demo','sim-payment') returning id`,
);
const price =
  db(`insert into veni_orders.price_revision(offer,version,description,terms,cadence,subject,valid_during,currency,unit_minor,tax_rule,tax_bps)
 values(${q(offer)},1,'Synthetic R500','Fixture','monthly','self',tstzrange('2000-01-01',null),'ZAR',50000,'synthetic_inclusive_v1',0) returning id`);
db(`insert into veni_orders.release values(${q(offer)},clock_timestamp(),'published')`);
const prices = await ok(
  await rpc('commercial_available_prices', { p_account: account, p_beneficiary: party }, owner.token),
  'prices',
);
const scope = prices.find((x) => x.price === price).scope_key;
const otherPrices = await ok(
  await rpc(
    'commercial_available_prices',
    { p_account: otherAccount, p_beneficiary: person },
    other.token,
  ),
  'other prices',
);
const otherScope = otherPrices.find((x) => x.price === price).scope_key;
const book = db(
  `insert into veni_finance.book(supplier,currency,policy) values(${q(supplier)},'ZAR','synthetic_accrual_v1') returning id`,
);
db(`insert into veni_finance.period(book,days) values(${q(book)},daterange(current_date,current_date+30));
insert into veni_finance.legal_revision(supplier,valid_from,legal_name,address,verification) values(${q(supplier)},current_date,'Synthetic Seller','Local A',gen_random_uuid());
insert into veni_finance.legal_revision(customer,valid_from,legal_name,address,verification) values(${q(party)},current_date,'Synthetic Buyer','Local B',gen_random_uuid());
insert into veni_finance.legal_revision(customer,valid_from,legal_name,address,verification) values(${q(person)},current_date,'Second Synthetic Buyer','Local C',gen_random_uuid());
create role c24_reviewer_fixture nologin; grant veni_payment_reviewer to c24_reviewer_fixture;
insert into veni_finance.authority values(${q(book)},'c24_reviewer_fixture','reconcile');
create role c24_billing_fixture nologin; grant veni_finance_operator to c24_billing_fixture;
create role c24_worker_fixture nologin; grant veni_payment_worker to c24_worker_fixture;
create role c24_ingress_fixture nologin; grant veni_payment_ingress to c24_ingress_fixture;
insert into veni_finance.authority select ${q(book)},'c24_billing_fixture',unnest(array['issue','credit','fixtures']);
insert into veni_finance.authority select ${q(book)},'c24_worker_fixture',unnest(array['fixtures','reconcile']);`);
const provider = db("insert into veni_payment.provider(code) values('sim_local') returning id");
const merchant = db(`insert into veni_payment.merchant(provider,book,environment,webhook_key,lookup_key)
 values(${q(provider)},${q(book)},'local_simulator',decode('${keys.webhook}','hex'),decode('${keys.lookup}','hex')) returning id`);
const docs = [];
for (let n = 0; n < 16; n++) {
  const secondPayer = n === 13;
  const order = await ok(
    await rpc(
      'commercial_place_order',
      {
        p_account: secondPayer ? otherAccount : account,
        p_key: randomUUID(),
        p_supplier: supplier,
        p_currency: 'ZAR',
        p_lines: [
          {
            price,
            beneficiary: secondPayer ? person : party,
            quantity: 1,
            scope_key: secondPayer ? otherScope : scope,
          },
        ],
      },
      secondPayer ? other.token : owner.token,
    ),
    'order',
  );
  const fact =
    db(`insert into veni_finance.evidence(book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256,unconditional_right)
 values(${q(book)},'issue',gen_random_uuid()::text,${q(order.id)},50000,current_date,'synthetic_accrual_v1','Synthetic right',encode(sha256(uuid_send(gen_random_uuid())),'hex'),true) returning id`);
  const invoice = JSON.parse(
    db(
      `set session authorization c24_billing_fixture;select veni_finance.execute_fact(${q(book)},${q(fact)},gen_random_uuid())`,
    ),
  ).document;
  docs.push({ order: order.id, invoice });
}
const body = (idx, k) => ({
  p_account: account,
  p_invoice: docs[idx].invoice,
  p_merchant: merchant,
  p_key: k,
});
const initiate = (payload, t) => rpc('commercial_payment_intent', payload, t);
const one = body(0, randomUUID());
assert.equal((await initiate(one, other.token)).status, 403);
const { authorizeClient } = await import(pathToFileURL(resolve(reserve, 'local/onboarding-oauth.mjs')));
for (const product of ['reserve', 'performance']) {
  const callback = origin + '/synthetic/payment-' + product;
  const client = await ok(
    await post(
      '/auth/v1/admin/oauth/clients',
      {
        client_name: 'Synthetic payment ' + product,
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
    `insert into ${product}_internal.oauth_clients values(${cid}); insert into veni_account_routing.oauth_clients values(${cid},'${product === 'reserve' ? 'authenticated' : 'performance_api'}')`,
  );
  const ticket = await authorizeClient({ auth, ok, client, token: owner.token, callback });
  assert.ok([401, 403].includes((await initiate(one, ticket.access)).status));
}
db(
  `insert into veni_billing.actor_grant(account_id,person_id,role) values(${q(account)},${q(person)},'manager')`,
);
docs[0].intent = await ok(await initiate(one, other.token), 'manager intent');
db(`delete from veni_billing.actor_grant where account_id=${q(account)} and person_id=${q(person)}`);
assert.equal((await initiate(one, other.token)).status, 403);
assert.equal(await ok(await initiate(one, owner.token), 'retry'), docs[0].intent);
assert.ok(!(await initiate({ ...one, p_amount: 1 }, owner.token)).ok);
assert.ok(!(await initiate(body(1, one.p_key), owner.token)).ok);
for (let n = 1; n < docs.length; n++)
  if (n !== 11 && n !== 13)
    docs[n].intent = await ok(await initiate(body(n, randomUUID()), owner.token), 'intent');
for (const doc of docs)
  if (doc.intent)
    doc.reference = db('select reference from veni_payment.attempt where intent=' + q(doc.intent));
assert.equal(
  await ok(
    await rpc(
      'commercial_cancel_payment',
      { p_account: account, p_intent: docs[1].intent },
      owner.token,
    ),
    'cancel',
  ),
  'cancelled',
);
console.log(JSON.stringify({ account, otherAccount, party, otherParty: person, book, merchant, docs }));
