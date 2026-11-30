"""Restore the completed book, then recover its original receipts under current scoped principals."""

from contextlib import ExitStack
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from uuid import uuid4

here = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("iso", here / "commercial-finance-isolation.py")
iso = importlib.util.module_from_spec(spec)
spec.loader.exec_module(iso)
lane = sys.argv[1]
assert lane in ("clean", "upgrade")
p = Path(lane)
c = "supabase_db_veni_c23_" + lane
assert (
    iso.docker("context", "show") == "desktop-linux"
    and iso.docker("inspect", c, "--format", '{{index .Config.Labels "com.supabase.cli.project"}}')
    == "veni_c23_" + lane
)


def run(*a):
    return iso.docker("exec", c, *a)


d = json.loads((p / "c31-docs.json").read_text())
receipt = json.loads((Path("receipts") / (lane + "-c31.json")).read_text())
q = iso.literal
m = q(d["integration"])
b = q(d["book"])
ev = q(receipt["economic_dedup"]["receipt"]["event"])
target = "c31_sealed_" + uuid4().hex
dump = "/tmp/" + target + ".dump"
with ExitStack() as st:

    def session(db, role=None):
        s = iso.Session(c, db)
        st.callback(s.close)
        if role:
            s.query("set session authorization " + role)
        return s.query

    source = session("postgres")

    def fingerprint(query):
        tables = query(
            "select schemaname||'.'||tablename from pg_tables where schemaname in ('veni_billing','veni_orders','veni_finance','veni_payment','veni_entitlement','veni_provider_test') order by 1"
        ).splitlines()
        assert (
            len(tables) == 76
            and query("select count(*) from supabase_migrations.schema_migrations") == "24"
        )
        return {
            t: query(
                "select count(*)||':'||encode(sha256(convert_to(coalesce(string_agg(to_jsonb(x)::text,'' order by to_jsonb(x)::text),''),'UTF8')),'hex') from "
                + t
                + " x"
            )
            for t in tables
        }

    before = fingerprint(source)
    st.callback(run, "rm", "-f", dump)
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
    st.callback(run, "dropdb", "-U", "supabase_admin", target)
    run("pg_restore", "--exit-on-error", "-U", "supabase_admin", "-d", target, dump)
    a = session(target)
    assert fingerprint(a) == before
    consumer = session(target, "c25_worker_fixture")
    reviewer = session(target, "c25_reviewer_fixture")
    verifier = session(target, "c31_verify")
    refund = session(target, "c31_refund")
    original = json.loads(consumer(f"select veni_entitlement.apply_provider_test({b},{ev})"))
    assert original == receipt["rollback_and_checkpoint"]["held"]
    op, proof = a(
        f"select operation||':'||proof from veni_provider_test.line_decision where event={ev} and receipt->>'disposition'='activated' and not initial"
    ).split(":")
    recovered = json.loads(
        reviewer(f"select veni_entitlement.apply_provider_test({b},{ev},{q(op)},{q(proof)})")
    )
    assert recovered == [receipt["primary_replay"]["recovered"]]
    e = json.loads(a(f"select to_jsonb(c) from veni_provider_test.collection c where id={ev}"))
    vals = [
        e["integration"],
        e["reference"],
        e["transaction_id"],
        e["payer"],
        e["minor"],
        e["currency"],
        "test",
        e["paid_at"],
        e["digest"],
    ]
    replay = json.loads(
        verifier(
            "select veni_provider_test.verify_collection(" + ",".join(q(x) for x in vals) + ")"
        )
    )
    assert replay == receipt["economic_dedup"]["receipt"]
    r = receipt["reservation"]
    key = a(
        "select op from veni_provider_test.refund_reservation where reference=" + q(r["reference"])
    )
    assert (
        refund(
            f"select veni_provider_test.reserve_refund({m},{ev},{q(r['credit'])},{r['cents']},{q(key)})"
        )
        == r["reference"]
    )
    assert fingerprint(a) == before
    evidence = dict(
        tables=76,
        ledger=24,
        fingerprint_sha256=hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest(),
        immutable_payment=replay,
        initial_activation=original,
        recovered_activation=recovered,
        refund_reservation=r,
        rows_changed_by_replay=0,
    )
(Path("receipts") / (lane + "-c31-sealed-restore.json")).write_text(json.dumps(evidence, indent=2))
print("PASS 76 commercial tables, 24 migrations, 4 original receipts, zero changed rows")
