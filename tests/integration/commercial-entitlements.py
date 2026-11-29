"""Exercise the local C2.5 source, lifecycle, adapter and restore contracts. Fixture JSON arrives on stdin."""

import hashlib
import importlib.util
import json
import secrets
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID, uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "scripts" / "payments_local"))
sys.path.insert(0, str(HERE.parents[1] / "scripts" / "entitlements_local"))
from provider import Simulator  # noqa: E402 (isolated local fixture imports)
from worker import Worker, Database, decode_signed  # noqa: E402 (isolated local fixture imports)
from adapter import decide  # noqa: E402 (isolated local fixture imports)
from consumer import consume_batch  # noqa: E402 (isolated local fixture imports)

spec = importlib.util.spec_from_file_location(
    "isolation", HERE / "commercial-finance-isolation.py"
)
isolation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(isolation)


def uid():
    return str(uuid4())


def q(value):
    return "'" + str(UUID(value)) + "'"


def proof(label):
    return hashlib.sha256(label.encode()).hexdigest()


class Fixture:
    def __init__(self, stack, lane, seed):
        assert lane in ("clean", "upgrade")
        self.stack = stack
        self.seed = seed
        self.container = "supabase_db_veni_c23_" + lane
        assert isolation.docker(
            "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
        ).startswith(("npipe:////./pipe/", "unix:///"))
        assert (
            isolation.docker(
                "inspect",
                self.container,
                "--format",
                '{{index .Config.Labels "com.supabase.cli.project"}}',
            )
            == "veni_c23_" + lane
        )
        self.port = 59021 if lane == "clean" else 58921
        self.book = q(seed["book"])
        self.m = q(seed["merchant"])
        self.admin = self.session()
        self.operator = self.session("c24_worker_fixture")
        self.ingress = self.session("c24_ingress_fixture")
        self.billing = self.session("c24_billing_fixture")
        self.reviewer = self.session("c24_reviewer_fixture")
        self.db = Database(seed["merchant"], self.operator.query, self.ingress.query)
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        token = secrets.token_hex(32)
        self.sim = Simulator(
            Path(tmp) / "sim.sqlite",
            seed["merchant"],
            bytes.fromhex(seed["webhook"]),
            bytes.fromhex(seed["lookup"]),
            token,
        )
        self.client = Worker(self.db, self.sim.start(), token, lambda *args: None)
        stack.callback(self.sim.stop)

    def session(self, role=None, database="postgres"):
        s = isolation.Session(self.container, database)
        self.stack.callback(s.close)
        if role:
            s.query("set session authorization " + role)
        return s

    def publish(self, doc, kind="capture", amount=50000, status="confirmed", **fields):
        s = self.seed
        d = s["docs"][doc]
        p = dict(
            event=uid(),
            economic=uid(),
            merchant=s["merchant"],
            environment="local_simulator",
            kind=kind,
            amount=amount,
            currency="ZAR",
            status=status,
            payer=d["account"],
            reference=d["reference"],
            source=None,
        )
        p.update(fields)
        self.sim.record(p)
        delivery = self.db.ingest(self.sim.notify(p["event"]))
        raw, sig = decode_signed(self.client.http("GET", "/events/" + p["event"]))
        result = self.db.call("apply_lookup", delivery, raw, sig)
        return self.describe(p, result)

    def describe(self, p, result):
        observation = dict(
            provider_event=p["event"], economic=p["economic"], result=result
        )
        if "event" in result:
            observation["job"] = self.admin.query(
                f"select id from veni_payment.outbox where topic='payment_recorded' and merchant={self.m} and reference={q(result['event'])}"
            )
        return observation

    def allocate(self, source, amount):
        s = self.seed
        d = s["docs"]["schoolB"]
        e = q(source["result"]["event"])
        instruction = self.reviewer.query(f"""select veni_payment.attest_allocation({self.m},{e},{q(source["economic"])},null,
          {q(d["account"])},{q(d["invoice"])},{q(s["B"]["customer"])},{amount},'{proof(source["economic"] + d["invoice"])}',
          'Synthetic independent payer verification',clock_timestamp()-interval '1 minute',clock_timestamp()+interval '1 day')""")
        receipt = json.loads(
            self.operator.query(
                f"select veni_payment.allocate_unapplied({self.m},{q(instruction)})"
            )
        )
        assert receipt["event"] == source["result"]["event"]
        return self.admin.query(
            f"select id from veni_payment.outbox where topic='unapplied_allocated' and reference={q(instruction)}"
        )

    def fact(self, doc, kind, amount, source=None):
        d = self.seed["docs"][doc]
        fact = self.admin.query(f"""insert into veni_finance.evidence(book,kind,external_ref,purchase,amount,effective_on,policy,reason,
          proof_sha256,position,related_fact) values({self.book},'{kind}',gen_random_uuid()::text,{q(d["order"])},{amount},current_date,
          'synthetic_accrual_v1','Synthetic adjustment',encode(sha256(uuid_send(gen_random_uuid())),'hex'),
          {1 if kind == "credit" else "null"},{q(source) if source else "null"}) returning id""")
        return json.loads(
            self.billing.query(
                f"select veni_finance.execute_fact({self.book},{q(fact)},gen_random_uuid())"
            )
        )

    def prepare(self):
        s = self.seed
        observations = {}
        # Genuine C2.4 claim and loopback dispatch, followed by independent signed lookup.
        for label in ("schoolA", "personal"):
            ref = s["docs"][label]["reference"]
            job = next(j for j in self.db.call("work") if j["reference"] == ref)
            self.client.dispatch(job)
            notification = self.client.http("GET", "/requests/" + ref)
            event = json.loads(decode_signed(notification)[0])["event"]
            p = self.sim.event(event)
            result = self.db.call(
                "apply_lookup",
                event,
                *decode_signed(self.client.http("GET", "/events/" + event)),
            )
            assert result["status"] == "allocated"
            observations[label] = self.describe(p, result)
        for name, amount in (("partial", 20000), ("remainder", 30000)):
            observations[name] = self.publish(
                "schoolB", amount=amount, payer=None, reference=uid()
            )
            assert observations[name]["result"]["status"] == "unapplied"
        observations["partial_job"] = self.allocate(observations["partial"], 20000)
        observations["pending"] = self.publish("reserve", status="pending")
        observations["declined"] = self.publish("reserve", status="declined")
        assert (
            observations["pending"]["result"]["status"] == "pending"
            and observations["declined"]["result"]["status"] == "declined"
        )
        assert not self.db.call("ingest", b"{}", bytes(32))
        return observations


