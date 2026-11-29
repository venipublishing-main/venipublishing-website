import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID, createHash } from 'node:crypto';

// The parent has already verified both Docker and the API origin. Every SQL session is local.
export async function checkFinance({
  project,
  db,
  rpc,
  ok,
  pass,
  owner,
  bursar,
  other,
  coach,
  A,
  envRow,
  personal,
  supplier,
  reserveToken,
  performanceToken,
  literal: q,
  expectedEntries = 21,
  upgrade,
}) {
  assert.ok(['veni_c23_upgrade', 'veni_c23_clean'].includes(project));
  const str = (value) => "'" + String(value).replaceAll("'", "''") + "'";
  const nonce = () => randomUUID();
  const finance = 'veni_finance.';
  function sql(statement) {
    return new Promise((resolve, reject) => {
      const child = spawn('docker', [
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
      ]);
      let output = '',
        error = '';
      child.stdout.on('data', (v) => (output += v));
      child.stderr.on('data', (v) => (error += v));
      child.on('error', reject);
      child.on('close', (code) => (code === 0 ? resolve(output.trim()) : reject(new Error(error.trim()))));
      child.stdin.end(statement);
    });
  }
  const plan = db(`insert into veni_orders.offer(supplier,product,capability,plan_code)
    values(${q(supplier)},'performance','workspace','c23-accrual') returning id`);
  function makePrice(id, rate) {
    return db(`insert into veni_orders.price_revision(offer,version,description,terms,cadence,subject,
      valid_during,currency,unit_minor,tax_rule,tax_bps) values(${q(id)},1,'Synthetic R500','Fixture only',
      'monthly','environment',tstzrange('2000-01-01',null,'[)'),'ZAR',50000,'synthetic_inclusive_v1',${rate}) returning id`);
  }
  const price = makePrice(plan, 0);
  const alternate = db(`insert into veni_orders.offer(supplier,product,capability,plan_code)
    values(${q(supplier)},'performance','workspace','c23-unsupported') returning id`);
  const badPrice = makePrice(alternate, 123);
  db(
    `insert into veni_orders.release values(${q(plan)},clock_timestamp(),'published'),(${q(alternate)},clock_timestamp(),'published')`,
  );
  const offers = await ok(
    await rpc('commercial_available_prices', { p_account: A.account, p_beneficiary: envRow }, owner.token),
    'price',
  );
  async function buy(id = price) {
    const line = {
      price: id,
      quantity: 1,
      beneficiary: envRow,
      scope_key: offers.find((o) => o.price === id).scope_key,
    };
    return (
      await ok(
        await rpc(
          'commercial_place_order',
          { p_account: A.account, p_supplier: supplier, p_currency: 'ZAR', p_key: nonce(), p_lines: [line] },
          owner.token,
        ),
        'finance source order',
      )
    ).id;
  }
  const [l01, l02, race, expired, random, unsupported] = await Promise.all([
    buy(),
    buy(),
    buy(),
    buy(),
    buy(),
    buy(badPrice),
  ]);
  const historical =
    db(`select l.purchase from veni_orders.order_line l join veni_billing.environment e on e.id=l.beneficiary
    where l.subject='environment' and (l.scope).payer<>e.account_id limit 1`);
  const family = db("select purchase from veni_orders.order_line where subject='dependent' limit 1");
  const pilot = db("select id from veni_orders.purchase where status='no_charge' limit 1");
  const digestOrder = () =>
    db("select md5(string_agg(veni_orders.receipt(id)::text,'' order by id)) from veni_orders.purchase");
  const before = digestOrder();
  if (upgrade) {
    assert.equal(db("select to_regnamespace('veni_finance') is null"), 't');
    upgrade();
  }
  assert.equal(db('select count(*) from supabase_migrations.schema_migrations'), String(expectedEntries));
  assert.equal(digestOrder(), before);
  assert.equal(db('select count(*) from veni_finance.entry'), '0');
  assert.equal(db('select count(*) from veni_finance.document'), '0');
  pass(
    'C23 populated immutable orders preserved; installation created no journal, invoice, revenue or payment',
  );
  const book = db(
    `insert into veni_finance.book(supplier,currency,policy) values(${q(supplier)},'ZAR','synthetic_accrual_v1') returning id`,
  );
  const altSupplier = db(
    "insert into veni_billing.supplier(legal_name,jurisdiction) values('Synthetic second entity','ZA') returning id",
  );
  const altBook = db(
    `insert into veni_finance.book(supplier,currency,policy) values(${q(altSupplier)},'ZAR','synthetic_accrual_v1') returning id`,
  );
  const day = "(now() at time zone 'UTC')::date";
  const period = db(
    `insert into veni_finance.period(book,days) values(${q(book)},daterange(${day},${day}+31,'[)')) returning id`,
  );
  db(`insert into veni_finance.period(book,days) values(${q(altBook)},daterange(${day},${day}+31,'[)'));
    insert into veni_finance.legal_revision(supplier,valid_from,legal_name,address,verification)
      values(${q(supplier)},${day},'Synthetic Supplier Ltd','Fixture address A',gen_random_uuid());
    insert into veni_finance.legal_revision(customer,valid_from,legal_name,address,verification)
      select distinct customer,${day},'Synthetic buyer '||customer,'Fixture address B',gen_random_uuid()
      from (select distinct customer from veni_orders.purchase) buyers`);
  const operator = 'c23_fixture_operator',
    observer = 'c23_fixture_observer';
  await sql(`create role ${operator} nologin; create role ${observer} nologin;
    grant veni_finance_operator to ${operator},${observer};
    insert into veni_finance.authority select ${q(book)},'${operator}',cap from unnest(array['issue','credit','fixtures','reconcile','close']) cap`);
  const asOperator = (statement, role = operator) => sql(`set session authorization ${role}; ${statement}`);
  function evidence(kind, order, amount, ref = nonce(), b = book, position = 1) {
    const basis = { refund: 'credit', return_unallocated: 'expired_receipt', chargeback: 'collect' }[kind];
    const related = basis
      ? db(`select evidence from veni_finance.entry where book=${q(b)} and purchase=${q(order)}
      and kind=${str(basis)} order by posted_at,id limit 1`)
      : '';
    const proof = createHash('sha256')
      .update('SYNTHETIC ' + ref)
      .digest('hex');
    return db(`insert into veni_finance.evidence(book,kind,external_ref,purchase,position,amount,effective_on,
      valid_until,policy,reason,proof_sha256,unconditional_right,related_fact) values(${q(b)},${str(kind)},${str(ref)},${q(order)},
      ${kind === 'credit' ? position : 'null'},${amount},${day},${kind === 'pilot' ? day + '+15' : 'null'},
      'synthetic_accrual_v1',${str('Synthetic reviewed ' + kind + ' fixture')},${str(proof)},${kind === 'issue'},${related ? q(related) : 'null'}) returning id`);
  }
  const call = (id, key, b = book) => `select veni_finance.execute_fact(${q(b)},${q(id)},${q(key)})`;
  async function apply(id, key = nonce(), b = book) {
    return JSON.parse(await asOperator(call(id, key, b)));
  }
  const act = (kind, target, n, ref) => apply(evidence(kind, target, n, ref));
  const byCode = (order, code) =>
    Number(db(`select veni_finance.balance(${q(book)},${q(order)},${str(code)})`));
  const documents = (account, token, id = null) =>
    rpc('commercial_financial_documents', { p_account: account, p_document: id }, token);
  const counts = () =>
    db(
      `select json_build_array(${['entry', 'posting', 'document', 'document_line', 'operation', 'exception']
        .map((table) => '(select count(*) from ' + finance + table + ')')
        .join(',')})`,
    );
  const issue = evidence('issue', l01, 50000, 'L01-invoice'),
    key = nonce();
  await assert.rejects(asOperator(call(issue, key), observer), /authority required/);
  await assert.rejects(apply(issue, key, altBook), /authority required/);
  await sql(`insert into veni_finance.authority values(${q(altBook)},'${operator}','issue')`);
  await assert.rejects(
    apply(evidence('issue', l01, 50000, 'wrong-supplier', altBook), nonce(), altBook),
    /scope or effective date/,
  );
  await assert.rejects(act('issue', unsupported, 50000), /cannot be invoiced/);
  await assert.rejects(act('issue', l01, 49999), /cannot be invoiced/);
  // Abort after each successive class of write and prove that neither a serial nor a posting survives.
  for (const table of ['entry', 'document', 'document_line', 'posting', 'operation']) {
    const start = counts();
    await sql(`create function veni_finance.fixture_abort() returns trigger language plpgsql as $$begin raise exception 'fixture abort'; end$$;
      create trigger fixture_abort before insert on veni_finance.${table} for each row execute function veni_finance.fixture_abort()`);
    try {
      await assert.rejects(apply(issue, key), /fixture abort/);
    } finally {
      await sql(
        `drop trigger fixture_abort on veni_finance.${table}; drop function veni_finance.fixture_abort()`,
      );
    }
    assert.equal(counts(), start);
  }
  const invoices = await Promise.all(Array.from({ length: 6 }, () => apply(issue, key)));
  for (const r of invoices) assert.deepEqual(r, invoices[0]);
  const invoice = invoices[0].document;
  await assert.rejects(apply(issue, nonce()), /already recorded/);
  await assert.rejects(act('issue', l01, 50000), /cannot be invoiced/);
  const collection = evidence('collect', l01, 50000, 'L01-collection');
  await assert.rejects(apply(collection, key), /key conflict/);
  assert.equal(byCode(l01, 'receivable'), 50000);
  assert.equal(byCode(l01, 'deferred'), -50000);
  await apply(collection);
  await act('fee', l01, 1550, 'L01-fee');
  await act('settle', l01, 48450, 'L01-bank');
  const pre = Object.fromEntries(
    ['receivable', 'clearing', 'bank', 'deferred', 'fee_expense', 'service_revenue'].map((c) => [
      c,
      byCode(l01, c),
    ]),
  );
  assert.deepEqual(Object.values(pre), [0, 0, 48450, -50000, 1550, 0]);
  console.log('BALANCE L01 before fulfilment ' + JSON.stringify(pre));
  await act('deliver', l01, 50000);
  assert.equal(byCode(l01, 'service_revenue'), -50000);
  pass(
    'L01 gross R500 retained, separate R15.50 fee, R484.50 bank; recognition only after synthetic fulfilment',
  );
  const competing = await Promise.allSettled([act('issue', l02, 50000), act('issue', l02, 50000)]);
  assert.equal(competing.filter((r) => r.status === 'fulfilled').length, 1);
  assert.match(competing.find((r) => r.status === 'rejected').reason.message, /cannot be invoiced/);
  const invoice2 = competing.find((r) => r.status === 'fulfilled').value;
  await act('collect', l02, 50000);
  await act('settle', l02, 50000);
  const credit = await act('credit', l02, 10000);
  assert.equal(byCode(l02, 'refund_due'), -10000);
  assert.equal(byCode(l02, 'deferred'), -40000);
  assert.equal(
    db(`select original from veni_finance.document where id=${q(credit.document)}`),
    invoice2.document,
  );
  await act('refund', l02, 10000, 'L02-refund');
  await assert.rejects(act('refund', l02, 1), /exceeded/);
  await act('deliver', l02, 40000);
  assert.deepEqual(
    ['refund_due', 'deferred', 'bank', 'service_revenue'].map((c) => byCode(l02, c)),
    [0, 0, 40000, -40000],
  );
  await act('issue', race, 50000);
  const races = await Promise.allSettled([act('credit', race, 30000), act('credit', race, 30000)]);
  assert.equal(races.filter((r) => r.status === 'fulfilled').length, 1);
  assert.match(races.find((r) => r.status === 'rejected').reason.message, /credit exceeds/);
  assert.equal(byCode(race, 'receivable'), 20000);
  pass(
    'L02 R100 paid credit and evidenced refund, R400 earned; concurrent R300 credits produced one note and one obligation reduction',
  );
  await act('expired_receipt', expired, 50000, 'L03-expired');
  assert.equal(byCode(expired, 'unallocated'), -50000);
  assert.equal(
    db(
      `select count(*) from veni_finance.exception x join veni_finance.entry j on j.id=x.entry where j.purchase=${q(expired)}`,
    ),
    '1',
  );
  await assert.rejects(act('issue', expired, 50000), /cannot be invoiced/);
  await act('return_unallocated', expired, 50000);
  assert.equal(byCode(expired, 'unallocated'), 0);
  pass(
    'L03 expired-order cash held as an unallocated liability, exception recorded, evidenced return balanced',
  );
  const beforePilot = db('select count(*) from veni_finance.entry');
  const free = await act('pilot', pilot, 0);
  assert.equal(free.entry, null);
  await assert.rejects(act('collect', pilot, 1), /positive consideration/);
  assert.equal(db('select count(*) from veni_finance.entry'), beforePilot);
  pass('L04 bounded complimentary evidence retained with zero journal, payment, revenue or grant');
  const historicalTotal = Number(
    db('select total_minor from veni_orders.purchase where id=' + q(historical)),
  );
  const oldInvoice = await act('issue', historical, historicalTotal);
  const history = (
    await ok(await documents(A.account, owner.token, oldInvoice.document), 'historical invoice')
  )[0];
  const originalLine = JSON.parse(
    db('select to_jsonb(l) from veni_orders.order_line l where purchase=' + q(historical)),
  );
  assert.deepEqual(history.lines[0].source_line, originalLine);
  assert.notEqual(
    originalLine.scope.performance_org,
    db('select performance_org from veni_billing.environment where id=' + q(originalLine.beneficiary)),
  );
  assert.equal(history.supplier_snapshot.supplier, supplier);
  assert.equal(history.customer_snapshot.customer, history.order_snapshot.customer);
  const creditedTax = [];
  for (const n of [1, 49, historicalTotal - 50]) {
    const note = await act('credit', historical, n);
    creditedTax.push(Number(db('select tax_minor from veni_finance.document where id=' + q(note.document))));
  }
  assert.equal(
    creditedTax.reduce((a, b) => a + b, 0),
    originalLine.tax_minor,
  );
  assert.equal(byCode(historical, 'receivable'), 0);
  const familyAmount = Number(db('select total_minor from veni_orders.purchase where id=' + q(family)));
  const familyInvoice = await act('issue', family, familyAmount);
  const familyDoc = (
    await ok(await documents(personal, owner.token, familyInvoice.document), 'personal document')
  )[0];
  assert.equal(familyDoc.lines[0].source_line.scope.subject, 'dependent');
  assert.ok(familyDoc.lines[0].source_line.scope.verification);
  assert.equal((await ok(await documents(A.account, bursar.token, invoice), 'manager read')).length, 1);
  assert.deepEqual(await ok(await documents(A.account, other.token, invoice), 'unrelated read'), []);
  for (const token of [reserveToken, performanceToken]) {
    const res = await documents(A.account, token, invoice);
    assert.ok([401, 403].includes(res.status));
  }
  db(
    `insert into veni_billing.actor_grant(account_id,person_id,role) values(${q(A.account)},${q(coach.party)},'viewer')`,
  );
  try {
    assert.equal((await ok(await documents(A.account, coach.token, invoice), 'viewer read')).length, 1);
  } finally {
    db(
      `delete from veni_billing.actor_grant where account_id=${q(A.account)} and person_id=${q(coach.party)}`,
    );
  }
  assert.deepEqual(await ok(await documents(A.account, coach.token, invoice), 'revoked read'), []);
  pass(
    'C23 historical beneficiary and legal snapshots, split synthetic tax credits, owner/manager/viewer reads and revoked/delegated/cross-payer denials',
  );
  await act('issue', random, 50000);
  let seed = 1234,
    collected = 0;
  for (let i = 0; i < 12; i++) {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    const n = 1 + (seed % 1900);
    collected += n;
    await act('collect', random, n);
  }
  assert.equal(byCode(random, 'clearing'), collected);
  assert.equal(byCode(random, 'receivable'), 50000 - collected);
  // Each malformed write uses a valid fresh source, period and principal inside a single disposable transaction.
  const probe = evidence('collect', random, 5, 'balance-probe');
  const j = nonce();
  const entrySQL = `insert into veni_finance.entry(id,book,period,evidence,purchase,kind,effective_on,actor)
      values(${q(j)},${q(book)},${q(period)},${q(probe)},${q(random)},'collect',${day},session_user);`;
  const row = (b, id, code, n) =>
    `insert into veni_finance.posting values(${q(b)},${q(id)},${str(code)},${n});`;
  for (const [body, pattern] of [
    [entrySQL, /empty or unbalanced/],
    [entrySQL + row(book, j, 'bank', 5), /unbalanced/],
    [row(book, nonce(), 'bank', 1), /sealed or unavailable/],
    [entrySQL + row(altBook, j, 'bank', 5), /sealed or unavailable/],
    [entrySQL + row(book, j, 'invalid', 5), /foreign key/],
    [row(book, invoices[0].entry, 'bank', 1), /sealed/],
  ]) {
    await assert.rejects(sql('begin;' + body + 'commit;'), pattern);
  }
  await assert.rejects(
    sql(
      `insert into veni_finance.book(supplier,currency,policy) values(${q(supplier)},'USD','synthetic_accrual_v1')`,
    ),
    /check constraint/,
  );
  await assert.rejects(
    sql(`insert into veni_finance.evidence select * from veni_finance.evidence where id=${q(collection)}`),
    /duplicate/,
  );
  await assert.rejects(
    sql(`insert into veni_finance.evidence(book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256)
    select book,kind,'rewrapped-collection',purchase,amount,effective_on,policy,reason,proof_sha256
    from veni_finance.evidence where id=${q(collection)}`),
    /duplicate key/,
  );
  await assert.rejects(
    sql(`insert into veni_finance.evidence(book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256,source_environment)
    select book,kind,'wrong-environment',purchase,amount,effective_on,policy,reason,repeat('a',64),'live'
    from veni_finance.evidence where id=${q(collection)}`),
    /check constraint/,
  );
  pass(
    'L06 deterministic variable allocations conserved; empty, unbalanced, orphan, cross-book, sealed and wrong-currency writes denied',
  );
  await act('chargeback', l01, 3000, 'L08-dispute');
  assert.equal(byCode(l01, 'dispute_loss'), 3000);
  assert.equal(byCode(l01, 'service_revenue'), -50000);
  assert.equal(byCode(l01, 'bank'), 45450);
  await assert.rejects(act('chargeback', l01, 49000), /exceeded/);
  pass(
    'L08 synthetic R30 bank removal linked to dispute loss after fulfilment; original R500 revenue retained',
  );
  function batch(clean) {
    const id =
      db(`insert into veni_finance.statement_batch(book,days,digest) values(${q(book)},daterange(${day},${day}+1,'[)'),
      encode(sha256(convert_to(gen_random_uuid()::text,'UTF8')),'hex')) returning id`);
    db(`insert into veni_finance.statement_line select ${q(id)},row_number() over(order by e.external_ref),e.external_ref,e.kind,
      case when e.external_ref='L08-dispute' and ${!clean} then 'USD' else 'ZAR' end,
      e.amount+case when e.external_ref='L01-fee' and ${!clean} then 1 else 0 end
      from veni_finance.evidence e join veni_finance.entry j on j.evidence=e.id where e.book=${q(book)}
      and e.kind in ('collect','fee','settle','refund','expired_receipt','return_unallocated','chargeback')
      and (${clean} or e.external_ref<>'L02-refund')`);
    if (!clean)
      db(`insert into veni_finance.statement_line values(${q(id)},990,'L01-bank','settle','ZAR',48450),
      (${q(id)},991,'unknown-statement','collect','ZAR',700)`);
    return id;
  }
  const reportKey = nonce(),
    badBatch = batch(false);
  const reportQuery = (id, k) => `select veni_finance.reconcile(${q(book)},${q(id)},${q(k)})`;
  await assert.rejects(asOperator(reportQuery(badBatch, key)), /key conflict/);
  const report = await asOperator(reportQuery(badBatch, reportKey));
  assert.equal(await asOperator(reportQuery(badBatch, reportKey)), report);
  const groups = (id) =>
    JSON.parse(
      db(`select jsonb_object_agg(result,n) from (select result,count(*) n from veni_finance.reconciliation_item
    where reconciliation=${q(id)} group by result) x`),
    );
  const actual = groups(report);
  assert.equal(actual.duplicate, 2);
  assert.equal(actual.missing_statement, 1);
  assert.equal(actual.missing_journal, 1);
  assert.equal(actual.mismatch, 2);
  const goodBatch = batch(true);
  await assert.rejects(asOperator(reportQuery(goodBatch, reportKey)), /key conflict/);
  const cleanReport = await asOperator(reportQuery(goodBatch, nonce()));
  assert.deepEqual(Object.keys(groups(cleanReport)), ['matched']);
  await assert.rejects(
    sql(`insert into veni_finance.statement_line values(${q(goodBatch)},995,'late','fee','ZAR',1)`),
    /sealed/,
  );
  console.log('RECONCILIATION ' + JSON.stringify({ exceptions: actual, exact: groups(cleanReport) }));
  pass(
    'L05 unmatched, missing, duplicate, fee and currency mismatches remained recorded; exact statement reconciled in a new sealed batch',
  );
  const closeKey = nonce();
  const close = `select veni_finance.close_period(${q(book)},${q(period)},${q(closeKey)})`;
  await assert.rejects(asOperator(`select veni_finance.close_period(${q(book)},${q(period)},${q(reportKey)})`), /key conflict/);
  assert.equal(await asOperator(close), period);
  assert.equal(await asOperator(close), period);
  await assert.rejects(act('collect', random, 1), /period unavailable/);
  await assert.rejects(sql('delete from veni_finance.period_close'), /immutable/);
  await assert.rejects(sql('update veni_finance.period set days=days'), /immutable/);
  assert.deepEqual(await apply(issue, key), invoices[0]);
  const fingerprint = (id) =>
    db(`select encode(sha256(convert_to((to_jsonb(d)||jsonb_build_object('lines',
    (select jsonb_agg(to_jsonb(l) order by position) from veni_finance.document_line l where document=d.id)))::text,'UTF8')),'hex')
    from veni_finance.document d where id=${q(id)}`);
  const familyHash = fingerprint(familyInvoice.document);
  console.log(
    'FINANCE_RESTORE ' +
      JSON.stringify({
        book,
        issue,
        key,
        receipt: invoices[0],
        document: familyInvoice.document,
        familyHash,
        historical: oldInvoice.document,
        historicalHash: fingerprint(oldInvoice.document),
        operator,
      }),
  );
  pass('L07 lost invoice response recovered after period close; restore replay input captured');
  return {
    async afterDeletion() {
      assert.equal(fingerprint(familyInvoice.document), familyHash);
      assert.equal(
        db(`select p.login_id is null from veni_finance.document d join veni_billing.party p
      on p.id=(d.customer_snapshot->>'customer')::uuid where d.id=${q(familyInvoice.document)}`),
        't',
      );
      const res = await documents(personal, owner.token, familyInvoice.document);
      assert.ok([401, 403].includes(res.status));
      pass(
        'C23 buyer Auth deletion retained the complete financial document, legal identity, journal and original dependent scope',
      );
    },
  };
}
