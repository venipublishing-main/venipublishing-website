// Run once per dedicated fresh fixture. All provider calls stay on loopback.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { copyFileSync, existsSync, readFileSync, constants } from 'node:fs';
import { resolve, join } from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';

const [fixturePath, reservePath, lane, milestone = 'c21'] = process.argv.slice(2);
assert.ok(['upgrade', 'clean'].includes(lane));
const fixture = resolve(fixturePath);
assert.ok(['c21', 'c22', 'c23', 'c24', 'c25'].includes(milestone));
const payments = ['c24','c25'].includes(milestone);
if (payments) assert.equal(lane,'clean');
const finance = payments || milestone === 'c23';
const orders = finance || milestone === 'c22';
const finalEntries = milestone === 'c25' ? 23 : payments ? 22 : finance ? 21 : orders ? 20 : 19;
const project = (finance ? 'veni_c23_' : orders ? 'veni_c22r_' : 'veni_c21r_') + lane;
const ports = finance
  ? { upgrade: 58921, clean: 59021 }
  : orders
    ? { upgrade: 58721, clean: 58821 }
    : { upgrade: 58321, clean: 58421 };
const origin = 'http://127.0.0.1:' + ports[lane];
const config = readFileSync(join(fixture, 'supabase/config.toml'), 'utf8');
assert.ok(config.split(/\r?\n/).includes('project_id = "' + project + '"'));
assert.ok(!existsSync(join(fixture, 'supabase/.temp/project-ref')));
assert.ok(!process.env.DOCKER_HOST && !process.env.DOCKER_CONTEXT);
const run = (bin, args, input) =>
  execFileSync(bin, args, { input, encoding: 'utf8', stdio: ['pipe', 'pipe', 'pipe'] }).trim();
assert.match(
  run('docker', ['context', 'inspect', '--format', '{{.Endpoints.docker.Host}}']),
  /^(npipe:\/\/\/\/\.\/pipe\/|unix:\/\/\/)/,
);
const publications = JSON.parse(
  run('docker', ['inspect', 'supabase_kong_' + project, '--format', '{{json .NetworkSettings.Ports}}']),
);
assert.deepEqual(publications['8000/tcp'], [{ HostIp: '127.0.0.1', HostPort: new URL(origin).port }]);
const db = (q) =>
  run(
    'docker',
    ['exec', '-i', 'supabase_db_' + project, 'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres'],
    q,
  );
const cli = (...args) =>
  run(process.execPath, [
    join(resolve(reservePath), 'node_modules/supabase/dist/supabase.js'),
    ...args,
    '--workdir',
    fixture,
  ]);
const state = JSON.parse(cli('status', '-o', 'json'));
assert.equal(state.API_URL, origin);
const auth = (path, init = {}) => {
  const url = new URL(path, origin);
  assert.equal(url.origin, origin);
  return fetch(url, {
    ...init,
    redirect: 'manual',
    headers: { apikey: state.PUBLISHABLE_KEY, ...init.headers },
  });
};
const bearer = (token) => ({ Authorization: 'Bearer ' + token });
const admin = { apikey: state.SERVICE_ROLE_KEY, ...bearer(state.SERVICE_ROLE_KEY) };
const post = (path, body, headers) =>
  auth(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...headers },
    body: JSON.stringify(body),
  });
const ok = async (res, label) => {
  if (!res.ok) {
    const error = await res.json();
    throw Error(label + ' HTTP ' + res.status + ' ' + (error.code || error.error_code || ''));
  }
  return res.json();
};
const rpc = (name, body, token) => post('/rest/v1/rpc/' + name, body, bearer(token));
const denied = async (res) =>
  assert.ok([401, 403].includes(res.status), 'expected denial, got ' + res.status);
