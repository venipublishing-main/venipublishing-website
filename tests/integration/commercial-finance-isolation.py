"""C23-R01. Run against an already populated, corrected local C2.3 acceptance lane.

python tests/integration/commercial-finance-isolation.py clean|upgrade
Only the uniquely named disposable clone receives test commands.
"""

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


class Session:
    def __init__(self, container, database):
        self.process = subprocess.Popen(
            [
                "docker",
                "exec",
                "-i",
                container,
                "sh",
                "-c",
                'exec psql "$@" 2>&1',
                "psql",
                "-XqAt",
                "-v",
                "VERBOSITY=terse",
                "-U",
                "supabase_admin",
                "-d",
                database,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf8",
            bufsize=1,
        )
        self.query("set statement_timeout='30s'")
        self.pid = int(self.query("select pg_backend_pid()"))

    def query(self, sql, *, error=None, message=None):
        marker = "result_" + uuid4().hex
        self.process.stdin.write(
            sql.rstrip(";")
            + ";\n\\echo "
            + marker
            + " :SQLSTATE"
            + (" :LAST_ERROR_MESSAGE" if error else "")
            + "\n"
        )
        self.process.stdin.flush()
        rows = []
        for text in self.process.stdout:
            line = text.rstrip("\r\n")
            if line.startswith(marker + " "):
                state = line.split()[1]
                output = "\n".join(rows)
                assert state == (error or "00000"), (state, output, sql)
                if message:
                    assert message in line, (message, line, output)
                return output
            rows.append(line)
        raise RuntimeError("SQL session ended before returning its result")

    def begin(self, mode="read committed"):
        self.query("begin isolation level " + mode)
        return self.query("select pg_current_snapshot()")

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=35)
        self.process.stdout.close()


