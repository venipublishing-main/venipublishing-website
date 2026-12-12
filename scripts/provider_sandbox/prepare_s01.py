"""Offline S01-only custodian utility. No admission, owner release, or network provider interface."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from uuid import UUID, uuid4

if __name__ == "__main__":
    if not (sys.flags.isolated and sys.dont_write_bytecode and not sys.flags.optimize):
        raise SystemExit("Use python -IB.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.provider_sandbox import continuation as ct, launch
from scripts.provider_test.contracts import require

ROOT = launch.S01_ROOT
SOURCE = ROOT/"successor-01"
PREP = ROOT/"s01-continuation-preparation"
BUILD_PARENT = "94787f0827836300389c536868d36c6a51f2531a"


def cmd(args, *, payload=None, timeout=30):
    p = subprocess.run(args, input=payload, capture_output=True, timeout=timeout)
    if p.returncode:
        tags = {b"already exists":"object already present",b"does not exist":"missing dependency",
                b"permission denied":"insufficient local authority", b"could not connect":"local connection failed"}
        category = next((v for k,v in tags.items() if k in p.stderr.lower()), "local command failed")
        raise RuntimeError(category)
    return p.stdout


def read(path):
    return json.loads(ct.contents(path))


def write_once(path, obj):
    with path.open("x", encoding="utf8") as f:
        json.dump(obj, f, sort_keys=True)
        f.flush()
        ct.os.fsync(f.fileno())


def prepare(restore):
    cfg = read(SOURCE/"fixture.json")
    fixture = SOURCE/"pre-admission-fixture"
    meta = read(fixture/"manifest.json")
    raw = ct.contents(fixture/"synthetic.pgdump")
    require(raw.startswith(b"PGDMP") and ct.digest(raw) == meta["archive_sha256"]
            and meta["run"] == cfg["run"] and meta["entries"] == 25
            and meta["invoices"] == 3 and meta["receivable_minor"] == 3000
            and meta["checkout_references"] == 0, "fixture hash or scope differs")
    manifest = launch.REPO/"docs/architecture/commercial-c31-r01/migrations.sha256"
    pins = {n:h for h,n in (line.split() for line in manifest.read_text().splitlines())}
    paths = list((SOURCE/"fixture/supabase/migrations").glob("*.sql"))
    require(len(pins)==len(paths)==25 and {p.name:ct.digest(ct.contents(p)) for p in paths}==pins
            and ct.digest(manifest.read_bytes())==cfg["manifest_sha256"], "migration bytes differ")
    print("PASS encrypted fixture archive digest and 25 migration inputs", flush=True)
    p = read(SOURCE/"setup/proposed-binding.json")
    decision = read(SOURCE/"setup/independent-binding-decision.json")
    custody = read(ROOT/"setup/owner-custody.json")
    predecessor = ROOT/"runs"/cfg["run"]
    old = read(predecessor/"window.json")
    previous = read(SOURCE/"setup/successor-readiness-preserved.json")
    previous_seal = ct.contents(predecessor/"closeout.json")
    sealed = json.loads(previous_seal)
    require(ct.contents(predecessor/"STOP")==b"" and
            set(x.name for x in predecessor.iterdir())==
                {"STOP","run.lock","run.sqlite","window.json","closeout.json"} and
            sealed["files"]=={"window.json":ct.digest(ct.contents(predecessor/"window.json"))}
            and sealed["control"]["phase"]=="operation failed; review required"
            and sealed["control"]["busy"] is None and
            sealed["control"]["cases"]==[dict(post=i==0,reads=0,outcome=None,tx=None) for i in range(3)],
            "ambiguous predecessor")
    with ct.closing(ct.sqlite3.connect(launch.private_path(predecessor/"run.sqlite").as_uri()+
            "?mode=ro&immutable=1",uri=True)) as db:
        require(json.loads(db.execute("select state from control where id=1").fetchone()[0])==
                sealed["control"], "predecessor database differs")
    require(p["run"]==cfg["run"]==old["run_id"]==previous["run_id"] and
            p["book"]==previous["book"] and p["integration"]==old["integration"]==custody["integration"]
            and previous["manifest_sha256"]==sealed["files"]["window.json"]
            and old["standard_digest"]==custody["digest"] and
            decision["decision"]=="approved" and decision["reference"]==ct.APPROVAL and
            decision["proposal_sha256"]==ct.digest(ct.contents(SOURCE/"setup/proposed-binding.json")),
            "approved merchant custody differs")
    print("PASS predecessor seal, exact merchant pairing, retired reservation and no local attempt file",flush=True)
    require(not any(k in ct.os.environ for k in ("DOCKER_HOST","DOCKER_CONTEXT","DOCKER_TLS_VERIFY","DOCKER_CERT_PATH")),
            "unexpected Docker override")
    def docker(*args, payload=None, timeout=30):
        return cmd(["docker","--context","desktop-linux",*args],payload=payload,timeout=timeout)
    require(cmd(["docker","context","inspect","desktop-linux","--format","{{.Endpoints.docker.Host}}"]).strip()
            == b"npipe:////./pipe/dockerDesktopLinuxEngine", "local Docker pipe required")
    name = "supabase_db_"+cfg["project"]
    node, = json.loads(docker("inspect",name,timeout=12))
    require(node["Config"]["Labels"]["com.supabase.cli.project"]==cfg["project"]
            and node["State"]["Running"] and node["NetworkSettings"]["Ports"]["5432/tcp"]==
            [{"HostIp":"127.0.0.1","HostPort":str(cfg["port"])}], "S01 container ownership differs")
    container = node["Id"]
    def sql(db, statement):
        return docker("exec","-i",container,"psql","-XqAt","-v","ON_ERROR_STOP=1","-U","supabase_admin",
                      "-d",db,payload=statement.encode(),timeout=45).decode().strip()
    source_db = "veni_c32b_"+UUID(cfg["run"]).hex
    cases = read(SOURCE/"setup/cases.json")
    require(source_db==cfg["db"] and cases["book"]==p["book"] and cases["documents"]==p["case_invoices"]
            and len(set(cases["documents"]))==3 and all(ct.identifier(x) for x in
            [*cases["documents"],cases["book"],cases["account"]]) and
            all(x["payer"]==cases["account"] for x in old["claims"])
            and re.fullmatch("[1-9][0-9]{0,38}",p["integration"]), "invalid source book")
    before = read(SOURCE/"opening-evidence/opening.json")["fingerprints"]
    protected = {k:v for k,v in before.items() if k.split(".")[0] in
                 ("veni_billing","veni_orders","veni_finance","veni_entitlement","veni_payment")}
    require(len(before)==160 and len(protected)>0, "opening fingerprints missing")
    def verify_db(db, references):
        require(all(re.fullmatch(r"[a-z_][a-z_0-9]*\.[a-z_][a-z_0-9]*",t) for t in protected),
                "unexpected table name")
        q = ["begin isolation level repeatable read read only"]
        for t in sorted(protected):
            q.append(f"""select encode(sha256(convert_to(coalesce(string_agg(to_jsonb(x)::text,''
                    order by to_jsonb(x)::text),''),'UTF8')),'hex') from {t} x""")
        q += ["select count(*) from veni_provider_test."+t for t in ("claim","dispatch_result","effect","adverse_observation")]
        q += ["select count(*) from veni_provider_test.checkout",
              "select count(*) from veni_provider_test.checkout where expires_at>clock_timestamp()",
              "select string_agg(version,',' order by version) from supabase_migrations.schema_migrations",
              "select string_agg(id::text,',' order by id) from veni_finance.document where kind='invoice' and currency='ZAR' and total_minor=1000 and payer='"+
              cases["account"]+"' and book='"+p["book"]+"' and veni_finance.balance(book,purchase,'receivable')=1000",
              "commit"]
        result = sql(db,";".join(q)+";").splitlines()
        require(result==[protected[t]["sha256"] for t in sorted(protected)]+["0"]*4+
                [str(references),"0",",".join(sorted(n.split("_")[0] for n in pins)),
                 ",".join(sorted(cases["documents"]))], "source financial facts or admission state differ")
    def verify_original_refs():
        rows=json.loads(sql(source_db, """begin read only; select json_agg(row_to_json(q)) from
          (select reference, invoice, payer, book, integration, minor, currency from veni_provider_test.checkout) q;commit;"""))
        expected=[dict(reference=c["reference"], invoice=inv, payer=cases["account"], book=p["book"],
                       integration=p["integration"], minor=1000, currency="ZAR")
                  for c,inv in zip(old["claims"],cases["documents"],strict=True)]
        require(sorted(rows,key=lambda r:r["reference"])==sorted(expected,key=lambda r:r["reference"]),
                "historical checkout identity differs")
    verify_db(source_db,3)
    verify_original_refs()
    def binding(db):
        return sql(db,"begin read only; set local session authorization veni_c32b_dispatch; select count(*)=1 and bool_and(book='"+
                   p["book"]+"' and integration='"+p["integration"]+"') from veni_c32b_local.dispatch_binding;commit;")=="t"
    require(binding(source_db), "predecessor binding differs")
    print("PASS current source database, zero claims and effects, three expired references, R30 outstanding", flush=True)
    if not restore:
        return
    build=cmd(["git","-C",str(launch.REPO),"rev-parse","HEAD"]).decode().strip()
    launch.check_build(build)
    require(cmd(["git","-C",str(launch.REPO),"rev-parse","HEAD^"]).decode().strip()==BUILD_PARENT,
            "wrong continuation build")
    PREP.mkdir(exist_ok=True)
    launch.private_path(PREP)
    ticket=PREP/"restore-target.json"
    if not ticket.exists():
        write_once(ticket,{"successor":str(uuid4()),"archive":meta["archive_sha256"]})
    chosen=read(ticket)
    require(chosen["archive"]==meta["archive_sha256"] and ct.identifier(chosen["successor"]) and
            chosen["successor"]!=cfg["run"], "target differs")
    target="veni_c32b_"+UUID(chosen["successor"]).hex
    exists=sql(source_db,"select exists(select from pg_database where datname='"+target+"');")
    if exists=="f":
        # No --create, --clean, SQL migration or financial interface. Target must be new.
        sql("template1","create database "+target+" template template0 owner supabase_admin;")
        docker("exec","-i",container,"pg_restore","--exit-on-error","--single-transaction","-U",
               "supabase_admin","-d",target,payload=raw,timeout=180)
    # Constrain CONNECT on this new database alone. Auth/PostgREST may be pointed
    # at it only after continuation review. Existing source and cluster roles are unchanged.
    sql("template1","begin;revoke connect on database "+target+
        " from public;grant connect on database "+target+
        " to veni_c32b_dispatch,authenticator,supabase_auth_admin;commit;")
    verify_db(target,0)
    # The encrypted fixture may predate merchant provisioning. Reuse only the approved pairing.
    if not binding(target):
        require(sql(target,"select count(*) from veni_provider_test.integration union all select count(*) from veni_provider_test.authority;").splitlines()==["0","0"],"unexpected restored authority")
        sql(target,"begin;insert into veni_provider_test.integration(id,book) values ('"+p["integration"]+"','"+p["book"]+"');insert into veni_provider_test.authority(integration,principal,duty) values ('"+p["integration"]+"','veni_c32b_dispatch','dispatch');commit;")
    require(binding(target),"restored merchant differs")
    view = launch.REPO/"scripts/provider_sandbox/successor-binding.sql"
    if sql(target,"select to_regclass('veni_c32b_local.successor_checkout') is null;")=="t":
        sql(target,view.read_text().format(success_invoice=UUID(cases["documents"][1]),
                                          decline_invoice=UUID(cases["documents"][2])))
    require(sql(target,"begin read only;set local session authorization veni_c32b_dispatch;"
                "select count(*) from veni_c32b_local.successor_checkout;commit;")=="0",
            "scoped successor evidence view failed")
    verify_db(target,0)
    verify_db(source_db,3)
    verify_original_refs()
    seal=ct.digest(ct.contents(predecessor/"closeout.json"))
    require(seal==ct.digest(previous_seal), "predecessor changed")
    evidence=dict(successor=chosen["successor"],book=p["book"],payer=cases["account"],
        invoices=p["case_invoices"][1:],db_port=cfg["port"],seal=seal,archive_sha256=meta["archive_sha256"],
        proposal_sha256=decision["proposal_sha256"],proof=ct.PROOF,verified_inputs=25,
        opening_receivable_minor=3000,eligible_references=0,restored=True)
    proof_file=PREP/"verification.json"
    if not proof_file.exists():
        write_once(proof_file,evidence)
    require(read(proof_file)==evidence,"restored evidence differs")
    m=dict(plan=ct.PLAN,approval=ct.APPROVAL,predecessor=cfg["run"],successor=chosen["successor"],
        book=p["book"],payer=cases["account"],integration=p["integration"],credential_digest=custody["digest"],
        db_port=cfg["port"],invoices=evidence["invoices"],seal=seal,proof=ct.PROOF,
        fixture_sha256=meta["archive_sha256"],proposal_sha256=decision["proposal_sha256"],build=build)
    ct.provision(ROOT,m)
    print("PASS isolated restore and single successor registration; no checkout admitted",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore",action="store_true")
    try:
        prepare(parser.parse_args().restore)
    except (Exception,KeyboardInterrupt) as e:
        safe = str(e) if type(e) is RuntimeError else type(e).__name__
        print("HOLD. Preserve all private state.",safe,flush=True)
        sys.exit(1)