const uuid = (value) => {
  assert.match(value, /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/);
  return value;
};
const literal = (value) => "'" + uuid(value) + "'";
const pass = (s) => console.log('PASS ' + s);
const { authorizeClient } = await import(pathToFileURL(resolve(reservePath, 'local/onboarding-oauth.mjs')));
async function identity() {
  const email = randomUUID() + '@example.invalid',
    password = randomUUID() + 'aA1!';
  const u = await ok(
    await post('/auth/v1/admin/users', { email, password, email_confirm: true }, admin),
    'create synthetic identity',
  );
  const sign = await ok(
    await post('/auth/v1/token?grant_type=password', { email, password }),
    'password sign-in',
  );
  return {
    id: uuid(u.id),
    token: sign.access_token,
    refresh: sign.refresh_token,
    async signInAgain() {
      const next = await ok(
        await post('/auth/v1/token?grant_type=password', { email, password }),
        'fresh password sign-in',
      );
      this.token = next.access_token;
      this.refresh = next.refresh_token;
    },
  };
}
async function delegated(product, person) {
  const callback = origin + '/synthetic/' + product;
  const client = await ok(
    await post(
      '/auth/v1/admin/oauth/clients',
      {
        client_name: 'Synthetic ' + product,
        client_type: 'confidential',
        token_endpoint_auth_method: 'client_secret_basic',
        redirect_uris: [callback],
      },
      admin,
    ),
    'client',
  );
  const cid = literal(client.client_id);
  const role = product === 'performance' ? 'performance_api' : 'authenticated';
  db(
    'begin; insert into ' +
      product +
      '_internal.oauth_clients values (' +
      cid +
      '); insert into veni_account_routing.oauth_clients values (' +
      cid +
      ",'" +
      role +
      "'); commit;",
  );
  const ticket = await authorizeClient({ auth, ok, client, token: person.token, callback });
  assert.equal(ticket.claims.role, role);
  assert.equal(ticket.claims.sub, person.id);
  return ticket.access;
}
const filename = orders
  ? '20261128094610_commercial_catalogue_orders.sql'
  : '20261128073142_commercial_verified_transfer.sql';
assert.equal(
  db('select count(*) from supabase_migrations.schema_migrations'),
  String(lane === 'upgrade' ? finalEntries - 1 : finalEntries),
);
assert.equal(db('select count(*) from auth.users'), '0');
const owner = await identity(),
  bursar = await identity(),
  coach = await identity(),
  other = await identity(),
  viewer = await identity(),
  replacement = await identity();
const reserveToken = await delegated('reserve', owner);
const performanceToken = await delegated('performance', owner);
const held = db('select id from auth.sessions order by id');
assert.equal(held.split(/\s+/).length, 8);
const hook = db("select pg_get_functiondef('veni_account_routing.access_token(jsonb)'::regprocedure)");
const cards = await ok(
  await auth('/rest/v1/arcana_cards?select=id', { headers: bearer(owner.token) }),
  'catalogue',
);
assert.equal(cards.length, 6);
const reading = uuid(
  await ok(
    await rpc(
      'save_arcana_single_card_reading',
      { p_card_id: cards[0].id, p_question: 'Synthetic question', p_note: 'Synthetic note' },
      owner.token,
    ),
    'Arcana',
  ),
);
for (const [table, column] of [
  ['arcana_readings', 'id'],
  ['arcana_reading_cards', 'reading_id'],
  ['arcana_journal_entries', 'reading_id'],
]) {
  for (const [token, count] of [
    [owner.token, 1],
    [other.token, 0],
    [reserveToken, 0],
  ]) {
    const rows = await ok(
      await auth('/rest/v1/' + table + '?' + column + '=eq.' + reading, { headers: bearer(token) }),
      'private Arcana rows',
    );
    assert.equal(rows.length, count);
  }
}
pass(
  '13 direct owner, unrelated person and same-person delegate Arcana private reading, card and journal boundaries',
);
const supplier = uuid(
  db(
    "insert into veni_billing.supplier(legal_name,jurisdiction) values ('Synthetic Veni','ZA') returning id",
  ),
);
const open = (t) => rpc('commercial_open_personal', { p_supplier: supplier }, t);
const list = async (u, id) => ok(await rpc('commercial_accounts', { p_account: id }, u.token), 'scoped read');
const createResults = await Promise.all(
  Array.from({ length: 8 }, async () => ok(await open(owner.token), 'personal open')),
);
assert.equal(new Set(createResults).size, 1);
const personal = uuid(createResults[0]);
assert.equal(
  db('select count(*) from veni_billing.authority_event where account_id=' + literal(personal)),
  '1',
);
pass('01 eight concurrent creates produced one personal account and one opening event');
for (const u of [bursar, coach, other, viewer, replacement]) {
  u.party = uuid(db('select veni_billing.ensure_person(' + literal(u.id) + ')'));
}
db(
  'insert into public.entitlements(user_id,product_id) select ' +
    literal(viewer.id) +
    ",id from public.products where slug='veni-performance'",
);
const organiserToken = await delegated('performance', viewer);
async function school(principal) {
  const org = uuid(
    db('insert into veni_account_entitlements.organizations values(gen_random_uuid()) returning id'),
  );
  const account = uuid(
    db(
      'select veni_billing.open_organisation(' +
        [supplier, org, principal.id, randomUUID()].map(literal).join(',') +
        ')',
    ),
  );
  const env = uuid(
    await ok(
      await rpc(
        'performance_create_organization',
        { p_name: 'Synthetic school', p_kind: 'School' },
        organiserToken,
      ),
      'product organisation',
    ),
  );
  const sport = uuid(
    db(
      'insert into performance.sports(organization_id,name) values(' +
        literal(env) +
        ",'Test sport') returning id",
    ),
  );
  const squad = uuid(
    db(
      'insert into performance.squads(organization_id,sport_id,name,season_label) values(' +
        literal(env) +
        ',' +
        literal(sport) +
        ",'Test squad','Test season') returning id",
    ),
  );
  db(
    'insert into performance.organization_users(organization_id,user_id) values(' +
      literal(env) +
      ',' +
      literal(coach.id) +
      ')',
  );
  db(
    'insert into performance.role_assignments(organization_id,user_id,sport_id,squad_id,role) values(' +
      [env, coach.id, sport, squad].map(literal).join(',') +
      ",'coach')",
  );
  return { org, account, env };
}
const A = await school(owner),
  B = await school(other);
