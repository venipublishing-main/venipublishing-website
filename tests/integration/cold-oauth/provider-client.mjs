// Disposable OAuth relying party for public Website/provider CI. All traffic uses
// the loopback transport supplied by the harness. This file is never deployed.
import assert from 'node:assert/strict';
import { createHash, randomBytes, randomUUID } from 'node:crypto';

export function providerClient({ client, origin, auth, post }) {
  const transactions = new Map();
  const sessions = new Map();
  const callback = origin + '/auth/veni/callback';
  const redirect = (location, cookie) => new Response(null, {
    status: 303,
    headers: cookie ? {location, 'Set-Cookie': cookie} : {location}
  });
  const cookie = (name, value) => name + '=' + value + '; Secure; HttpOnly; SameSite=Lax; Path=/';
  const rpc = (name, token, args = {}) => post('/rest/v1/rpc/' + name, args, {Authorization: 'Bearer ' + token});
  return async request => {
    const url = new URL(request.url);
    assert.equal(url.origin, origin);
    const cookies = new Map((request.headers.get('Cookie') || '').split(/;\s*/).map(pair => pair.split('=')));
    if (url.pathname === '/auth/veni/start') {
      const state = randomUUID();
      const verifier = randomBytes(32).toString('base64url');
      transactions.set(state, verifier);
      const params = new URLSearchParams({
        client_id:client.client_id, response_type:'code', scope:'email', redirect_uri:callback,
        state, code_challenge_method:'S256', code_challenge:createHash('sha256').update(verifier).digest('base64url')
      });
      const response = await auth('/auth/v1/oauth/authorize?' + params);
      assert.equal(response.status, 302);
      const destination = new URL(response.headers.get('location'));
      assert.equal(destination.origin + destination.pathname, 'https://venipublishing.co.za/account/authorize/');
      return redirect(destination.href, cookie('__Host-review_state', state));
    }
    if (url.pathname === '/auth/veni/callback') {
      const state = url.searchParams.get('state');
      assert.equal(state, cookies.get('__Host-review_state'));
      const verifier = transactions.get(state);
      assert.ok(verifier);
      transactions.delete(state);
      if (url.searchParams.get('error') === 'access_denied') return redirect('/');
      const code = url.searchParams.get('code');
      assert.ok(code);
      const response = await auth('/auth/v1/oauth/token', {
        method:'POST', headers:{Authorization:'Basic ' + Buffer.from(client.client_id + ':' + client.client_secret).toString('base64')},
        body:new URLSearchParams({grant_type:'authorization_code',code,redirect_uri:callback,code_verifier:verifier})
      });
      assert.equal(response.status, 200);
      const issued = await response.json();
      const workspace = await rpc('performance_workspace', issued.access_token);
      if (workspace.status === 403) return Response.json({}, {status:403});
      assert.equal(workspace.status, 200);
      const session = randomUUID();
      sessions.set(session, issued.access_token);
      return redirect('/owner', cookie('__Host-review_session',session));
    }
    if (url.pathname === '/' || url.pathname === '/owner') return new Response('Disposable client');
    const token = sessions.get(cookies.get('__Host-review_session'));
    if (!token) return Response.json({}, {status:401});
    if (url.pathname === '/api/workspace') {
      const response = await rpc('performance_workspace',token);
      if (response.status === 403 || response.status === 401) return Response.json({}, {status:401});
      assert.equal(response.status, 200);
      return response;
    }
    if (url.pathname === '/api/organizations' && request.method === 'POST') {
      const {name, kind} = await request.json();
      const response = await rpc('performance_create_organization', token, {p_name:name,p_kind:kind});
      assert.ok(response.ok);
      return Response.json(await response.json(),{status:201});
    }
    return Response.json({}, {status:404});
  };
}
