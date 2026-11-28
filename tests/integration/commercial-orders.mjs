import assert from 'node:assert/strict';
import { checkAssociationRaces, receiptFingerprint } from './commercial-scope-races.mjs';
import { randomUUID } from 'node:crypto';

// Called with the genuine C2.1 identities and verified bindings on each isolated C2.2 fixture.
export async function checkOrders({
  raceTargets,
  project,
  db,
  rpc,
  ok,
  denied,
  pass,
  owner,
  bursar,
  other,
  coach,
  viewer,
  A,
  B,
  personal,
  supplier,
  envRow,
  secondBinding,
  practiceBinding,
  reserveToken,
  performanceToken,
  literal,
}) {
  const q = literal;
  const now = 'clock_timestamp()';
  const past = "'2000-01-01 UTC'::timestamptz";
  const span = (start = past, end = 'null') => `tstzrange(${start},${end},'[)')`;
  db(`insert into veni_billing.supplier_revision(supplier_id,effective_from,registered_name,tax_status,verification)
      values(${q(supplier)},${past},'Synthetic review supplier','unverified',gen_random_uuid());
      insert into veni_orders.product values ('performance'),('reserve'),('synthetic_fixture');
      insert into veni_orders.capability values ('performance','workspace'),('reserve','workspace'),('synthetic_fixture','personal_demo'),('synthetic_fixture','dependent_demo')`);
  function offer(code, source = supplier, product = 'performance', capability = 'workspace') {
    return db(`insert into veni_orders.offer(supplier,product,capability,plan_code)
      values(${q(source)},'${product}','${capability}','${code}') returning id`);
  }
  function price(
    plan,
    {
      amount = 101,
      subject = 'environment',
      cadence = 'monthly',
      period = span(),
      version = 1,
      currency = 'ZAR',
    } = {},
  ) {
    return db(`insert into veni_orders.price_revision(offer,version,description,terms,cadence,
      subject,valid_during,currency,unit_minor,tax_rule,tax_bps) values
      (${q(plan)},${version},'Synthetic plan','Synthetic terms v${version}','${cadence}','${subject}',
      ${period},'${currency}',${amount},'synthetic_inclusive_v1',2000) returning id`);
  }
  const release = (plan, status) =>
    db(`insert into veni_orders.release values(${q(plan)},${now},'${status}')`);
  const plan = offer('org');
  const mainPrice = price(plan);
  const scopeKeys = new Map();
  const line = (priceId = mainPrice, target = envRow, quantity = 1) => ({
    scope_key: scopeKeys.get(target) ?? '0'.repeat(64),
    price: priceId,
    beneficiary: target,
    quantity,
  });
  const request = (lines = [line()], account = A.account) => ({
    p_account: account,
    p_key: randomUUID(),
    p_supplier: supplier,
    p_currency: 'ZAR',
    p_lines: lines,
  });
  const place = (body, token = bursar.token) => rpc('commercial_place_order', body, token);
  const prices = (target, account = A.account, token = bursar.token) =>
    rpc('commercial_available_prices', { p_account: account, p_beneficiary: target }, token);
  async function discover(priceId, target, account = A.account, token = bursar.token) {
    const matches = await ok(await prices(target, account, token), 'discover verified target');
    const key = matches.find((p) => p.price === priceId)?.scope_key;
    assert.match(key ?? '', /^[0-9a-f]{64}$/);
    scopeKeys.set(target, key);
  }
  const read = (id, account = A.account, token = bursar.token) =>
    rpc('commercial_order_receipt', { p_account: account, p_order: id }, token);
  const invalid = async (body, token) => {
    const response = await place(body, token);
    assert.ok([400, 403, 409].includes(response.status), 'rejection status ' + response.status);
  };
  const count = (table) => Number(db('select count(*) from veni_orders.' + table));
  const counts = () => ['purchase', 'order_line', 'order_event'].map(count);
  const productState = () =>
    db(`select jsonb_build_array(
    (select md5(string_agg(to_jsonb(r)::text,'' order by id)) from performance.role_assignments r),
    (select md5(string_agg(to_jsonb(m)::text,'' order by organization_id,user_id)) from performance.organization_users m),
    (select md5(string_agg(to_jsonb(e)::text,'' order by user_id,product_id)) from public.entitlements e))`);
  const beforeRoles = productState();
  assert.deepEqual(await ok(await prices(envRow), 'unpublished list'), []);
  await invalid(request());
  release(plan, 'published');
  await discover(mainPrice, envRow);
  assert.deepEqual(
    (await ok(await prices(envRow), 'published list')).map((x) => x.price),
    [mainPrice],
  );
  assert.deepEqual(await ok(await prices(secondBinding), 'unrelated target'), []);
  for (const target of [secondBinding, practiceBinding, coach.party])
    await invalid(request([line(mainPrice, target)]));
  db(`update veni_billing.environment set active=false where id=${q(envRow)}`);
  await invalid(request());
  db(`update veni_billing.environment set active=true where id=${q(envRow)}`);
  for (const token of [other.token, coach.token, viewer.token, reserveToken, performanceToken])
    await denied(await place(request(), token));
  const foreignSupplier = db(
    "insert into veni_billing.supplier(legal_name,jurisdiction) values('Synthetic other','ZA') returning id",
  );
  const foreignOffer = offer('other', foreignSupplier);
  const foreignPrice = price(foreignOffer);
  release(foreignOffer, 'published');
  await invalid(request([line(foreignPrice)]));
  // The same held JWT loses write authority as soon as its manager grant is removed.
  const manager =
    db(`delete from veni_billing.actor_grant where account_id=${q(A.account)} and person_id=${q(bursar.party)}
    returning row_to_json(actor_grant)`);
  try {
    await denied(await place(request()));
  } finally {
    db(`insert into veni_billing.actor_grant(account_id,person_id,role,starts_at,ends_at)
    select account_id,person_id,role,starts_at,ends_at from json_populate_record(null::veni_billing.actor_grant,'${manager}')`);
  }
  const req = request();
  await invalid({ ...req, p_supplier: foreignSupplier });
  await invalid({ ...req, p_currency: 'USD' });
  const receipts = await Promise.all(
    Array.from({ length: 8 }, async () => ok(await place(req), 'concurrent order')),
  );
  const first = receipts[0];
  for (const receipt of receipts) assert.deepEqual(receipt, first);
  assert.deepEqual(counts(), [1, 1, 1]);
  assert.equal(first.customer, db('select customer_id from veni_billing.account where id=' + q(A.account)));
  assert.equal(first.supplier_name, 'Synthetic review supplier');
  assert.equal(first.actor, bursar.party);
  assert.equal(first.gross_minor, 101);
  assert.equal(first.tax_minor, 17);
  assert.equal(first.net_minor, 84);
  assert.equal(first.total_minor, 101);
  assert.equal(first.status, 'payable');
  assert.deepEqual(await ok(await place(req), 'lost response'), first);
  await invalid({ ...req, p_lines: [line(mainPrice, envRow, 2)] });
  assert.deepEqual(await ok(await read(first.id), 'receipt'), first);
  assert.deepEqual(
    await ok(
      await place({
        ...req,
        p_lines: [{ quantity: 1, beneficiary: envRow, price: mainPrice, scope_key: scopeKeys.get(envRow) }],
      }),
      'canonical JSON retry',
    ),
    first,
  );
  db(
    `insert into veni_billing.actor_grant(account_id,person_id,role) values(${q(A.account)},${q(coach.party)},'viewer')`,
  );
  try {
    assert.deepEqual(await ok(await read(first.id, A.account, coach.token), 'viewer receipt'), first);
    await denied(await place(request(), coach.token));
  } finally {
    db(
      `delete from veni_billing.actor_grant where account_id=${q(A.account)} and person_id=${q(coach.party)}`,
    );
  }
  for (const [account, token] of [
    [B.account, other.token],
    [A.account, other.token],
  ]) {
    const response = await read(first.id, account, token);
    assert.equal(response.status, 200);
    assert.ok(['', 'null'].includes(await response.text()));
  }
  pass(
    'C22 04-09 server totals, direct manager, two school bindings sharing coach, foreign supplier, unrelated/delegated actors, eight concurrent submissions, canonical retry and conflict',
  );

  const finite = offer('finite');
  release(finite, 'published');
  const boundary = db("select clock_timestamp()+interval '5 seconds'");
  const cut = "'" + boundary + "'::timestamptz";
  const old = price(finite, { period: span(past, cut), cadence: 'annual' });
  const historicalRequest = request([line(old)]);
  const ordered = await ok(await place(historicalRequest), 'old revision');
  const successor = price(finite, { version: 2, period: span(cut), amount: 205, cadence: 'once_off' });
  assert.throws(() => price(finite, { version: 3, period: span() }));
  assert.equal(
    db(`select (select valid_during @> ${cut} from veni_orders.price_revision where id=${q(old)})
    or not (select valid_during @> ${cut} from veni_orders.price_revision where id=${q(successor)})`),
    'f',
  );
  await invalid(request([line(successor)]));
  db(`select pg_sleep(greatest(0,extract(epoch from (${cut}-clock_timestamp()))))`);
  await invalid(request([line(old)]));
  const revised = await ok(await place(request([line(successor)])), 'new revision');
  assert.equal(revised.total_minor, 205);
  assert.equal(revised.lines[0].terms, 'Synthetic terms v2');
  release(finite, 'retired');
  release(finite, 'published'); // A scheduled publication cannot reverse retirement.
  await invalid(request([line(successor)]));
  assert.deepEqual(await ok(await read(ordered.id), 'historical receipt'), ordered);
  assert.equal(ordered.lines[0].terms, 'Synthetic terms v1');
  assert.deepEqual(await ok(await place(historicalRequest), 'retry after retirement'), ordered);
  pass(
    'C22 01-03 exact inclusive start/exclusive end, nonoverlap, unpublished/future/expired/retired denial and immutable prior price and terms',
  );

  const body = request();
  for (const quantity of [0, -1, 1.25, 1001, '1', null])
    await invalid({ ...body, p_lines: [line(mainPrice, envRow, quantity)] });
  for (const field of ['amount', 'unit_minor', 'discount_bps', 'tax_bps', 'total_minor'])
    await invalid({ ...body, p_lines: [{ ...line(), [field]: 1 }] });
  await invalid({ ...body, p_lines: [] });
  await invalid({ ...body, p_lines: Array(21).fill(line()) });
  const big = offer('maximum');
  const bigPrice = price(big, { amount: 10000000000 });
  release(big, 'published');
  const maximum = await ok(await place(request([line(bigPrice, envRow, 100)])), 'maximum order');
  assert.equal(maximum.gross_minor, 1000000000000);
  assert.equal(maximum.tax_minor, 166666666667);
  await invalid(request([line(bigPrice, envRow, 101)]));
  assert.throws(() => price(offer('bad-currency'), { currency: 'USD' }));
  assert.throws(() => price(offer('negative'), { amount: -1 }));
  function promotion(rate, account = A.account, period = span(past, "clock_timestamp()+interval '1 day'")) {
    return db(`insert into veni_orders.promotion(price,account,valid_during,discount_bps)
      values(${q(mainPrice)},${q(account)},${period},${rate}) returning id`);
  }
  for (const rate of [-1, 0, 10000]) assert.throws(() => promotion(rate));
  const promo = promotion(5000);
  const promoted = () => request([{ ...line(), promotion: promo }, line()]);
  await invalid(request([{ ...line(mainPrice, secondBinding), promotion: promo }], B.account), other.token);
  await invalid(
    request([{ ...line(), promotion: promotion(100, A.account, span(past, "'2001-01-01 UTC'")) }]),
  );
  const racers = await Promise.all([place(promoted()), place(promoted())]);
  assert.equal(racers.filter((x) => x.ok).length, 1);
  assert.equal(racers.find((x) => !x.ok).status, 409);
  const sale = await ok(
    racers.find((x) => x.ok),
    'bounded promotion',
  );
  assert.equal(sale.lines[0].discount_minor, 51); // 50.5 cents rounds up.
  assert.deepEqual(
    [sale.gross_minor, sale.discount_minor, sale.tax_minor, sale.net_minor, sale.total_minor],
    [202, 51, 25, 126, 151],
  );
  const baseline = counts();
  const retry = request();
  db(
    "create function veni_orders.fixture_fail() returns trigger language plpgsql as $$begin raise exception 'fixture rollback'; end$$; create trigger fixture_fail before insert on veni_orders.order_event for each row execute function veni_orders.fixture_fail()",
  );
  try {
    assert.equal((await place(retry)).ok, false);
  } finally {
    db('drop trigger fixture_fail on veni_orders.order_event; drop function veni_orders.fixture_fail()');
  }
  assert.deepEqual(counts(), baseline);
  await ok(await place(retry), 'recovered retry');
  pass(
    'C22 10-11 bounded quantity/currency/amount, aggregate limit, two-line tax and discount rounding, one concurrent redemption and atomic final-event failure/retry',
  );

  const pilot = offer('pilot', supplier, 'synthetic_fixture', 'personal_demo');
  const free = price(pilot, { amount: 0, cadence: 'complimentary', subject: 'self' });
  release(pilot, 'published');
  await discover(free, owner.party, personal, owner.token);
  const freeReq = request([line(free, owner.party)], personal);
  const gift = await ok(await place(freeReq, owner.token), 'personal complimentary');
  assert.equal(gift.status, 'no_charge');
  assert.deepEqual([gift.gross_minor, gift.discount_minor, gift.tax_minor, gift.total_minor], [0, 0, 0, 0]);
  assert.equal(
    db(`select prior_state||'/'||outcome from veni_orders.order_event where purchase=${q(gift.id)}`),
    'draft/no_charge',
  );
  const family = offer('family', supplier, 'synthetic_fixture', 'dependent_demo');
  const childPrice = price(family, { subject: 'dependent' });
  release(family, 'published');
  await invalid(request([line(childPrice, coach.party)], personal), owner.token);
  const proof = randomUUID();
  db(
    `insert into veni_billing.dependent_beneficiary(account_id,person_id,verification) values(${q(personal)},${q(coach.party)},${q(proof)})`,
  );
  await discover(childPrice, coach.party, personal, owner.token);
  const familyReq = request([line(childPrice, coach.party)], personal);
  const familyReceipt = await ok(await place(familyReq, owner.token), 'verified dependent');
  assert.deepEqual(familyReceipt.lines[0].scope, {
    payer: personal,
    customer: owner.party,
    subject: 'dependent',
    beneficiary: coach.party,
    verification: proof,
    organisation: null,
    performance_org: null,
    reserve_business: null,
  });
  assert.deepEqual(gift.lines[0].scope, {
    ...familyReceipt.lines[0].scope,
    subject: 'self',
    beneficiary: owner.party,
    verification: null,
  });
  const reservePlan = offer('practice', supplier, 'reserve');
  const reservePrice = price(reservePlan, { amount: 0, cadence: 'complimentary' });
  release(reservePlan, 'published');
  await discover(reservePrice, practiceBinding);
  const practice = await ok(
    await place(request([line(reservePrice, practiceBinding)])),
    'Reserve verified environment',
  );
  for (const [kind, receipt] of [
    ['self', gift],
    ['dependent', familyReceipt],
    ['reserve', practice],
  ])
    receiptFingerprint(db, q, kind, receipt.id);
  const reserveScope = practice.lines[0].scope;
  assert.equal(
    reserveScope.reserve_business,
    db('select reserve_business from veni_billing.environment where id=' + q(practiceBinding)),
  );
  assert.equal(reserveScope.performance_org, null);
  assert.equal(reserveScope.organisation, A.org);
  assert.equal(
    reserveScope.verification,
    db('select verification from veni_billing.environment where id=' + q(practiceBinding)),
  );
  for (const [product, institutional, wrong] of [
    ['reserve', reservePrice, envRow],
    ['performance', mainPrice, practiceBinding],
  ]) {
    for (const subject of ['self', 'dependent']) {
      for (const complimentary of [false, true]) {
        const bad = offer(product + '-' + subject + '-' + complimentary, supplier, product);
        assert.throws(
          () =>
            price(bad, {
              subject,
              amount: complimentary ? 0 : 101,
              cadence: complimentary ? 'complimentary' : 'monthly',
            }),
          (err) => err.stderr.includes('foreign key constraint'),
        );
      }
    }
    for (const target of [owner.party, coach.party]) {
      assert.ok(
        !(await ok(await prices(target, personal, owner.token), 'personal price list')).some(
          (p) => p.price === institutional,
        ),
      );
      await invalid(request([line(institutional, target)], personal), owner.token);
    }
    await invalid(request([line(institutional, wrong)]));
  }
  assert.throws(() => db("insert into veni_orders.capability values('performance','personal_demo')"));
  assert.ok(!(await ok(await prices(envRow), 'shared coach school A')).some((p) => p.price === reservePrice));
  assert.deepEqual(await ok(await prices(secondBinding), 'shared coach other payer'), []);
  pass(
    'C22-R01 both institutional products rejected paid and complimentary personal/dependent provisioning and orders; exact Reserve and Performance targets, cross-payer scope and synthetic positive capabilities verified',
  );
  await checkAssociationRaces({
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
    otherToken: other.token,
  });
  db(
    `update veni_billing.dependent_beneficiary set active=false where account_id=${q(personal)} and person_id=${q(coach.party)}`,
  );
  await invalid({ ...familyReq, p_key: randomUUID() }, owner.token);
  assert.deepEqual(
    await ok(await place(familyReq, owner.token), 'inactive historic dependent'),
    familyReceipt,
  );
  db(
    `delete from veni_billing.dependent_beneficiary where account_id=${q(personal)} and person_id=${q(coach.party)}`,
  );
  await invalid(request([line(childPrice, coach.party)], personal), owner.token);
  db(`insert into veni_billing.dependent_beneficiary(account_id,person_id,verification)
    values(${q(personal)},${q(coach.party)},gen_random_uuid())`);
  await invalid({ ...familyReq, p_key: randomUUID() }, owner.token);
  assert.deepEqual(
    await ok(await read(familyReceipt.id, personal, owner.token), 'replaced dependent proof'),
    familyReceipt,
  );
  db(
    `delete from veni_billing.dependent_beneficiary where account_id=${q(personal)} and person_id=${q(coach.party)}`,
  );
  assert.equal(productState(), beforeRoles);
  for (const name of ['price_revision', 'release', 'purchase', 'order_line', 'order_event']) {
    assert.throws(() => db('delete from veni_orders.' + name));
    assert.throws(() => db('truncate veni_orders.' + name + ' cascade'));
  }
  pass(
    'C22 13-14 complimentary zero consideration, verified personal dependent only, immutable history, unchanged entitlement, membership and role digests',
  );
  return {
    async afterDeletionAndLogout() {
      assert.equal(db('select login_id is null from veni_billing.party where id=' + q(gift.actor)), 't');
      assert.deepEqual(JSON.parse(db('select veni_orders.receipt(' + q(gift.id) + ')')), gift);
      assert.deepEqual(
        JSON.parse(db('select veni_orders.receipt(' + q(familyReceipt.id) + ')')),
        familyReceipt,
      );
      pass(
        'C22-R02 full personal and dependent receipts retained after payer Auth deletion and removal of original verification',
      );
      await denied(await place(freeReq, owner.token));
      await denied(await place(request(), other.token));
      pass(
        'C22 07/12 deleted personal buyer and logged-out organisational owner denied with original JWT, entire order receipt survived Auth deletion',
      );
    },
  };
}