assert.equal((await list(other, A.account)).length, 0);
assert.equal((await list(owner, B.account)).length, 0);
assert.equal((await list(owner, A.account))[0].billing_role, 'owner');
pass('02 unrelated organisational accounts return empty scoped reads in both directions');
const args = (account, revision, action, person, ends = null) => ({
  p_account: account,
  p_revision: revision,
  p_action: action,
  p_person: person,
  p_ends_at: ends,
});
const change = (u, rev, act, person, ends = null) =>
  rpc('commercial_change_authority', args(A.account, rev, act, person, ends), u.token);
const reference = (u, rev, value) =>
  rpc('commercial_update_reference', { p_account: A.account, p_revision: rev, p_reference: value }, u.token);
let revision = await ok(await change(owner, 1, 'manager', bursar.party), 'appoint manager');
revision = await ok(await reference(bursar, revision, 'Synthetic accounts office'), 'manager reference');
const billingState = () =>
  db(
    'select jsonb_agg(jsonb_build_array(id,owner_id,customer_id,revision,billing_reference) order by id) from veni_billing.account',
  );
const originalState = billingState();
const originalEvents = db('select count(*) from veni_billing.authority_event');
function applyMigration(name) {
  copyFileSync(
    fileURLToPath(new URL('../../supabase/migrations/' + name, import.meta.url)),
    join(fixture, 'supabase/migrations', name),
    constants.COPYFILE_EXCL,
  );
  cli('migration', 'up', '--local');
}
if (lane === 'upgrade' && !finance) applyMigration(filename);
assert.equal(
  db('select count(*) from supabase_migrations.schema_migrations'),
  String(finance && lane === 'upgrade' ? 20 : finalEntries),
);
assert.ok(
  held.split(/\s+/).every((id) => db('select count(*) from auth.sessions where id=' + literal(id)) === '1'),
);
assert.equal(db("select pg_get_functiondef('veni_account_routing.access_token(jsonb)'::regprocedure)"), hook);
assert.equal(
  (await ok(await auth('/auth/v1/user', { headers: bearer(owner.token) }), 'held session')).id,
  owner.id,
);
assert.equal(await ok(await rpc('reserve_current_reserve_user', {}, reserveToken), 'held Reserve'), owner.id);
pass(
  lane + ' installation; six direct and two delegated sessions retained; existing hook definition identical',
);

