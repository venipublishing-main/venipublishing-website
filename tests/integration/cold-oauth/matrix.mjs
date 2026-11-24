import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {createRequire} from 'node:module';
import {api,site,worker,browserAPI,sql,ok,auth,post,admin,bearer,sdk,servers,uuid,toolchain,root,providerOnly} from './loopback.mjs';
const {chromium} = createRequire(path.join(toolchain,'package.json'))('playwright');
const reserve = path.resolve(process.env.RESERVE_CHECKOUT);
assert.equal(execFileSync('git',['-C',reserve,'rev-parse','HEAD'],{encoding:'utf8'}).trim(),'756e25a8919eae41964ece4e836388fa0dbd3a8a');
execFileSync('git',['-C',reserve,'diff','--quiet','HEAD','--','local/onboarding-oauth.mjs']);
const {authorizeClient} = await import(pathToFileURL(path.join(reserve,'local/onboarding-oauth.mjs')).href);

const users=[],registrations=[],orgs=[],contexts=[],clients={};
const counter=(table,where='true')=>Number(sql('select count(*) from '+table+' where '+where));
const pass=s=>console.log('PASS '+(providerOnly ? s.replaceAll('Worker','test client') : s));
let stage='fixture identity',server,browser,lastPage;
const trace=[];
function labelPath(raw){
  const u=new URL(raw);
  if(![site,worker,api,browserAPI].includes(u.origin))return 'other';
  return ['/account/authorize/','/account/sign-in/','/oauth/authorize','/auth/v1/oauth/authorize','/auth/v1/token','/auth/veni/start','/auth/veni/callback','/owner'].includes(u.pathname)?u.pathname:'resource';
}
const asserted=(condition,msg)=>assert.ok(condition,msg);
const health=await ok(await auth('/auth/v1/health'),'health');
assert.equal(health.version,'v2.198.0');assert.match(sql('show server_version'),/^17\./);
assert.equal(counter('supabase_migrations.schema_migrations'),17);
assert.equal(counter('auth.users')+counter('auth.sessions')+counter('auth.oauth_clients','deleted_at is null'),0);
async function register(app,callback){
  const label='Veni '+(app==='reserve'?'Reserve':'Performance')+' staging';
  const fields={client_name:label,client_type:'confidential',token_endpoint_auth_method:'client_secret_basic',redirect_uris:[callback]};
  const c=await ok(await post('/auth/v1/admin/oauth/clients',fields,admin),'register');
  uuid(c.client_id);registrations.push(c);clients[app]=c;
  const row=await ok(await auth('/auth/v1/admin/oauth/clients/'+c.client_id,{headers:admin}),'registration readback');
  for(const [k,v] of Object.entries(fields))assert.deepEqual(row[k],v);
  if(app==='performance'){
    const evidence=execFileSync('python',['-I','-B',path.join(root,'verify-bound.py')],{input:JSON.stringify({client_id:c.client_id,...fields}),encoding:'utf8',stdio:['pipe','pipe','pipe']});
    console.log(evidence.trim());
  }
  sql("begin;insert into "+app+"_internal.oauth_clients values ('"+c.client_id+"');insert into veni_account_routing.oauth_clients values ('"+c.client_id+"','"+(app==='reserve'?'authenticated':'performance_api')+"');commit;");
}
async function identity(entitled){
  const u={email:randomUUID()+'@example.invalid',password:randomUUID()+'qA1!'};
  const res=await ok(await post('/auth/v1/admin/users',{...u,email_confirm:true},admin),'synthetic user');
  u.id=uuid(res.id);users.push(u);
  if(entitled)sql("insert into public.entitlements(user_id,product_id) select '"+u.id+"',id from public.products where slug='veni-performance'");
  return u;
}
const scopes={reserve:'#connected-applications',performance:'#performance-connection'};
async function context(mode){
  const ctx=await browser.newContext({serviceWorkers:'block'});contexts.push(ctx);
  const release=Promise.withResolvers();let signInSdk=false,credentialsInQuery=false,unexpectedNav=false;
  await ctx.addInitScript(()=>{
    const add=EventTarget.prototype.addEventListener;
    const bound=new WeakSet();
    Object.defineProperty(window,'qaBound',{value:form=>bound.has(form)});
    EventTarget.prototype.addEventListener=function(type,...args){
      const result=add.call(this,type,...args);
      if(type==='submit' && this instanceof HTMLFormElement && this.matches('[data-sign-in-form]'))bound.add(this);
      return result;
    };
  });
  await ctx.route('**/*',async route=>{
    const req=route.request(),u=new URL(req.url());
    if(u.searchParams.has('email')||u.searchParams.has('password')){credentialsInQuery=true;return route.abort();}
    if(u.origin==='https://cdn.jsdelivr.net' && ['/npm/@supabase/supabase-js@2','/npm/@supabase/supabase-js@2.119.0'].includes(u.pathname)){
      const signIn=new URL(req.frame().url()).pathname==='/account/sign-in/';
      if(signIn){signInSdk=true;if(mode==='fail')return route.abort();if(mode==='delay')await release.promise;}
      return route.fulfill({contentType:'text/javascript',body:sdk});
    }
    if([site,api,worker,browserAPI].includes(u.origin))return route.continue();
    if(req.isNavigationRequest())unexpectedNav=true;
    return route.abort();
  });
  const page=await ctx.newPage();page.setDefaultTimeout(20000);
  lastPage=page;trace.length=0;
  page.on('response',r=>{const label=labelPath(r.url());if(!['resource','other'].includes(label))trace.push(label+' '+r.status());});
  const plumbing=await ctx.newPage();
  for(const origin of [site,browserAPI,worker]){
    const r=await plumbing.goto(origin+'/_loopback_proof');
    assert.ok(r.status()===200 && (await r.text())===server.marker && (await r.serverAddr()).ipAddress==='127.0.0.1','Loopback transport must be proven before entering fixture data');
  }
  return {ctx,page,plumbing,release,recover:()=>{mode='normal';release.resolve();},
    check:()=>assert.ok(!credentialsInQuery&&!unexpectedNav&&!server.stats.queryFields),sdkRequested:()=>signInSdk};
}
async function openFresh(c){
  const p=c.page;assert.equal((await c.ctx.cookies()).length,0);
  await p.goto(worker+'/auth/veni/start',{waitUntil:'commit'});
  await p.waitForURL(u=>u.origin===site&&u.pathname==='/account/sign-in/',{waitUntil:'commit'});
  await p.locator('#email').waitFor();
  const resume=new URL(new URL(p.url()).searchParams.get('next'),site);
  assert.equal(resume.origin,site);assert.equal(resume.pathname,'/account/authorize/');
  const id=resume.searchParams.get('authorization_id');assert.ok(id);
  return id;
}
async function blockedForm(c){
  const p=c.page;
  assert.ok(await p.locator('#email').isDisabled()&&await p.locator('#password').isDisabled()&&await p.locator('[type=submit]').isDisabled());
  assert.ok(await p.evaluate(()=>{
    const f=document.querySelector('[data-sign-in-form]');
    return !window.qaBound(f)&&!f.dataset.signInReady&&f.method==='post'&&
      [...new FormData(f)].length===0;
  }));
  // Empty/sentinel local controls only. The document itself must block native dispatch.
  const blocked=await p.evaluate(async()=>{
    const f=document.querySelector('[data-sign-in-form]');
    f.querySelector('#email').value='sentinel@example.invalid';f.querySelector('#password').value='LOCAL-SENTINEL';
    const violation=new Promise(resolve=>{
      const t=setTimeout(()=>resolve(false),2000);
      document.addEventListener('securitypolicyviolation',e=>{clearTimeout(t);resolve(e.effectiveDirective==='form-action');},{once:true});
    });
    f.requestSubmit();return violation;
  });
  assert.ok(blocked,'CSP blocked native form action');c.check();
}
async function cold(c,u,mode,baseline=false){
  stage='fresh Worker start and resume';const id=await openFresh(c),p=c.page;
  if(mode==='delay'){
    if(baseline){
      assert.ok(await p.locator('#email').isEnabled());
      assert.ok(await p.evaluate(()=>{const f=document.querySelector('[data-sign-in-form]');return f.method==='get'&&!window.qaBound(f);}));
      pass('baseline visible enabled form before submit listener; default GET observed without submitting private data');
    }else {
      assert.ok(await p.locator('#email').isDisabled() && await p.locator('#password').isDisabled() && await p.locator('[type=submit]').isDisabled());
      assert.ok(await p.evaluate(()=>new FormData(document.querySelector('[data-sign-in-form]')).entries().next().done));
    }
    c.release.resolve();
  }
  stage='installed submit handler';
  await p.waitForFunction(b=>{const f=document.querySelector('[data-sign-in-form]');return window.qaBound(f)&&!!window.veniAccount?.client&&(b||f.dataset.signInReady==='true');},baseline);
  assert.ok(c.sdkRequested());
  async function submit(password){
    await p.locator('#email').fill(u.email);await p.locator('#password').fill(password);
    const [response]=await Promise.all([p.waitForResponse(r=>{const t=new URL(r.url());return t.origin===browserAPI&&t.pathname==='/auth/v1/token'&&t.searchParams.get('grant_type')==='password'&&r.request().method()==='POST';}),p.locator('[type=submit]').click()]);
    return response;
  }
  if(!baseline&&mode==='delay'){
    stage='rejected provider password';const result=await submit(randomUUID());
    assert.equal(result.status(),400);assert.equal(new URL(p.url()).pathname,'/account/sign-in/');
    const error=await result.json();
    assert.ok(!error.access_token&&!error.refresh_token&&
      (error.error_code==='invalid_credentials'||error.code==='invalid_credentials'||error.error_description==='Invalid login credentials'||error.message==='Invalid login credentials'));
    c.check();
  }
  stage='genuine Website password grant';
  const details=p.waitForResponse(r=>{const t=new URL(r.url());return t.origin===browserAPI&&t.pathname==='/auth/v1/oauth/authorizations/'+id&&r.request().method()==='GET';});
  // Handle a potential later rejection if the provider password step fails first.
  details.catch(()=>{});
  const response=await submit(u.password);assert.equal(response.status(),200);
  stage='resume exact authorization and display consent';
  const record=await okResponse(await details);
  assert.ok(record.authorization_id===id && record.user.id===u.id && record.client.id===clients.performance.client_id &&
    record.redirect_uri===worker+'/auth/veni/callback'&&record.scope==='email');
  await p.locator('[data-oauth-deny]:enabled').waitFor();
  const resumed=new URL(p.url());assert.equal(resumed.origin,site);assert.equal(resumed.searchParams.get('authorization_id'),id);
  assert.equal(await p.locator('[data-oauth-client-label]').textContent(),'Veni Performance staging');
  // The password response document has already navigated away. Read the session
  // issued by that form through the normal account SDK in the same browser.
  const account=await c.ctx.newPage();
  try{
    await account.goto(site+'/account/settings/');
    await account.waitForFunction(()=>document.documentElement.dataset.accountState==='signed-in');
    u.direct=await account.evaluate(async()=>{const {data,error}=await window.veniAccount.client.auth.getSession();return error?null:data.session;});
    assert.ok(u.direct?.user.id===u.id);
  }finally{await account.close();}
  c.check();return id;
}
async function okResponse(r){assert.ok(r.ok(),'provider details HTTP '+r.status());return r.json();}
async function decide(c,approve,status=303){
  const p=c.page;
  const [consent,callback]=await Promise.all([
    p.waitForResponse(r=>new URL(r.url()).origin===browserAPI&&new URL(r.url()).pathname.endsWith('/consent')&&r.request().method()==='POST'),
    p.waitForResponse(r=>r.request().isNavigationRequest()&&new URL(r.url()).origin===worker&&new URL(r.url()).pathname==='/auth/veni/callback'),
    p.locator(approve?'[data-oauth-approve]':'[data-oauth-deny]').click()]);
  assert.equal(consent.status(),200);assert.equal(callback.status(),status);assert.equal(server.stats.callbackStatus,status);
  if(status===303)await p.waitForURL(u=>u.origin===worker&&u.pathname===(approve?'/owner':'/'));
  c.check();
}
async function selectGrant(c,app){
  const p=c.page;await p.goto(site+'/account/settings/');
  const card=p.locator(scopes[app]);
  await card.locator('[data-open-disconnection]').click();await card.locator('[data-confirm-disconnection]').click();
  await card.getByText((app==='reserve'?'Reserve':'Performance')+' staging disconnected on all devices.',{exact:true}).waitFor();c.check();
}
const refresh=(client,token)=>auth('/auth/v1/oauth/token',{method:'POST',headers:{Authorization:'Basic '+Buffer.from(client.client_id+':'+client.client_secret).toString('base64')},body:new URLSearchParams({grant_type:'refresh_token',refresh_token:token})});
const token=(c,u)=>authorizeClient({auth,ok,client:c,token:u.direct.access_token,callback:c.redirect_uris[0]});
async function closeGrant(u,c){
  const list=await ok(await auth('/auth/v1/user/oauth/grants',{headers:bearer(u.direct.access_token)}),'list grants');
  if(list.some(g=>g.client.id===c.client_id))assert.equal((await auth('/auth/v1/user/oauth/grants?client_id='+c.client_id,{method:'DELETE',headers:bearer(u.direct.access_token)})).status,204);
}
function grantCount(u,c){return counter('auth.oauth_consents',"user_id='"+u.id+"' and client_id='"+c.client_id+"' and revoked_at is null");}
async function workerRequest(c,path,options){
  const result=await c.plumbing.evaluate(async({path,options})=>{
    const r=await fetch(path,options);return {status:r.status,body:await r.json()};
  },{path,options});
  return {status:()=>result.status,json:async()=>result.body};
}
const workspace=c=>workerRequest(c,'/api/workspace');

