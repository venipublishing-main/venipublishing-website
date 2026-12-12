"""Private Windows entry point. Run using python -IB scripts/provider_sandbox/launch.py."""

import argparse
import ctypes
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from uuid import UUID

REPO = Path(__file__).resolve().parents[2]
if __name__ == "__main__":
    if not (sys.flags.isolated and sys.dont_write_bytecode):
        raise SystemExit("Use an isolated interpreter with -IB.")
    sys.path.insert(0, str(REPO))

from scripts.provider_sandbox import continuation, private_input, session, transport, window
from scripts.provider_test.contracts import require
from scripts.provider_test.paystack import decode, matches
from scripts.provider_test.store import postgres_store

S01_ROOT = Path("W:/Veni-Paystack-Sandbox")
ROOT = S01_ROOT
GIT = Path("C:/Program Files/Git/cmd/git.exe")
LOGIN = "veni_c32b_dispatch"


def private_path(path):
    require(
        path.is_absolute()
        and path.resolve(strict=True) == path
        and not path.drive.startswith("\\\\")
        and not any(
            p.is_symlink() or p.is_junction() or (p / ".git").exists()
            for p in (path, *path.parents)
        ),
        "private local custody required",
    )
    if path.is_file():
        require(path.stat().st_nlink == 1, "private single-link file required")
    return path


def read_approval():
    path = private_path(ROOT / "approval.json")
    with path.open("rb") as handle:
        raw = handle.read(4097)
    require(len(raw) <= 4096, "invalid private approval")
    a = decode(raw)
    require(
        set(a) - {"continuation"} == {"decision", "commit", "run_id", "manifest_sha256", "db_port", "book"}
        and a["decision"] in ("readiness_only", "authorised_external_test")
        and matches(r"[a-f0-9]{40}", a["commit"])
        and matches(r"[a-f0-9]{64}", a["manifest_sha256"])
        and type(a["db_port"]) is int
        and 1024 <= a["db_port"] <= 65535,
        "invalid private approval",
    )
    for k in ("book", "run_id"):
        require(
            type(a[k]) is str and str(UUID(a[k])) == a[k], "invalid custody identity"
        )
    return a


def check_build(commit):
    def git(*args):
        return subprocess.check_output(
            [GIT, "-C", REPO, *args],
            stderr=subprocess.DEVNULL,
            env={"SystemRoot": "C:\\Windows"},
            timeout=10,
        )

    require(
        git("rev-parse", "HEAD").decode().strip() == commit
        and not git(
            "status",
            "--porcelain",
            "--untracked-files=all",
            "--ignored",
            "--",
            "scripts/provider_sandbox",
            "scripts/provider_test",
        )
        and not git("diff", "--name-only", "HEAD", "--", "scripts"),
        "approved source required",
    )


def dispatch_store(a, integration):
    # Imports and local database authentication belong exclusively to initialization.
    import psycopg

    require(
        not any(k.upper().startswith("PG") for k in os.environ),
        "clear database overrides",
    )
    database = "veni_c32b_" + UUID(a["run_id"]).hex

    def connect():
        conn = psycopg.connect(
            host="127.0.0.1",
            hostaddr="127.0.0.1",
            port=a["db_port"],
            dbname=database,
            user=LOGIN,
            password=password,
            passfile="NUL",
            options="-c search_path= -c default_transaction_isolation=read\\ committed",
            connect_timeout=3,
            sslmode="disable",
            gssencmode="disable",
            require_auth="scram-sha-256",
        )
        try:
            (ok,) = conn.execute(
                """
                select current_database()=%s and session_user=%s and current_user=session_user
                  and current_setting('transaction_isolation')='read committed'
                  and pg_has_role(session_user,'veni_pt_dispatch','usage')
                  and not exists(select from pg_catalog.pg_roles r where
                    pg_has_role(session_user,r.oid,'member') and
                    (r.rolname not in (%s,'veni_pt_dispatch') or r.rolsuper or r.rolcreaterole
                     or r.rolcreatedb or r.rolreplication or r.rolbypassrls))
                  and not has_database_privilege(session_user,current_database(),'CREATE')
                  and (select count(*)=1 and bool_and(binding.integration=%s and binding.book=%s::uuid)
                       from veni_c32b_local.dispatch_binding binding)
                """,
                (database, LOGIN, LOGIN, integration, a["book"]),
            ).fetchone()
            require(ok, "dedicated disposable dispatcher required")
            w = transport.APPROVED_WINDOW
            if w and w.authority:
                continuation.check_invoices(conn, w)
            return conn
        except BaseException:
            conn.close()
            raise

    # Check the login and its exact authority before reserving an initialization.
    # The store repeats the same checks on each fresh transaction.
    error = ""
    while True:
        if transport.APPROVED_WINDOW is not None:
            require(not transport.stopped(transport.APPROVED_WINDOW), "operator stop")
        password = _db_password(error)
        if not password or not password.isascii() or not password.isprintable():
            error = "Enter the complete printable database password."
            continue
        if password.lstrip().startswith(("sk_", "rk_", "pk_test_", "pk_live_")):
            error = "That looks like a provider key. Use the disposable SQL password here."
            continue
        try:
            with connect():
                pass
        except psycopg.OperationalError as exc:
            # libpq connection failures may have no sqlstate. Only retry a
            # password rejection for this fixed local login, never a SQL error.
            if exc.sqlstate != "28P01" and not (
                exc.sqlstate is None
                and f'password authentication failed for user "{LOGIN}"' in str(exc)
            ):
                raise
            error = "PostgreSQL rejected this password. Paste the current runâ€™s SQL password again."
            continue
        return postgres_store(connect)


