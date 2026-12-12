"""One S01 successor. Custody state is outside the disposable database and run backups."""
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import json
import os
import sqlite3
from uuid import UUID

from scripts.provider_test.contracts import require
from scripts.provider_test.paystack import decode, matches

DIRECTORY = "s01-continuation-authority"
PLAN = "retire-A-without-outcome;SUCCESS-then-DECLINE;defer-abandonment;2x1+2x4"
APPROVAL = "C32B-S01-MB-20261207-01"
LABELS = ("SUCCESS", "DECLINE")
PROOF = {"database_claims": 0, "dispatch_results": 0, "provider_attempts": 0,
         "lookups": 0, "financial_changes": 0, "unexpired_predecessor_references": 0}


def digest(b):
    return sha256(b).hexdigest()


def contents(path):
    from .launch import private_path
    return private_path(path).read_bytes()


def identifier(value):
    return type(value) is str and str(UUID(value)) == value


@dataclass(frozen=True)
class Authority:
    directory: Path
    mandate: dict
    pin: str


def inspect(root, m):
    require(set(m) == {"plan", "approval", "predecessor", "seal", "successor", "book",
                        "integration", "credential_digest", "db_port", "invoices", "payer",
                        "proof", "fixture_sha256", "proposal_sha256", "build"}
            and m["plan"] == PLAN and m["approval"] == APPROVAL
            and all(identifier(m[k]) for k in ("predecessor","successor","payer","book"))
            and m["predecessor"] != m["successor"] and len(m["invoices"]) == 2
            and all(identifier(v) for v in m["invoices"]) and len(set(m["invoices"])) == 2
            and all(matches(r"[a-f0-9]{64}", m[k]) for k in
                    ("seal","credential_digest","fixture_sha256","proposal_sha256"))
            and matches(r"[a-f0-9]{40}", m["build"])
            and type(m["db_port"]) is int and 1024 <= m["db_port"] <= 65535
            and m["proof"] == PROOF and all(type(v) is int for v in m["proof"].values()),
            "continuation mandate differs")
    folder = root/"runs"/m["predecessor"]
    require(contents(folder/"STOP") == b"", "predecessor must be stopped")
    raw = contents(folder/"closeout.json")
    require(digest(raw) == m["seal"], "predecessor seal differs")
    s = decode(raw)
    c = s["control"]
    expected = [dict(post=i == 0, reads=0, outcome=None, tx=None) for i in range(3)]
    require(c["cases"] == expected and c["busy"] is None and
            c["phase"] == "operation failed; review required"
            and set(s["files"]) == {"window.json"} and
            {p.name for p in folder.iterdir()} ==
            {"window.json","closeout.json","run.sqlite","run.lock","STOP"},
            "ambiguous predecessor history")
    from .launch import private_path
    uri = private_path(folder/"run.sqlite").as_uri()+"?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        require([decode(row[0].encode()) for row in db.execute("select state from control")] == [c],
                "predecessor control differs")
    manifest = contents(folder/"window.json")
    w = decode(manifest)
    require(digest(manifest) == s["files"]["window.json"] and w["run_id"] == m["predecessor"]
            and w["integration"] == m["integration"] and w["standard_digest"] == m["credential_digest"]
            and w["environment"] == "paystack_za_test" and w["credential_policy"] == "standard_test_exception"
            and len(w["claims"]) == 3, "predecessor merchant differs")
    setup = root/"successor-01"/"setup"
    proposal = contents(setup/"proposed-binding.json")
    p, d = decode(proposal), decode(contents(setup/"independent-binding-decision.json"))
    custody = decode(contents(root/"setup"/"owner-custody.json"))
    require(d["decision"] == "approved" and d["reference"] == APPROVAL and
            digest(proposal) == d["proposal_sha256"] == m["proposal_sha256"] and
            p["run"] == m["predecessor"] and p["book"] == m["book"] and
            p["integration"] == m["integration"] == custody["integration"] and
            custody["digest"] == m["credential_digest"] and
            len(set(p["case_invoices"])) == 3 and p["case_invoices"][1:] == m["invoices"]
            and all(row["payer"] == m["payer"] for row in w["claims"]),
            "approved pairing or invoice lineage differs")
    fixture = decode(contents(root/"successor-01"/"pre-admission-fixture"/"manifest.json"))
    require(fixture["archive_sha256"] == m["fixture_sha256"] and fixture["run"] == m["predecessor"]
            and (fixture["entries"], fixture["invoices"], fixture["receivable_minor"],
                 fixture["checkout_references"]) == (25,3,3000,0), "restored fixture differs")
    evidence = decode(contents(root/"s01-continuation-preparation"/"verification.json"))
    require(evidence == {"successor":m["successor"], "book":m["book"], "payer":m["payer"],
            "invoices":m["invoices"], "db_port":m["db_port"], "seal":m["seal"],
            "archive_sha256":m["fixture_sha256"], "proposal_sha256":m["proposal_sha256"],
            "proof":PROOF, "verified_inputs":25, "opening_receivable_minor":3000,
            "eligible_references":0, "restored":True}, "missing independent local verification")
    return {x["reference"] for x in w["claims"]}