def exercise(container, database):
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=1) as pool:
        admin, first, second = [Session(container, database) for _ in range(3)]
        for s in (admin, first, second):
            stack.callback(s.close)
        assert len({s.pid for s in (admin, first, second)}) == 3
        contract = admin.query(
            "select pg_get_functiondef('veni_finance.lock_book(uuid)'::regprocedure)"
        )
        assert "transaction_isolation" in contract and "25000" in contract, (
            "corrected candidate required"
        )
        # Reproduce the engine's snapshot semantics on an ordinary version marker.
        admin.query("create table public.r01_marker(v int)")
        admin.query("insert into public.r01_marker values(1)")
        first.begin("repeatable read")
        assert first.query("select v from public.r01_marker") == "1"
        second.begin()
        second.query("select pg_advisory_xact_lock(72301)")
        second.query("update public.r01_marker set v=2")
        second.query("commit")
        first.query("select pg_advisory_xact_lock(72301)")
        assert first.query("select v from public.r01_marker") == "1"
        first.query("commit")
        assert first.query("select v from public.r01_marker") == "2"
        print(
            "PASS snapshot control: retained revision 1 after mutex, new transaction observed revision 2"
        )

        book = literal(
            admin.query(
                "select book from veni_finance.authority where capability='fixtures'"
            )
        )
        orders = admin.query(
            "select purchase from veni_orders.order_line where plan_code='c23-accrual' order by purchase"
        ).splitlines()
        assert len(orders) >= 5
        refund_order, service_order, period_order, retry_order, expired_order = orders[
            :5
        ]
        operator = "set session authorization c23_fixture_operator"
        custodian = "reset session authorization"
        for s in (first, second):
            s.query(operator)

        def fact(kind, order, amount, *, source=None, day=0):
            fields = f"{book},{literal(kind)},gen_random_uuid()::text,{literal(order)},{amount},current_date+{day}"
            return admin.query(f"""insert into veni_finance.evidence
                (book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256,
                 unconditional_right,position,related_fact) values ({fields},'synthetic_accrual_v1',
                 'Synthetic R01 fixture',encode(sha256(convert_to(gen_random_uuid()::text,'UTF8')),'hex'),
                 {literal(kind)}='issue',{"1" if kind == "credit" else "null"},{literal(source) if source else "null"})
                 returning id""")

        def execute(e, key=None):
            return f"select veni_finance.execute_fact({book},{literal(e)},{literal(key or uuid4())})"

        def command(kind, order, amount, **fields):
            return execute(fact(kind, order, amount, **fields))

        def balance(order, code):
            return int(
                admin.query(
                    f"select veni_finance.balance({book},{literal(order)},{literal(code)})"
                )
            )

        def batch():
            return literal(
                admin.query(f"""insert into veni_finance.statement_batch(book,days,digest)
              values({book},daterange(current_date,current_date+1),
              encode(sha256(convert_to(gen_random_uuid()::text,'UTF8')),'hex')) returning id""")
            )

        def reconcile(batch_id, key=None):
            return f"select veni_finance.reconcile({book},{batch_id},{literal(key or uuid4())})"

        def line(batch_id):
            return f"insert into veni_finance.statement_line values({batch_id},1,'r01-fixture','fee','ZAR',1)"

        def period(offset):
            return literal(
                admin.query(f"""insert into veni_finance.period(book,days)
                values({book},daterange(current_date+{offset},current_date+{offset + 1})) returning id""")
            )

        def close_period(p, key=None):
            return f"select veni_finance.close_period({book},{p},{literal(key or uuid4())})"

        def counts():
            tables = (
                "entry",
                "posting",
                "document",
                "document_line",
                "operation",
                "exception",
                "reconciliation",
                "reconciliation_item",
                "period_close",
                "statement_line",
                "authority",
            )
            return admin.query(
                "select json_build_array("
                + ",".join(
                    "(select count(*) from veni_finance." + t + ")" for t in tables
                )
                + ")"
            )

        def race(name, holder, waiter, *, reject=None, state="P0001", rollback=False):
            # Start both transactions and establish both snapshots before releasing the holder.
            snap1, snap2 = first.begin(), second.begin()
            result = first.query(holder)
            with_error = {"error": state, "message": reject} if reject else {}
            future = pool.submit(second.query, waiter, **with_error)
            try:
                deadline = time.monotonic() + 10
                while True:
                    blocked = admin.query(f"""select exists(select from pg_stat_activity
                      where pid={second.pid} and wait_event_type='Lock' and wait_event='advisory'
                      and {first.pid}=any(pg_blocking_pids(pid)))""")
                    if blocked == "t":
                        break
                    if future.done():
                        raise AssertionError(("waiter did not block", future.result()))
                    if time.monotonic() >= deadline:
                        raise TimeoutError("expected advisory wait edge")
                    time.sleep(0.025)
                first.query("rollback" if rollback else "commit")
                observed = future.result(timeout=32)
                second.query("rollback" if reject else "commit")
            finally:
                # Release a holder even when an assertion fails during observation.
                if not future.done():
                    first.query("rollback")
            print(
                "WAIT",
                json.dumps(
                    dict(
                        scenario=name,
                        holder=first.pid,
                        waiter=second.pid,
                        snapshots=[snap1, snap2],
                        lock="advisory",
                        holder_end="rollback" if rollback else "commit",
                        waiter_sqlstate=state if reject else "00000",
                    )
                ),
                flush=True,
            )
            return result, observed

        issue = command("issue", refund_order, 50000)
        p = period(35)
        st = batch()
        before = counts()
        second.begin()
        second.query(
            issue
        )  # Hold the real mutex and an uncommitted invoice throughout the mode checks.
        for mode in ("repeatable read", "serializable", "read uncommitted"):
            for operation in (
                issue,
                close_period(p),
                reconcile(st),
                line(st),
                f"insert into veni_finance.entry(book) values({book})",
                f"delete from veni_finance.authority where book={book} and capability='fixtures'",
            ):
                privileged = operation.startswith(("insert", "delete"))
                first.query(custodian if privileged else operator)
                first.begin(mode)
                first.query(
                    operation,
                    error="25000",
                    message="financial writes require READ COMMITTED",
                )
                first.query("rollback")
        second.query("rollback")
        assert counts() == before
        first.query(operator)
        print(
            "PASS unsupported isolation: 18 command, period guard, authority and statement writes rejected; counts unchanged"
        )

        original = first.query(issue)
        ca, cb = (
            command("collect", refund_order, 30000),
            command("collect", refund_order, 30000),
        )
        first_receipt, _ = race(
            "two R300 collections on R500", ca, cb, reject="collection exceeds"
        )
        assert (
            balance(refund_order, "receivable") == 20000
            and balance(refund_order, "clearing") == 30000
        )
        assert second.query(ca) == first_receipt and second.query(issue) == original
        race(
            "fee then settlement",
            command("fee", refund_order, 20000),
            command("settle", refund_order, 20000),
            reject="clearing allocation exceeded",
        )
        first.query(command("collect", refund_order, 20000))
        race(
            "settlement then fee",
            command("settle", refund_order, 20000),
            command("fee", refund_order, 20000),
            reject="clearing allocation exceeded",
        )
        assert balance(refund_order, "clearing") == 10000
        first.query(command("settle", refund_order, 10000))
        credit = fact("credit", refund_order, 25000)
        first.query(execute(credit))
        first.query(command("credit", refund_order, 5000))
        race(
            "refunds linked to one credit",
            command("refund", refund_order, 15000, source=credit),
            command("refund", refund_order, 15000, source=credit),
            reject="compensation source exceeded",
        )
        assert balance(refund_order, "refund_due") == -15000

        first.query(command("issue", service_order, 50000))
        collect = fact("collect", service_order, 50000)
        first.query(execute(collect))
        first.query(command("settle", service_order, 50000))
        race(
            "competing fulfilment",
            command("deliver", service_order, 30000),
            command("deliver", service_order, 30000),
            reject="unearned obligation exceeded",
        )
        race(
            "competing dispute compensation",
            command("chargeback", service_order, 20000, source=collect),
            command("chargeback", service_order, 20000, source=collect),
            reject="settled dispute allocation exceeded",
        )
        assert (
            balance(service_order, "dispute_loss") == 20000
            and balance(service_order, "service_revenue") == -30000
        )

        late = fact("expired_receipt", expired_order, 50000)
        first.query(execute(late))
        race(
            "competing unallocated returns",
            command("return_unallocated", expired_order, 30000, source=late),
            command("return_unallocated", expired_order, 30000, source=late),
            reject="compensation source exceeded",
        )
        assert balance(expired_order, "unallocated") == -20000
        race(
            "competing line credits",
            command("credit", refund_order, 15000),
            command("credit", refund_order, 15000),
            reject="credit exceeds remaining line amount",
        )
        assert balance(refund_order, "refund_due") == -30000

        def revoke():
            return f"delete from veni_finance.authority where book={book} and capability='fixtures'"

        fresh = command("deliver", service_order, 1)
        first.query(custodian)
        race(
            "revocation then financial command",
            revoke(),
            fresh,
            reject="finance authority required",
            state="42501",
        )
        second.query(ca, error="42501", message="finance authority required")
        admin.query(
            f"insert into veni_finance.authority values({book},'c23_fixture_operator','fixtures')"
        )
        first.query(operator)
        second.query(custodian)
        race("financial command then revocation", fresh, revoke())
        admin.query(
            f"insert into veni_finance.authority values({book},'c23_fixture_operator','fixtures')"
        )
        second.query(operator)

        first.query(custodian)
        _, report = race(
            "statement insert then reconciliation", line(st), reconcile(st)
        )
        assert (
            admin.query(
                f"select result from veni_finance.reconciliation_item where reconciliation={literal(report)} and position=1"
            )
            == "missing_journal"
        )
        first.query(operator)
        second.query(custodian)
        st2 = batch()
        race(
            "reconciliation then statement insert",
            reconcile(st2),
            line(st2),
            reject="statement batch sealed",
        )
        assert (
            admin.query(
                f"select count(*) from veni_finance.statement_line where batch={st2}"
            )
            == "0"
        )
        second.query(operator)

        first.query(command("issue", period_order, 50000))
        race(
            "closure then posting",
            close_period(p),
            command("collect", period_order, 1, day=35),
            reject="financial period unavailable",
        )
        p2 = period(36)
        race(
            "posting then closure",
            command("collect", period_order, 2, day=36),
            close_period(p2),
        )
        assert balance(period_order, "receivable") == 49998

        first.query(command("issue", retry_order, 50000))
        key = uuid4()
        cash = fact("collect", retry_order, 1)
        record, _ = race(
            "fact then reconciliation sharing key",
            execute(cash, key),
            reconcile(batch(), key),
            reject="operation key conflict",
            state="23505",
        )
        assert second.query(execute(cash, key)) == record
        second.query(
            execute(fact("collect", retry_order, 1), key),
            error="23505",
            message="operation key conflict",
        )
        key = uuid4()
        race(
            "reconciliation then closure sharing key",
            reconcile(batch(), key),
            close_period(period(37), key),
            reject="operation key conflict",
            state="23505",
        )
        key = uuid4()
        race(
            "closure then fact sharing key",
            close_period(period(38), key),
            execute(fact("collect", retry_order, 1), key),
            reject="operation key conflict",
            state="23505",
        )
        retry = command("collect", retry_order, 700)
        _, recovered = race(
            "same key after holder rollback", retry, retry, rollback=True
        )
        frozen = counts()
        assert (
            second.query(retry) == recovered
            and counts() == frozen
            and balance(retry_order, "receivable") == 49299
        )
        print("PASS retry after rejection, holder rollback and lost response")
        for label, winner, loser in (
            (
                "reconciliation then fact sharing key",
                lambda k: reconcile(batch(), k),
                lambda k: execute(fact("collect", retry_order, 1), k),
            ),
            (
                "closure then reconciliation sharing key",
                lambda k: close_period(period(39), k),
                lambda k: reconcile(batch(), k),
            ),
            (
                "fact then closure sharing key",
                lambda k: execute(fact("collect", retry_order, 1), k),
                lambda k: close_period(period(40), k),
            ),
        ):
            key = uuid4()
            race(
                label,
                winner(key),
                loser(key),
                reject="operation key conflict",
                state="23505",
            )

        # A fact inserted by the mutex holder is visible to the waiting command's capability lookup.
        staged = uuid4()
        first.query(custodian)
        new_fact = f"""insert into veni_finance.evidence
            (id,book,kind,external_ref,purchase,amount,effective_on,policy,reason,proof_sha256)
            values({literal(staged)},{book},'collect',{literal(staged)},{literal(retry_order)},1,current_date,
            'synthetic_accrual_v1','Synthetic pending evidence',encode(sha256(convert_to(gen_random_uuid()::text,'UTF8')),'hex'))"""
        race(
            "newly committed evidence lookup",
            f"select veni_finance.lock_book({book}); " + new_fact,
            execute(staged),
        )
        assert balance(retry_order, "receivable") == 49297
        audit = Path(__file__).with_name("commercial-allocation-check.sql").read_text()
        checks, receipt = audit.rsplit("select 'PASS", 1)
        admin.query(checks.strip().rstrip(";"))
        print(admin.query("select 'PASS" + receipt.rstrip().rstrip(";")))