def exercise(f):
    s = f.seed
    o = s["observations"]
    a = f.admin.query
    b = f.book

    def record(label, value):
        print(json.dumps({"check": label, "evidence": value}), flush=True)

    a("""do $$begin if not exists(select from pg_roles where rolname='c25_worker_fixture') then
    create role c25_worker_fixture nologin;create role c25_reviewer_fixture nologin;end if;end$$;
    grant veni_entitlement_consumer to c25_worker_fixture;grant veni_entitlement_reviewer to c25_reviewer_fixture""")
    a(
        f"insert into veni_entitlement.authority values ({b},'c25_worker_fixture','consume'),({b},'c25_reviewer_fixture','review'),({b},'c25_reviewer_fixture','manage')"
    )
    worker = f.session("c25_worker_fixture")
    other = f.session("c25_worker_fixture")
    review = f.session("c25_reviewer_fixture")
    subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            f.container,
            "psql",
            "-Xq",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "supabase_admin",
            "-d",
            "postgres",
        ],
        input=(HERE / "entitlement-probes.sql").read_bytes(),
        stdout=subprocess.DEVNULL,
        check=True,
    )

    def policy(
        product,
        basis="paid",
        version=1,
        end="interval '1 day'",
        start="- interval '1 hour'",
    ):
        price = q(s["prices"][product]) if basis == "paid" else "null"
        cap = "personal_demo" if product == "synthetic_fixture" else "workspace"
        return a(f"""insert into veni_entitlement.policy(book,product,capability,version,basis,price,validity,proof,rule)
        values({b},'{product}','{cap}',{version},'{basis}',{price},tstzrange(clock_timestamp(){start},clock_timestamp()+{end}),
        '{proof(product + basis)}','synthetic_full_invoice_hold_on_any_adjustment_v1') returning id""")

    for prod in s["prices"]:
        policy(prod)

    def sql(job):
        return f"select veni_entitlement.consume({b},{q(job)})"

    def consume(job):
        return json.loads(worker.query(sql(job)))

    def access(prod, target, user, want):
        res = decide(f.port, prod, target, s[user]["token"], s["apikey"])
        assert res["status"] == want, (prod, target, user, want, res)
        record(
            "adapter",
            dict(
                product=prod,
                target=target,
                actor=user,
                **{k: v for k, v in res.items() if k in ("decision", "status")},
            ),
        )

    def school(key, user="perf", want="DENIED"):
        access("performance", s[key]["target"], user, want)

    def reserve(want):
        access("reserve", s["practice"], "reserveSession", want)

    def personal(want):
        access("personal", s["person"], "payer", want)

    def nonpaid(
        prod, basis, group, target, end="interval '1 day'", start="- interval '1 hour'"
    ):
        p = policy(prod, basis, end=end, start=start)
        digest = proof(uid())
        statement = f"select veni_entitlement.review({b},{q(p)},{q(group)},{q(target)},'{digest}','Independent synthetic review')"
        i = review.query(statement)
        assert review.query(statement) == i
        apply = f"select veni_entitlement.apply_instruction({b},{q(i)})"
        g = worker.query(apply)
        assert worker.query(apply) == g
        record(
            "independently_attested",
            dict(basis=basis, policy=p, instruction=i, grant=g),
        )
        return g

    def change(g, revision, action):
        statement = f"select veni_entitlement.change_state({b},{q(g)},{revision},'{action}',{q(uid())},'Synthetic review','{proof(uid())}')"
        assert (
            int(review.query(statement)) == revision + 1
            and int(review.query(statement)) == revision + 1
        )
        return statement

    def observe_http_wait(blocker):
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            pid = a(
                f"select pid from pg_stat_activity where wait_event='advisory' and {int(blocker)}=any(pg_blocking_pids(pid))"
            )
            if pid:
                return int(pid)
            time.sleep(0.01)
        raise AssertionError(
            "PostgREST request did not wait for the entitlement book lock"
        )

    def counts():
        return a(
            "select jsonb_build_array((select count(*) from veni_entitlement.entitlement_grant),(select count(*) from veni_entitlement.consumption),(select count(*) from veni_entitlement.contribution))"
        )

    def operational():
        return {
            table: a(
                f"select md5(coalesce(string_agg(to_jsonb(t)::text,'' order by to_jsonb(t)::text),'')) from {table} t"
            )
            for table in (
                "performance.organization_users",
                "performance.role_assignments",
                "public.entitlements",
                "veni_account_entitlements.reserve_publish_grants",
                "reserve.memberships",
                "reserve.membership_roles",
            )
        }

    base_ops = operational()
    assert (
        a(
            "select count(*) from pg_tables where schemaname='veni_entitlement' and not rowsecurity"
        )
        == "0"
    )
    for role in (
        "anon",
        "authenticated",
        "performance_api",
        "service_role",
        "c24_worker_fixture",
        "c24_reviewer_fixture",
    ):
        assert (
            a(f"select has_schema_privilege('{role}','veni_entitlement','usage')")
            == "f"
        )
    for mode in ("repeatable read", "serializable", "read uncommitted"):
        worker.begin(mode)
        worker.query(sql(o["schoolA"]["job"]), error="25000")
        worker.query("rollback")
    review.query(sql(o["schoolA"]["job"]), error="42501")
    worker.query(f"select veni_entitlement.pending({q(uid())})", error="42501")
    worker.query(sql(uid()), error="42501")
    assert o["schoolA"]["job"] in worker.query(
        f"select * from veni_entitlement.pending({b})"
    )
    assert not o["pending"].get("job") and not o["declined"].get("job")
    time.sleep(1)
    school("A")
    school("B")
    personal("DENIED")
    reserve("DENIED")
    for key in ("partial", "remainder"):
        assert consume(o[key]["job"])["decision"] == "not_verified_allocation"
    r = consume(o["partial_job"])
    assert (
        r["decision"] == "insufficient_coverage"
        and r["coverage_minor"] == 20000
        and not r["grants"]
    )
    record("partial_reviewed", r)
    school("B")
    job = o["schoolA"]["job"]
    snap1 = worker.begin()
    snap2 = other.begin()
    first = json.loads(worker.query(sql(job)))
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(other.query, sql(job))
        try:
            for _ in range(100):
                if (
                    a(
                        f"select exists(select from pg_stat_activity where pid={other.pid} and wait_event='advisory' and {worker.pid}=any(pg_blocking_pids(pid)))"
                    )
                    == "t"
                ):
                    break
                time.sleep(0.02)
            else:
                raise AssertionError("missing advisory dependency")
        finally:
            worker.query("commit")
        assert json.loads(waiting.result()) == first
    other.query("commit")
    assert (
        first["decision"] == "activated"
        and len(first["grants"]) == 1
        and consume(job) == first
    ), first
    record(
        "concurrent_direct_capture",
        dict(
            blocker=worker.pid,
            waiter=other.pid,
            snapshots=[snap1, snap2],
            receipt=first,
        ),
    )
    duplicate = f.publish("schoolA", economic=o["schoolA"]["economic"])
    assert (
        duplicate["provider_event"] != o["schoolA"]["provider_event"]
        and duplicate["result"] == o["schoolA"]["result"]
    )
    assert duplicate["job"] == job and consume(duplicate["job"]) == first
    wrong_currency = f.publish("schoolB", currency="USD")
    assert wrong_currency["result"][
        "status"
    ] == "quarantined" and not wrong_currency.get("job")
    wrong_payer = f.publish("schoolB", payer=s["A"]["account"], amount=100)
    assert (
        wrong_payer["result"]["status"] == "unapplied"
        and consume(wrong_payer["job"])["decision"] == "not_verified_allocation"
    )
    record(
        "economic_replay_and_mismatch",
        dict(
            delivery=duplicate["provider_event"],
            original_job=job,
            wrong_currency=wrong_currency["result"]["status"],
            wrong_payer=wrong_payer["result"]["status"],
        ),
    )
    school("A", want="ALLOWED")
    school("B")
    for user in ("bursar", "stranger", "coach", "reserveSession"):
        school("A", user)
    access("reserve", s["practice"], "perf", "DENIED")
    second = f.allocate(o["remainder"], 30000)
    rb = consume(second)
    assert (
        rb["decision"] == "activated"
        and rb["coverage_minor"] == 50000
        and len(rb["grants"]) == 1
        and consume(second) == rb
    )
    assert (
        a(
            f"select cardinality(sources) from veni_entitlement.entitlement_grant where id={q(rb['grants'][0])}"
        )
        == "2"
    )
    record("fully_reviewed", rb)
    school("B", want="ALLOWED")
    member = f"organization_id={q(s['A']['target'])} and user_id={q(s['coach']['id'])}"
    a(f"update performance.organization_users set status='suspended' where {member}")
    school("A")
    school("B", want="ALLOWED")
    a(f"update performance.organization_users set status='active' where {member}")
    spare = a(
        "select id from performance.organizations where id not in(select performance_org from veni_billing.environment where performance_org is not null) limit 1"
    )
    a(
        f"update veni_billing.environment set performance_org={q(spare)},verification=gen_random_uuid() where id={q(s['A']['binding'])}"
    )
    school("A")
    access("performance", spare, "perf", "DENIED")
    school("B", want="ALLOWED")
    a(
        f"update veni_billing.environment set performance_org={q(s['A']['target'])},verification={q(s['A']['proof'])} where id={q(s['A']['binding'])}"
    )
    school("A", want="ALLOWED")
    before = counts()
    a("""create function pg_temp.c25_fault() returns trigger language plpgsql as $$begin raise exception 'injected C25 receipt fault';end$$;
      create trigger c25_fault before insert on veni_entitlement.consumption for each row execute function pg_temp.c25_fault()""")
    worker.query(
        sql(o["personal"]["job"]), error="P0001", message="injected C25 receipt fault"
    )
    assert counts() == before
    a("drop trigger c25_fault on veni_entitlement.consumption")
    rp = consume(o["personal"]["job"])
    assert rp["decision"] == "activated" and consume(o["personal"]["job"]) == rp
    record("rollback_and_personal", rp)
    personal("ALLOWED")
    access("personal", s["person"], "outsider", "DENIED")
    access("personal", s["person"], "reserveSession", "DENIED")
    future = nonpaid(
        "synthetic_fixture",
        "manual",
        s["personal"],
        s["person"],
        start="+ interval '1 hour'",
    )
    personal("ALLOWED")
    assert (
        a(
            f"select exists(select from veni_entitlement.access_decision d,jsonb_array_elements(d.evaluations) e where e->>'id'={q(future)}::text and e->>'state'='outside_validity')"
        )
        == "t"
    )
    finance_before = a(f"select count(*) from veni_finance.entry where book={b}")
    pilot = nonpaid(
        "reserve",
        "pilot",
        s["A"]["account"],
        s["reserveBinding"],
        end="interval '4 seconds'",
    )
    reserve("ALLOWED")
    expire_at = f"(select upper(p.validity) from veni_entitlement.policy p join veni_entitlement.entitlement_grant g on g.policy=p.id where g.id={q(pilot)})"
    snapshot = worker.begin()
    worker.query(f"select job from veni_entitlement.pending({b})")
    time.sleep(
        max(
            0,
            float(a(f"select extract(epoch from ({expire_at}-clock_timestamp()))"))
            - 0.45,
        )
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        req = pool.submit(
            decide,
            f.port,
            "reserve",
            s["practice"],
            s["reserveSession"]["token"],
            s["apikey"],
        )
        try:
            waiter = observe_http_wait(worker.pid)
            a(
                f"select pg_sleep(greatest(0,extract(epoch from ({expire_at}-clock_timestamp())))::double precision+0.02)"
            )
        finally:
            worker.query("commit")
        expired = req.result()
    assert expired["status"] == "DENIED" and expired.get("decision"), expired
    record(
        "expiry_vs_adapter",
        dict(snapshot=snapshot, blocker=worker.pid, waiter=waiter, receipt=expired),
    )
    reserve("DENIED")
    assert (
        a(
            f"select exists(select from veni_entitlement.access_decision d,jsonb_array_elements(d.evaluations) e where e->>'id'={q(pilot)}::text and e->>'state'='outside_validity')"
        )
        == "t"
    )
    comp = nonpaid("reserve", "complimentary", s["A"]["account"], s["reserveBinding"])
    manual = nonpaid("reserve", "manual", s["A"]["account"], s["reserveBinding"])
    reserve("ALLOWED")
    action = change(comp, 0, "revoke")
    review.query(
        action.replace("Synthetic review", "Changed reason"),
        error="P0001",
        message="decision key conflict",
    )
    review.query(
        f"select veni_entitlement.change_state({b},{q(comp)},1,'resume',{q(uid())},'stale replay','{proof(uid())}')",
        error="P0001",
        message="invalid grant transition",
    )
    reserve("ALLOWED")
    change(manual, 0, "suspend")
    reserve("DENIED")
    change(manual, 1, "resume")
    reserve("ALLOWED")
    assert (
        a(
            f"delete from auth.sessions where id={q(s['reserveSession']['session'])} returning 1"
        )
        == "1"
    )
    reserve("DENIED")
    school("A", want="ALLOWED")
    change(manual, 2, "revoke")
    reserve("DENIED")
    assert (
        consume(o["partial_job"]) == r
        and a(f"select count(*) from veni_finance.entry where book={b}")
        == finance_before
    )
    # Hold the revoke uncommitted while the real PostgREST request reaches the same book fence.
    snap = review.begin()
    change(rb["grants"][0], 0, "revoke")
    with ThreadPoolExecutor(max_workers=1) as pool:
        req = pool.submit(
            decide,
            f.port,
            "performance",
            s["B"]["target"],
            s["perf"]["token"],
            s["apikey"],
        )
        try:
            waiter = observe_http_wait(review.pid)
        finally:
            review.query("commit")
        revoked = req.result()
    assert revoked["status"] == "DENIED" and revoked.get("decision"), revoked
    record(
        "revoke_vs_adapter",
        dict(snapshot=snap, blocker=review.pid, waiter=int(waiter), receipt=revoked),
    )
    assert consume(second) == rb
    school("B")
    assert operational() == base_ops
    consent = f"user_id={q(s['coach']['id'])} and client_id={q(s['perf']['client'])}"
    assert (
        a(
            f"update auth.oauth_consents set revoked_at=clock_timestamp() where {consent} returning 1"
        )
        == "1"
    )
    school("A")
    a(f"update auth.oauth_consents set revoked_at=null where {consent}")
    school("A", want="ALLOWED")
    assert (
        f.publish("schoolA", kind="fee", amount=1550, source=o["schoolA"]["economic"])[
            "result"
        ]["status"]
        == "fee"
    )
    assert (
        f.publish(
            "schoolA", kind="settlement", amount=48450, source=o["schoolA"]["economic"]
        )["result"]["status"]
        == "settlement"
    )
    school("A", want="ALLOWED")
    note = f.fact("schoolA", "credit", 10000)
    school("A")
    independent = nonpaid(
        "performance", "complimentary", s["A"]["account"], s["A"]["binding"]
    )
    school("A", want="ALLOWED")
    change(independent, 0, "revoke")
    school("A")
    refund_ref = f.operator.query(
        f"select veni_payment.reserve_refund({f.m},{q(o['schoolA']['result']['event'])},{q(note['document'])},10000,{q(uid())})"
    )
    refund = f.publish(
        "schoolA",
        kind="refund",
        amount=10000,
        reference=refund_ref,
        source=o["schoolA"]["economic"],
    )
    assert (
        refund["result"]["status"] == "refund"
        and consume(refund["job"])["decision"] == "not_verified_allocation"
    ), refund
    f.fact("personal", "deliver", 50000)
    settlement = f.publish(
        "personal", kind="settlement", amount=50000, source=o["personal"]["economic"]
    )
    assert settlement["result"]["status"] == "settlement", settlement
    dispute = f.publish(
        "personal", kind="dispute", amount=5000, source=o["personal"]["economic"]
    )
    assert (
        dispute["result"]["status"] == "dispute"
        and consume(dispute["job"])["decision"] == "not_verified_allocation"
    ), dispute
    personal("DENIED")
    school("A")
    assert consume(o["schoolA"]["job"]) == first
    assert (
        a(
            "select count(*) from veni_entitlement.access_decision x,jsonb_array_elements(x.evaluations) e where e->>'state'='financial_review' and jsonb_array_length(e->'adverse')>0"
        )
        != "0"
    )
    batch = consume_batch(worker.query, s["book"])
    assert batch and all(
        item["decision"] == "not_verified_allocation" for item in batch
    )
    assert not worker.query(f"select job from veni_entitlement.pending({b})")
    reconciliation = f.db.call("reconcile")
    assert (
        reconciliation["journal_mismatches"] == 0
        and a(
            f"select count(*) from (select j.id from veni_finance.entry j join veni_finance.posting p on p.entry=j.id where j.book={b} group by j.id having sum(p.signed_minor)<>0) x"
        )
        == "0"
    )
    expected = {
        "gross": 150100,
        "allocated": 100000,
        "unapplied_at_capture": 50100,
        "reviewed_allocation": 50000,
        "fee": 1550,
        "settlement": 98450,
        "refund": 10000,
        "dispute": 5000,
        "journal_mismatches": 0,
    }
    assert all(reconciliation[k] == v for k, v in expected.items()), reconciliation
    journal = json.loads(
        a(f"""select jsonb_build_object('entries',count(distinct j.id),'postings',count(*),
      'debit',sum(p.signed_minor) filter(where p.signed_minor>0),'credit',-sum(p.signed_minor) filter(where p.signed_minor<0))
      from veni_finance.entry j join veni_finance.posting p on p.entry=j.id where j.book={b}""")
    )
    assert journal["debit"] == journal["credit"]
    record("entitlement_fixture_journal", journal)
    lineage = json.loads(
        a(f"""select jsonb_agg(jsonb_build_object('grant',g.id,'policy',p.id,'version',p.version,'basis',p.basis,
        'capability',p.capability,'product',p.product,'scope',to_jsonb(g.scope),'invoice',g.invoice,'order',g.purchase,
        'line',g.position,'instruction',g.instruction,'sources',(select jsonb_agg(to_jsonb(c) order by c.event)
        from veni_entitlement.contribution c where c.event=any(g.sources)),'validity',p.validity::text) order by g.id)
        from veni_entitlement.entitlement_grant g join veni_entitlement.policy p on p.id=g.policy where p.book={b}""")
    )
    paid = [g for g in lineage if g["basis"] == "paid"]
    assert len(paid) == 3 and all(
        sum(x["amount"] for x in g["sources"]) == 50000 for g in paid
    )
    assert len({x["economic"] for g in paid for x in g["sources"]}) == 4
    record("immutable_lineage", lineage)
    record(
        "financial_review",
        dict(
            credit=note,
            refund=refund["result"],
            dispute=dispute["result"],
            reconciliation=reconciliation,
        ),
    )
    assert operational() == base_ops
    record("unchanged_operational_tables", base_ops)
    full_restore(f, [(job, first), (second, rb), (o["personal"]["job"], rp)])
    record(
        "complete",
        dict(
            grants_receipts_contributions=json.loads(counts()),
            decisions=int(a("select count(*) from veni_entitlement.access_decision")),
        ),
    )


def full_restore(f, receipts, reviews=()):
    def run(*args):
        return isolation.docker("exec", f.container, *args)

    def fingerprint(session):
        tables = session.query(
            "select schemaname||'.'||tablename from pg_tables where schemaname in ('veni_entitlement','veni_finance','veni_orders','veni_billing','veni_payment') order by 1"
        ).splitlines()
        assert len(tables) == 63, len(tables)
        return {
            t: session.query(
                "select count(*)||':'||encode(sha256(convert_to(coalesce(string_agg(to_jsonb(t)::text,'' order by to_jsonb(t)::text),''),'UTF8')),'hex') from "
                + t
                + " t"
            )
            for t in tables
        }

    original = fingerprint(f.admin)
    target = "c25_restore_" + uuid4().hex
    dump = "/tmp/" + target + ".dump"
    with ExitStack() as cleanup:
        cleanup.callback(run, "rm", "-f", dump)
        run(
            "pg_dump",
            "-Fc",
            "--no-publications",
            "--no-subscriptions",
            "-U",
            "supabase_admin",
            "-d",
            "postgres",
            "-f",
            dump,
        )
        run("createdb", "-U", "supabase_admin", "-T", "template0", target)
        cleanup.callback(run, "dropdb", "-U", "supabase_admin", target)
        run("pg_restore", "--exit-on-error", "-U", "supabase_admin", "-d", target, dump)
        admin = isolation.Session(f.container, target)
        cleanup.callback(admin.close)
        assert (
            admin.query("select count(*) from supabase_migrations.schema_migrations")
            == "23"
        )
        worker = isolation.Session(f.container, target)
        cleanup.callback(worker.close)
        worker.query("set session authorization c25_worker_fixture")
        for job, expect in receipts:
            assert (
                json.loads(
                    worker.query(f"select veni_entitlement.consume({f.book},{q(job)})")
                )
                == expect
            )
        if reviews:
            reviewer = isolation.Session(f.container, target)
            cleanup.callback(reviewer.close)
            reviewer.query("set session authorization c25_reviewer_fixture")
            for sql, expected in reviews:
                assert json.loads(reviewer.query(sql)) == expected
        assert fingerprint(admin) == original
        print(
            json.dumps(
                {
                    "check": "logical_restore",
                    "evidence": {
                        "tables": len(original),
                        "ledger": 23,
                        "replayed": len(receipts),
                        "reviewed_replays": len(reviews),
                        "sha256": proof(json.dumps(original, sort_keys=True)),
                    },
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    lane, phase = sys.argv[1:]
    with ExitStack() as stack:
        fixture = Fixture(stack, lane, json.load(sys.stdin))
        if phase == "prepare":
            print(json.dumps(fixture.prepare()))
        elif phase == "exercise":
            exercise(fixture)
        else:
            raise ValueError("invalid phase")
