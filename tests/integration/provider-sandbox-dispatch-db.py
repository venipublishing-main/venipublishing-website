"""Exercise the local dispatcher against PostgreSQL in a new, labelled, loopback-only container."""

import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from unittest.mock import patch
from uuid import uuid4

repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo))
if len(sys.argv) == 2:
    sys.path.insert(0, str(Path(sys.argv[1]).resolve(strict=True)))
from scripts.provider_sandbox import launch
from scripts.provider_test.contracts import ContractError

image = "public.ecr.aws/supabase/postgres:17.11.0.006"
run = uuid4()
database = "veni_c32b_" + run.hex
label = "veni.c32b.fixture=" + run.hex


def docker(*args, sql=None):
    p = subprocess.run(
        ["docker", *args],
        input=sql,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if p.returncode:
        raise RuntimeError("disposable PostgreSQL command failed: " + args[0])
    return p.stdout.strip()


# No mounts, image pulls, or operations on pre-existing containers.
container = docker(
    "run",
    "--rm",
    "-d",
    "--pull=never",
    "--label",
    label,
    "--user",
    "postgres",
    "-p",
    "127.0.0.1::5432",
    "--entrypoint",
    "/bin/sh",
    image,
    "-ec",
    "initdb -D /tmp/c32b-pg --auth-local=trust --auth-host=scram-sha-256 -U postgres >/dev/null; "
    "echo 'host all veni_c32b_dispatch samenet scram-sha-256' >>/tmp/c32b-pg/pg_hba.conf; "
    "exec postgres -D /tmp/c32b-pg -k /tmp -c listen_addresses='*'",
)
assert re.fullmatch("[0-9a-f]{64}", container)


def sql(stmt, db=database):
    return docker(
        "exec",
        "-i",
        container,
        "psql",
        "-XqAt",
        "-v",
        "ON_ERROR_STOP=1",
        "-h",
        "/tmp",
        "-U",
        "postgres",
        "-d",
        db,
        sql=stmt,
    )


try:
    for _ in range(60):
        try:
            sql("select 1", "postgres")
            break
        except RuntimeError:
            time.sleep(0.5)
    sql("create database " + database, "postgres")
    password = secrets.token_hex(32)
    sql(
        "create role veni_pt_executor; create role veni_pt_dispatch; create role veni_c32b_dispatch login password '"
        + password
        + "'; grant veni_pt_dispatch to veni_c32b_dispatch;"
    )
    migration = (
        repo / "supabase/migrations/20261130120000_commercial_provider_test.sql"
    ).read_text()

    def function(name):
        start = migration.index("create function veni_provider_test." + name + "(")
        end = migration.index("end $$;", start) + len("end $$;")
        return migration[start:end]

    # The accepted dispatch SQL runs verbatim; only the financial balance and book-lock dependencies are fixtures.
    ddl = migration[
        migration.index(
            "create table veni_provider_test.integration"
        ) : migration.index("create table veni_provider_test.inbox")
    ]
    dispatch_table = re.search(
        r"create table veni_provider_test\.dispatch_result \(.*?\n\);", migration, re.S
    ).group()
    sql(
        "create schema veni_provider_test authorization veni_pt_executor; create schema veni_finance;"
        "grant usage on schema veni_finance to veni_pt_executor;"
        "create function veni_finance.lock_book(uuid) returns void language sql as $$select pg_advisory_xact_lock(17)$$;"
        "create function veni_finance.balance(uuid,uuid,text) returns bigint language sql as $$select 1000::bigint$$;"
        "set role veni_pt_executor; alter default privileges revoke execute on functions from public;"
        + ddl
        + dispatch_table
        + "".join(
            function(n)
            for n in (
                "lock_integration",
                "authorize",
                "claim_checkout",
                "record_dispatch",
            )
        )
        + "grant usage on schema veni_provider_test to veni_pt_dispatch;"
        "grant execute on function veni_provider_test.claim_checkout(text,text),veni_provider_test.record_dispatch(text,text,text) to veni_pt_dispatch;"
    )
    sql((repo / "scripts/provider_sandbox/disposable-binding.sql").read_text())
    book, payer, reference = uuid4(), uuid4(), "veni-" + str(uuid4())
    sql(
        f"insert into veni_provider_test.integration(id,book) values('17','{book}');"
        "insert into veni_provider_test.authority values('17','veni_c32b_dispatch','dispatch');"
        "insert into veni_provider_test.checkout(reference,integration,book,invoice,purchase,payer,minor,currency,request_key,expires_at)"
        f" values('{reference}','17','{book}',gen_random_uuid(),gen_random_uuid(),'{payer}',1000,'ZAR',gen_random_uuid(),now()+interval '10 minutes');"
    )
    port = docker("port", container, "5432/tcp")
    assert re.fullmatch(r"127\.0\.0\.1:\d+", port)
    a = dict(run_id=str(run), book=str(book), db_port=int(port.split(":")[1]))

    def deny(approval, integration="17"):
        try:
            launch.dispatch_store(approval, integration).claim(integration, reference)
        except ContractError:
            return
        raise AssertionError("wrong local binding accepted")

    # A corrected password must authenticate without claiming the checkout.
    with patch.object(
        launch, "_db_password", side_effect=[secrets.token_hex(32), password]
    ) as prompt:
        launch.dispatch_store(a, "17")
        assert prompt.call_count == 2
        assert "rejected" in prompt.call_args.args[0]
        assert sql("select count(*) from veni_provider_test.claim") == "0"

    with patch.object(launch, "_db_password", return_value=password):
        deny(dict(a, book=str(uuid4())))
        deny(a, "18")
        sql("grant pg_read_all_data to veni_c32b_dispatch")
        deny(a)
        sql("revoke pg_read_all_data from veni_c32b_dispatch")
        store = launch.dispatch_store(a, "17")
        assert store.claim("17", reference) == dict(
            mode="submit", reference=reference, payer=str(payer), minor=1000
        )
        assert store.claim("17", reference) == dict(mode="lookup")
        store.acknowledge_dispatch("17", reference, "initialized")
    assert sql("select count(*) from veni_provider_test.claim") == "1"
    assert sql("select count(*) from veni_provider_test.dispatch_result") == "1"
    print(
        json.dumps(
            dict(
                result="PASS",
                postgres=sql("show server_version"),
                auth="SCRAM-SHA-256",
                password_retry_before_claim=True,
                wrong_book_denied=True,
                wrong_integration_denied=True,
                extra_role_denied=True,
                committed_claims=1,
                retry="lookup",
                acknowledgements=1,
                provider_calls=0,
            )
        )
    )
finally:
    ids = docker("ps", "-aq", "--no-trunc", "--filter", "label=" + label).splitlines()
    if ids:
        assert ids == [container]
        docker("rm", "-f", container)
    assert not docker("ps", "-aq", "--filter", "label=" + label)
