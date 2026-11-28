// Run once per dedicated fresh fixture. All provider calls stay on loopback.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { copyFileSync, existsSync, readFileSync, constants } from 'node:fs';
import { resolve, join } from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';

const [fixturePath, reservePath, lane] = process.argv.slice(2);
assert.ok(['upgrade', 'clean'].includes(lane));
const fixture = resolve(fixturePath);
const project = 'veni_c21_' + lane;
const origin = 'http://127.0.0.1:' + (lane === 'upgrade' ? '58121' : '58221');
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
  return { id: uuid(u.id), token: sign.access_token, refresh: sign.refresh_token };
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
const version = '20261128035823';
const filename = version + '_commercial_billing_authority.sql';
assert.equal(
  db('select count(*) from supabase_migrations.schema_migrations'),
  lane === 'upgrade' ? '17' : '18',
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
if (lane === 'upgrade') {
  copyFileSync(
    fileURLToPath(new URL('../../supabase/migrations/' + filename, import.meta.url)),
    join(fixture, 'supabase/migrations', filename),
    constants.COPYFILE_EXCL,
  );
  cli('migration', 'up', '--local');
}
assert.equal(db('select count(*) from supabase_migrations.schema_migrations'), '18');
assert.equal(db('select id from auth.sessions order by id'), held);
assert.equal(db("select pg_get_functiondef('veni_account_routing.access_token(jsonb)'::regprocedure)"), hook);
assert.equal(
  (await ok(await auth('/auth/v1/user', { headers: bearer(owner.token) }), 'held session')).id,
  owner.id,
);
assert.equal(await ok(await rpc('reserve_current_reserve_user', {}, reserveToken), 'held Reserve'), owner.id);
pass(
  lane + ' installation; six direct and two delegated sessions retained; existing hook definition identical',
);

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
pass(
  '05 one verified Performance environment and one Reserve business; shared member does not extend sponsorship to school B',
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
const race = await Promise.all([
  change(owner, revision, 'transfer', bursar.party),
  change(owner, revision, 'transfer', replacement.party),
]);
assert.equal(race.filter((r) => r.ok).length, 1);
const winner = race[0].ok ? bursar : replacement;
revision = await ok(
  race.find((r) => r.ok),
  'winning transfer',
);
assert.equal((await list(winner, A.account))[0].billing_role, 'owner');
assert.equal((await list(owner, A.account)).length, 0);
assert.equal((await list(winner, A.account))[0].customer_id, customer);
assert.equal(sponsored(), '1');
pass(
  '06/08 two competing transfers, one commit, one rejection; original owner denied and contract and sponsorship preserved',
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
db(
  'select veni_billing.recover_owner(' +
    literal(A.account) +
    ',' +
    revision +
    ',' +
    literal(other.id) +
    ',' +
    literal(randomUUID()) +
    ')',
);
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
pass('revoked direct session refused with its original, unexpired access token');
pass('private tables under RLS and no client schema access, table ACLs or recovery execution');