try{
  await register('performance',worker+'/auth/veni/callback');await register('reserve','https://vf-reserve-stg.veni-reserve.workers.dev/auth/veni/callback');
  server=await servers(clients);
  const destination = providerOnly ? '127.0.0.1:57443' : '127.0.0.1';
  const hostRules = [site, browserAPI, worker].map(origin => 'MAP ' + new URL(origin).hostname + ' ' + destination);
  hostRules.push('MAP * ~NOTFOUND');
  browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH,
    args:['--disable-background-networking','--disable-quic','--no-proxy-server','--host-resolver-rules='+hostRules.join(', '),'--ignore-certificate-errors-spki-list='+server.pin]});
  console.log('Runtime Chrome '+browser.version()+'; Node '+process.version+'; GoTrue '+health.version);
  const a=await identity(true),b=await identity(true),n=await identity(false);
  stage='failed SDK negative';
  const failed=await context('fail');await openFresh(failed);
  await failed.page.waitForFunction(()=>document.documentElement.dataset.accountState==='unconfigured');
  await blockedForm(failed);failed.recover();
  await failed.page.reload();await failed.page.locator('[data-sign-in-ready=true]').waitFor();
  await failed.ctx.close();pass('failed SDK leaves credentials disabled, native submit blocked, clean reload restores the handler');
  stage='delayed SDK native-submit safety';
  const delayedSubmission=await context('delay');await openFresh(delayedSubmission);
  await blockedForm(delayedSubmission);delayedSubmission.recover();
  await delayedSubmission.page.reload();await delayedSubmission.page.locator('[data-sign-in-ready=true]').waitFor();delayedSubmission.check();
  await delayedSubmission.ctx.close();pass('delayed SDK blocks native submission before any credential request');
  const participants=[];
  for(const [u,mode] of [[a,'delay'],[b,'normal'],[n,'normal']]){
    const c=await context(mode);await cold(c,u,mode);
    stage='cancel consent and Worker denial callback';await decide(c,false);
    assert.equal(grantCount(u,clients.performance),0);assert.equal(counter('auth.sessions',"user_id='"+u.id+"' and oauth_client_id='"+clients.performance.client_id+"'"),0);
    assert.equal((await workspace(c)).status(),401);
    stage='fresh reconsent and callback';
    await c.page.goto(worker+'/auth/veni/start');await c.page.locator('[data-oauth-approve]:enabled').waitFor();
    await decide(c,true,u===n?403:303);
    if(u===n){assert.equal((await workspace(c)).status(),401);pass('unentitled callback HTTP 403; protected Worker HTTP 401');continue;}
    stage='entitled Worker and own organization';
    const current=await (await workspace(c)).json();assert.ok(current.user_id===u.id&&!current.organizations.length);
    const cookies=await c.ctx.cookies(worker);
    assert.ok(cookies.some(v=>v.name===(providerOnly ? '__Host-review_session' : '__Host-vp_session')&&v.secure&&v.httpOnly&&v.sameSite==='Lax'));
    const created=await workerRequest(c,'/api/organizations',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'Disposable '+randomUUID(),kind:'Club'})});
    assert.equal(created.status(),201);const org=uuid(await created.json());orgs.push(org);participants.push({u,c,org});
    pass('fresh browser cancellation and independently approved reconsent, entitled workspace and owner creation ('+mode+' SDK)');
  }
  assert.equal(counter('performance.organization_users'),2);
  for(const {u} of participants)sql("insert into public.arcana_readings(user_id,title) values ('"+u.id+"','Offline private canary')");
  for(const {c,u,org} of participants){
    stage='two-organisation and product isolation';
    const rows=await (await workspace(c)).json();
    assert.ok(rows.organizations.length===1&&rows.organizations[0].id===org&&rows.roles.every(x=>x.organization_id===org));
    const ticket=await token(clients.performance,u);
    assert.equal(ticket.claims.role,'performance_api');
    assert.ok([401,403].includes((await post('/rest/v1/rpc/reserve_list_setup_tenants',{},bearer(ticket.access))).status));
    assert.ok([401,403].includes((await post('/rest/v1/rpc/performance_workspace',{},bearer(u.direct.access_token))).status));
    assert.ok([401,403].includes((await auth('/rest/v1/arcana_cards?select=id',{headers:bearer(ticket.access)})).status));
    const rotate=await ok(await refresh(clients.performance,ticket.refresh),'Performance refresh');
    assert.ok(rotate.refresh_token!==ticket.refresh);
    const sibling=await token(clients.reserve,u);
    assert.equal(sibling.claims.role,'authenticated');
    const reserveWorkspace=await ok(await post('/rest/v1/rpc/reserve_list_setup_tenants',{},bearer(sibling.access)),'Reserve workspace');
    assert.deepEqual(reserveWorkspace,[]);
    assert.ok([401,403].includes((await post('/rest/v1/rpc/performance_workspace',{},bearer(sibling.access))).status));
    if(u===a){
      await selectGrant(c,'reserve');assert.equal(grantCount(u,clients.performance),1);assert.equal((await workspace(c)).status(),200);
      assert.ok([400,401,403].includes((await refresh(clients.reserve,sibling.refresh)).status));
    }
    stage='exact Performance disconnection and rotated refresh rejection';
    await selectGrant(c,'performance');const rejected=await refresh(clients.performance,rotate.refresh_token);
    assert.ok([400,401,403].includes(rejected.status));const rejection=await rejected.json();
    assert.ok(!rejection.access_token&&!rejection.refresh_token);
    console.log('PASS most recent rotated Performance refresh rejected HTTP '+rejected.status);
    assert.equal((await workspace(c)).status(),401);assert.equal(grantCount(u,clients.performance),0);
    if(u===b){
      assert.equal(grantCount(u,clients.reserve),1);await ok(await refresh(clients.reserve,sibling.refresh),'unrelated Reserve refresh');await selectGrant(c,'reserve');
    }
    const directOK=await c.page.evaluate(async(owner)=>{
      const client=window.veniAccount.client;
      const refreshed=await client.auth.refreshSession();if(refreshed.error||refreshed.data.user.id!==owner)return false;
      const profile=await client.from('profiles').select('id'),catalogue=await client.from('arcana_cards').select('id'),privateRows=await client.from('arcana_readings').select('user_id');
      return !profile.error&&profile.data.length===1&&profile.data[0].id===owner&&!catalogue.error&&catalogue.data.length===6&&!privateRows.error&&privateRows.data.length===1&&privateRows.data[0].user_id===owner;
    },u.id);
    assert.ok(directOK);c.check();
  }
  assert.ok(!server.stats.invalidCallback&&server.stats.cancellations===3);
  pass('two-organisation visibility, cross-product denials, both card revocation directions, real Performance rotation and rejection after revocation, Website refresh, Reserve and Arcana continuity');
} catch(e){
  console.error('FAIL '+stage+' ('+(e.name||'error')+')');
  console.error('Redacted flow '+trace.slice(-18).join(', '));
  if(lastPage&&!lastPage.isClosed()){
    const state=await lastPage.evaluate(()=>({
      state:document.readyState,sdk:!!window.supabase?.createClient,account:!!window.veniAccount?.client,
      consentError:document.querySelector('[data-oauth-status]')?.dataset.kind==='error',
      signedOut:document.documentElement.dataset.accountState==='signed-out',
      handler:!!document.querySelector('[data-sign-in-ready]'),
      errorStatus:['Veni Account is temporarily unavailable.','This authorization request has expired or could not be verified. Please retry from the app.','We could not verify this request. Please try again from the app.'].indexOf(document.querySelector('[data-oauth-status]')?.textContent)
    })).catch(()=>({}));
    console.error('Redacted document '+JSON.stringify(state));
  }
  const line=e.stack?.split('\n').find(s=>s.includes('matrix.mjs:'));if(line)console.error(line.match(/matrix\.mjs:\d+:\d+/)?.[0]||'');
  if(typeof e.actual==='number'&&typeof e.expected==='number')console.error('Observed '+e.actual+' expected '+e.expected);
  process.exitCode=1;
} finally{
  await browser?.close();await server?.close();
  for(const org of orgs)sql("delete from performance.organizations where id='"+org+"'");
  for(const u of users){
    if(u.direct){for(const c of registrations)await closeGrant(u,c);assert.ok((await auth('/auth/v1/logout?scope=local',{method:'POST',headers:bearer(u.direct.access_token)})).ok);}
    sql("delete from public.arcana_readings where user_id='"+u.id+"';delete from public.entitlements where user_id='"+u.id+"'");
    assert.ok((await auth('/auth/v1/admin/users/'+u.id,{method:'DELETE',headers:admin})).ok);
  }
  for(const [kind,c] of Object.entries(clients)){
    const idColumn=kind==='reserve'?'client_id':'id';
    sql("begin;delete from "+kind+"_internal.oauth_clients where "+idColumn+"='"+c.client_id+"';delete from veni_account_routing.oauth_clients where client_id='"+c.client_id+"';commit");
    assert.ok((await auth('/auth/v1/admin/oauth/clients/'+c.client_id,{method:'DELETE',headers:admin})).ok);
  }
  for(const table of ['auth.users','auth.sessions','public.arcana_readings','performance.organizations','performance.organization_users','public.entitlements','performance_internal.oauth_clients','veni_account_routing.oauth_clients','reserve.tenants'])assert.equal(counter(table),0);
  assert.equal(counter('auth.oauth_consents','revoked_at is null'),0);assert.equal(counter('auth.oauth_clients','deleted_at is null'),0);
  pass('local fixture cleanup verified');
}