assert.equal(billingState(), originalState);
assert.equal(db('select count(*) from veni_billing.authority_event'), originalEvents);
pass('pre-existing accounts, owners, manager, references, revisions and audit count preserved');
await denied(await change(bursar, revision, 'manager', coach.party));
await denied(await rpc('performance_workspace', {}, bursar.token));
db(
  'insert into performance.athletes(organization_id,display_name) values(' +
    literal(A.env) +
    ",'Synthetic athlete')",
);
assert.equal(
  db(
    "select has_table_privilege('authenticated','performance.athletes','select') and has_schema_privilege('authenticated','performance','usage')",
  ),
  'f',
);
assert.equal(
  db('select count(*) from performance.organization_users where user_id=' + literal(bursar.id)),
  '0',
);
pass(
  '03 bursar can update billing reference; authority administration, Performance workspace and athlete table denied',
);
await denied(await reference(coach, revision, 'Denied'));
assert.equal((await list(coach, A.account)).length, 0);
pass('04 operational authority at both schools confers zero billing authority');
const roleCount = () => db('select count(*) from performance.role_assignments');
// Establish both spare operational targets before taking the no-grants baseline.
const raceTargets = [];
if (orders) {
  for (const name of ['Original scope fixture', 'Replacement scope fixture']) {
    raceTargets.push(
      uuid(
        await ok(
          await rpc('performance_create_organization', { p_name: name, p_kind: 'School' }, organiserToken),
          'provision Performance target',
        ),
      ),
    );
  }
}
const oldRoles = roleCount();
const customer = uuid((await list(owner, A.account))[0].customer_id);
const envRow = uuid(
  db(
    'insert into veni_billing.environment(account_id,customer_id,organisation_id,performance_org,verification) values(' +
      [A.account, customer, A.org, A.env, randomUUID()].map(literal).join(',') +
      ') returning id',
  ),
);
const sponsored = (environment = envRow) =>
  db(
    'select count(*) from veni_billing.sponsored_user where environment_id=' +
      literal(environment) +
      ' and user_id=' +
      literal(coach.id),
  );
assert.equal(sponsored(), '1');
assert.equal(
  db('select count(*) from veni_billing.environment where performance_org=' + literal(B.env)),
  '0',
);
db('update veni_billing.environment set active=false where id=' + literal(envRow));
assert.equal(sponsored(), '0');
db('update veni_billing.environment set active=true where id=' + literal(envRow));
const reserveCoach = await delegated('reserve', coach);
const setup = await ok(
  await rpc('reserve_bootstrap_setup_tenant', { request_key: randomUUID() }, reserveCoach),
  'Reserve setup',
);
const business = uuid(setup.tenant_id);
db(
  'insert into veni_account_entitlements.reserve_businesses values(' +
    literal(business) +
    ',' +
    literal(A.org) +
    ')',
);
db(
  'insert into veni_billing.environment(account_id,customer_id,organisation_id,reserve_business,verification) values(' +
    [A.account, customer, A.org, business, randomUUID()].map(literal).join(',') +
    ')',
);
const practiceBinding = uuid(
  db('select id from veni_billing.environment where reserve_business=' + literal(business)),
);
assert.equal(sponsored(practiceBinding), '0');
db(
  "begin isolation level serializable; update reserve.tenants set status='ACTIVE' where id=" +
    literal(business) +
    '; commit;',
);
assert.equal(sponsored(practiceBinding), '1');
async function banCoach(duration) {
  const result = await auth('/auth/v1/admin/users/' + coach.id, {
    method: 'PUT',
    headers: { ...admin, 'Content-Type': 'application/json' },
    body: JSON.stringify({ ban_duration: duration }),
  });
  assert.ok(result.ok, 'update synthetic user status');
}
await banCoach('1h');
assert.equal(sponsored(), '0');
assert.equal(sponsored(practiceBinding), '0');
await banCoach('none');
assert.equal(sponsored(), '1');
assert.equal(sponsored(practiceBinding), '1');
const bCustomer = uuid((await list(other, B.account))[0].customer_id);
assert.throws(() =>
  db(
    'insert into veni_billing.environment(account_id,customer_id,organisation_id,reserve_business,verification) values(' +
      [B.account, bCustomer, B.org, business, randomUUID()].map(literal).join(',') +
      ')',
  ),
);
const secondBinding = uuid(
  db(
    'insert into veni_billing.environment(account_id,customer_id,organisation_id,performance_org,verification) values(' +
      [B.account, bCustomer, B.org, B.env, randomUUID()].map(literal).join(',') +
      ') returning id',
  ),
);
for (const [id, expected] of [
  [envRow, A.account],
  [secondBinding, B.account],
]) {
  assert.equal(
    db(
      'select account_id from veni_billing.sponsored_user where environment_id=' +
        literal(id) +
        ' and user_id=' +
        literal(coach.id),
    ),
    expected,
  );
}
assert.equal(sponsored(secondBinding), '1');
db(
  "update performance.organization_users set status='suspended' where organization_id=" +
    literal(A.env) +
    ' and user_id=' +
    literal(coach.id),
);
assert.equal(sponsored(), '0');
assert.equal(sponsored(secondBinding), '1');
db(
  "update performance.organization_users set status='active' where organization_id=" +
    literal(A.env) +
    ' and user_id=' +
    literal(coach.id),
);
const coachRole = db(
  'select id from performance.role_assignments where organization_id=' +
    literal(B.env) +
    ' and user_id=' +
    literal(coach.id),
);
const removed = db(
  'delete from performance.role_assignments where id=' +
    literal(coachRole) +
    ' returning row_to_json(role_assignments)',
);
assert.equal(sponsored(), '1');
assert.equal(sponsored(secondBinding), '0');
db(
  "insert into performance.role_assignments select * from json_populate_record(null::performance.role_assignments,'" +
    removed +
    "')",
);
assert.equal(sponsored(secondBinding), '1');
pass(
  'R03 two separately bound schools: membership suspension in A and role removal in B affected only the corresponding environment',
);

