import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';

async function run() {
const [stack, toolchain] = process.argv.slice(2);
const cli = process.env.SUPABASE_CLI || 'supabase';
assert.match(readFileSync(path.join(stack, 'supabase/config.toml'), 'utf8'), /^project_id = "veni_signin_review"$/m);
const state = JSON.parse(execFileSync(cli, ['status', '-o', 'json', '--workdir', stack], {stdio:['ignore','pipe','pipe']}));
const provider = new URL(state.API_URL);
assert.equal(provider.origin, 'http://127.0.0.1:57421');
const packages = createRequire(path.resolve(toolchain, 'package.json'));
const { chromium } = packages('playwright');
const sdk = path.resolve(toolchain, 'node_modules/@supabase/supabase-js/dist/umd/supabase.js');
const site = 'https://account.test';
const headers = {apikey: state.SERVICE_ROLE_KEY, Authorization:'Bearer '+state.SERVICE_ROLE_KEY, 'Content-Type':'application/json'};
const email = randomUUID()+'@example.invalid', password = randomUUID()+'aA!';
const create = await fetch(new URL('/auth/v1/admin/users',provider),{method:'POST', headers,body:JSON.stringify({email,password,email_confirm:true})});
assert.ok(create.ok,'Create disposable identity');
const {id} = await create.json();
assert.match(id,/^[0-9a-f-]{36}$/);
let browser;
try {
  browser = await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH,args:['--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']});
  for (const initial of ['failed','delayed','normal']) {
    const ctx=await browser.newContext({serviceWorkers:'block'});
    const release=Promise.withResolvers();
    let mode=initial, unsafeRequests=0, successfulPasswords=0, proxyFailed=false;
    await ctx.route('**/*',async route=>{
      const request=route.request(), url=new URL(request.url());
      if(url.searchParams.has('email') || url.searchParams.has('password') ||
        (request.isNavigationRequest() && request.method()==='POST')){
        ++unsafeRequests;
        return route.abort();
      }
      if(url.href==='https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.119.0'){
        if(mode==='failed') return route.abort();
        if(mode==='delayed') await release.promise;
        return route.fulfill({contentType:'text/javascript',path:sdk});
      }
      if(url.origin!==site) return route.abort();
      if(/^\/(auth|rest)\/v1\//.test(url.pathname)){
        let response;
        try {
          response = await route.fetch({url: provider.origin + url.pathname + url.search, maxRedirects: 0});
        } catch {
          proxyFailed = true;
          return route.abort();
        }
        if(url.pathname==='/auth/v1/token' && url.searchParams.get('grant_type')==='password' && response.ok()) ++successfulPasswords;
        return route.fulfill({response});
      }
      if(url.pathname==='/assets/js/supabase-config.js')return route.fulfill({contentType:'text/javascript',body:'window.VENI_SUPABASE='+JSON.stringify({url:site,publishableKey:state.PUBLISHABLE_KEY})});
      const file=path.resolve('.','.'+url.pathname+(url.pathname.endsWith('/')?'index.html':''));
      if(!file.startsWith(process.cwd()+path.sep)||!existsSync(file)||!statSync(file).isFile())return route.fulfill({status:404,body:''});
      return route.fulfill({path:file,...(/\.(mjs|js)$/.test(file)?{contentType:'text/javascript'}:{})});
    });
    const page=await ctx.newPage();
    page.setDefaultTimeout(15000);
    await page.goto(site+'/account/sign-in/?next=%2Faccount%2Fsettings%2F',{waitUntil:'commit'});
    const form=page.locator('[data-sign-in-form]');
    await form.waitFor();
    if(initial!=='normal'){
      if(initial==='failed')await page.waitForFunction(()=>document.documentElement.dataset.accountState==='unconfigured');
      for(const selector of ['#email','#password','button[type=submit]'])assert.ok(await form.locator(selector).isDisabled());
      assert.equal(await form.evaluate(el=>el.method),'post');
      const blocked=await form.evaluate(async el=>{
        el.querySelector('#email').value='sentinel@example.invalid';
        el.querySelector('#password').value='local-sentinel';
        const policy=new Promise(resolve=>{
          const timer=setTimeout(()=>resolve(false),3000);
          document.addEventListener('securitypolicyviolation',e=>{clearTimeout(timer);resolve(e.effectiveDirective==='form-action');},{once:true});
        });
        el.requestSubmit();
        return policy;
      });
      assert.ok(blocked,'Browser blocks native submission before SDK readiness');
      assert.equal(unsafeRequests,0);assert.equal(successfulPasswords,0);
      mode='normal';release.resolve();await page.reload();
    }
    await page.locator('[data-sign-in-ready="true"]').waitFor();
    await form.locator('#email').fill(email);
    await form.locator('#password').fill(password);
    const result=page.waitForResponse(r=>new URL(r.url()).pathname==='/auth/v1/token' && new URL(r.url()).searchParams.get('grant_type')==='password' && r.request().method()==='POST');
    await form.locator('button[type=submit]').click();
    assert.equal((await result).status(),200);
    await page.waitForURL(site+'/account/settings/');
    await page.waitForFunction(()=>document.documentElement.dataset.accountState==='signed-in');
    const sameSubject=await page.evaluate(async expected=>{
      const auth=window.veniAccount.client.auth;
      const {data,error}=await auth.refreshSession();
      const ok=!error && data.user?.id===expected;
      const closed=await auth.signOut({scope:'local'});
      return ok && !closed.error;
    },id);
    assert.ok(sameSubject);assert.equal(unsafeRequests,0);assert.equal(successfulPasswords,1);
    await ctx.unrouteAll({behavior:'wait'});
    assert.equal(proxyFailed,false,'Local Auth proxy completed all requests');
    await ctx.close();
    console.log('PASS '+initial+' SDK, fresh Website login, safe resume, provider refresh and scoped sign-out');
  }
} finally {
  await browser?.close();
  const deleted=await fetch(new URL('/auth/v1/admin/users/'+id,provider),{method:'DELETE',headers});
  assert.ok(deleted.ok,'Remove the disposable test identity');
}

}

run().catch(error => {
  const line = error.stack?.match(/signin-readiness\.mjs:(\d+)/)?.[1] ?? 'unknown';
  console.error('FAIL Website sign-in safety at test line ' + line + ' (' + error.name + ')');
  process.exitCode = 1;
});
