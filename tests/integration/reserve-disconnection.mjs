// Run from the Website checkout with an isolated, migrated real-auth-stack.
// node tests/integration/reserve-disconnection.mjs <stack> <Reserve checkout> <npm toolchain>
// Toolchain dependencies: playwright and @supabase/supabase-js@2.119.0.
import assert from 'node:assert/strict';
import { checkExplorer, signInFromHub } from './website-navigation.mjs';
import { execFileSync, spawn } from 'node:child_process';
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { existsSync, readFileSync, unlinkSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { resolve, sep } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const [stack, reserve, tools] = process.argv.slice(2);
const website = process.cwd();
const provider = 'http://127.0.0.1:56321';
const worker = 'http://127.0.0.1:5193';
const site = 'http://127.0.0.1:3000';
const callback = worker + '/auth/veni/callback';
const packages = createRequire(resolve(tools, 'package.json'));
const { chromium } = packages('playwright');
const sdk = resolve(tools, 'node_modules/@supabase/supabase-js');
assert.equal(JSON.parse(readFileSync(resolve(sdk, 'package.json'))).version, '2.119.0');
assert.match(readFileSync(resolve(stack, 'supabase/config.toml'), 'utf8'), /^project_id = "veni_disconnect_1118"$/m);
const cli = resolve(reserve, 'node_modules/supabase/dist/supabase.js');
const state = JSON.parse(execFileSync(process.execPath, [cli, 'status', '--workdir', resolve(stack), '-o', 'json'],
  { stdio: ['ignore', 'pipe', 'ignore'] }));
assert.equal(state.API_URL, provider);
const json = { 'Content-Type': 'application/json' };
const bearer = token => ({ Authorization: 'Bearer ' + token });
function request(origin, path, init = {}) {
  const url = new URL(path, origin);
  assert.equal(url.origin, origin);
  return fetch(url, { ...init, redirect: 'manual', signal: AbortSignal.timeout(20000),
    headers: { ...(origin === provider ? { apikey: state.PUBLISHABLE_KEY } : {}), ...init.headers } });
}
const auth = (path, init) => request(provider, path, init);
const app = (path, init) => request(worker, path, init);
async function payload(response, label) {
  assert.ok(response.ok, label + ' returned HTTP ' + response.status);
  return response.json();
}
function cookie(response, name) {
  const match = response.headers.getSetCookie().find(value => value.startsWith(name + '='));
  assert.ok(match, name + ' cookie missing');
  return match.split(';')[0];
}
const admin = { ...json, apikey: state.SERVICE_ROLE_KEY, ...bearer(state.SERVICE_ROLE_KEY) };
const clients = '/auth/v1/admin/oauth/clients';
const registrations = [];
let approvedClient, performanceClient;
async function register(name, redirectUri = callback) {
  const registration = await payload(await auth(clients, { method: 'POST', headers: admin,
    body: JSON.stringify({ client_name: name, redirect_uris: [redirectUri], client_type: 'confidential',
      token_endpoint_auth_method: 'client_secret_basic' }) }), 'client registration');
  registrations.push(registration.client_id);
  const persisted = await payload(await auth(clients + '/' + registration.client_id, { headers: admin }), 'client readback');
  for (const client of [registration, persisted]) {
    assert.equal(client.client_id, registration.client_id);
    assert.equal(client.client_name, name);
    assert.equal(client.client_type, 'confidential');
    assert.equal(client.token_endpoint_auth_method, 'client_secret_basic');
    assert.deepEqual(client.redirect_uris, [redirectUri]);
  }
  assert.ok(registration.client_secret, 'confidential credential received');
  return registration;
}
// Only the disposable Reserve client can be an operator. Its Account grant
// is managed independently of this local approval row.
function setReserveApproval(id, approved) {
  assert.match(id, /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/);
  const input = approved
    ? "insert into reserve_internal.oauth_clients (client_id) values (:'client_id') returning client_id;"
    : "delete from reserve_internal.oauth_clients where client_id = :'client_id' returning client_id;";
  const changed = execFileSync('docker', ['exec', '-i', 'supabase_db_veni_disconnect_1118',
    'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1', '-v', 'client_id=' + id, '-U', 'postgres'],
    { input, encoding: 'utf8' });
  assert.equal(changed.trim(), id, 'change exactly the local Reserve approval');
  approvedClient = approved ? id : undefined;
}
async function checkAccess(token, label, { direct = false, operator = false } = {}) {
  const rpc = name => auth('/rest/v1/rpc/' + name, {
    method: 'POST', headers: { ...json, ...bearer(token) }, body: '{}',
  }).then(response => payload(response, label + ' ' + name));
  assert.equal(await rpc('veni_account_is_direct_session'), direct, label + ' direct Account access');
  assert.equal(await rpc('reserve_current_reserve_user'), operator ? websiteUser : null, label + ' Reserve access');
}
// Match reserve-account-admission.mjs: evaluate routing once on a genuine
// OAuth session without enabling a hook. Replay the same routed claims even
// if Auth removes the session, so a routing failure cannot pass as revocation.
function fixtureSql(role, input) {
  return execFileSync('docker', ['exec', '-i', 'supabase_db_veni_disconnect_1118',
    'sh', '-c', 'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 "$@"', 'psql',
    '-XqAt', '-U', role, '-d', 'postgres', '-v', 'ON_ERROR_STOP=1', '-v', 'VERBOSITY=verbose'],
    { input, encoding: 'utf8', stdio: ['pipe', 'pipe', 'pipe'] }).trim();
}
function performanceWorkspace(token, clientId) {
  const claims = JSON.parse(Buffer.from(token.split('.')[1], 'base64url'));
  assert.equal(claims.sub, websiteUser);
  assert.equal(claims.client_id, clientId);
  assert.equal(claims.role, 'authenticated', 'Auth hook remains disabled');
  for (const id of [websiteUser, clientId, claims.session_id]) {
    assert.match(id, /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/);
  }
  // The migration already supplies the product. Only enrol this fixture user.
  assert.equal(fixtureSql('postgres', `begin;
    insert into performance_internal.oauth_clients values ('${clientId}');
    insert into veni_account_routing.oauth_clients values ('${clientId}', 'performance_api');
    insert into public.entitlements(user_id, product_id)
      select '${websiteUser}', id from public.products where slug = 'veni-performance' returning user_id;
    commit;`), websiteUser);
  performanceClient = clientId;
  const literal = value => JSON.stringify(value).replaceAll("'", "''");
  const event = literal({ user_id: websiteUser, claims });
  const { claims: routed } = JSON.parse(fixtureSql('supabase_auth_admin', `begin;
    select veni_account_routing.access_token('${event}'); rollback;`));
  assert.deepEqual(routed, { ...claims, role: 'performance_api' });
  const query = `begin; set local role performance_api;
    set local request.jwt.claims = '${literal(routed)}';
    select public.performance_workspace(); rollback;`;
  return () => JSON.parse(fixtureSql('authenticator', query));
}
const varsFile = resolve(reserve, '.dev.vars');
let server, browser, websiteUser, ownsVars = false;
try {
  const version = await payload(await auth('/auth/v1/health'), 'Auth health');
  assert.equal(version.version, 'v2.198.0', 'Match the hosted OAuth logout behavior');
  const primary = await register('Isolated Reserve staging');
  const other = await register('Isolated control application');
  const performance = await register('Veni Performance staging', site + '/performance/callback');
  setReserveApproval(primary.client_id, true);
  const vars = { SUPABASE_URL: provider, SUPABASE_PUBLISHABLE_KEY: state.PUBLISHABLE_KEY,
    VENI_ACCOUNT_MODE: 'shared', VENI_OAUTH_CLIENT_ID: primary.client_id,
    VENI_OAUTH_CLIENT_SECRET: primary.client_secret, VENI_OAUTH_COOKIE_KEY: randomBytes(32).toString('base64url') };
  writeFileSync(varsFile, Object.entries(vars).map(([key, value]) => key + '=' + JSON.stringify(value)).join('\n'),
    { flag: 'wx', mode: 0o600 });
  ownsVars = true;
  server = spawn(process.execPath, [resolve(reserve, 'node_modules/vite/bin/vite.js'),
    '--host', '127.0.0.1', '--port', '5193', '--strictPort'], { cwd: reserve, stdio: 'ignore', windowsHide: true });
  for (let attempt = 0; attempt < 60; ++attempt) {
    assert.equal(server.exitCode, null, 'isolated Worker exited');
    try { if ((await app('/health')).ok) break; } catch { /* Wait for startup. */ }
    await delay(500);
  }
  const credentials = { email: randomUUID() + '@example.invalid', password: randomUUID() + 'aB!' };
  const identity = await payload(await auth('/auth/v1/signup', { method: 'POST', headers: json,
    body: JSON.stringify(credentials) }), 'QA identity');
  websiteUser = identity.user.id;
  const websiteHeaders = { ...json, ...bearer(identity.access_token) };

  async function consent(authorization, registration, fresh, approve = true) {
    const start = await auth(authorization);
    const destination = new URL(start.headers.get('location'));
    assert.equal(destination.origin, site);
    const id = destination.searchParams.get('authorization_id');
    assert.ok(id);
    const endpoint = '/auth/v1/oauth/authorizations/' + encodeURIComponent(id);
    const details = await payload(await auth(endpoint, { headers: websiteHeaders }), 'authorization details');
    assert.equal(!details.redirect_url, fresh, 'unexpected fresh-consent requirement');
    if (details.redirect_url) return details.redirect_url;
    assert.equal(details.client.id, registration.client_id);
    assert.equal(details.redirect_uri, registration.redirect_uris[0]);
    assert.equal(details.scope, 'email');
    if (!approve) return;
    return (await payload(await auth(endpoint + '/consent', { method: 'POST', headers: websiteHeaders,
      body: JSON.stringify({ action: 'approve' }) }), 'consent')).redirect_url;
  }
  async function device(fresh) {
    const login = await app('/login');
    const start = await app(login.headers.get('location'));
    const target = await consent(start.headers.get('location'), primary, fresh);
    const finish = await app(target, { headers: { Cookie: cookie(start, 'vr_transaction') } });
    assert.equal(finish.status, 303, 'Worker OAuth callback');
    assert.equal(finish.headers.get('location'), '/app');
    const headers = { Cookie: cookie(finish, 'vr_session') };
    assert.equal((await app('/app', { headers })).status, 200);
    const workspace = await payload(await app('/api/workspace/session', { headers }), 'workspace');
    assert.ok(workspace.user.id === websiteUser, 'workspace belongs to the isolated identity');
    assert.deepEqual(workspace.tenants, []);
    return headers;
  }
  async function token(registration, fresh, approve = true) {
    const verifier = randomBytes(32).toString('base64url');
    const redirectUri = registration.redirect_uris[0];
    const state = randomUUID();
    const params = new URLSearchParams({ response_type: 'code', client_id: registration.client_id,
      redirect_uri: redirectUri, scope: 'email', state, code_challenge_method: 'S256',
      code_challenge: createHash('sha256').update(verifier).digest('base64url') });
    const target = await consent('/auth/v1/oauth/authorize?' + params, registration, fresh, approve);
    if (!approve) return;
    assert.equal(new URL(target).searchParams.get('state'), state);
    assert.equal(target.split('?')[0], redirectUri);
    const body = new URLSearchParams({ grant_type: 'authorization_code', redirect_uri: redirectUri,
      code: new URL(target).searchParams.get('code'), code_verifier: verifier });
    const basic = Buffer.from(registration.client_id + ':' + registration.client_secret).toString('base64');
    return (await payload(await auth('/auth/v1/oauth/token', { method: 'POST',
      headers: { Authorization: 'Basic ' + basic }, body }), 'code exchange')).access_token;
  }
  const a = await device(true);
  const b = await device(false);
  assert.ok(a.Cookie !== b.Cookie, 'two independent Worker sessions');
  const jwt = await token(primary, false);
  const control = await token(other, true);
  const performanceToken = await token(performance, true);
  assert.equal((await auth('/auth/v1/user', { headers: bearer(performanceToken) })).status, 200);
  async function checkNonOperators() {
    await checkAccess(identity.access_token, 'Website', { direct: true });
    await checkAccess(control, 'Control');
    await checkAccess(performanceToken, 'Performance');
  }
  await checkNonOperators();
  await checkAccess(jwt, 'Reserve', { operator: true });
  const target = '/api/tenants/' + randomUUID() + '/business-settings';
  const settings = () => app(target, { headers: bearer(jwt) });
  assert.equal((await settings()).status, 404, 'live session, no such tenant');
  const oldLogout = await auth('/auth/v1/logout?scope=local', { method: 'POST', headers: bearer(jwt) });
  assert.equal(oldLogout.status, 403);
  assert.equal((await oldLogout.json()).error_code, 'no_authorization');
  const localOnly = await device(false);
  const localLogout = await app('/api/workspace/logout', { method: 'POST', headers: { ...localOnly, Origin: worker } });
  assert.equal(localLogout.status, 303);
  assert.ok(localLogout.headers.getSetCookie().some(value => value.startsWith('vr_session=;') && value.includes('Max-Age=0')));
  assert.equal((await app('/api/workspace/session')).status, 401);
  assert.equal((await app('/api/workspace/session', { headers: b })).status, 200);

  browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH });
  const context = await browser.newContext();
  const page = await context.newPage();
  const pinnedCdn = 'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.119.0';
  const assets = resolve(website, 'assets');
  let deletes = 0;
  let expectedDelete = primary.client_id;
  let performanceDeletes = 0;
  const successfulDelete = Promise.withResolvers();
  const releaseDelete = Promise.withResolvers();
  async function serveLocalWebsite(route) {
    const url = new URL(route.request().url());
    if (url.href === pinnedCdn || url.href === 'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2') {
      return route.fulfill({ path: resolve(sdk, 'dist/umd/supabase.js') });
    }
    if (url.origin === site && /^\/(auth|rest)\/v1\//.test(url.pathname)) {
      if (route.request().method() === 'DELETE') {
        assert.equal(url.pathname, '/auth/v1/user/oauth/grants');
        assert.equal(url.searchParams.get('client_id'), expectedDelete, 'only the explicitly selected registered client');
        if (expectedDelete === performance.client_id) {
          ++performanceDeletes;
        } else {
          if (++deletes === 1) return route.fulfill({ status: 503, contentType: 'application/json',
            headers: { 'access-control-allow-origin': site }, body: '{"message":"Simulated provider outage"}' });
          successfulDelete.resolve();
          await releaseDelete.promise;
        }
      }
      // Keep the virtual Website origin same-origin in Chromium. Every provider
      // response except the injected first failure comes from the real stack.
      const response = await route.fetch({ url: provider + url.pathname + url.search, maxRedirects: 0 });
      return route.fulfill({ response });
    }
    if (url.origin !== site) return route.abort();
    if (['/', '/account/', '/account/settings/', '/account/sign-in/', '/flow/performance/'].includes(url.pathname)) {
      return route.fulfill({ path: resolve(website, '.' + url.pathname, 'index.html') });
    }
    if (url.pathname === '/assets/js/supabase-config.js') return route.fulfill({ contentType: 'text/javascript',
      body: 'window.VENI_SUPABASE=' + JSON.stringify({ url: site, publishableKey: state.PUBLISHABLE_KEY }) });
    if (url.pathname === '/assets/js/veni-oauth-clients.js') {
      const registry = readFileSync(resolve(assets, 'js/veni-oauth-clients.js'), 'utf8');
      const localIds = { 'reserve-staging': primary.client_id, 'performance-staging': performance.client_id };
      return route.fulfill({ contentType: 'text/javascript', body: registry +
        '\nwindow.VENI_OAUTH_ALLOWED_CLIENTS = Object.freeze(window.VENI_OAUTH_ALLOWED_CLIENTS.map(app => ' +
        'Object.freeze({...app, clientId: ' + JSON.stringify(localIds) + '[app.app]})));' });
    }
    const path = resolve(website, '.' + url.pathname);
    if (path.startsWith(assets + sep) && existsSync(path)) return route.fulfill({ path,
      ...(path.endsWith('.mjs') ? { contentType: 'text/javascript' } : {}) });
    return route.fulfill({ status: 404, body: '' });
  }
  await context.route('**/*', serveLocalWebsite);
  await checkExplorer(page, site);
  await signInFromHub(page, site, credentials);
  async function signInWebsite(tab) {
    const signedIn = await tab.evaluate(async session => {
      const { error } = await window.veniAccount.client.auth.setSession(session);
      return !error;
    }, { access_token: identity.access_token, refresh_token: identity.refresh_token });
    assert.ok(signedIn, 'Website session initialized');
  }
  function controls(tab, product = 'Reserve') {
    const card = tab.locator(product === 'Reserve' ? '#connected-applications' : '#performance-connection');
    const dialog = card.getByRole('dialog', { name: 'Disconnect ' + product + ' staging on all devices?', exact: true });
    return {
      card, dialog, open: card.getByRole('button', { name: 'Disconnect ' + product + ' staging', exact: true }),
      status: card.locator('[data-connection-status]'),
      retry: card.getByRole('button', { name: 'Retry', exact: true }),
      cancel: dialog.getByRole('button', { name: 'Cancel', exact: true }),
      confirm: dialog.getByRole('button', { name: 'Disconnect on all devices', exact: true }),
    };
  }
  const ui = controls(page);
  const perfUI = controls(page, 'Performance');
  const { status } = ui;
  async function checkCard({ card, open, retry }, connected) {
    const badge = card.locator('[data-connected-badge]');
    const notice = card.locator('[data-connect-notice]');
    await (connected ? badge : notice).waitFor();
    assert.equal(await badge.isVisible(), connected);
    assert.equal(await notice.isVisible(), !connected);
    assert.equal(await open.isVisible(), connected);
    assert.equal(await retry.isVisible(), false);
    if (connected) assert.equal(await badge.textContent(), 'Connected');
    else assert.ok(await notice.getByRole('button', { name: 'Connect', exact: true }).isDisabled());
  }
  async function checkUnknown({ card, open }) {
    assert.equal(await card.locator('[data-connected-badge]').isVisible(), false);
    assert.equal(await card.locator('[data-connect-notice]').isVisible(), false);
    assert.equal(await open.isVisible(), false);
  }
  async function checkCards(reserveConnected, performanceConnected) {
    await checkCard(ui, reserveConnected);
    await checkCard(perfUI, performanceConnected);
  }
  await checkCards(true, true);
  assert.equal(await perfUI.status.innerText(), 'Performance staging is connected.');
  // Withdrawing operator approval must not revoke either Account grant.
  setReserveApproval(primary.client_id, false);
  try {
    await checkAccess(jwt, 'Unapproved Reserve');
    await page.reload();
    await checkCards(true, true);
  } finally {
    setReserveApproval(primary.client_id, true);
  }
  await checkAccess(jwt, 'Reapproved Reserve', { operator: true });
  console.log('PASS only the approved Reserve client has operator access. Both grants survive approval withdrawal and restoration.');
  const focused = locator => locator.evaluate(el => el === document.activeElement);
  async function checkDevices() {
    for (const headers of [a, b]) {
      const session = await payload(await app('/api/workspace/session', { headers }), 'existing Reserve session');
      assert.ok(session.user.id === websiteUser);
      assert.deepEqual(session.tenants, []);
    }
  }
  for (const dismissal of ['Cancel', 'Escape', 'backdrop', 'Enter', 'Cancel']) {
    await ui.open.click();
    await ui.dialog.waitFor();
    assert.ok(await ui.dialog.getByText('This will disconnect Reserve staging across your browsers and devices. Your Veni Account will remain signed in. Reconnecting Reserve will require fresh consent.', { exact: true }).isVisible());
    assert.ok(await focused(ui.cancel), 'Cancel has initial focus');
    assert.equal(deletes, 0, 'opening never revokes');
    if (dismissal === 'Cancel') await ui.cancel.click();
    else if (dismissal === 'backdrop') await page.mouse.click(2, 2);
    else await page.keyboard.press(dismissal);
    await ui.dialog.waitFor({ state: 'hidden' });
    assert.ok(await focused(ui.open), 'focus returned to opener');
    await checkDevices();
    assert.equal(deletes, 0, dismissal + ' never revokes');
  }
  await ui.open.dblclick();
  await page.reload();
  await ui.open.waitFor();
  assert.equal(await ui.dialog.isVisible(), false);
  // Model a handoff with a confirmation left open in another browser profile.
  const otherProfile = await browser.newContext();
  await otherProfile.route('**/*', serveLocalWebsite);
  const abandoned = await otherProfile.newPage();
  await abandoned.goto(site + '/account/settings/');
  await signInWebsite(abandoned);
  const abandonedUI = controls(abandoned);
  await checkCard(controls(abandoned, 'Performance'), true);
  await abandonedUI.open.click();
  await abandonedUI.dialog.waitFor();
  await ui.open.click();
  await ui.cancel.click();
  await otherProfile.close();
  await checkDevices();
  assert.equal(deletes, 0, 'an interrupted confirmation never commits in either profile');
  const peer = await context.newPage();
  await peer.goto(site + '/account/settings/');
  const peerUI = controls(peer);
  await Promise.all([ui.open.click(), peerUI.open.click()]);
  await Promise.all([ui.cancel.click(), peerUI.cancel.click()]);
  await checkDevices();
  assert.equal(deletes, 0);
  // A normal keyboard activation of the explicit final button also works.
  await ui.open.click();
  await ui.cancel.press('Tab');
  assert.ok(await focused(ui.confirm));
  await ui.confirm.press('Enter');
  await ui.retry.waitFor();
  assert.match(await status.textContent(), /Could not confirm disconnection/);
  assert.equal(deletes, 1, 'one failed attempt');
  await checkUnknown(ui);
  await checkCard(perfUI, true);
  await checkDevices();
  await ui.retry.click();
  await ui.open.waitFor();
  assert.equal(deletes, 1, 'Retry only checks the grant');
  await checkCards(true, true);
  await Promise.all([ui.open.click(), peerUI.open.click()]);
  assert.equal(deletes, 1);
  try {
    await ui.confirm.dblclick();
    await Promise.race([successfulDelete.promise, delay(5000).then(() => { throw new Error('expected explicit DELETE'); })]);
    // The dialog closes before the request completes, so its button is hidden from role queries.
    assert.ok(await ui.card.locator('[data-confirm-disconnection]').isDisabled());
    await checkUnknown(ui);
    assert.match(await status.innerText(), /Disconnecting/);
    // This tab explicitly confirms too, while the first request is in flight.
    await peerUI.confirm.click();
    assert.equal(deletes, 2, 'only one in-flight DELETE across both tabs');
  } finally {
    releaseDelete.resolve();
  }
  await ui.card.getByText('Reserve staging disconnected on all devices.', { exact: true }).waitFor();
  await peerUI.card.getByText('Reserve staging is disconnected.', { exact: true }).waitFor();
  assert.equal(deletes, 2);
  await checkCards(false, true);
  const readGrants = () => page.evaluate(async () => {
    const { auth } = window.veniAccount.client;
    const { data, error } = await auth.oauth.listGrants();
    if (error) throw new Error('grant listing failed');
    return { user: (await auth.getUser()).data.user?.id, grants: data.map(grant => grant.client.id) };
  });
  const remaining = await readGrants();
  assert.ok(remaining.user === websiteUser, 'Website account remains signed in');
  assert.deepEqual(remaining.grants.sort(), [other.client_id, performance.client_id].sort(), 'both sibling grants remain');
  assert.equal(await perfUI.status.innerText(), 'Performance staging is connected.');
  assert.equal((await auth('/auth/v1/user', { headers: bearer(performanceToken) })).status, 200);
  for (const headers of [a, b]) {
    assert.equal((await app('/api/workspace/session', { headers })).status, 401);
    assert.equal((await app('/app', { headers })).status, 302);
  }
  assert.equal((await settings()).status, 403, 'previously issued Reserve JWT is unauthorized');
  assert.equal((await auth('/auth/v1/user', { headers: bearer(control) })).status, 200);
  await checkNonOperators();
  await page.reload();
  await ui.card.getByText('Reserve staging is disconnected.', { exact: true }).waitFor();
  await checkCards(false, true);
  const restart = await app('/auth/veni/start');
  await consent(restart.headers.get('location'), primary, true, false);
  const reconnected = await device(true);
  await page.reload();
  await checkCards(true, true);
  expectedDelete = performance.client_id;
  await perfUI.open.click();
  await perfUI.cancel.click();
  assert.equal(performanceDeletes, 0, 'cancelling Performance never revokes');
  await checkCards(true, true);
  const originalWorkspace = performanceWorkspace(performanceToken, performance.client_id);
  assert.equal(originalWorkspace().user_id, websiteUser, 'authorised Performance workspace');
  await perfUI.open.click();
  await perfUI.confirm.click();
  await perfUI.card.getByText('Performance staging disconnected on all devices.', { exact: true }).waitFor();
  assert.equal(performanceDeletes, 1);
  assert.equal(deletes, 2);
  assert.throws(originalWorkspace, error => error.status === 3 &&
    /ERROR:\s+42501:\s+Performance access is required\s*$/m.test(error.stderr),
    'the same protected Performance operation must deny the original session');
  await checkCards(true, false);
  assert.equal(await ui.status.innerText(), 'Reserve staging is connected.');
  await page.reload();
  await checkCards(true, false);
  const afterPerformance = await readGrants();
  assert.equal(afterPerformance.user, websiteUser);
  assert.deepEqual(afterPerformance.grants.sort(), [primary.client_id, other.client_id].sort());
  const sibling = await payload(await app('/api/workspace/session', { headers: reconnected }),
    'Reserve after Performance disconnect');
  assert.equal(sibling.user.id, websiteUser);
  assert.deepEqual(sibling.tenants, []);
  assert.equal((await auth('/auth/v1/user', { headers: bearer(control) })).status, 200);
  await checkAccess(control, 'Control after Performance disconnect');
  await checkAccess(identity.access_token, 'Website after Performance disconnect', { direct: true });
  // Inspect the next authorization without consenting or recreating a grant.
  await token(performance, true, false);
  console.log('PASS Performance workspace allowed then denied (42501) with identical routed claims. Fresh consent required.');
  console.log('PASS direct Account access and Reserve admission remain separate through both disconnections.');
  console.log('PASS GoTrue v2.198.0 with three isolated grants. Dismissals sent zero DELETEs. One simulated failure, one successful revocation per product.');
  console.log('PASS connected badges and disabled Connect after reload in both directions. Website, sibling and control sessions retained.');
  console.log('PASS two Reserve Worker sessions and bearer denied after revocation. Reconnection required fresh consent and returned an empty workspace.');
} finally {
  await browser?.close();
  server?.kill();
  if (ownsVars) unlinkSync(varsFile);
  if (approvedClient) setReserveApproval(approvedClient, false);
  // Client retirement can be a soft delete. Remove both fixture registrations
  // explicitly. The synthetic user's entitlement cascades on user deletion.
  if (performanceClient) fixtureSql('postgres', `begin;
    delete from veni_account_routing.oauth_clients where client_id = '${performanceClient}';
    delete from performance_internal.oauth_clients where id = '${performanceClient}';
    commit;`);
  for (const id of registrations) await auth(clients + '/' + id, { method: 'DELETE', headers: admin });
  if (websiteUser) await auth('/auth/v1/admin/users/' + websiteUser, { method: 'DELETE', headers: admin });
}
