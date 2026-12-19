// Run from the pinned, fixture-adapted Reserve checkout on the combined loopback ledger.
import assert from 'node:assert/strict';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const local = file => import(pathToFileURL(resolve('local', file)));
const { sql, rpc } = await local('practitioner-schedules/fixture.mjs');
const { install, seed, configureHours } = await local('published-catalogue/fixture.mjs');
const { installFormReader, seedForm } = await local('published-catalogue/form-fixture.mjs');
const { installCommit } = await local('published-catalogue/commit-fixture.mjs');
const { commitHttp } = await local('published-catalogue/commit-http.mjs');
install();
installFormReader();
installCommit();
const business = await configureHours(await seed());
const ids = seedForm(business);
sql(`delete from reserve_internal.oauth_clients where client_id='${business.client.client_id}'`);
assert.deepEqual(await (await rpc(business.token, 'read_tenant_business_settings', {target:business.target})).json(), {error:'unauthorized'});
assert.equal(sql('select count(*) from reserve_internal.oauth_clients'),'0');
await commitHttp(business, ids);
const count = sql(`select count(*) from reserve_internal.appointments a
  join reserve_internal.appointment_history h on h.appointment_id=a.id and h.revision=1
  join reserve_internal.public_booking_principals p on p.tenant_id=a.tenant_id and p.id=a.origin_principal_id
  where a.tenant_id='${business.target}' and a.booking_source='PUBLIC_BOOKING'
    and a.actor_user_id is null and h.actor_user_id is null and h.actor_principal_id=p.id
    and p.active_transaction is null`);
assert.ok(Number(count) >= 2);
console.log('PASS public customer availability, commitment, attribution and recovery with empty Reserve operator registry');
