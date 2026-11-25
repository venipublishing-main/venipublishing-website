import assert from 'node:assert/strict';
import http from 'node:http';
import https from 'node:https';
import {execFileSync} from 'node:child_process';
import {randomBytes, X509Certificate, createHash} from 'node:crypto';
import {readFileSync,existsSync,mkdtempSync,unlinkSync,rmdirSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';

export const root=path.dirname(fileURLToPath(import.meta.url)), site='https://venipublishing.co.za',
  api='http://127.0.0.1:57421', browserAPI='https://droslqfcazwkwvqlbtsq.supabase.co', worker='https://vf-performance-stg.veni-reserve.workers.dev';
export const website = path.resolve(root, '../../..');
export const providerOnly = process.argv.includes('--provider-contract');
const perf = providerOnly ? null : path.resolve(process.env.PERFORMANCE_CHECKOUT);
export const toolchain = path.resolve(process.env.BROWSER_TOOLS);
const fixture = path.resolve(process.env.DISPOSABLE_STACK);
const cli = process.env.SUPABASE_CLI || 'supabase';
assert.match(readFileSync(path.join(fixture,'supabase/config.toml'),'utf8'), /^project_id = "veni_cold_auth_1124"$/m);
const options={encoding:'utf8',stdio:['ignore','pipe','pipe']};
export const gitBlob=(ref,f)=>execFileSync('git',['-C',website,'show',ref+':'+f],{stdio:['ignore','pipe','pipe']});
export const base='4aec019a4bab092b6f8c8de833262827c865b0d3', compat='99e57ac677c8a3e3c1f92fd9421ddf5a74a224c8';
const pinned='e4f42b6ab6dd94effa94125ccb4e560d846991ca';
async function pinnedWorker() {
assert.equal(execFileSync('git',['-C',perf,'rev-parse','HEAD'],options).trim(),pinned);
execFileSync('git',['-C',perf,'diff','--exit-code',pinned,'--','server','src','package-lock.json'],options);
return (await import(pathToFileURL(path.join(perf,'server/worker.ts')).href)).handle;
}
export const config=JSON.parse(execFileSync(cli,['status','--workdir',fixture,'-o','json'],options));
assert.equal(config.API_URL,api);
export const sql=q=>execFileSync('docker',['exec','-i','supabase_db_veni_cold_auth_1124','psql','-XqAt','-U','postgres','-v','ON_ERROR_STOP=1'],{input:q,encoding:'utf8',stdio:['pipe','pipe','pipe']}).trim();
export function uuid(value){assert.ok(/^[a-f0-9-]{36}$/.test(value));return value;}
const fetchLocal=globalThis.fetch;
globalThis.fetch=(input,options={})=>{
  const url=new URL(input instanceof Request?input.url:input);
  assert.ok([api,browserAPI].includes(url.origin),'Only fixture issuer allowed');
  return fetchLocal(api+url.pathname+url.search,{...options,redirect:options.redirect??'manual',signal:AbortSignal.timeout(12000)});
};
export const auth=(p,o={})=>fetch(new URL(p,api),{...o,headers:{apikey:config.PUBLISHABLE_KEY,...o.headers}});
export const ok=async(r,name)=>{assert.ok(r.ok,name+' HTTP '+r.status);return r.json();};
export const bearer=t=>({Authorization:'Bearer '+t});
export const admin={...bearer(config.SERVICE_ROLE_KEY),apikey:config.SERVICE_ROLE_KEY};
export const post=(p,data,h={})=>auth(p,{method:'POST',headers:{...h,'Content-Type':'application/json'},body:JSON.stringify(data)});
const sdkDir=path.join(toolchain,'node_modules/@supabase/supabase-js');
assert.equal(JSON.parse(readFileSync(path.join(sdkDir,'package.json'))).version,'2.119.0');
assert.equal(JSON.parse(readFileSync(path.join(toolchain,'node_modules/playwright/package.json'))).version,'1.61.1');
assert.equal(process.versions.node,'24.17.0');
export const sdk=readFileSync(path.join(sdkDir,'dist/umd/supabase.js'));
assert.equal(createHash('sha256').update(sdk).digest('hex'),'a867edbcfb029370aeec7223dd6180b560b621fbe3bc64c6584fb0369d1b7bce');
export async function servers(clients){
  let handle;
  let env;
  if (providerOnly) {
    const {providerClient} = await import('./provider-client.mjs');
    handle = providerClient({client:clients.performance, origin:worker, auth, post});
  } else {
    handle = await pinnedWorker();
    env={PERFORMANCE_ORIGIN:worker,SUPABASE_URL:browserAPI,SUPABASE_PUBLISHABLE_KEY:config.PUBLISHABLE_KEY,
      PERFORMANCE_COOKIE_KEY:randomBytes(32).toString('base64url'),PERFORMANCE_OAUTH_CLIENT_ID:clients.performance.client_id,
      PERFORMANCE_OAUTH_CLIENT_SECRET:clients.performance.client_secret,ASSETS:{fetch:async()=>new Response(readFileSync(path.join(perf,'dist/index.html')),{headers:{'Content-Type':'text/html'}})}};
    // Use the actual SPA shell. Keep the browser's static asset requests in the same local build.
    env.ASSETS.fetch=async request=>{
      const name=new URL(request.url).pathname;
      const asset=name.startsWith('/assets/')?name.slice(1):'index.html';
      const file=path.resolve(perf,'dist',asset);
      if(!file.startsWith(path.resolve(perf,'dist')+path.sep)||!existsSync(file)) return new Response('',{status:404});
      return new Response(readFileSync(file),{headers:{'Content-Type':mime(file)}});
    };
  }
  const stats={ queryFields:false, cancellations:0, invalidCallback:false,callbackStatus:0};
  const marker=randomBytes(24).toString('hex');
  const wc=http.createServer(async(req,res)=>{
    try{
      const target=new URL(req.url,worker);
      assert.equal(target.origin,worker);
      if(target.searchParams.has('password')||target.searchParams.has('email')){stats.queryFields=true;res.writeHead(400);return res.end();}
      const data=[];for await(const b of req)data.push(b);
      const out=await handle(new Request(target,{method:req.method,headers:req.headers,...(data.length?{body:Buffer.concat(data)}:{})}),env);
      if(target.pathname==='/auth/veni/callback' && target.searchParams.has('error')){
        stats.cancellations++;
        stats.invalidCallback ||= target.searchParams.get('error')!=='access_denied'||target.searchParams.has('code')||
          out.status!==303||out.headers.get('location')!=='/'||out.headers.getSetCookie().some(s=>s.includes('vp_session='));
      }
      if(target.pathname==='/auth/veni/callback')stats.callbackStatus=out.status;
      for(const [k,v] of out.headers)if(k!=='set-cookie')res.setHeader(k,v);
      const cookies=out.headers.getSetCookie();if(cookies.length)res.setHeader('set-cookie',cookies);
      res.writeHead(out.status);res.end(Buffer.from(await out.arrayBuffer()));
    }catch{res.writeHead(500);res.end();}
  });
  const tmp=mkdtempSync(path.join(tmpdir(),'veni-loopback-tls-')),key=path.join(tmp,'key'),cert=path.join(tmp,'cert');
  let tls;
  try{
    execFileSync(process.env.OPENSSL_BIN || 'openssl',['req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=site.localhost','-addext','subjectAltName=DNS:site.localhost,DNS:provider.localhost','-keyout',key,'-out',cert],options);
    tls={key:readFileSync(key),cert:readFileSync(cert)};
  }finally{for(const f of [key,cert])if(existsSync(f))unlinkSync(f);rmdirSync(tmp);}
  const pin=createHash('sha256').update(new X509Certificate(tls.cert).publicKey.export({type:'spki',format:'der'})).digest('base64');
  const files=['account/settings/index.html','assets/css/account-v2.css','assets/js/connected-applications.mjs','assets/js/veni-oauth-clients.js'];
  const ssl=https.createServer(tls,(req,res)=>{
    try{
      const url=new URL(req.url,'https://'+req.headers.host);
      if(url.searchParams.has('password')||url.searchParams.has('email')){stats.queryFields=true;res.writeHead(400);return res.end();}
      if([worker,site,browserAPI].includes(url.origin)&&url.pathname==='/_loopback_proof'){res.writeHead(200,{'Content-Type':'text/plain'});return res.end(marker);}
      if(url.origin===worker){
        const up=http.request('http://127.0.0.1:57431'+url.pathname+url.search,{method:req.method,headers:req.headers},r=>{res.writeHead(r.statusCode,r.headers);r.pipe(res);});
        up.on('error',()=>{res.writeHead(502);res.end();});req.pipe(up);return;
      }
      if(url.origin===browserAPI && /^\/(auth|rest)\/v1\//.test(url.pathname)){
        const up=http.request(new URL(url.pathname+url.search,api),{method:req.method,headers:{...req.headers,host:'127.0.0.1:57421'}},r=>{res.writeHead(r.statusCode,r.headers);r.pipe(res);});
        up.on('error',()=>{res.writeHead(502);res.end();});req.pipe(up);return;
      }
      if(url.origin!==site || req.method!=='GET'){res.writeHead(404);return res.end();}
      let f=url.pathname.slice(1);if(!f||f.endsWith('/'))f+='index.html';
      const file=path.resolve(website,f);
      if(!file.startsWith(website+path.sep)||!existsSync(file)){res.writeHead(404);return res.end();}
      let bytes=files.includes(f)?gitBlob('HEAD',f):
        ['account/sign-in/index.html','assets/js/veni-account.js'].includes(f)?gitBlob('HEAD',f):readFileSync(file);
      if(f==='assets/js/supabase-config.js')bytes='window.VENI_SUPABASE='+JSON.stringify({url:browserAPI,publishableKey:config.PUBLISHABLE_KEY});
      if(f==='assets/js/veni-oauth-clients.js'){
        const binding=JSON.parse(readFileSync(path.join(root,'release-binding.json'),'utf8'));
        assert.equal(createHash('sha256').update(bytes).digest('hex'),binding.boundSHA256);
        assert.equal(bytes.toString().split(binding.uuid).length,2);
        const template=bytes.toString().replace(binding.uuid,'__FRESH_PERFORMANCE_STAGING_CLIENT_UUID__');
        assert.equal(createHash('sha256').update(template).digest('hex'),binding.templateSHA256);
        assert.equal(template.split('__FRESH_PERFORMANCE_STAGING_CLIENT_UUID__').length,2);
        const bound=template.replace('__FRESH_PERFORMANCE_STAGING_CLIENT_UUID__',clients.performance.client_id);
        // Only the disposable Reserve registration differs from the proposed live bytes.
        const reserveId='708f2b73-1c2c-4565-bf94-4325c4af0d31';
        assert.equal(bound.split(reserveId).length,2);
        bytes=bound.replace(reserveId,clients.reserve.client_id);
      }
      res.writeHead(200,{'Content-Type':mime(file),'Cache-Control':'no-store'});res.end(bytes);
    }catch{res.writeHead(500);res.end();}
  });
  const tlsPort = providerOnly ? 57443 : 443;
  const listen = (server, port) => new Promise((resolve, reject) =>
    server.once('error', reject).listen(port, '127.0.0.1', resolve));
  await listen(ssl, tlsPort);
  try {
    await listen(wc, 57431);
  } catch (error) {
    await new Promise(resolve => ssl.close(resolve));
    throw error;
  }
  return {stats,pin,marker,close:()=>Promise.all([ssl,wc].map(s=>new Promise(resolve=>{s.close(resolve);s.closeAllConnections();})))};
}
function mime(f){return ({'.html':'text/html','.js':'text/javascript','.mjs':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.webmanifest':'application/manifest+json'})[path.extname(f)]||'application/octet-stream';}
