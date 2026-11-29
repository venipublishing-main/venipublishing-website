import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';

export function localFixture(lane, fixture, reserve) {
  assert.ok(['clean', 'upgrade'].includes(lane));
  const project = 'veni_c23_' + lane;
  const origin = 'http://127.0.0.1:' + (lane === 'clean' ? 59021 : 58921);
  assert.ok(
    readFileSync(join(fixture, 'supabase/config.toml'), 'utf8').includes(
      'project_id = "' + project + '"',
    ),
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
  return { db, auth, ok, rpc, post, admin, identity, q, origin, apikey: state.PUBLISHABLE_KEY };
}
