"""Exercise the private provider bridge against one prepared disposable C2.6 lane."""

import hashlib
import hmac
import importlib.util
import json
import secrets
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from scripts.provider_test.paystack import Grant, PaystackOffline, SigningKey, provision_offline  # noqa: E402
from scripts.provider_test.store import Database, postgres_store  # noqa: E402
from provider_test_connection import principal_connector  # noqa: E402
from scripts.provider_test.worker import dispatch, recover  # noqa: E402
from provider_test_peer import Peer  # noqa: E402

spec = importlib.util.spec_from_file_location("legacy", HERE / "commercial-entitlements.py")
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
iso = legacy.isolation


def q(v):
    return "null" if v is None else iso.literal(v)


def uid():
    return str(uuid4())


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def sqlcmd(name, *args):
    assert name in {
        "claim_checkout",
        "record_dispatch",
        "verify_collection",
        "pending",
        "dispatch_work",
        "notify",
        "notices",
        "ack_notice",
        "reserve_refund",
    }
    return "select * from veni_provider_test." + name + "(" + ",".join(q(x) for x in args) + ")"


def database(session):
    def call(name, *args):
        out = session.query(sqlcmd(name, *args))
        if name in {"pending", "dispatch_work", "notices"}:
            return out.splitlines()
        return json.loads(out) if name in {"claim_checkout", "verify_collection"} else out

    return Database(call)