revision = await ok(await change(owner, revision, 'viewer', viewer.party), 'viewer appointment');
assert.equal((await list(viewer, A.account))[0].billing_role, 'viewer');
await denied(await reference(viewer, revision, 'Denied'));
revision = await ok(await change(owner, revision, 'revoke', viewer.party), 'revoke');
assert.equal((await list(viewer, A.account)).length, 0);
await denied(await reference(viewer, revision, 'Denied'));
const nearExpiry = db("select clock_timestamp()+interval '2 seconds'");
revision = await ok(await change(owner, revision, 'viewer', viewer.party, nearExpiry), 'time-limited viewer');
assert.equal((await list(viewer, A.account))[0].billing_role, 'viewer');
// Wait on the fixture's database clock for the bound viewer grant to expire.
db(
  'select pg_sleep(greatest(0,extract(epoch from (ends_at-clock_timestamp())))) from veni_billing.actor_grant where account_id=' +
    literal(A.account) +
    ' and person_id=' +
    literal(viewer.party),
);
assert.equal((await list(viewer, A.account)).length, 0);
pass('07 revoked viewer denied using the same live token; unrevoked viewer was read-only');
owner.party = uuid(db('select owner_id from veni_billing.account where id=' + literal(A.account)));
let orderChecks;
let financeChecks;
if (orders) {
  const { checkOrders } = await import('./commercial-orders.mjs');
  orderChecks = await checkOrders({
    raceTargets,
    project,
    db,
    rpc,
    ok,
    denied,
    pass,
    owner,
    bursar,
    other,
    coach,
    viewer,
    A,
    B,
    personal,
    supplier,
    envRow,
    secondBinding,
    practiceBinding,
    reserveToken,
    performanceToken,
    literal,
  });
  if (finance) {
    const { checkFinance } = await import('./commercial-finance.mjs');
    financeChecks = await checkFinance({
      project,
      db,
      rpc,
      ok,
      pass,
      owner,
      bursar,
      other,
      coach,
      A,
      envRow,
      personal,
      supplier,
      reserveToken,
      performanceToken,
      literal,
      expectedEntries: finalEntries,
      upgrade:
        lane === 'upgrade' ? () => applyMigration('20261128131026_commercial_financial_journal.sql') : null,
    });
  }
  // Start the independent transfer checks with genuine fresh consent sessions after the order races.
  await owner.signInAgain();
  await replacement.signInAgain();
}
function attest(
  target,
  {
    from = owner.party,
    purpose = 'transfer',
    ttl = 3600,
    rev = revision,
    account = A.account,
    org = A.org,
    party = customer,
  } = {},
) {
  const id = randomUUID();
  const values =
    [id, account, party, org].map(literal).join(',') +
    ',' +
    Number(rev) +
    ",'" +
    purpose +
    "'," +
    [from, target.party, target.id, viewer.party].map(literal).join(',') +
    ',sha256(convert_to(' +
    literal(id) +
    "::text,'UTF8')),clock_timestamp()+make_interval(secs=>" +
    Number(ttl) +
    ')';
  // A separate offline SQL principal attests the synthetic mandate. No verifier credential is given to a client.
  run(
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
    'begin; set local role veni_mandate_verifier; insert into veni_billing.transfer_mandate(id,account_id,customer_id,organisation_id,revision,purpose,outgoing,recipient,recipient_login,reviewer,evidence_sha256,expires_at) values(' +
      values +
      '); commit;',
  );
  return id;
}
const propose = (u, mandate, account = A.account, rev = revision) =>
  rpc('commercial_propose_transfer', { p_account: account, p_revision: rev, p_mandate: mandate }, u.token);
const decide = (u, id, action, account = A.account) =>
  rpc('commercial_resolve_transfer', { p_account: account, p_proposal: id, p_decision: action }, u.token);
