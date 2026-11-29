"""C25-R01 synthetic acceptance. Run after the original entitlement suite on its own local lane."""

import importlib.util
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "entitlements", HERE / "commercial-entitlements.py"
)
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
q, uid, proof = legacy.q, legacy.uid, legacy.proof


def record(check, evidence):
    print(json.dumps(dict(check=check, evidence=evidence)), flush=True)


def exercise(f):
    s = f.seed
    b = f.book
    a = f.admin.query
    worker = f.session("c25_worker_fixture")
    reviewer = f.session("c25_reviewer_fixture")
    a(f"""create role c25_second_reviewer nologin;grant veni_entitlement_reviewer to c25_second_reviewer;
        insert into veni_entitlement.authority values({b},'c25_second_reviewer','review')""")
    second = f.session("c25_second_reviewer")
    actor = "c25_reviewer_fixture"
    bind = q(s["A"]["binding"])
    env = q(s["A"]["target"])
    verifier = q(s["A"]["proof"])

    def product_access(expected):
        decision = legacy.decide(
            f.port, "performance", s["A"]["target"], s["perf"]["token"], s["apikey"]
        )
        assert decision["status"] == expected and decision.get("decision"), decision
        record("original_school_access", decision)

    def current(active):
        a(
            f"update veni_billing.environment set active={'true' if active else 'false'} where id={bind}"
        )

    def policy(code, version, duration):
        return a(f"""insert into veni_entitlement.policy(book,product,capability,version,basis,price,validity,proof,rule)
          values({b},'performance','workspace',{version},'paid',{q(s["priceFor"][code])},tstzrange(clock_timestamp()-interval '1 minute',
          clock_timestamp()+interval '{duration}'),'{proof(code)}','synthetic_full_invoice_hold_on_any_adjustment_v1') returning id""")

    def pay(label):
        amt = s["docs"][label]["amount"]
        ev = f.publish(label, amount=amt)
        assert ev["result"]["status"] == "allocated", ev
        return ev

    def consumption(ev):
        return json.loads(
            worker.query(f"select veni_entitlement.consume({b},{q(ev['job'])})")
        )

    def command(case, k):
        return f"select veni_entitlement.recover_paid({b},{q(case)},{q(k)},'{proof(case + k)}','Independent local evidence review')"

    def recovery(case, session=None):
        sql = command(case, uid())
        row = json.loads((session or reviewer).query(sql))
        return sql, row

    def count_grants(case):
        return int(
            a(f"""select count(*) from veni_entitlement.paid_line_outcome c join veni_entitlement.entitlement_grant g
          on (g.purchase,g.position)=(c.purchase,c.position) where c.id={q(case)}""")
        )

    def fingerprint(tables):
        return {
            t: a(
                f"select count(*)||':'||md5(coalesce(string_agg(to_jsonb(r)::text,'' order by to_jsonb(r)::text),'')) from {t} r"
            )
            for t in tables
        }

    def financial():
        return fingerprint(
            [
                "veni_finance.entry",
                "veni_finance.posting",
                "veni_payment.event",
                "veni_payment.effect",
                "veni_entitlement.contribution",
            ]
        )

    observer = f.session()

    def wait_on(holder, waiter):
        for _ in range(150):
            state = observer.query(
                f"select wait_event from pg_stat_activity where pid={waiter.pid} and {holder.pid}=any(pg_blocking_pids(pid))"
            )
            if state:
                return dict(waiter=waiter.pid, blocker=holder.pid, event=state)
            time.sleep(0.02)
        raise AssertionError("independent backend did not wait")

    op_tables = [
        "performance.organization_users",
        "performance.role_assignments",
        "reserve.memberships",
        "reserve.membership_roles",
        "public.entitlements",
        "veni_account_entitlements.reserve_publish_grants",
    ]
    op_before = fingerprint(op_tables)
    labels = ("mixed", "credit", "dispute", "missing", "expiring")
    events = {label: pay(label) for label in labels}
    current(False)
    policy("expiring", 91, "4 seconds")
    receipts = {label: consumption(events[label]) for label in labels}
    mixed = receipts["mixed"]
    assert mixed["decision"] == "partially_activated" and len(mixed["lines"]) == 2
    assert {x["disposition"] for x in mixed["lines"]} == {
        "scope_review",
        "activated",
    } and len(mixed["grants"]) == 1
    held = next(x for x in mixed["lines"] if x["disposition"] == "scope_review")
    case = held["case"]
    assert count_grants(case) == 0
    product_access("DENIED")
    cases = {
        label: receipts[label]["lines"][0]["case"]
        for label in labels
        if label != "mixed"
    }
    assert all(
        receipts[n]["lines"][0]["disposition"] == "scope_review"
        for n in ("credit", "dispute", "expiring")
    )
    assert receipts["missing"]["lines"][0]["disposition"] == "missing_policy"
    queue = json.loads(
        reviewer.query(
            f"select jsonb_agg(x) from veni_entitlement.review_paid_cases({b}) x"
        )
    )
    assert {case, *cases.values()} <= {r["id"] for r in queue}
    record("funded_lines", dict(mixed=mixed, other_cases=cases, visible=len(queue)))
    current(True)
    # A later policy on the same price cannot backdate terms onto the case.
    policy("missing", 92, "1 day")
    command_missing, missing = recovery(cases["missing"])
    assert (
        missing["disposition"] == "missing_policy"
        and missing["policy"] is None
        and not missing["grant"]
    )
    end = float(
        a(
            f"select greatest(0,extract(epoch from (upper(p.validity)-clock_timestamp()))) from veni_entitlement.policy p where p.id={q(receipts['expiring']['lines'][0]['policy'])}"
        )
    )
    time.sleep(end + 0.04)
    _, expired = recovery(cases["expiring"])
    assert expired["disposition"] == "expired_policy" and not expired["grant"]
    record("policy_dispositions", [missing, expired])
    frozen = financial()
    spare = q(
        a(
            "select id from performance.organizations where id not in(select performance_org from veni_billing.environment where performance_org is not null) limit 1"
        )
    )
    a(
        f"update veni_billing.environment set performance_org={spare},verification=gen_random_uuid() where id={bind}"
    )
    _, replacement = recovery(case)
    assert (
        replacement["disposition"] == "scope_review"
        and not replacement["grant"]
        and replacement["scope"]["performance_org"] == s["A"]["target"]
    )
    a(
        f"update veni_billing.environment set performance_org={env},verification={verifier} where id={bind}"
    )
    # The reviewer waits on an uncommitted association change, then evaluates its committed state.
    snapshot = f.admin.begin()
    current(False)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(reviewer.query, command(case, uid()))
        try:
            scope_wait = wait_on(f.admin, reviewer)
        finally:
            a("commit")
        blocked = json.loads(task.result())
    assert blocked["disposition"] == "scope_review" and not count_grants(case)
    record(
        "scope_change_wait",
        dict(
            snapshot=snapshot,
            dependency=scope_wait,
            decision=blocked,
            replacement=replacement,
        ),
    )
    current(True)
    sql = command(case, uid())
    worker.query(sql, error="42501")
    worker.query(
        f"select * from veni_entitlement.review_paid_cases({b})", error="42501"
    )
    reviewer.query(sql.replace(b, q(uid()), 1), error="42501")
    for mode in ("repeatable read", "serializable", "read uncommitted"):
        reviewer.begin(mode)
        reviewer.query(sql, error="25000")
        reviewer.query("rollback")
    a(
        f"delete from veni_entitlement.authority where book={b} and principal='{actor}' and duty='review'"
    )
    reviewer.query(sql, error="42501")
    a(f"insert into veni_entitlement.authority values({b},'{actor}','review')")
    before = fingerprint(
        [
            "veni_entitlement.entitlement_grant",
            "veni_entitlement.paid_recovery",
            "veni_entitlement.consumption",
            "veni_entitlement.paid_line_outcome",
        ]
    )
    a("""create function pg_temp.inject_recovery_failure() returns trigger language plpgsql as $$begin raise exception 'local recovery fault';end$$;
       create trigger recovery_fault before insert on veni_entitlement.paid_recovery for each row execute function pg_temp.inject_recovery_failure()""")
    reviewer.query(sql, error="P0001", message="local recovery fault")
    assert fingerprint(before) == before
    a("drop trigger recovery_fault on veni_entitlement.paid_recovery")
    first_snapshot = reviewer.begin()
    result = json.loads(reviewer.query(sql))
    second_snapshot = second.begin()
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(second.query, command(case, uid()))
        try:
            race = wait_on(reviewer, second)
        finally:
            reviewer.query("commit")
        other = json.loads(task.result())
    second.query("commit")
    assert (
        race["event"] == "advisory"
        and result["disposition"] == "activated"
        and other["disposition"] == "already_granted"
    )
    assert (
        result["grant"] == other["grant"]
        and count_grants(case) == 1
        and result["sources"] == held["sources"]
        and result["policy"] == held["policy"]
    )
    assert (
        result["scope"]["verification"] == s["A"]["proof"]
        and result["scope"]["performance_org"] == s["A"]["target"]
    )
    assert (
        json.loads(reviewer.query(sql)) == result
        and consumption(events["mixed"]) == mixed
    )
    reviewer.query(
        sql.replace("Independent local evidence review", "Changed proof reason"),
        error="P0001",
        message="key conflict",
    )
    assert financial() == frozen
    product_access("ALLOWED")
    record(
        "concurrent_recovery",
        dict(
            snapshots=[first_snapshot, second_snapshot],
            dependency=race,
            first=result,
            other=other,
            rollback_exact=True,
            financial_fingerprint=frozen,
        ),
    )
    snapshot = reviewer.begin()
    reviewer.query(
        f"select veni_entitlement.change_state({b},{q(result['grant'])},0,'revoke',{q(uid())},'Synthetic revocation','{proof(case)}')"
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(second.query, command(case, uid()))
        try:
            rev_wait = wait_on(reviewer, second)
        finally:
            reviewer.query("commit")
        revoked = json.loads(task.result())
    assert (
        revoked["disposition"] == "existing_revoked"
        and revoked["grant"] == result["grant"]
        and count_grants(case) == 1
    )
    assert json.loads(reviewer.query(sql)) == result
    product_access("DENIED")
    record(
        "revocation_wait",
        dict(snapshot=snapshot, dependency=rev_wait, decision=revoked),
    )
    # Negative adjustments are real synthetic journal facts in the original book.
    cap = events["credit"]
    assert (
        f.publish("credit", kind="settlement", source=cap["economic"])["result"][
            "status"
        ]
        == "settlement"
    )
    credit = f.fact("credit", "credit", 10000)
    _, after_credit = recovery(cases["credit"])
    assert (
        after_credit["disposition"] == "financial_review"
        and credit["entry"] in after_credit["adjustments"]
    )
    ref = f.operator.query(
        f"select veni_payment.reserve_refund({f.m},{q(cap['result']['event'])},{q(credit['document'])},10000,{q(uid())})"
    )
    refund = f.publish(
        "credit", kind="refund", amount=10000, reference=ref, source=cap["economic"]
    )
    assert refund["result"]["status"] == "refund"
    _, after_refund = recovery(cases["credit"])
    assert (
        after_refund["disposition"] == "financial_review"
        and refund["result"]["journal"] in after_refund["adjustments"]
    )
    origin = events["dispute"]["economic"]
    f.fact("dispute", "deliver", 50000)
    assert (
        f.publish("dispute", kind="settlement", source=origin)["result"]["status"]
        == "settlement"
    )
    dispute = f.publish("dispute", kind="dispute", amount=5000, source=origin)
    _, after_dispute = recovery(cases["dispute"])
    assert (
        dispute["result"]["status"] == "dispute"
        and after_dispute["disposition"] == "financial_review"
        and dispute["result"]["journal"] in after_dispute["adjustments"]
    )
    assert not any(count_grants(c) for c in cases.values())
    record(
        "financial_holds",
        dict(credit=after_credit, refund=after_refund, dispute=after_dispute),
    )
    assert fingerprint(op_tables) == op_before
    assert all(consumption(events[label]) == receipts[label] for label in labels)
    reconciliation = f.db.call("reconcile")
    assert reconciliation["journal_mismatches"] == 0
    record("conservation", dict(operational=op_before, reconciliation=reconciliation))
    legacy.full_restore(
        f,
        [(events[k]["job"], receipts[k]) for k in labels],
        [(sql, result), (command_missing, missing)],
    )
    record(
        "targeted_complete",
        dict(
            scenarios=12,
            paid_grants_created_by_recovery=1,
            original_receipts=len(receipts),
        ),
    )


if __name__ == "__main__":
    with ExitStack() as stack:
        exercise(legacy.Fixture(stack, sys.argv[1], json.load(sys.stdin)))
