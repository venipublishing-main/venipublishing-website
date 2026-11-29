"""Run the local payment scenarios after payment-setup.mjs. Receive synthetic fixture JSON on stdin."""

import hashlib
import importlib.util
import json
import http.client
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from uuid import UUID, uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "scripts" / "payments_local"))
from provider import Simulator, encode  # noqa: E402 (repository-local fixture)
from worker import Database, Worker, decode_signed  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "r01", HERE / "commercial-finance-isolation.py"
)
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)
Session = sessions.Session
docker = sessions.docker


def uid():
    return str(uuid4())


def q(value):
    return "'" + str(UUID(value)) + "'"


def byte(value):
    return "decode('" + value.hex() + "','hex')"


def run(lane, seed):
    assert lane in ("upgrade", "clean")
    container = "supabase_db_veni_c23_" + lane
    assert docker(
        "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    ).startswith(("npipe:////./pipe/", "unix:///"))
    assert (
        docker(
            "inspect",
            container,
            "--format",
            '{{index .Config.Labels "com.supabase.cli.project"}}',
        )
        == "veni_c23_" + lane
    )

    def local(*args):
        return docker("exec", container, *args)

    merchant = seed["merchant"]
    book = seed["book"]
    payer = seed["account"]
    docs = seed["docs"]
    m = q(merchant)
    b = q(book)
    with ExitStack() as cleanup, tempfile.TemporaryDirectory() as temp:

        def clone(source):
            target = "c24_review_" + uuid4().hex
            dump = "/tmp/" + target + ".dump"
            cleanup.callback(local, "rm", "-f", dump)
            local(
                "pg_dump",
                "-U",
                "supabase_admin",
                "-d",
                source,
                "--no-publications",
                "--no-subscriptions",
                "-Fc",
                "-f",
                dump,
            )
            local("createdb", "-U", "supabase_admin", "-T", "template0", target)
            cleanup.callback(local, "dropdb", "-U", "supabase_admin", target)
            local(
                "pg_restore",
                "-U",
                "supabase_admin",
                "-d",
                target,
                "--exit-on-error",
                dump,
            )
            return target

        active = clone("postgres")

        def session(database=active, role=None):
            s = Session(container, database)
            cleanup.callback(s.close)
            if role:
                s.query("set session authorization " + role)
            return s

        admin = session()
        worker = session(role="c24_worker_fixture")
        ingress = session(role="c24_ingress_fixture")
        billing = session(role="c24_billing_fixture")
        waiter = session(role="c24_worker_fixture")
        api = Database(merchant, worker.query, ingress.query)
        # The copied admission data was created over genuine Auth/PostgREST. Advance the synthetic
        # expiry clock explicitly for this isolated replay, independent of time spent reviewing the source.
        admin.query(
            f"update veni_payment.intent set expires_at=clock_timestamp()+interval '15 minutes' where merchant={m}"
        )
        assert (
            admin.query(f"select count(*) from veni_payment.event where merchant={m}")
            == "0"
        )
        assert (
            admin.query(f"select count(*) from veni_payment.intent where merchant={m}")
            == "14"
        )
        f = Path(temp) / "provider.sqlite"
        token = secrets.token_hex(32)

        def provider():
            return Simulator(
                f,
                merchant,
                bytes.fromhex(seed["webhook"]),
                bytes.fromhex(seed["lookup"]),
                token,
            )

        sim = provider()

        def consume(k, ref):
            with closing(sqlite3.connect(f)) as db, db:
                db.execute("insert or ignore into consumed values(?)", (k,))

        client = Worker(api, sim.start(), token, consume)
        cleanup.callback(lambda: sim.stop())

        def request_job(ref):
            return next(j for j in api.call("work") if j["reference"] == ref)

        def signed_lookup(event):
            return decode_signed(client.http("GET", "/events/" + event))

        def apply_sql(delivery, event):
            raw, sig = signed_lookup(event)
            return f"select veni_payment.apply_lookup({m},{q(delivery)},{byte(raw)},{byte(sig)})"

        def apply(event, delivery=None):
            delivery = delivery or event
            assert api.ingest(sim.notify(event, delivery)) == delivery
            return json.loads(worker.query(apply_sql(delivery, event)))

        def payload(idx, kind="capture", amount=50000, **changes):
            return dict(
                dict(
                    merchant=merchant,
                    environment="local_simulator",
                    event=uid(),
                    economic=uid(),
                    reference=docs[idx]["reference"],
                    payer=payer,
                    source=None,
                    kind=kind,
                    amount=amount,
                    currency="ZAR",
                    status="confirmed",
                ),
                **changes,
            )

        def publish(p):
            sim.record(p)
            return apply(p["event"])

        def with_source(idx, kind, amount, cap, **fields):
            return payload(idx, kind, amount, source=cap["economic"], **fields)

        def entry_receivable(idx):
            return int(
                admin.query(
                    f"select veni_finance.balance({b},{q(docs[idx]['order'])},'receivable')"
                )
            )

        def finance(kind, idx, amount, related=None, execute=True):
            fact = admin.query(f"""insert into veni_finance.evidence(book,kind,external_ref,purchase,amount,effective_on,
              policy,reason,proof_sha256,position,related_fact) values({b},'{kind}',gen_random_uuid()::text,{q(docs[idx]["order"])},
              {amount},current_date,'synthetic_accrual_v1','Synthetic review',encode(sha256(uuid_send(gen_random_uuid())),'hex'),
              {"1" if kind == "credit" else "null"},{q(related) if related else "null"}) returning id""")
            query = f"select veni_finance.execute_fact({b},{q(fact)},gen_random_uuid())"
            return json.loads(billing.query(query)) if execute else query

        def refund(cap, note, cents, key=None):
            return f"select veni_payment.reserve_refund({m},{q(cap)},{q(note)},{cents},{q(key or uid())})"

        def race(
            label, left, lsql, right, rsql, error=None, reason=None, rollback=False
        ):
            a = left.begin()
            z = right.begin()
            v = left.query(lsql)
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(right.query, rsql, error=error, message=reason)
                try:
                    for _ in range(200):
                        if (
                            admin.query(
                                f"select exists(select from pg_stat_activity where pid={right.pid} and wait_event='advisory' and {left.pid}=any(pg_blocking_pids(pid)))"
                            )
                            == "t"
                        ):
                            break
                        if pending.done():
                            raise AssertionError(
                                ("missing lock dependency", pending.result())
                            )
                        time.sleep(0.025)
                    else:
                        raise AssertionError("unobserved wait")
                finally:
                    left.query("rollback" if rollback else "commit")
                result = pending.result(timeout=30)
                right.query("rollback" if error else "commit")
            print(
                "WAIT",
                json.dumps(
                    dict(
                        case=label,
                        lock="advisory",
                        holder=left.pid,
                        waiter=right.pid,
                        snapshots=[a, z],
                        result=error or "00000",
                    )
                ),
                flush=True,
            )
            return v, result

        # Authentication and economic proof are independent. A notification only adds an inbox item.
        probe = payload(0)
        raw, sig = decode_signed(sim.notify(probe["event"]))
        assert not api.call("ingest", raw, sig[:-1] + bytes([sig[-1] ^ 1]))
        assert not api.call("ingest", raw, b"")
        for bad in (
            dict(
                merchant=uid(),
                environment="local_simulator",
                delivery=uid(),
                event=uid(),
            ),
            dict(merchant=merchant, environment="live", delivery=uid(), event=uid()),
            dict(
                merchant=merchant,
                environment="local_simulator",
                delivery=uid(),
                event=uid(),
                instrument="forbidden",
            ),
        ):
            assert not api.ingest(sim.signed("notify", bad))
        import hmac

        broken = b"{broken"
        assert not api.call(
            "ingest",
            broken,
            hmac.digest(sim.keys["notify"], b"notify:" + broken, "sha256"),
        )
        assert entry_receivable(0) == 50000
        print(
            "PASS forged, malformed, mismatched environment/merchant and extra fields rejected; digest-only quarantine"
        )
        # Commit at the provider, lose the response, then restart both the adapter and provider.
        ref = docs[0]["reference"]
        job = request_job(ref)
        dispatch_payload = dict(
            reference=ref,
            merchant=merchant,
            environment="local_simulator",
            source=None,
            payer=payer,
            amount=50000,
            currency="ZAR",
            kind="capture",
        )
        for different in (dict(merchant=uid()), dict(environment="wrong")):
            try:
                client.http("POST", "/requests", dict(dispatch_payload, **different))
            except OSError:
                pass
            else:
                raise AssertionError("misbound simulated merchant accepted dispatch")
        assert client.http("GET", "/requests/" + ref) is None
        sim.next_response = "timeout"
        try:
            client.dispatch(job)
        except (OSError, http.client.HTTPException):
            pass
        else:
            raise AssertionError("expected lost response")
        assert entry_receivable(0) == 50000 and request_job(ref)["id"] == job["id"]
        sim.stop()
        sim = provider()
        client = Worker(api, sim.start(), token, consume)
        client.dispatch(job)
        notice = client.http("GET", "/requests/" + ref)
        event = json.loads(bytes.fromhex(notice["raw"]))["event"]
        cap = sim.event(event)
        assert entry_receivable(0) == 50000
        worker.query(
            apply_sql(event, event).replace(
                byte(signed_lookup(event)[1]), byte(bytes(32))
            ),
            error="P0001",
            message="invalid provider signature",
        )
        for different in (dict(merchant=uid()), dict(environment="wrong")):
            signed = decode_signed(sim.signed("lookup", dict(cap, **different)))
            worker.query(
                f"select veni_payment.apply_lookup({m},{q(event)},{byte(signed[0])},{byte(signed[1])})",
                error="P0001",
                message="invalid merchant binding",
            )
        assert entry_receivable(0) == 50000
        original = apply(event)
        assert original["status"] == "allocated" and entry_receivable(0) == 0
        with closing(sqlite3.connect(f)) as db:
            assert (
                db.execute(
                    "select count(*) from requests where reference=?", (ref,)
                ).fetchone()[0]
                == 1
            )
        assert apply(event) == original
        duplicate = dict(cap, event=uid())
        sim.record(duplicate)
        assert apply(duplicate["event"]) == original
        assert publish(dict(cap, event=uid(), status="declined")) == original
        print(
            "PASS durable initiation, timeout, restart and authoritative lookup; duplicate deliveries/economic captures and out-of-order status"
        )
        fee = publish(with_source(0, "fee", 1550, cap))
        net = publish(with_source(0, "settlement", 48450, cap))
        assert fee["status"] == "fee" and net["status"] == "settlement"
        summary = api.call("reconcile")
        assert [
            summary[k]
            for k in ("gross", "allocated", "fee", "settlement", "journal_mismatches")
        ] == [50000, 50000, 1550, 48450, 0]
        exact = client.reconcile()
        assert exact["counts"] == {"matched": 3} and exact["journal"] == summary
        print("EXACT_STATEMENT", json.dumps(exact["counts"]))
        print("GROSS", json.dumps(summary))
        assert publish(dict(cap, event=uid(), amount=49999))["status"] == "quarantined"
        assert publish(with_source(0, "fee", 1, cap))["status"] == "quarantined"

        note = finance("credit", 0, 20000)
        reserve = refund(original["event"], note["document"], 15000, uid())
        win, _ = race(
            "two R150 refund reservations on R200 payable",
            worker,
            reserve,
            waiter,
            refund(original["event"], note["document"], 15000),
            "P0001",
            "headroom exceeded",
        )
        assert worker.query(reserve) == win
        billing.query(
            finance("refund", 0, 10000, note["evidence"], False),
            error="P0001",
            message="reserved",
        )
        rjob = request_job(win)
        sim.next_response = "ambiguous"
        try:
            client.dispatch(rjob)
        except OSError:
            pass
        else:
            raise AssertionError("expected ambiguous refund")
        assert (
            admin.query(
                f"select state from veni_payment.refund where reference={q(win)}"
            )
            == "reserved"
        )
        worker.query(
            refund(original["event"], note["document"], 5001),
            error="P0001",
            message="headroom exceeded",
        )
        client.dispatch(rjob)

        def event_for(ref):
            return json.loads(
                bytes.fromhex(client.http("GET", "/requests/" + ref)["raw"])
            )["event"]

        refund_event = event_for(win)
        receipt = apply(refund_event)
        assert receipt["status"] == "refund" and apply(refund_event, uid()) == receipt
        failed = worker.query(refund(original["event"], note["document"], 5000))
        sim.next_response = "declined"
        client.dispatch(request_job(failed))
        assert apply(event_for(failed))["status"] == "declined"
        final = worker.query(refund(original["event"], note["document"], 5000))
        sim.next_response = "duplicate"
        client.dispatch(request_job(final))
        assert apply(event_for(final))["status"] == "refund"
        assert api.call("reconcile")["refund"] == 20000
        finance("deliver", 0, 30000)
        assert publish(with_source(0, "dispute", 1000, cap))["status"] == "dispute"
        print(
            "PASS separate credit, reservations, ambiguous retention, proven decline release, partial refunds and source-linked dispute"
        )

        # Listing never claims a job. The commit order determines the cancellation response.
        owner = session(role="veni_billing_executor")

        def claim(job):
            return f"select veni_payment.claim_dispatch({m},{q(job['id'])},{q(uid())})"

        def cancel(idx):
            return f"select veni_payment.cancel({q(payer)},{q(docs[idx]['intent'])})"

        def cached(idx):
            return request_job(docs[idx]["reference"])

        def ack_pending(job):
            return (
                admin.query(
                    f"select acknowledged_at is null from veni_payment.outbox where id={q(job['id'])}"
                )
                == "t"
            )

        # Verify expiry against an already listed request before any provider operation.
        stale = cached(2)
        admin.query(
            f"delete from veni_finance.authority where book={b} and principal='c24_worker_fixture' and capability='fixtures'"
        )
        worker.query(claim(stale), error="42501", message="finance authority required")
        admin.query(
            f"insert into veni_finance.authority values({b},'c24_worker_fixture','fixtures')"
        )
        admin.query(
            f"update veni_payment.intent set expires_at=clock_timestamp()-interval '1 second' where id={q(docs[2]['intent'])}"
        )
        client.dispatch(stale)
        assert client.http(
            "GET", "/requests/" + stale["reference"]
        ) is None and not ack_pending(stale)
        stale = cached(14)
        _, result = race(
            "credit reduces headroom before first dispatch claim",
            billing,
            finance("credit", 14, 1000, execute=False),
            worker,
            claim(stale),
        )
        assert json.loads(result)["mode"] == "done" and entry_receivable(14) == 49000
        client.dispatch(stale)
        assert client.http("GET", "/requests/" + stale["reference"]) is None
        stale = cached(10)
        decision_cancel, no_send = race(
            "cancel wins before cached job claims dispatch",
            owner,
            cancel(10),
            worker,
            claim(stale),
        )
        assert decision_cancel == "cancelled" and json.loads(no_send)["mode"] == "done"
        client.dispatch(stale)
        assert client.http("GET", "/requests/" + stale["reference"]) is None
        frozen_job = cached(3)
        permit, requested = race(
            "dispatch claim wins before cancellation",
            worker,
            claim(frozen_job),
            owner,
            cancel(3),
        )
        permit = json.loads(permit)
        assert (
            requested == "cancel_requested"
            and permit["mode"] == "submit"
            and ack_pending(frozen_job)
        )
        client.dispatch(frozen_job)
        assert (
            ack_pending(frozen_job)
            and client.http("GET", "/requests/" + frozen_job["reference"]) is None
        )
        worker.query(
            f"select veni_payment.ack({m},{q(frozen_job['id'])})",
            error="P0001",
            message="verified terminal",
        )
        proof = client.http("POST", "/requests", permit["request"])
        late_event = json.loads(decode_signed(proof)[0])["event"]
        assert (
            apply(late_event)["status"] == "unapplied"
            and not ack_pending(frozen_job)
            and entry_receivable(3) == 50000
        )
        # A definitive simulated decline cannot be rewritten. Independently signed contradictory cash
        # is deliberately injected outside that simulator contract to exercise quarantine/accounting.
        terminal_job = cached(15)
        sim.next_response = "declined"
        client.dispatch(terminal_job)
        failed_event = json.loads(
            decode_signed(client.http("GET", "/requests/" + terminal_job["reference"]))[
                0
            ]
        )["event"]
        assert apply(failed_event)["status"] == "declined" and not ack_pending(
            terminal_job
        )
        inverted = dict(sim.event(failed_event), status="confirmed")
        try:
            sim.record(inverted)
        except ValueError as err:
            assert "definitive" in str(err)
        else:
            raise AssertionError("simulator rewrote terminal decline")
        try:
            sim.record(dict(inverted, event=uid(), economic=uid()))
        except ValueError as err:
            assert "definitive" in str(err)
        else:
            raise AssertionError(
                "simulator accepted a new success for a definitively declined submission"
            )
        assert api.ingest(sim.notify(failed_event)) == failed_event
        contrary = api.call(
            "apply_lookup", failed_event, *decode_signed(sim.signed("lookup", inverted))
        )
        assert contrary["status"] == "unapplied" and entry_receivable(15) == 50000
        assert (
            api.call(
                "apply_lookup",
                failed_event,
                *decode_signed(sim.signed("lookup", inverted)),
            )
            == contrary
        )
        print(
            "PASS R02 expiry and credit stop stale jobs; cancellation order proven; authorised late cash held; definitive decline proof and contradictory signed cash retained"
        )

        cancelled = publish(payload(1))
        assert cancelled["status"] == "unapplied"
        admin.query(
            f"update veni_payment.intent set expires_at=clock_timestamp()-interval '1 second' where id={q(docs[2]['intent'])}"
        )
        for idx, kwargs in [(2, {}), (3, {"amount": 60000}), (4, {"payer": uid()})]:
            assert (
                publish(payload(idx, **kwargs))["status"] == "unapplied"
                and entry_receivable(idx) == 50000
            )
        orphan = publish(payload(4, amount=700, reference=uid(), payer=None))
        assert orphan["status"] == "unapplied"
        assert publish(payload(4, currency="USD"))["status"] == "quarantined"
        reviewer = session(role="c24_reviewer_fixture")
        orphan_cash = json.loads(
            admin.query(
                f"select to_jsonb(e) from veni_payment.event e where id={q(orphan['event'])}"
            )
        )

        evidence_payload = {
            "case": "synthetic bank payer identification",
            "source_economic": orphan_cash["economic_id"],
            "source_event": orphan_cash["id"],
            "original_payer": None,
            "verified_payer": payer,
            "customer": seed["party"],
            "invoice": docs[4]["invoice"],
            "merchant": merchant,
            "book": book,
            "environment": "local_simulator",
            "currency": "ZAR",
            "minor_units": 700,
        }
        evidence_digest = hashlib.sha256(encode(evidence_payload)).hexdigest()

        def attestation(
            cash=orphan_cash,
            idx=4,
            original=None,
            verified=payer,
            amount=700,
            merchant_id=merchant,
            proof=evidence_digest,
            starts="clock_timestamp()-interval '1 minute'",
            ends="clock_timestamp()+interval '10 minutes'",
        ):
            invoice = q(docs[idx]["invoice"])
            customer = q(seed["otherParty"] if idx == 13 else seed["party"])
            return f"select veni_payment.attest_allocation({q(merchant_id)},{q(cash['id'])},{q(cash['economic_id'])},{q(original) if original else 'null'},{q(verified)},{invoice},{customer},{amount},'{proof}','Synthetic bank instruction',{starts},{ends})"

        def resolve(instruction):
            return f"select veni_payment.allocate_unapplied({m},{q(instruction)})"

        alternate = admin.query(f"""with registry as (insert into veni_payment.provider(code) values('sim_boundary_alt') returning id)
          insert into veni_payment.merchant(provider,book,environment,webhook_key,lookup_key)
          select id,{b},'local_simulator',sha256(uuid_send(gen_random_uuid())),sha256(uuid_send(gen_random_uuid())) from registry returning id""")
        worker.query(resolve(uid()), error="P0002")
        worker.query(attestation(), error="42501")
        reviewer.query(attestation(amount=699), error="P0001", message="does not match")
        reviewer.query(attestation(merchant_id=alternate), error="P0002")
        reviewer.query(
            attestation().replace(q(seed["party"]), q(seed["otherParty"])),
            error="P0001",
            message="does not match",
        )
        reviewer.query(attestation(proof="invalid"), error="23514")
        known = json.loads(
            admin.query(
                f"select to_jsonb(e) from veni_payment.event e where id={q(cancelled['event'])}"
            )
        )
        reviewer.query(
            attestation(known, 13, payer, seed["otherAccount"], 50000),
            error="P0001",
            message="does not match",
        )
        reviewer.query(attestation(known, 4, None, payer, 50000), error="P0001")
        reviewer.query(
            attestation(ends="clock_timestamp()-interval '1 second'"), error="P0001"
        )
        future = reviewer.query(
            attestation(starts="clock_timestamp()+interval '1 minute'")
        )
        worker.query(resolve(future), error="P0001", message="unavailable")
        expiring = reviewer.query(
            attestation(ends="clock_timestamp()+interval '200 milliseconds'")
        )
        time.sleep(0.25)
        worker.query(resolve(expiring), error="P0001", message="unavailable")
        decision = reviewer.query(attestation())
        allocation = resolve(decision)
        worker.query(
            f"select veni_payment.allocate_unapplied({q(alternate)},{q(decision)})",
            error="P0002",
        )
        reviewer.query(
            f"update veni_payment.allocation_instruction set invoice={q(docs[13]['invoice'])} where id={q(decision)}",
            error="42501",
        )
        worker.query(
            f"delete from veni_payment.allocation_instruction where id={q(decision)}",
            error="42501",
        )
        reviewer.query(allocation, error="42501")
        admin.query(
            f"delete from veni_finance.authority where book={b} and principal='c24_reviewer_fixture'"
        )
        worker.query(allocation, error="P0001", message="unavailable")
        admin.query(
            f"insert into veni_finance.authority values({b},'c24_reviewer_fixture','reconcile')"
        )
        admin.query(
            "create function public.c24_resolution_abort() returns trigger language plpgsql as $$begin raise exception 'injected allocation outcome failure';end$$"
        )
        admin.query(
            "create trigger abort_resolution before insert on veni_payment.outbox for each row when (new.topic='unapplied_allocated') execute function public.c24_resolution_abort()"
        )
        counts_sql = f"select jsonb_build_array((select count(*) from veni_finance.entry where book={b}),(select count(*) from veni_payment.resolution),(select count(*) from veni_payment.outbox where merchant={m}))"
        initial = admin.query(counts_sql)
        worker.query(
            allocation, error="P0001", message="injected allocation outcome failure"
        )
        assert admin.query(counts_sql) == initial and entry_receivable(4) == 50000
        admin.query("drop trigger abort_resolution on veni_payment.outbox")
        admin.query("drop function public.c24_resolution_abort()")
        competing = reviewer.query(attestation())
        first, second = race(
            "one reviewed instruction consumed by two workers",
            worker,
            allocation,
            waiter,
            allocation,
        )
        assert first == second == worker.query(allocation)
        receipt_allocation = json.loads(first)
        assert (
            receipt_allocation["instruction"] == decision
            and receipt_allocation["invoice"] == docs[4]["invoice"]
            and receipt_allocation["customer"] == seed["party"]
            and receipt_allocation["amount"] == 700
        )
        worker.query(resolve(competing), error="P0001", message="already resolved")
        assert entry_receivable(4) == 49300 and entry_receivable(13) == 50000
        typed = next(j for j in api.call("work") if j["topic"] == "unapplied_allocated")
        assert typed["reference"] == decision and typed["outcome"] == receipt_allocation
        assert (
            admin.query(
                f"select evidence_sha256 from veni_payment.allocation_instruction where id={q(decision)}"
            )
            == evidence_digest
        )
        print(
            "REVIEW_EVIDENCE",
            json.dumps({"payload": evidence_payload, "sha256": evidence_digest}),
        )
        print("ALLOCATION", json.dumps(receipt_allocation))
        print(
            "PASS R01 independent reviewer, cross-payer target, missing/forged/future and incorrect instructions denied; rollback, concurrent single-use and original receipt recovered"
        )

        print(
            "PASS verified cancelled, expired, excess, wrong-payer and orphan money in suspense; separately reviewed reallocation and wrong-currency quarantine"
        )
        sim.next_response = "delayed"
        client.dispatch(request_job(docs[5]["reference"]))
        delayed = event_for(docs[5]["reference"])
        assert apply(delayed)["status"] == "pending" and entry_receivable(5) == 50000
        sim.record(dict(sim.event(delayed), status="confirmed"))
        assert apply(delayed)["status"] == "allocated"
        sim.next_response = "malformed"
        malformed_job = request_job(docs[6]["reference"])
        try:
            client.dispatch(malformed_job)
        except ValueError:
            pass
        else:
            raise AssertionError("expected malformed provider response")
        assert entry_receivable(6) == 50000
        client.dispatch(malformed_job)
        assert apply(event_for(docs[6]["reference"]))["status"] == "allocated"

        def prepared(p, delivery=None):
            sim.record(p)
            d = delivery or p["event"]
            api.ingest(sim.notify(p["event"], d))
            return apply_sql(d, p["event"])

        same = payload(7)
        one = prepared(same)
        two = prepared(dict(same, event=uid()))
        v, w = race("two deliveries naming one capture", worker, one, waiter, two)
        assert json.loads(v) == json.loads(w)
        early = payload(8)
        later = prepared(early)
        race(
            "credit commits before verification",
            billing,
            finance("credit", 8, 10000, execute=False),
            worker,
            later,
        )
        assert (
            entry_receivable(8) == 40000
            and apply(early["event"])["status"] == "unapplied"
        )
        atomic = payload(9)
        action = prepared(atomic)

        def counts():
            return admin.query(
                f"select jsonb_build_array((select count(*) from veni_payment.event where merchant={m}),(select count(*) from veni_finance.entry where book={b}),(select count(*) from veni_payment.outbox where merchant={m}))"
            )

        before = counts()
        admin.query(
            "create function public.c24_abort() returns trigger language plpgsql as $$begin raise exception 'synthetic rollback'; end$$"
        )
        admin.query(
            "create trigger abort_notification before insert on veni_payment.outbox for each row execute function public.c24_abort()"
        )
        worker.query(action, error="P0001", message="synthetic rollback")
        assert counts() == before and entry_receivable(9) == 50000
        admin.query("drop trigger abort_notification on veni_payment.outbox")
        admin.query("drop function public.c24_abort()")
        first, second = race(
            "distinct captures on one outstanding invoice",
            worker,
            action,
            waiter,
            prepared(payload(9)),
        )
        assert [json.loads(first)["status"], json.loads(second)["status"]] == [
            "allocated",
            "unapplied",
        ]
        late = payload(10)
        action = prepared(late)
        _, w = race(
            "cancellation commits before capture",
            owner,
            f"select veni_payment.cancel({q(payer)},{q(docs[10]['intent'])})",
            worker,
            action,
        )
        assert json.loads(w)["status"] == "unapplied"
        second_owner = session(role="veni_billing_executor")
        admit = f"select veni_payment.admit({q(payer)},{q(docs[11]['invoice'])},{m},{q(uid())})"
        v, w = race(
            "identical concurrent initiation", owner, admit, second_owner, admit
        )
        assert v == w
        docs[11]["intent"] = v
        docs[11]["reference"] = admin.query(
            "select reference from veni_payment.attempt where intent=" + q(v)
        )
        confirmed = payload(12)
        _, w = race(
            "capture commits before cancellation",
            worker,
            prepared(confirmed),
            owner,
            f"select veni_payment.cancel({q(payer)},{q(docs[12]['intent'])})",
        )
        assert w == "confirmed" and entry_receivable(12) == 0
        for mode in ("repeatable read", "serializable", "read uncommitted"):
            for stmt in (action, reserve, f"select veni_payment.reconcile({m})"):
                worker.begin(mode)
                worker.query(stmt, error="25000", message="READ COMMITTED")
                worker.query("rollback")
        print(
            "PASS transactional rollback and same inbox retry; all nine unsupported financial commands rejected"
        )
        # Deliver typed local events using an idempotent sink. Simulate crash after consumption, before ACK.
        emitted = [j for j in api.call("work") if j["topic"] == "payment_recorded"]
        assert emitted
        consume(emitted[0]["id"], emitted[0]["reference"])
        recovered = Worker(api, client.port, token, consume)
        for job in emitted:
            recovered.dispatch(job)
        with closing(sqlite3.connect(f)) as db:
            assert db.execute("select count(*) from consumed").fetchone()[0] == len(
                emitted
            )
        crash_job = cached(11)
        primary, concurrent = race(
            "two workers race to submit; elected worker crashes before network",
            worker,
            claim(crash_job),
            waiter,
            claim(crash_job),
        )
        assert (
            json.loads(primary)["mode"] == "submit"
            and json.loads(concurrent)["mode"] == "lookup"
        )
        assert (
            ack_pending(crash_job)
            and client.http("GET", "/requests/" + crash_job["reference"]) is None
        )
        # Advance only the synthetic lease clock after the original process dies.
        admin.query(
            f"update veni_payment.outbox set lease_until=clock_timestamp()-interval '1 second' where id={q(crash_job['id'])}"
        )
        # Normal worker entry point performs lookup, dispatch, durable intake and independent verification.
        assert recovered.drain() == [] and entry_receivable(11) == 0
        assert recovered.drain() == []
        assert not api.call("work") and not api.call("pending")
        # A stalled former lease holder and its successor use the same immutable provider request.
        duplicate = client.http("POST", "/requests", json.loads(primary)["request"])
        retry_event = json.loads(decode_signed(duplicate)[0])["event"]
        assert apply(retry_event)["status"] == "allocated"
        with closing(sqlite3.connect(f)) as db:
            assert (
                db.execute(
                    "select count(*) from requests where reference=?",
                    (crash_job["reference"],),
                ).fetchone()[0]
                == 1
            )
        print(
            "PASS worker authority revocation, stale lease recovery and repeated same-reference submission with a single provider effect"
        )
        summary = api.call("reconcile")
        assert (
            summary["journal_mismatches"] == 0
            and summary["gross"]
            == summary["allocated"] + summary["unapplied_at_capture"]
        )
        assert (
            summary["fee"] == 1550
            and summary["settlement"] == 48450
            and summary["refund"] == 20000
            and summary["reviewed_allocation"] == 700
        )
        report = client.reconcile()
        assert (
            report["counts"].get("missing_book", 0) > 0 and report["journal"] == summary
        )
        altered = json.loads(decode_signed(sim.statement())[0])
        keep = next(x for x in altered["lines"] if x["kind"] == "settlement")
        altered["lines"] = [
            x for x in altered["lines"] if x["economic"] != cap["economic"]
        ] + [keep]
        signed_statement = decode_signed(sim.signed("statement", altered))
        contrary = api.call("statement", *signed_statement)
        assert contrary == api.call("statement", *signed_statement)
        assert (
            contrary["counts"]["missing_statement"]
            == report["counts"].get("missing_statement", 0) + 1
            and contrary["counts"]["duplicate"] == 2
        )
        assert (
            report["counts"]["mismatch"] == 1
            and report["counts"]["missing_statement"] == 1
        )
        print("ALTERED_STATEMENT", json.dumps(contrary["counts"]))
        print("FINAL", json.dumps(summary))
        print("STATEMENT", json.dumps(report["counts"]))

        def fingerprints(s):
            tables = s.query(
                "select schemaname||'.'||tablename from pg_tables where schemaname in ('veni_payment','veni_finance','veni_billing','veni_orders') order by 1"
            ).splitlines()
            return {
                t: s.query(
                    "select count(*)||':'||encode(sha256(convert_to(coalesce(string_agg(to_jsonb(t)::text,'' order by to_jsonb(t)::text),''),'UTF8')),'hex') from "
                    + t
                    + " t"
                )
                for t in tables
            }

        def validate(database):
            for name in (
                "commercial-orders-check.sql",
                "commercial-finance-check.sql",
                "commercial-allocation-check.sql",
                "commercial-payment-check.sql",
            ):
                output = (
                    subprocess.check_output(
                        [
                            "docker",
                            "exec",
                            "-i",
                            container,
                            "psql",
                            "-XqAt",
                            "-v",
                            "ON_ERROR_STOP=1",
                            "-U",
                            "supabase_admin",
                            "-d",
                            database,
                        ],
                        input=(HERE / name).read_bytes(),
                    )
                    .decode()
                    .strip()
                )
                assert output.startswith("PASS "), output
            return True

        assert validate(active)
        # Simulate losing the database immediately after the provider commits a newly claimed request.
        again = owner.query(
            f"select veni_payment.admit({q(payer)},{q(docs[14]['invoice'])},{m},{q(uid())})"
        )
        restore_ref = admin.query(
            f"select reference from veni_payment.attempt where intent={q(again)}"
        )
        in_flight = request_job(restore_ref)
        sim.next_response = "timeout"
        try:
            client.dispatch(in_flight)
        except (OSError, http.client.HTTPException):
            pass
        else:
            raise AssertionError(
                "expected provider commit with lost response before backup"
            )
        assert ack_pending(in_flight) and entry_receivable(14) == 49000
        frozen = fingerprints(admin)
        restore = clone(active)
        ra = session(restore)
        rw = session(restore, "c24_worker_fixture")
        ri = session(restore, "c24_ingress_fixture")
        restored = Database(merchant, rw.query, ri.query)
        expected_ledger = (
            "23"
            if admin.query("select to_regnamespace('veni_entitlement') is not null")
            == "t"
            else "22"
        )
        assert (
            ra.query("select count(*) from supabase_migrations.schema_migrations")
            == expected_ledger
            and fingerprints(ra) == frozen
        )
        version_names = "select version||'_'||name from supabase_migrations.schema_migrations order by version"
        assert admin.query(version_names) == ra.query(version_names)
        journal_sums = (
            "select coalesce(sum(p.signed_minor) filter(where p.signed_minor>0),0), -coalesce(sum(p.signed_minor) filter(where p.signed_minor<0),0), count(p.entry),count(distinct p.entry) from veni_finance.posting p where p.book="
            + b
        )
        balances = ra.query(journal_sums)
        assert balances == admin.query(journal_sums)
        debit, credit, postings, entries = map(int, balances.split("|"))
        assert debit == credit and postings >= 2 * entries > 0
        print(
            "JOURNAL",
            json.dumps(
                dict(debit=debit, credit=credit, postings=postings, entries=entries)
            ),
        )
        if "prior" in seed:
            prior = seed["prior"]
            for item in prior["orders"]:
                assert (
                    ra.query(
                        "select encode(sha256(convert_to(veni_orders.receipt("
                        + q(item["id"])
                        + ")::text,'UTF8')),'hex')"
                    )
                    == item["digest"]
                )
            meta = prior["finance"]
            for id_key, digest_key in (
                ("document", "familyHash"),
                ("historical", "historicalHash"),
            ):
                assert (
                    ra.query(
                        "select encode(sha256(convert_to((to_jsonb(d)||jsonb_build_object('lines',(select jsonb_agg(to_jsonb(l) order by position) from veni_finance.document_line l where document=d.id)))::text,'UTF8')),'hex') from veni_finance.document d where id="
                        + q(meta[id_key])
                    )
                    == meta[digest_key]
                )
            previous = session(restore, "c23_fixture_operator")
            args = ",".join(q(meta[k]) for k in ("book", "issue", "key"))
            assert (
                json.loads(
                    previous.query("select veni_finance.execute_fact(" + args + ")")
                )
                == meta["receipt"]
            )
            print(
                "PASS restored five original order receipts, two original financial document hashes and original C2.3 issue receipt"
            )
        assert (
            json.loads(rw.query(allocation)) == receipt_allocation
            and fingerprints(ra) == frozen
        )
        print(
            "PASS R01 restored allocation receipt is byte-equivalent with original journal and typed outcome"
        )
        assert validate(restore)
        assert restored.ingest(sim.notify(event)) == event
        assert restored.call("apply_lookup", event, *signed_lookup(event)) == original
        assert restored.call("reconcile") == summary and fingerprints(ra) == frozen
        print(
            "RESTORE",
            json.dumps(
                dict(
                    tables=len(frozen),
                    ledger=int(expected_ledger),
                    all_equal=True,
                    receipt=original,
                    totals=summary,
                    content_digest=hashlib.sha256(encode(frozen)).hexdigest(),
                )
            ),
        )
        reconnect = Worker(restored, client.port, token, consume)
        assert reconnect.drain() == [] and reconnect.drain() == []
        final = restored.call("reconcile")
        assert (
            final["allocated"] == summary["allocated"] + 49000
            and final["gross"] == summary["gross"] + 49000
        )
        assert (
            final["journal_mismatches"] == 0
            and not restored.call("work")
            and not restored.call("pending")
        )
        assert (
            ra.query(
                f"select acknowledged_at is not null from veni_payment.outbox where id={q(in_flight['id'])}"
            )
            == "t"
        )
        assert (
            ra.query(
                f"select count(*) from veni_payment.event where reference={q(restore_ref)}"
            )
            == "1"
        )
        with closing(sqlite3.connect(f)) as db:
            assert (
                db.execute(
                    "select count(*) from requests where reference=?", (restore_ref,)
                ).fetchone()[0]
                == 1
            )
        final_balances = ra.query(journal_sums)
        dr, cr, rows, journals = map(int, final_balances.split("|"))
        assert (
            dr == cr == debit + 49000
            and journals == entries + 1
            and rows == postings + 2
        )
        assert validate(restore)
        print(
            "IN_FLIGHT_RESTORE",
            json.dumps(
                dict(
                    reference=restore_ref,
                    provider_requests=1,
                    financial_effects=1,
                    acknowledged=True,
                    debit=dr,
                    credit=cr,
                    entries=journals,
                    postings=rows,
                )
            ),
        )
    print(
        "PASS full logical restore and replay. Temporary payment databases, archives and simulated provider removed."
    )


if __name__ == "__main__":
    if len(sys.argv) == 2:
        fixture = json.load(sys.stdin)
    elif len(sys.argv) in (4, 5):
        keys = {k: secrets.token_hex(32) for k in ("webhook", "lookup")}
        setup = subprocess.run(
            ["node", str(HERE / "payment-setup.mjs"), *sys.argv[1:4]],
            input=json.dumps(keys),
            capture_output=True,
            text=True,
        )
        if setup.returncode:
            detail = setup.stderr
            for key in keys.values():
                detail = detail.replace(key, "[redacted]")
            raise RuntimeError(detail)
        fixture = dict(json.loads(setup.stdout), **keys)
        if len(sys.argv) == 5:
            log = Path(sys.argv[4]).read_text().splitlines()
            fixture["prior"] = {
                "orders": [
                    json.loads(line.removeprefix("PROVENANCE "))
                    for line in log
                    if line.startswith("PROVENANCE ")
                ],
                "finance": json.loads(
                    next(
                        line.removeprefix("FINANCE_RESTORE ")
                        for line in log
                        if line.startswith("FINANCE_RESTORE ")
                    )
                ),
            }
            assert len(fixture["prior"]["orders"]) == 5
    else:
        raise SystemExit(
            "usage: commercial-payments.py clean|upgrade [fixture-dir reserve-checkout [prior-commercial-log]]"
        )
    run(sys.argv[1], fixture)