const settle = async (u, id, action) => ok(await decide(u, id, action), 'resolve ' + action);
const validProposal = async (id) => assert.equal(await ok(await propose(owner, id), 'owner proposal'), id);
const recover = (u, proof) =>
  db(
    'select veni_billing.recover_owner(' +
      literal(A.account) +
      ',' +
      revision +
      ',' +
      literal(u.id) +
      ',' +
      literal(proof) +
      ')',
  );
const stateOfRoles = () =>
  db(
    "select md5(coalesce((select string_agg(to_jsonb(r)::text,'' order by id) from performance.role_assignments r),'')||coalesce((select string_agg(to_jsonb(m)::text,'' order by organization_id,user_id) from performance.organization_users m),''))",
  );
const initialRoles = stateOfRoles();
assert.equal((await change(owner, revision, 'transfer', replacement.party)).ok, false);
assert.equal((await propose(owner, randomUUID())).ok, false);
const recoveryWhileLinked = attest(other, { purpose: 'detached_recovery' });
assert.throws(() => recover(other, recoveryWhileLinked));
const mandate = attest(replacement);
await denied(await propose(other, mandate));
assert.equal((await propose(owner, mandate, personal, 1)).ok, false);
await denied(await propose(owner, mandate, B.account));
for (const token of [reserveToken, performanceToken]) {
  await denied(await propose({ token }, mandate));
}
await validProposal(mandate);
await validProposal(mandate); // same pending proposal, same receipt
assert.equal((await list(replacement, A.account)).length, 0);
assert.equal((await list(owner, A.account))[0].revision, revision);
await denied(await decide(owner, mandate, 'accept'));
await denied(await decide(other, mandate, 'accept'));
await denied(await decide(replacement, mandate, 'accept', B.account));
await denied(await decide(replacement, mandate, 'cancel'));
for (const token of [await delegated('reserve', replacement), await delegated('performance', replacement)]) {
  await denied(await decide({ token }, mandate, 'accept'));
}
assert.equal((await settle(owner, mandate, 'cancel')).outcome, 'cancelled');
assert.equal((await decide(replacement, mandate, 'accept')).ok, false);
const rejected = attest(replacement);
await validProposal(rejected);
assert.equal((await settle(replacement, rejected, 'reject')).outcome, 'rejected');
assert.equal((await propose(owner, rejected)).ok, false);
const expiring = attest(replacement, { ttl: 3 });
await validProposal(expiring);
db(
  'select pg_sleep(greatest(0,extract(epoch from expires_at-clock_timestamp()))) from veni_billing.transfer_mandate where id=' +
    literal(expiring),
);
assert.equal((await settle(replacement, expiring, 'accept')).outcome, 'expired');
const stale = attest(replacement);
await validProposal(stale);
revision = await ok(
  await reference(bursar, revision, 'Synthetic updated mandate context'),
  'advance revision',
);
assert.equal((await settle(replacement, stale, 'accept')).outcome, 'stale');
assert.equal((await list(replacement, A.account)).length, 0);
const gone = await identity();
gone.party = uuid(db('select veni_billing.ensure_person(' + literal(gone.id) + ')'));
const unavailable = attest(gone);
await validProposal(unavailable);
assert.ok((await auth('/auth/v1/admin/users/' + gone.id, { method: 'DELETE', headers: admin })).ok);
await denied(await decide(gone, unavailable, 'accept'));
assert.equal((await settle(owner, unavailable, 'expire')).outcome, 'unavailable');
const ban = (u, duration) =>
  auth('/auth/v1/admin/users/' + u.id, {
    method: 'PUT',
    headers: { ...admin, 'Content-Type': 'application/json' },
    body: JSON.stringify({ ban_duration: duration }),
  });
const blocked = attest(replacement);
await validProposal(blocked);
assert.ok((await ban(replacement, '1h')).ok);
await denied(await decide(replacement, blocked, 'accept'));
assert.equal((await settle(owner, blocked, 'expire')).outcome, 'unavailable');
assert.ok((await ban(replacement, 'none')).ok);
await replacement.signInAgain();
const blockedOwner = attest(replacement);
await validProposal(blockedOwner);
assert.ok((await ban(owner, '1h')).ok);
assert.throws(() => recover(other, attest(other, { purpose: 'detached_recovery' })));
assert.equal((await settle(replacement, blockedOwner, 'accept')).outcome, 'unavailable');
assert.ok((await ban(owner, 'none')).ok);
await owner.signInAgain();
pass(
  'R01/R02 old direct-transfer path denied; missing and wrong mandate, parties, account and delegated sessions denied; cancel, reject, expiry, stale revision and unavailable parties closed without changing ownership; linked/banned recovery denied',
);

