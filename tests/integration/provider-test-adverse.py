"""C31-R01. Fresh genuine product sessions use an injected peer and a dedicated synthetic book."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from contextlib import ExitStack, closing
import hashlib
import importlib.util
import json
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
if len(sys.argv) > 3:
    sys.path.insert(0, str(Path(sys.argv[3]).resolve()))
from scripts.provider_test.paystack import Grant, PaystackOffline  # noqa: E402
from scripts.provider_test.store import postgres_store  # noqa: E402
from scripts.provider_test.worker import dispatch, poll_collections, recover  # noqa: E402
from provider_test_connection import principal_connector  # noqa: E402
from provider_test_peer import Peer  # noqa: E402

spec = importlib.util.spec_from_file_location("legacy", HERE / "commercial-entitlements.py")
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
iso = legacy.isolation


def q(v):
    return "null" if v is None else iso.literal(v)


def uid():
    return str(uuid4())


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def command(o):
    args = (
        o.integration,
        o.reference,
        o.reported_integration,
        o.domain,
        o.reported_reference,
        o.transaction,
        o.payer,
        o.minor,
        o.currency,
        o.digest,
    )
    return "select veni_provider_test.record_adverse(" + ",".join(map(q, args)) + ")"


def run(lane, reserve):
    assert lane in ("clean", "upgrade")
    fixture = (Path(lane) / "fixture").resolve()
    auth = json.loads((Path(lane) / "entitlement-private.json").read_text())
    proc = subprocess.run(
        ["node", str(HERE / "provider-test-setup.mjs"), lane, str(fixture), str(reserve)],
        input=json.dumps(auth),
        text=True,
        capture_output=True,
    )
    if proc.returncode:
        raise RuntimeError("genuine C31 invoice fixture failed")
    d = json.loads(proc.stdout)
    m = d["integration"]
    b = q(d["book"])
    c = "supabase_db_veni_c23_" + lane
    assert (
        iso.docker("inspect", c, "--format", '{{index .Config.Labels "com.supabase.cli.project"}}')
        == "veni_c23_" + lane
    )
    ref = {k: v["reference"] for k, v in d["docs"].items()}
    results = {}
    waits = {}

    def receipt(k, v):
        results[k] = v
        print("PASS", k, flush=True)

    with ExitStack() as st, ThreadPoolExecutor(1) as pool:

        def session(role=None, db="postgres", stack=st):
            s = iso.Session(c, db)
            stack.callback(s.close)
            if role:
                s.query("set session authorization " + role)
            return s

        a = session().query
        holder = session("c31_verify")
        consumer = session("c25_worker_fixture")
        review = session("c25_reviewer_fixture").query
        cli = str(reserve / "node_modules/supabase/dist/supabase.js")
        writer, verifier = [
            postgres_store(principal_connector(lane, cli, role)) for role in ("dispatch", "verify")
        ]
        keys = ["rk_test_offline_" + secrets.token_hex(16) for _ in range(2)]
        storefile = Path(st.enter_context(tempfile.TemporaryDirectory())) / "offline.sqlite"
        peer = Peer(storefile, *keys, m)
        send, reader = [
            PaystackOffline(m, Grant(m, "transactions:" + duty, int(time.time()) + 3600, k), peer)
            for k, duty in zip(keys, ("write", "read"))
        ]

        def recover_ref(r):
            return recover(verifier, reader, m, r)

        def collect(n):
            return recover_ref(ref[n])

        def activate(n, session_query=consumer.query):
            return json.loads(
                session_query(f"select veni_entitlement.apply_provider_test({b},{q(n['event'])})")
            )[0]

        def new_review(n):
            op = uid()
            return json.loads(
                review(
                    f"select veni_entitlement.apply_provider_test({b},{q(n['event'])},{q(op)},{q(sha(op))})"
                )
            )[0]

        def cases(query=review):
            return json.loads(
                query(
                    f"select coalesce(jsonb_agg(x order by x->>'id'),'[]') from veni_entitlement.provider_adverse_cases({b},null,200) x"
                )
            )

        def decide():
            return legacy.decide(
                59021 if lane == "clean" else 58921,
                "performance",
                d["target"],
                auth["perf"]["token"],
                auth["apikey"],
            )

        def eligible(v):
            return json.loads(
                a(
                    "select to_jsonb(eligible) from veni_entitlement.access_decision where id="
                    + q(v["decision"])
                )
            )

        def blocked(label, fn):
            fut = pool.submit(fn)
            try:
                for _ in range(120):
                    pid = a(
                        f"select pid from pg_stat_activity where {holder.pid}=any(pg_blocking_pids(pid))"
                    )
                    if pid:
                        break
                    time.sleep(0.005)
                else:
                    raise AssertionError("missing dependency " + label)
                waits[label] = dict(holder=holder.pid, waiter=int(pid), snapshot=snapshot)
            finally:
                holder.query("commit")
            return fut.result(timeout=5)

        def fp(query, tables):
            return {
                t: query(
                    "select count(*)||':'||encode(sha256(convert_to(coalesce(string_agg(to_jsonb(x)::text,'' order by to_jsonb(x)::text),''),'UTF8')),'hex') from "
                    + t
                    + " x"
                )
                for t in tables
            }

        operations = (
            "performance.organization_users",
            "performance.role_assignments",
            "reserve.memberships",
            "reserve.membership_roles",
            "public.entitlements",
            "veni_account_entitlements.reserve_publish_grants",
        )
        op_before = fp(a, operations)
        a((HERE / "entitlement-probes.sql").read_text())
        st.callback(
            a,
            "drop function public.c25_demo_performance(uuid),public.c25_demo_reserve(uuid),public.c25_demo_personal(uuid);notify pgrst,'reload schema'",
        )
        for name in ("paid", "lost", "rollback", "amount", "wrong"):
            assert dispatch(writer, send, m, ref[name])[0] == "initialized"
        first, active, independent = [collect(n) for n in ("paid", "lost", "amount")]
        assert all(x["disposition"] == "allocated" for x in (first, active, independent))
        # No webhook in this fixture. Poll accepted references even after all acknowledgements.
        assert sorted(verifier.call("poll_collections", m, None, 200)) == sorted(
            [ref[n] for n in ("paid", "lost", "amount")]
        )
        one = verifier.call("poll_collections", m, None, 1)
        assert len(one) == 1 and one + verifier.call("poll_collections", m, one[0], 200) == sorted(
            [ref[n] for n in ("paid", "lost", "amount")]
        )
        peer.change(ref["paid"], status="reversed")
        obs = reader.verify(ref["paid"])
        snapshot = holder.begin()
        pre = json.loads(holder.query(command(obs)))
        assert pre["event"] == first["event"]
        withheld = blocked("record_vs_initial", lambda: activate(first))
        assert withheld["disposition"] == "provider_adverse_review" and not withheld["grant"]
        retry = new_review(first)
        assert retry["disposition"] == "provider_adverse_review" and not retry["grant"]
        receipt(
            "before_activation_and_review", dict(observation=pre, initial=withheld, review=retry)
        )
        grant = activate(active)
        assert grant["disposition"] == "activated"
        assert eligible(decide()) == [grant["grant"]]
        # A response digest and the reported identifiers are kept even when matching is impossible.
        r = ref["lost"]
        with closing(sqlite3.connect(storefile)) as cn:
            original = json.loads(
                cn.execute("select observation from payments where ref=?", (r,)).fetchone()[0]
            )
        invalid = {}
        variants = {
            "transaction": {"id": reader.verify(ref["amount"]).transaction},
            "integration": {"integration": str(int(m) + 1)},
            "domain": {"domain": "live"},
            "reference": {"reference": ref["paid"]},
            "amount": {"amount": 49999},
            "currency": {"currency": "USD"},
            "payer": {"customer": {"email": uid() + "@example.invalid"}},
            "missing_payer": {"customer": None},
            "missing_tx": {"id": None},
            "malformed_minor": {"amount": True},
        }
        for label, edits in variants.items():
            peer.change(r, **(original | {"status": "reversed"} | edits))
            observation = recover_ref(r)
            assert observation["state"] == "unresolved_review" and observation["event"] is None
            assert recover_ref(r) == observation
            invalid[label] = observation["observation"]
        assert len(set(invalid.values())) == len(variants) and eligible(decide()) == [
            grant["grant"]
        ]
        receipt("unattributed_mismatches", invalid)
        peer.change(r, **(original | {"status": "reversed"}))
        ob = reader.verify(r)
        sql = command(ob)
        for mode in ("repeatable read", "serializable"):
            holder.begin(mode)
            holder.query(sql, error="25000")
            holder.query("rollback")
        session("c31_dispatch").query(sql, error="42501")
        session("authenticated").query(sql, error="42501")
        for table, condition, restore in [
            (
                "veni_provider_test.authority",
                f"integration={q(m)} and principal='c31_verify'",
                f"{q(m)},'c31_verify','verify'",
            ),
            (
                "veni_finance.authority",
                f"book={b} and principal='c31_verify' and capability='fixtures'",
                f"{b},'c31_verify','fixtures'",
            ),
        ]:
            a("delete from " + table + " where " + condition)
            try:
                holder.query(sql, error="42501")
            finally:
                a("insert into " + table + " values(" + restore + ")")
        session("c25_worker_fixture").query(
            f"select * from veni_entitlement.provider_adverse_cases({b},null,20)", error="42501"
        )
        session("c25_reviewer_fixture").query(
            f"select * from veni_entitlement.provider_adverse_cases({q(uid())},null,20)",
            error="42501",
        )
        receipt(
            "authority_and_isolation",
            dict(
                wrong_role_denials=3,
                foreign_book_denials=1,
                revoked_authorities=2,
                unsupported_snapshots=2,
            ),
        )
        a("""create function veni_provider_test.fail_adverse_fixture() returns trigger language plpgsql as $$
          begin raise exception 'injected adverse failure'; end $$;
          create trigger fail_adverse_fixture after insert on veni_provider_test.adverse_match
          for each row execute function veni_provider_test.fail_adverse_fixture()""")
        before = cases()
        try:
            holder.query(sql, error="P0001", message="injected adverse failure")
        finally:
            a(
                "drop trigger fail_adverse_fixture on veni_provider_test.adverse_match;drop function veni_provider_test.fail_adverse_fixture()"
            )
        assert cases() == before and eligible(decide()) == [grant["grant"]]
        receipt("rollback", dict(cases=len(before), active_grant=grant["grant"], orphan_rows=0))
        immutable = (
            "veni_provider_test.collection",
            "veni_provider_test.effect",
            "veni_finance.entry",
            "veni_finance.posting",
            "veni_provider_test.line_decision",
            "veni_entitlement.entitlement_grant",
        )
        prior = fp(a, immutable)
        snapshot = holder.begin()
        matched = json.loads(holder.query(sql))
        denied = blocked("record_vs_current_postgrest_decision", decide)
        assert denied["status"] == "DENIED" and eligible(denied) == []
        assert (
            json.loads(
                a(
                    "select evaluations from veni_entitlement.access_decision where id="
                    + q(denied["decision"])
                )
            )[0]["state"]
            == "provider_adverse_review"
        )
        cursor, outcomes = poll_collections(verifier, reader, m)
        assert cursor is None and matched in outcomes and pre in outcomes
        assert collect("lost") == matched
        holder.query(
            command(replace(ob, minor=ob.minor + 1)),
            error="P0001",
            message="adverse digest conflict",
        )
        for mutation in (
            "update veni_provider_test.adverse_observation set status=status where false",
            "delete from veni_provider_test.adverse_match where false",
            "truncate veni_provider_test.adverse_match,veni_provider_test.adverse_observation",
        ):
            owner = session("veni_pt_executor")
            owner.begin()
            try:
                owner.query(mutation, error="55000")
            finally:
                owner.query("rollback")
        peer.change(r, status="success")
        assert collect("lost") == active and eligible(decide()) == []
        assert activate(active) == grant and fp(a, immutable) == prior
        peer.change(r, status="reversed")
        assert collect("lost") == matched and eligible(decide()) == []
        receipt(
            "active_paid_source_held",
            dict(
                original=active, grant=grant, observation=matched, decision=denied, unchanged=prior
            ),
        )
        # A complete adverse report can precede collection. Only the subsequent exact immutable effect can link it.
        later = ref["rollback"]
        peer.change(later, status="reversed")
        unbound = collect("rollback")
        assert unbound["event"] is None
        peer.change(later, status="success")
        later_effect = collect("rollback")
        held_later = activate(later_effect)
        assert held_later["disposition"] == "provider_adverse_review" and not held_later["grant"]
        later_case = next(x for x in cases() if x["id"] == unbound["observation"])
        assert later_case["event"] == later_effect["event"]
        assert all(x["event"] is None for x in cases() if x["id"] in invalid.values())
        receipt(
            "reversal_before_collection",
            dict(original=unbound, matched=later_case, activation=held_later),
        )
        scope_case = collect("wrong")
        a(f"update veni_billing.environment set active=false where id={q(d['binding'])}")
        scope_receipt = activate(scope_case)
        assert scope_receipt["disposition"] == "scope_review"
        a(f"update veni_billing.environment set active=true where id={q(d['binding'])}")
        peer.change(ref["wrong"], status="reversed")
        snapshot = holder.begin()
        scope_adverse = json.loads(holder.query(command(reader.verify(ref["wrong"]))))
        reviewed = blocked("record_vs_reviewed_recovery", lambda: new_review(scope_case))
        assert reviewed["disposition"] == "provider_adverse_review" and reviewed["grant"] is None
        assert reviewed["scope"] == scope_receipt["scope"] and activate(scope_case) == scope_receipt
        receipt(
            "review_with_restored_scope",
            dict(original=scope_receipt, subsequent=reviewed, observation=scope_adverse),
        )
        other = activate(independent)
        assert eligible(decide()) == [other["grant"]]
        policy = a(f"""insert into veni_entitlement.policy(book,product,capability,version,basis,validity,proof,rule)
          values({b},'performance','workspace',1,'manual',tstzrange(clock_timestamp()-interval '1 hour',clock_timestamp()+interval '1 day'),'{sha(uid())}','synthetic_full_invoice_hold_on_any_adjustment_v1') returning id""")
        ins = review(
            f"select veni_entitlement.review({b},{q(policy)},{q(d['account'])},{q(d['binding'])},'{sha(uid())}','Independent fixture instruction')"
        )
        manual = consumer.query(f"select veni_entitlement.apply_instruction({b},{q(ins)})")
        current = decide()
        assert set(eligible(current)) == {other["grant"], manual}
        assert a(f"select count(*) from veni_provider_test.inbox where integration={q(m)}") == "0"
        assert fp(a, operations) == op_before
        receipt(
            "independent_sources",
            dict(eligible=eligible(current), operational=op_before, webhooks=0),
        )
        receipt("observed_dependencies", waits)
        tables = a(
            "select schemaname||'.'||tablename from pg_tables where schemaname in ('veni_finance','veni_billing','veni_orders','veni_payment','veni_entitlement','veni_provider_test') order by 1"
        ).splitlines()
        fingerprints = fp(a, tables)
        assert (
            len(tables) == 78
            and a("select count(*) from supabase_migrations.schema_migrations") == "25"
        )
        target = "c31_adverse_" + uuid4().hex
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
            docker("createdb", "-U", "supabase_admin", "-T", "template0", target)
            restore.callback(docker, "dropdb", "-U", "supabase_admin", target)
            docker("pg_restore", "--exit-on-error", "-U", "supabase_admin", "-d", target, dump)
            restored = session(db=target, stack=restore).query
            assert fp(restored, tables) == fingerprints
            read = session("c25_reviewer_fixture", target, restore).query
            assert cases(read) == cases()
            assert (
                restored(
                    f"select veni_entitlement.provider_adverse_hold({b},{q(active['invoice'])},array[{q(active['event'])}::uuid])"
                )
                == "t"
            )
            assert (
                restored(
                    f"select veni_entitlement.provider_adverse_hold({b},{q(independent['invoice'])},array[{q(independent['event'])}::uuid])"
                )
                == "f"
            )
            restored_verifier = session("c31_verify", target, restore)
            assert json.loads(restored_verifier.query(command(reader.verify(r)))) == matched
            assert activate(first, session("c25_worker_fixture", target, restore).query) == withheld
            assert fp(restored, tables) == fingerprints
        receipt(
            "restored_review_and_replay",
            dict(
                tables=len(tables),
                fingerprints=sha(json.dumps(fingerprints, sort_keys=True)),
                cases=len(cases()),
                matches=sum(x["event"] is not None for x in cases()),
                restored_paid_hold=True,
                restored_independent_hold=False,
                zero_rows_changed=True,
            ),
        )
        totals = json.loads(
            a(f"""select jsonb_build_object('debit',sum(greatest(signed_minor,0)),'credit',sum(greatest(-signed_minor,0)))
          from veni_finance.posting where book={b}""")
        )
        assert (
            totals["debit"] == totals["credit"]
            and a(
                f"select count(*) from veni_finance.entry where book={b} and kind not in ('issue','collect')"
            )
            == "0"
        )
        receipt("financial_conservation", totals)
    Path("receipts", lane + "-adverse.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    run(sys.argv[1], Path(sys.argv[2]).resolve())