def provision(root, mandate):
    """Custodian only, after fresh local no-submission and restored fixture checks."""
    inspect(root, mandate)
    folder = root/DIRECTORY
    folder.mkdir()  # Exclusive. Never repair or replace an interrupted registration.
    raw = json.dumps(mandate, sort_keys=True, separators=(",",":")).encode()
    with (folder/"mandate.json").open("xb") as f:
        f.write(raw); f.flush(); os.fsync(f.fileno())
    with (folder/"run.lock").open("xb") as f:
        f.write(b"1"); f.flush(); os.fsync(f.fileno())
    with closing(sqlite3.connect(folder/"experiment.sqlite")) as db:
        db.execute("pragma synchronous=FULL")
        db.execute("create table registration(id integer primary key check(id=1), mandate text not null, binding text)")
        db.execute("insert into registration values(1,?,null)", (digest(raw),))
        db.execute("create table control(id integer primary key check(id=1), state text not null)")
        db.commit()


def connection(auth):
    from .launch import private_path
    db = sqlite3.connect(private_path(auth.directory/"experiment.sqlite").as_uri()+"?mode=rw", uri=True)
    try:
        db.execute("pragma synchronous=FULL")
        require(db.execute("select mandate from registration where id=1").fetchone() ==
                (auth.pin,), "experiment authority mismatch")
        return db
    except BaseException:
        db.close()
        raise


def load(root, a):
    folder = root/DIRECTORY
    raw = contents(folder/"mandate.json")
    m = decode(raw)
    require(a.get("continuation") == digest(raw) and m["build"] == a["commit"] and
            (m["successor"],m["book"],m["db_port"]) == (a["run_id"],a["book"],a["db_port"]),
            "unapproved successor")
    retired = inspect(root, m)
    auth = Authority(folder,m,digest(raw))
    with closing(connection(auth)):
        pass
    return auth, retired


def check_manifest(auth, retired, doc):
    m = auth.mandate
    require(doc.get("continuation") == auth.pin and doc["run_id"] == m["successor"]
            and doc["integration"] == m["integration"] and doc["standard_digest"] == m["credential_digest"]
            and len(doc["claims"]) == 2 and all(row["payer"] == m["payer"] and
            row["reference"] not in retired for row in doc["claims"]),
            "wrong continuation claims")


def check_invoices(conn, w):
    # Read-only view in the isolated successor only. Claim still checks current headroom.
    for claim, invoice in zip(w.checkouts, w.authority.mandate["invoices"], strict=True):
        ok, = conn.execute("""select count(*)=1 from veni_c32b_local.successor_checkout
          where reference=%s and invoice=%s::uuid and payer=%s::uuid and minor=1000
          and currency='ZAR' and book=%s::uuid and integration=%s and expires_at>=to_timestamp(%s)
          and expires_at>clock_timestamp()""", (claim.reference,invoice,str(claim.payer),
          w.authority.mandate["book"],w.integration,w.expires)).fetchone()
        require(ok, "successor checkout scope or expiry differs")
