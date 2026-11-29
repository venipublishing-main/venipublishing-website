import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';

// The calling harness has already verified the isolated Docker endpoint and loopback gateway.
function connection(project, sql, hold = false) {
  const child = spawn('docker', [
    'exec',
    '-i',
    'supabase_db_' + project,
    'psql',
    '-XqAt',
    '-v',
    'ON_ERROR_STOP=1',
    '-U',
    'postgres',
  ]);
  let diagnostic = '';
  child.stderr.on('data', (data) => {
    diagnostic += data;
  });
  child.stdout.resume();
  const done = new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('close', (code) => (code === 0 ? resolve() : reject(new Error(diagnostic))));
  });
  // Observation of the server wait graph below is the synchronization signal.
  if (hold) child.stdin.write(sql + '\n');
  else child.stdin.end(sql + '\n');
  return {
    done,
    release() {
      child.stdin.end('commit;\n');
    },
  };
}
async function until(db, condition) {
  const deadline = Date.now() + 20000;
  do {
    if (db('select exists(' + condition + ')') === 't') return;
    await delay(25);
  } while (Date.now() < deadline);
  throw new Error('Timed out observing the disposable PostgreSQL wait graph');
}
export function receiptFingerprint(db, q, kind, id) {
  const digest = db(`select encode(sha256(convert_to(veni_orders.receipt(${q(id)})::text,'UTF8')),'hex')`);
  console.log('PROVENANCE ' + JSON.stringify({ kind, id, digest }));
}

export async function checkAssociationRaces({
  raceTargets,
  project,
  db,
  q,
  A,
  B,
  envRow,
  first,
  discover,
  mainPrice,
  request,
  line,
  place,
  ok,
  read,
  invalid,
  pass,
  otherToken,
}) {
  assert.ok(['veni_c22r_upgrade', 'veni_c22r_clean', 'veni_c23_upgrade', 'veni_c23_clean'].includes(project));
  const customer = (account) => db('select customer_id from veni_billing.account where id=' + q(account));
  const proof = db('select verification from veni_billing.environment where id=' + q(envRow));
  assert.deepEqual(first.lines[0].scope, {
    payer: A.account,
    customer: customer(A.account),
    subject: 'environment',
    beneficiary: envRow,
    organisation: A.org,
    performance_org: A.env,
    reserve_business: null,
    verification: proof,
  });
  const [originalSchool, replacementSchool] = raceTargets;
  const originalProof = randomUUID(),
    replacementProof = randomUUID();
  const binding =
    db(`insert into veni_billing.environment(account_id,customer_id,organisation_id,performance_org,verification)
    values(${[A.account, customer(A.account), A.org, originalSchool, originalProof].map(q).join(',')}) returning id`);
  await discover(mainPrice, binding);
  const draft = request([line(mainPrice, binding)]);
  const idle =
    "select from pg_stat_activity where application_name='scope_gate' and state='idle in transaction'";
  const waiter =
    "select from pg_stat_activity w join pg_stat_activity g on g.pid=any(pg_blocking_pids(w.pid)) where g.application_name='scope_gate'";
  const deactivate = connection(
    project,
    `begin; set local application_name='scope_gate';
    update veni_billing.environment set active=false where id=${q(binding)};`,
    true,
  );
  let pending;
  try {
    await until(db, idle);
    pending = place(draft);
    await until(db, waiter);
  } finally {
    deactivate.release();
    await deactivate.done;
  }
  const denied = await pending;
  assert.equal(denied.status, 400);
  assert.equal(db('select count(*) from veni_orders.purchase where operation_key=' + q(draft.p_key)), '0');
  db('update veni_billing.environment set active=true where id=' + q(binding));
  // Hold the transaction after its scope was pinned. Then observe the competing writer behind that purchase.
  const gate = connection(
    project,
    "begin; set local application_name='scope_gate'; do $$begin perform pg_advisory_xact_lock(2202202); end$$;",
    true,
  );
  let writer;
  try {
    await until(db, idle);
    db(
      'create function veni_orders.fixture_scope_pause() returns trigger language plpgsql as $$begin perform pg_advisory_xact_lock(2202202); return new; end$$; create trigger fixture_scope_pause before insert on veni_orders.order_event for each row execute function veni_orders.fixture_scope_pause()',
    );
    pending = place(draft);
    await until(db, waiter);
    writer = connection(
      project,
      `begin; set local application_name='scope_reassociate';
      update veni_billing.environment set account_id=${q(B.account)},customer_id=${q(customer(B.account))},
      organisation_id=${q(B.org)},performance_org=${q(replacementSchool)},verification=${q(replacementProof)}
      where id=${q(binding)}; commit;`,
    );
    await until(
      db,
      "select from pg_stat_activity w join pg_stat_activity buyer on buyer.pid=any(pg_blocking_pids(w.pid)) join pg_stat_activity gate on gate.pid=any(pg_blocking_pids(buyer.pid)) where w.application_name='scope_reassociate' and gate.application_name='scope_gate'",
    );
  } finally {
    gate.release();
    await gate.done;
    if (writer) await writer.done;
    db(
      'drop trigger if exists fixture_scope_pause on veni_orders.order_event; drop function if exists veni_orders.fixture_scope_pause()',
    );
  }
  const purchased = await ok(await pending, 'order won race');
  assert.deepEqual(purchased.lines[0].scope, {
    payer: A.account,
    customer: customer(A.account),
    subject: 'environment',
    beneficiary: binding,
    organisation: A.org,
    performance_org: originalSchool,
    reserve_business: null,
    verification: originalProof,
  });
  assert.deepEqual(await ok(await place(draft), 'receipt after reassociation'), purchased);
  assert.deepEqual(await ok(await read(purchased.id), 'historical scope'), purchased);
  receiptFingerprint(db, q, 'original-environment', purchased.id);
  await invalid({ ...draft, p_key: randomUUID() });
  await invalid({ ...draft, p_account: B.account, p_key: randomUUID() }, otherToken);
  await discover(mainPrice, binding, B.account, otherToken);
  const replacement = await ok(
    await place(request([line(mainPrice, binding)], B.account), otherToken),
    'replacement scope',
  );
  assert.deepEqual(replacement.lines[0].scope, {
    payer: B.account,
    customer: customer(B.account),
    subject: 'environment',
    beneficiary: binding,
    organisation: B.org,
    performance_org: replacementSchool,
    reserve_business: null,
    verification: replacementProof,
  });
  receiptFingerprint(db, q, 'replacement-environment', replacement.id);
  pass(
    'C22-R02 observed both lock orderings: committed deactivation denied waiting purchase; reassociation waited behind accepted purchase. Original and replacement receipts pinned different payers, organisations, Performance targets and verification for the same association ID',
  );
}