const contenders = [attest(replacement), attest(replacement)];
const proposals = await Promise.all(contenders.map((id) => propose(owner, id)));
assert.equal(proposals.filter((r) => r.ok).length, 1);
const winningProposal = contenders[proposals.findIndex((r) => r.ok)];
assert.equal((await list(replacement, A.account)).length, 0);
assert.equal(stateOfRoles(), initialRoles);
const originalAuthTime = JSON.parse(Buffer.from(replacement.token.split('.')[1], 'base64url')).amr.find(
  (m) => m.method === 'password',
).timestamp;
const waitMs = Math.max(0, (originalAuthTime + 302) * 1000 - Date.now());
pass(
  'R01 exactly one competing proposal pending; original owner and product roles preserved; waiting for genuine authentication to age',
);
await new Promise((resolve) => setTimeout(resolve, waitMs));
await denied(await decide(replacement, winningProposal, 'accept'));
await replacement.signInAgain();
const winner = replacement;
const eventsBefore = Number(
  db(
    'select count(*) from veni_billing.authority_event where account_id=' +
      literal(A.account) +
      " and action='transfer'",
  ),
);
// A failure after owner mutation rolls back the entire acceptance, including the pending slot.
db(
  "create function veni_billing.fixture_fail_outcome() returns trigger language plpgsql as $$begin raise exception 'synthetic late failure'; end$$; create trigger fixture_fail before insert on veni_billing.transfer_outcome for each row execute function veni_billing.fixture_fail_outcome()",
);
try {
  assert.equal((await decide(winner, winningProposal, 'accept')).ok, false);
} finally {
  db(
    'drop trigger fixture_fail on veni_billing.transfer_outcome; drop function veni_billing.fixture_fail_outcome()',
  );
}
assert.equal((await list(owner, A.account))[0].revision, revision);
assert.equal((await list(winner, A.account)).length, 0);
const results = await Promise.all([
  settle(winner, winningProposal, 'accept'),
  settle(winner, winningProposal, 'accept'),
]);
assert.equal(results[0].outcome, 'accepted');
assert.deepEqual(results[0], results[1]);
assert.deepEqual(await settle(winner, winningProposal, 'accept'), results[0]); // lost-response retry
assert.equal(results[0].revision, revision + 1);
revision = results[0].revision;
assert.equal(
  Number(
    db(
      'select count(*) from veni_billing.authority_event where account_id=' +
        literal(A.account) +
        " and action='transfer'",
    ),
  ),
  eventsBefore + 1,
);
assert.equal(
  db('select count(*) from veni_billing.transfer_outcome where mandate_id=' + literal(winningProposal)),
  '1',
);
assert.equal((await list(owner, A.account)).length, 0);
assert.equal((await list(winner, A.account))[0].customer_id, customer);
assert.equal(stateOfRoles(), initialRoles);
assert.equal(
  db('select count(*) from performance.organization_users where user_id=' + literal(winner.id)),
  '0',
);
assert.equal(sponsored(), '1');
assert.equal(sponsored(secondBinding), '1');
for (const t of ['transfer_mandate', 'transfer_proposal', 'transfer_outcome']) {
  assert.throws(() => db('delete from veni_billing.' + t));
  assert.throws(() => db('truncate veni_billing.' + t + ' cascade'));
}
pass(
  'R01/R03 genuine aged direct token denied, fresh exact recipient accepted; concurrent acceptance and lost-response retry returned identical receipt; one owner revision, one immutable outcome, no product membership or role created',
);

const previous = uuid(db('select customer_id from veni_billing.account where id=' + literal(personal)));
for (const person of [viewer, other]) {
  db(
    'insert into veni_billing.dependent_beneficiary(account_id,person_id,verification) values(' +
      [personal, person.party, randomUUID()].map(literal).join(',') +
      ')',
  );
}
assert.equal(
  db('select count(*) from veni_billing.dependent_beneficiary where account_id=' + literal(personal)),
  '2',
);
assert.equal(roleCount(), oldRoles);
assert.equal(db('select count(*) from public.entitlements'), '1');
assert.equal((await list(viewer, personal)).length, 0);
pass('09 two typed dependent beneficiaries; no extra billing authority, product roles or entitlement grants');
for (const token of [reserveToken, performanceToken]) {
  await denied(await open(token));
  await denied(await rpc('commercial_accounts', { p_account: personal }, token));
  await denied(await rpc('commercial_change_authority', args(personal, 1, 'manager', viewer.party), token));
  await denied(
    await rpc(
      'commercial_update_reference',
      { p_account: personal, p_revision: 1, p_reference: 'Denied' },
      token,
    ),
  );
}
await denied(await post('/rest/v1/rpc/commercial_accounts', {}));
await denied(await post('/rest/v1/rpc/commercial_accounts', {}, admin));
pass('10 both genuine delegated product sessions denied on all four RPCs; anonymous and service role denied');
const hist = () =>
  db('select count(*) from veni_billing.authority_event where account_id=' + literal(A.account));
