// Genuine bearer tokens and the installed #35 registry on a loopback-only stack.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
const { authorize, createBusiness, newUser, ok, registerClient, request, rpc, signIn, sql, uuid } =
  await import(pathToFileURL(resolve('local/practitioner-schedules/fixture.mjs')));
const user = await newUser(), peer = await newUser(), reserve = await registerClient(), sibling = await registerClient();
const id = uuid(reserve.client_id), sid = uuid(sibling.client_id);
const approved = () => sql(`insert into reserve_internal.oauth_clients values ('${id}')`);
const withdraw = () => sql(`delete from reserve_internal.oauth_clients where client_id='${id}'`);
const read = async (token, table, schema = 'reserve') => ok(await request('/rest/v1/' + table, {
  headers: {Authorization:'Bearer ' + token, 'Accept-Profile':schema},
}));
const token = await authorize(reserve,user.token), other = await authorize(reserve,peer.token);
const wrong = await authorize(sibling,user.token);
const call = (token, name, args) => rpc(token,name,args).then(ok);
const outcome = async (token,name,args) => {
  const response=await rpc(token,name,args);
  assert.equal(response.status,200,name);
  return response.json();
};
approved();
try {
  const {target, practitioner} = await createBusiness(token);
  const foreign = await createBusiness(other);
  const tables = ['tenants','memberships','roles','membership_roles','role_permissions','users','audit_events'];
  for (const table of tables) {
    assert.ok((await read(token,table)).length, table);
    for (const nonOperator of [user.token,wrong]) assert.deepEqual(await read(nonOperator,table),[],table);
  }
  assert.deepEqual((await read(token,'tenants?select=id')).map(r=>r.id),[target]);
  assert.deepEqual((await read(other,'tenants?select=id')).map(r=>r.id),[foreign.target]);
  assert.deepEqual(await read(token,'profiles?select=id','public'),[]);
  assert.deepEqual(await read(user.token,'profiles?select=id','public'),[{id:user.id}]);
  withdraw();
  assert.deepEqual(await read(token,'tenants'),[]);
  approved();
  const fresh = await authorize(reserve,await signIn(user));
  assert.equal(await call(fresh,'current_reserve_user',{}),user.id);
  const write = (name,args) => call(fresh,name,{target,...args});
  const details = {email:'operator@example.invalid',phone:'',hours:[['09:00','16:00'],null,null,null,null,null,null],
    min_notice_minutes:0,max_advance_days:30};
  assert.equal((await write('save_business_onboarding',{expected:0,details})).revision,1);
  assert.equal((await outcome(fresh,'save_business_onboarding',{target,expected:0,details})).error,'revision_conflict');
  assert.equal((await write('read_business_onboarding',{})).revision,1);
  const common = {name:'Synthetic',description:null,status:'ACTIVE',public_visible:true,sort_order:0};
  const attributes = {...common,category:null,duration_minutes:30,price_minor_units:null,currency_override:null,
    price_display:'HIDDEN',buffer_before_minutes:0,buffer_after_minutes:0,min_notice_minutes:null,max_advance_days:null,online_bookable:true};
  const args={kind:'service',request_key:randomUUID(),attributes};
  const item=await write('create_catalogue_item',args);
  assert.deepEqual(await write('create_catalogue_item',args),item);
  assert.equal((await outcome(fresh,'create_catalogue_item',{target,...args,attributes:{...attributes,name:'Changed'}})).error,'revision_conflict');
  assert.equal(sql(`select count(*) from reserve_internal.catalogue_create_receipts where tenant_id='${target}'`),'1');
  const location=await write('save_tenant_location',{location:null,expected:0,attributes:{...common,kind:'PHYSICAL',timezone_override:null}});
  for (const [kind,staff_id,service_id,location_id] of [
    ['STAFF_SERVICE',practitioner,item.service_id,null],['STAFF_LOCATION',practitioner,null,location.location_id],
    ['SERVICE_LOCATION',null,item.service_id,location.location_id],
  ]) {
    await write('save_tenant_eligibility',{link:null,expected:0,attributes:{kind,staff_id,service_id,location_id,
      enabled:true,duration_override_minutes:null,price_override_minor_units:null,buffer_before_override_minutes:null,
      buffer_after_override_minutes:null,online_bookable_override:null}});
  }
  const review=()=>write('read_business_onboarding',{});
  const activate=async()=>write('activate_business_onboarding',{review_key:(await review()).review_key});
  assert.equal((await activate()).status,'pending_entitlement');
  const pending=await review();
  await activate();
  assert.equal((await review()).revision,pending.revision);
  for (const actor of [wrong,user.token,other]) {
    for(const [op,body] of [['read_business_onboarding',{}],['save_business_onboarding',{expected:pending.revision,details}],
      ['read_publish_entitlement',{}],['activate_business_onboarding',{review_key:pending.review_key}],['create_catalogue_item',args]]) {
      assert.equal((await outcome(actor,op,{target,...body})).error,'tenant_unavailable',op);
    }
  }
  sql(`begin;
    insert into veni_account_entitlements.organizations values ('${target}');
    insert into veni_account_entitlements.reserve_businesses values ('${target}','${target}');
    insert into veni_account_entitlements.reserve_publish_grants values
      (gen_random_uuid(),'${target}','${target}','free_pilot',now()-interval '1 minute',now()+interval '1 hour',null);
    commit`);
  withdraw();
  assert.equal((await outcome(fresh,'activate_business_onboarding',{target,review_key:pending.review_key})).error,'tenant_unavailable');
  approved();
  assert.equal((await activate()).status,'activated');
  const active=await review();
  assert.equal((await activate()).revision,active.revision);
  sql(`update veni_account_entitlements.reserve_publish_grants set revoked_at=now() where business_id='${target}'`);
  assert.equal((await write('read_publish_entitlement',{})).entitled,false);
  assert.equal(await call(fresh,'current_reserve_user',{}),user.id);
  console.log('PASS M1 metadata, Account profile boundary, reauthorization, onboarding revision, catalogue replay and owner-only activation');

  // Evaluate the proposed hook against a genuine sibling session without installing it.
  // Emulate PostgREST role selection with its returned claims on this SQL connection.
  sql(`begin; insert into performance_internal.oauth_clients values ('${sid}');
    insert into veni_account_routing.oauth_clients values ('${sid}','performance_api');
    insert into public.products(slug,title,platform,status) values ('veni-performance','Synthetic Performance','veni-flow','active')
      on conflict (slug) do update set status='active';
    insert into public.entitlements(user_id,product_id) select '${user.id}',id from public.products where slug='veni-performance';
    commit`);
  const claims=JSON.parse(Buffer.from(wrong.split('.')[1],'base64url'));
  const literal=o=>JSON.stringify(o).replaceAll("'","''");
  const roleConnection = (role,input) => execFileSync('docker',['exec','-i','supabase_db_reserve_m32_local',
     'sh','-c','PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 "$@"','psql','-XqAt','-U',role,'-d','postgres','-v','ON_ERROR_STOP=1'],{input,encoding:'utf8'}).trim();
  const routed=JSON.parse(roleConnection('supabase_auth_admin',`begin;
    select veni_account_routing.access_token('${literal({user_id:user.id,claims})}'); rollback`)).claims;
  assert.equal(routed.role,'performance_api');
  assert.equal(roleConnection('authenticator',`begin; set local role performance_api; set local request.jwt.claims='${literal(routed)}';
    select public.performance_workspace()->>'user_id'; rollback`),user.id);
  assert.equal(sql("select has_schema_privilege('performance_api','reserve_internal','usage') or has_function_privilege('performance_api','public.reserve_workspace_context(uuid)','execute')"),'f');
  assert.equal((await outcome(wrong,'read_tenant_business_settings',{target})).error,'unauthorized');
  console.log('PASS synthetic Performance workspace under routed SQL role, Reserve admission isolated, Auth hook disabled');
} finally {
  withdraw();
}