def exercise(lane, cli):
    assert lane in ("clean", "upgrade")
    root = Path.cwd()
    d = json.loads((root / lane / "c31-docs.json").read_text(encoding="utf-8-sig"))
    auth = json.loads((root / lane / "entitlement-private.json").read_text())
    c = "supabase_db_veni_c23_" + lane
    assert not (root / lane / "fixture/supabase/.temp/project-ref").exists()
    assert (
        iso.docker("context", "show") == "desktop-linux"
        and iso.docker(
            "inspect", c, "--format", '{{index .Config.Labels "com.supabase.cli.project"}}'
        )
        == "veni_c23_" + lane
    )
    m = d["integration"]
    b = q(d["book"])
    docs = d["docs"]
    account = d["account"]

    def ref(n):
        return docs[n]["reference"]

    port = 59021 if lane == "clean" else 58921
    result = {}

    def record(k, v):
        result[k] = v
        print("PASS", k, flush=True)

    op = [
        "performance.organization_users",
        "performance.role_assignments",
        "reserve.memberships",
        "reserve.membership_roles",
        "public.entitlements",
        "veni_account_entitlements.reserve_publish_grants",
    ]
    with ExitStack() as st, ThreadPoolExecutor(1) as pool:

        def session(role=None, db="postgres", scope=st):
            s = iso.Session(c, db)
            scope.callback(s.close)
            if role:
                s.query("set session authorization " + role)
            return s

        admin = session()
        a = admin.query

        def fp(run, tables):
            return {
                t: run(
                    "select count(*)||':'||encode(sha256(convert_to(coalesce(string_agg(to_jsonb(x)::text,'' order by to_jsonb(x)::text),''),'UTF8')),'hex') from "
                    + t
                    + " x"
                )
                for t in tables
            }

        original = fp(a, op)

        def act(r, worker="c25_worker_fixture", key=None, proof=None, db="postgres"):
            return json.loads(
                session(worker, db).query(
                    f"select veni_entitlement.apply_provider_test({b},{q(r['event'])},{q(key)},{q(proof)})"
                )
            )

        def check_access(user, expected):
            value = legacy.decide(
                port, "performance", d["target"], auth[user]["token"], auth["apikey"]
            )
            assert value["status"] == expected, value
            return value

        if a("select to_regprocedure('public.c25_demo_performance(uuid)') is null") == "t":
            a((HERE / "entitlement-probes.sql").read_text())
        st.callback(
            a,
            "drop function public.c25_demo_performance(uuid),public.c25_demo_reserve(uuid),public.c25_demo_personal(uuid);notify pgrst,'reload schema'",
        )
        ds, vs, ins, rs = [
            session("c31_" + duty) for duty in ("dispatch", "verify", "ingress", "refund")
        ]
        dispatcher, verifier, ingress = [
            postgres_store(principal_connector(lane, cli, duty))
            for duty in ("dispatch", "verify", "ingress")
        ]
        observe = session().query
        states = {}

        def compete(label, s1, s2, cmd1, cmd2, err=None):
            s1.begin()
            x = s1.query(cmd1)
            fut = pool.submit(s2.query, cmd2, error=err)
            try:
                for _ in range(250):
                    if observe(f"select {s1.pid}=any(pg_blocking_pids({s2.pid}))") == "t":
                        break
                    time.sleep(0.015)
                else:
                    raise AssertionError("book wait missing: " + label)
                states[label] = [s1.pid, s2.pid]
            finally:
                s1.query("commit")
            return x, fut.result(timeout=15)

        def get(role):
            return session("c31_" + role)

        # Database ACLs, sibling role separation, and snapshot-level fence.
        assert (
            a(
                "select bool_and(relrowsecurity) from pg_class where relnamespace='veni_provider_test'::regnamespace and relkind='r'"
            )
            == "t"
        )
        for role in ("anon", "authenticated", "performance_api", "service_role"):
            s = session(role)
            s.query("select * from veni_provider_test.collection", error="42501")
        for s in (ds, ins, rs):
            s.query(sqlcmd("pending", m), error="42501")
        for mode in ("repeatable read", "serializable"):
            vs.begin(mode)
            vs.query(sqlcmd("pending", m), error="25000")
            vs.query("rollback")
        a(f"delete from veni_provider_test.authority where integration={q(m)} and duty='dispatch'")
        ds.query(sqlcmd("claim_checkout", m, ref("paid")), error="42501")
        a(f"insert into veni_provider_test.authority values({q(m)},'c31_dispatch','dispatch')")
        a(f"insert into veni_provider_test.stop_dispatch values({q(m)})")
        assert dispatcher.claim(m, ref("paid"))["mode"] == "stopped"
        a(f"delete from veni_provider_test.stop_dispatch where integration={q(m)}")
        admin.query(
            "insert into veni_provider_test.integration(id,book) select '588',book from veni_payment.merchant limit 1",
            error="P0001",
            message="simulator book",
        )
        admin.query(
            f"insert into veni_payment.merchant(provider,book,environment,webhook_key,lookup_key) select provider,{b},environment,extensions.gen_random_bytes(32),extensions.gen_random_bytes(32) from veni_payment.merchant limit 1",
            error="P0001",
            message="provider-test book",
        )
        assert ds.query(sqlcmd("dispatch_work", m)).splitlines() == sorted(ref(n) for n in docs)
        record(
            "authority_and_isolation",
            dict(
                application_roles_denied=4,
                wrong_duty_denied=3,
                unsupported_modes_denied=2,
                current_authority_rechecked=True,
            ),
        )
        vkey, wkey = ["rk_test_offline_" + secrets.token_hex(24) for _ in range(2)]
        sk = SigningKey(
            m,
            "whk_offline",
            ("whsec_offline_" + secrets.token_hex(24)).encode(),
            0,
            int(time.time()) + 3600,
        )
        tmp = Path(st.enter_context(tempfile.TemporaryDirectory()))
        peer = Peer(tmp / "peer.sqlite", wkey, vkey, m)
        send, reader, hook = provision_offline(
            m,
            Grant(m, "transactions:write", sk.expires, wkey),
            Grant(m, "transactions:read", sk.expires, vkey),
            [sk],
            peer,
            ingress.notify,
        )

        def notice(name, delivery):
            raw = json.dumps(
                dict(
                    event="charge.success",
                    data=dict(reference=ref(name), integration=m, domain="test", delivery=delivery),
                )
            ).encode()
            ts = str(int(time.time()))
            mac = hmac.digest(sk.value, ts.encode() + b"." + raw, "sha512").hex()
            return hook.accept(
                [("Paystack-Signature", "t=" + ts + ",v1=" + sk.kid + ":" + mac)], raw
            )

        def cancel(name):
            return f"select veni_provider_test.cancel({q(m)},{q(account)},{q(ref(name))})"

        stopped, claim = compete(
            "cancellation_first",
            admin,
            ds,
            cancel("cancelled"),
            sqlcmd("claim_checkout", m, ref("cancelled")),
        )
        assert stopped == "f" and json.loads(claim)["mode"] == "stopped"
        claim, after = compete(
            "dispatch_first", ds, admin, sqlcmd("claim_checkout", m, ref("late")), cancel("late")
        )
        assert json.loads(claim)["mode"] == "submit" and after == "t"
        from scripts.provider_test.paystack import Checkout
        from uuid import UUID

        assert send.initialize(Checkout(ref("late"), UUID(account), 50000))
        late = recover(verifier, reader, m, ref("late"))
        assert late["reason"] == "late"
        assert notice("paid", 1) == notice("paid", 1) == 200
        vs.query(sqlcmd("ack_notice", m, ref("paid"), digest(uid()), uid()), error="P0001")
        assert ref("paid") in verifier.call("pending", m)
        assert recover(verifier, reader, m, ref("paid")).state == "unresolved"
        assert (
            check_access("perf", "DENIED")
            and a(
                f"select count(*) from veni_provider_test.collection where reference={q(ref('paid'))}"
            )
            == "0"
        )
        c1, c2 = compete(
            "two_dispatchers", ds, get("dispatch"), *[sqlcmd("claim_checkout", m, ref("paid"))] * 2
        )
        assert json.loads(c1)["mode"] == "submit" and json.loads(c2)["mode"] == "lookup"
        assert send.initialize(Checkout(ref("paid"), UUID(account), 50000))
        dispatcher.acknowledge_dispatch(m, ref("paid"), "initialized")
        for name in ("wrong", "amount", "rollback"):
            assert dispatch(dispatcher, send, m, ref(name))[0] == "initialized"
        peer.change(ref("wrong"), customer=dict(email=str(uuid4()) + "@example.invalid"))
        peer.change(ref("amount"), amount=49999)
        wrong = recover(verifier, reader, m, ref("wrong"))
        short = recover(verifier, reader, m, ref("amount"))
        assert [wrong["reason"], short["reason"]] == ["payer_review", "amount_review"]
        record("unapplied", [late, wrong, short])
        obs = reader.verify(ref("paid"))
        vals = (
            m,
            obs.reference,
            obs.transaction,
            obs.payer,
            obs.minor,
            "ZAR",
            "test",
            obs.paid_at,
            obs.digest,
        )
        x, y = compete(
            "duplicate_collection", vs, get("verify"), *[sqlcmd("verify_collection", *vals)] * 2
        )
        paid = json.loads(x)
        assert x == y and paid["disposition"] == "allocated"
        assert notice("paid", 2) == 200 and recover(verifier, reader, m, ref("paid")) == paid
        assert not verifier.notices(m, ref("paid"))
        vs.query(sqlcmd("verify_collection", *vals[:4], 49998, *vals[5:]), error="P0001")
        record(
            "economic_dedup",
            dict(receipt=paid, provider_id=obs.transaction, authenticated_notices=2),
        )
        deactivate = f"update veni_billing.environment set active=false where id={q(d['binding'])}"
        a(deactivate)
        held = act(paid)
        assert held[0]["disposition"] == "scope_review"
        peer.lost = True
        assert dispatch(dispatcher, send, m, ref("lost")) == ("lookup", None)
        assert dispatch(dispatcher, send, m, ref("lost")) == ("lookup", None)
        assert ref("lost") in verifier.call("pending", m)
        rollback_observation = reader.verify(ref("rollback"))
        vs.begin()
        rolled = database(vs).persist(rollback_observation)
        assert rolled["disposition"] == "allocated"
        vs.query("rollback")
        a("""create function veni_provider_test.c31_fixture_fail() returns trigger language plpgsql as $$
          begin raise exception 'injected fixture failure'; end $$;
          create trigger c31_fixture_fail after insert on veni_provider_test.effect for each row
          execute function veni_provider_test.c31_fixture_fail()""")
        try:
            import psycopg

            try:
                verifier.persist(rollback_observation)
            except psycopg.errors.RaiseException as exc:
                assert exc.diag.message_primary == "injected fixture failure"
            else:
                raise AssertionError("financial failure injection did not fire")
        finally:
            a(
                "drop trigger c31_fixture_fail on veni_provider_test.effect;drop function veni_provider_test.c31_fixture_fail()"
            )
        assert (
            a(
                f"select count(*) from veni_provider_test.collection where reference={q(ref('rollback'))}"
            )
            == "0"
        )
        record(
            "rollback_and_checkpoint",
            dict(
                held=held,
                ambiguous_ref=ref("lost"),
                provider_submissions=peer.submissions,
                rolled_back_effect=True,
            ),
        )
        # Snapshot all commercial tables plus authentication, operational state and migration ledger.
        tables = (
            a(
                "select schemaname||'.'||tablename from pg_tables where schemaname in ('veni_finance','veni_billing','veni_orders','veni_payment','veni_entitlement','veni_provider_test') order by 1"
            ).splitlines()
            + op
            + [
                "auth.users",
                "auth.sessions",
                "auth.oauth_consents",
                "supabase_migrations.schema_migrations",
            ]
        )
        fingerprints = fp(a, tables)
        target = "c31_restore_" + uuid4().hex
        dump = "/tmp/" + target + ".dump"

        def docker(*args):
            return iso.docker("exec", c, *args)

        with ExitStack() as restore:
            restore.callback(docker, "rm", "-f", dump)
            docker(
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
            # Inspect stream inside the disposable container. Only the success flag leaves it.
            for sentinel in ("rk_test_offline_", "whsec_offline_"):
                assert (
                    docker(
                        "sh",
                        "-c",
                        'set -e; pg_restore -f - "$1" > "$1.inspect"; if grep -Fq "$2" "$1.inspect"; then rm -f "$1.inspect"; exit 1; fi; rm -f "$1.inspect"; echo clear',
                        "sh",
                        dump,
                        sentinel,
                    )
                    == "clear"
                )
            docker("createdb", "-U", "supabase_admin", "-T", "template0", target)
            restore.callback(docker, "dropdb", "-U", "supabase_admin", target)
            docker("pg_restore", "--exit-on-error", "-U", "supabase_admin", "-d", target, dump)
            assert fp(session(db=target, scope=restore).query, tables) == fingerprints
            restored_peer = Peer(tmp / "peer.sqlite", wkey, vkey, m)
            resumed = PaystackOffline(m, reader.grant, restored_peer)
            key = uid()
            proof = digest(key)
            for dbname in (target, "postgres"):
                admin2 = session(db=dbname, scope=restore)
                verify2 = database(session("c31_verify", dbname, restore))
                worker = session("c25_worker_fixture", dbname, restore)
                review = session("c25_reviewer_fixture", dbname, restore)
                assert (
                    json.loads(
                        worker.query(
                            f"select veni_entitlement.apply_provider_test({b},{q(paid['event'])})"
                        )
                    )
                    == held
                )
                admin2.query(
                    f"update veni_billing.environment set active=true where id={q(d['binding'])}"
                )
                command = f"select veni_entitlement.apply_provider_test({b},{q(paid['event'])},{q(key)},{q(proof)})"
                if dbname == "postgres":
                    first, second = compete(
                        "reviewed_activation",
                        review,
                        session("c25_reviewer_fixture"),
                        command,
                        command,
                    )
                    assert first == second
                else:
                    first = review.query(command)
                recovered = json.loads(first)[0]
                assert (
                    recovered["disposition"] == "activated"
                    and recovered["scope"] == held[0]["scope"]
                    and recovered["event"] == paid["event"]
                )
                lost = recover(verify2, resumed, m, ref("lost"))
                assert (
                    lost["disposition"] == "allocated"
                    and recover(verify2, resumed, m, ref("lost")) == lost
                )
                assert ref("lost") not in verify2.call("pending", m)
                grant = json.loads(
                    worker.query(
                        f"select veni_entitlement.apply_provider_test({b},{q(lost['event'])})"
                    )
                )[0]
                assert grant["disposition"] == "activated"
                record(
                    "restored_replay" if dbname == target else "primary_replay",
                    dict(held=held[0], recovered=recovered, lost_receipt=lost, lost_grant=grant),
                )
            assert restored_peer.submissions == 0
        record(
            "restore_fingerprints",
            dict(
                tables=len(tables),
                digest=digest(json.dumps(fingerprints, sort_keys=True)),
                original_credentials_absent=True,
            ),
        )
        check_access("perf", "ALLOWED")
        check_access("stranger", "DENIED")
        # Retire both paid grants independently, with a separately authorised manual instruction still active.
        policy = a(f"""insert into veni_entitlement.policy(book,product,capability,version,basis,validity,proof,rule)
         values({b},'performance','workspace',1,'manual',tstzrange(clock_timestamp()-interval '1 hour',clock_timestamp()+interval '1 day'),'{digest(uid())}','synthetic_full_invoice_hold_on_any_adjustment_v1') returning id""")
        review = session("c25_reviewer_fixture").query
        consume = session("c25_worker_fixture").query
        ins_id = review(
            f"select veni_entitlement.review({b},{q(policy)},{q(account)},{q(d['binding'])},'{digest(uid())}','Synthetic C31 independent review')"
        )
        manual = consume(f"select veni_entitlement.apply_instruction({b},{q(ins_id)})")
        for g in (grant["grant"], recovered["grant"]):
            review(
                f"select veni_entitlement.change_state({b},{q(g)},0,'revoke',{q(uid())},'Synthetic review','{digest(uid())}')"
            )
        surviving = check_access("perf", "ALLOWED")
        assert (
            a(
                "select eligible=array["
                + q(manual)
                + "::uuid] from veni_entitlement.access_decision where id="
                + q(surviving["decision"])
            )
            == "t"
        )
        assert act(paid, "c25_reviewer_fixture", uid(), digest(uid()))[0]["disposition"] == "revoke"
        record("independent_source", dict(manual=manual, decision=surviving))
        fact = a(f"""insert into veni_finance.evidence(book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256,position)
          values({b},'credit',gen_random_uuid()::text,{q(docs["paid"]["order"])},30000,current_date,'synthetic_accrual_v1','Synthetic refund review','{digest(uid())}',1) returning id""")
        note = json.loads(
            session("c24_billing_fixture").query(
                f"select veni_finance.execute_fact({b},{q(fact)},gen_random_uuid())"
            )
        )["document"]
        rkey = uid()

        def reserve(key):
            return sqlcmd("reserve_refund", m, paid["event"], note, 20000, key)

        reservation, _ = compete(
            "refund_reservation", rs, get("refund"), reserve(rkey), reserve(uid()), err="P0001"
        )
        assert rs.query(reserve(rkey)) == reservation
        record("reservation", dict(reference=reservation, cents=20000, credit=note))
        rollback_receipt = recover(verifier, reader, m, ref("rollback"))
        assert rollback_receipt["disposition"] == "allocated"
        assert act(rollback_receipt)[0]["disposition"] == "activated"
        totals = json.loads(
            a(f"""select jsonb_build_object('gross',sum(c.minor),'allocated',sum(c.minor) filter(where f.disposition='allocated'),
         'unapplied',sum(c.minor) filter(where f.disposition='unapplied'),'events',count(*),'effects',count(distinct f.journal))
         from veni_provider_test.collection c join veni_provider_test.effect f on f.event=c.id where c.book={b}""")
        )
        assert totals == dict(
            gross=299999, allocated=150000, unapplied=149999, events=6, effects=6
        ), totals
        assert (
            a(
                f"select count(*) from (select entry from veni_finance.posting where book={b} group by entry having sum(signed_minor)<>0) x"
            )
            == "0"
        )
        assert consume(f"select count(*) from veni_entitlement.provider_test_work({b})") == "0"
        assert fp(a, op) == original
        assert (
            a(
                f"select count(*) from veni_provider_test.collection c where c.book={b} and not exists(select from veni_provider_test.effect f where f.event=c.id)"
            )
            == "0"
        )
        debits, credits = map(
            int,
            a(
                f"select sum(greatest(signed_minor,0))||':'||sum(greatest(-signed_minor,0)) from veni_finance.posting where book={b}"
            ).split(":"),
        )
        assert debits == credits
        record(
            "conservation",
            dict(
                debit_minor=debits,
                credit_minor=credits,
                **totals,
                unbalanced=0,
                pending_entitlement_events=0,
                unchanged_operational_tables=len(op),
            ),
        )
        assert notice("paid", 3) == 200
        peer.change(ref("paid"), status="reversed")
        adverse = recover(verifier, reader, m, ref("paid"))
        assert adverse["event"] == paid["event"] and adverse["observation"]
        assert adverse["state"] == "adverse_review" and adverse["reason"] == "reversed"
        assert (
            ref("paid") in verifier.call("pending", m)
            and len(verifier.notices(m, ref("paid"))) == 1
        )
        assert (
            json.loads(
                a(
                    f"select to_jsonb(f) from veni_provider_test.effect f where event={q(paid['event'])}"
                )
            )
            == paid
        )
        record(
            "adverse_lookup",
            dict(
                reference=adverse["reference"],
                disposition=adverse["state"],
                status=adverse["reason"],
                redacted_digest=adverse["digest"],
                durable_unacknowledged_notices=1,
                original_effect_retained=True,
            ),
        )
        record("observed_waits", states)
    result["lane"] = lane
    (root / "receipts" / (lane + "-c31.json")).write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    exercise(sys.argv[1], sys.argv[2])