def _db_password(error=""):
    return private_input.prompt(
        "1 of 2  Â·  Disposable database password",
        "Use the password you saved for this runâ€™s SQL dispatcher "
        "(veni_c32b_dispatch). The Paystack key goes in the next box.",
        error,
    )


def private_checkout(link):
    # Keep the checkout bearer off stdout, clipboard, disk and process command lines.
    # The operator enters the displayed URL only in the approved private browser.
    require(sys.stdin.isatty() and sys.stderr.isatty(), "private terminal required")
    require(
        ctypes.windll.user32.MessageBoxW(
            None, link, "Private Paystack test checkout", 0
        )
        == 1,
        "private checkout display unavailable",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        nargs="?",
        default="preflight",
        choices=(
            "preflight",
            "prepare",
            "initialize",
            "verify",
            "status",
            "stop",
            "seal",
        ),
    )
    parser.add_argument("case", nargs="?", choices=("A", "B", "C", *continuation.LABELS))
    args = parser.parse_args(argv)
    require(
        (args.case is not None) == (args.action in ("initialize", "verify")),
        "case binding required",
    )
    a = read_approval()
    root = ROOT / "runs" / a["run_id"]
    if args.action == "stop":
        # A stop remains available even after build drift, expiry or a failed credential entry.
        if (ROOT / continuation.DIRECTORY).exists() and (
            decode(continuation.contents(ROOT / continuation.DIRECTORY / "mandate.json"))["successor"] == a["run_id"]
        ):
            session.stop(ROOT / continuation.DIRECTORY)
        session.stop(private_path(root))
        return "operator stop"
    check_build(a["commit"])
    lineage = (continuation.load(ROOT, a) if ROOT == S01_ROOT or
               (ROOT / continuation.DIRECTORY).exists() or "continuation" in a else None)
    labels = continuation.LABELS if lineage else ("A", "B", "C")
    require(args.case is None or args.case in labels, "case outside approved plan")
    window.bind(
        private_path(root / "window.json"),
        expected_digest=a["manifest_sha256"],
        check_clock=False,
        lineage=lineage,
    )
    try:
        w = transport.APPROVED_WINDOW
        require(
            w.credential_policy == transport.STANDARD,
            "standard test exception required",
        )
        # The sealed state binds the local book, dispatch database address and build as well as the window.
        binding = sha256(
            f"{a['commit']}/{a['book']}/{a['db_port']}/{a['manifest_sha256']}".encode()
        ).hexdigest()
        if args.action == "preflight":
            for c in w.checkouts:
                transport.validate_claim(transport.READ, c)
            return "preflight passed; no provider request"
        if args.action == "prepare":
            transport.validate_claim(transport.READ, w.checkouts[0])
            session.prepare(w, binding)
            return "prepared; no provider request"
        if args.action in ("initialize", "verify"):
            require(
                a["decision"] == "authorised_external_test", "external execution closed"
            )

        def credentials(duty):
            store = dispatch_store(a, w.integration) if duty == transport.WRITE else None
            require(not (root / "STOP").exists(), "operator stop")
            key = transport.private_entry(duty)
            check_build(a["commit"])
            require(read_approval() == a, "approval changed during entry")
            if lineage:
                require(continuation.load(ROOT, a) == lineage, "continuation changed during entry")
            return store, key

        result, link = session.operate(
            w,
            binding,
            args.action,
            None if args.case is None else labels.index(args.case),
            credentials=credentials,
        )
        if link:
            require(not (root / "STOP").exists(), "operator stop")
            private_checkout(link)
        return result
    finally:
        transport.APPROVED_WINDOW = None


if __name__ == "__main__":
    try:
        print(main())
    except private_input.EntryCancelled:
        sys.exit("Cancelled before reservation. No request was made.")
    except (Exception, KeyboardInterrupt):
        # Dependencies, databases and operator input may raise errors containing private material.
        sys.exit("Sandbox command stopped. Inspect the private run status.")