def main(lane):
    assert lane in ("upgrade", "clean")
    name = "supabase_db_veni_c23_" + lane
    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    assert endpoint.startswith(("npipe:////./pipe/", "unix:///"))
    assert (
        docker(
            "inspect",
            name,
            "--format",
            '{{index .Config.Labels "com.supabase.cli.project"}}',
        )
        == "veni_c23_" + lane
    )
    db = "r01_fixture_" + uuid4().hex
    archive = "/tmp/" + db + ".dump"

    def local(*args):
        return docker("exec", name, *args)

    excluded = (
        "entry",
        "posting",
        "document",
        "document_line",
        "evidence",
        "operation",
        "statement_batch",
        "statement_line",
        "reconciliation",
        "reconciliation_item",
        "period_close",
        "exception",
    )
    local("createdb", "-U", "supabase_admin", "-T", "template0", db)
    try:
        local(
            "pg_dump",
            "-Fc",
            "-U",
            "supabase_admin",
            "-d",
            "postgres",
            "--no-publications",
            "--no-subscriptions",
            *["--exclude-table-data=veni_finance." + t for t in excluded],
            "-f",
            archive,
        )
        local(
            "pg_restore", "--exit-on-error", "-U", "supabase_admin", "-d", db, archive
        )
        exercise(name, db)
    finally:
        local("dropdb", "-U", "supabase_admin", db)
        local("rm", "-f", archive)
    print("PASS isolated race clone and dump removed")


if __name__ == "__main__":
    main(sys.argv[1])