const before = hist();
assert.equal((await reference(winner, revision, 'x'.repeat(81))).ok, false);
assert.equal((await change(winner, revision - 1, 'manager', viewer.party)).ok, false);
assert.equal((await change(winner, revision, 'manager', viewer.party, '2001-01-01T00:00:00Z')).ok, false);
assert.equal(hist(), before);
assert.equal((await list(winner, A.account))[0].revision, revision);
assert.throws(() => db('truncate veni_billing.authority_event'));
assert.throws(() => db('delete from veni_billing.authority_event where account_id=' + literal(A.account)));
// Force a late failure after the role write. Both data and event must roll back.
db(
  "create function veni_billing.fixture_reject_event() returns trigger language plpgsql as $$ begin raise exception 'synthetic late failure'; end $$; create trigger fixture_reject before insert on veni_billing.authority_event for each row execute function veni_billing.fixture_reject_event()",
);
try {
  assert.equal((await change(winner, revision, 'manager', viewer.party)).ok, false);
} finally {
  db(
    'drop trigger fixture_reject on veni_billing.authority_event; drop function veni_billing.fixture_reject_event()',
  );
}
assert.equal((await list(viewer, A.account)).length, 0);
assert.equal((await list(winner, A.account))[0].revision, revision);
assert.equal(hist(), before);
pass('12 invalid and stale operations preserved account revision and immutable history');
const personalHistory = db(
  'select count(*) from veni_billing.authority_event where account_id=' + literal(personal),
);
assert.ok((await auth('/auth/v1/admin/users/' + owner.id, { method: 'DELETE', headers: admin })).ok);
assert.equal(db('select login_id is null from veni_billing.party where id=' + literal(previous)), 't');
assert.equal(db('select owner_id=customer_id from veni_billing.account where id=' + literal(personal)), 't');
assert.equal(
  db('select count(*) from veni_billing.authority_event where account_id=' + literal(personal)),
  personalHistory,
);
await denied(await rpc('commercial_accounts', { p_account: personal }, owner.token));
assert.ok((await auth('/auth/v1/admin/users/' + winner.id, { method: 'DELETE', headers: admin })).ok);
assert.throws(() => recover(other, randomUUID()));
const recovery = attest(other, { purpose: 'detached_recovery', from: winner.party });
assert.throws(() => recover(bursar, recovery));
recover(other, recovery);
await other.signInAgain();
assert.equal((await list(other, A.account)).length, 0);
assert.equal((await settle(other, recovery, 'accept')).outcome, 'accepted');
assert.equal((await list(other, A.account))[0].billing_role, 'owner');
pass(
  '11 Auth deletion detached the login, retained personal and organisation identities/history, and audited verified owner recovery',
);
assert.equal(
  db(
    "select bool_and(relrowsecurity) from pg_class where relnamespace='veni_billing'::regnamespace and relkind='r'",
  ),
  't',
);
assert.equal(
  db(
    "select bool_or(has_schema_privilege(r,'veni_billing','usage') or has_table_privilege(r,'veni_billing.account','truncate,select,update') or has_function_privilege(r,'veni_billing.recover_owner(uuid,bigint,uuid,uuid)','execute')) from unnest(array['anon','authenticated','performance_api','service_role']) r",
  ),
  'f',
);
assert.equal(
  (await auth('/auth/v1/logout?scope=local', { method: 'POST', headers: bearer(other.token) })).status,
  204,
);
await denied(await rpc('commercial_accounts', { p_account: A.account }, other.token));
if (orders) await orderChecks.afterDeletionAndLogout();
if (finance) await financeChecks.afterDeletion();
pass('revoked direct session refused with its original, unexpired access token');
pass('private tables under RLS and no client schema access, table ACLs or recovery execution');
