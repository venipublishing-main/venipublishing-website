"""Run from an accepted disposable C2.6 evidence root with a website checkout."""

from pathlib import Path
import sys
import hashlib
import json
import shutil
import subprocess as sp
from importlib.util import spec_from_file_location, module_from_spec

root = Path.cwd()
lane = sys.argv[1]
assert lane in ("clean", "upgrade")
container = "supabase_db_veni_c23_" + lane
test = Path(__file__).resolve().parent
spec = spec_from_file_location("isolation", test / "commercial-finance-isolation.py")
iso = module_from_spec(spec)
spec.loader.exec_module(iso)
assert (
    iso.docker("context", "show") == "desktop-linux"
    and iso.docker(
        "inspect", container, "--format", '{{index .Config.Labels "com.supabase.cli.project"}}'
    )
    == "veni_c23_" + lane
)
f = root / lane / "fixture"
assert not (f / "supabase/.temp/project-ref").exists() and "host_binding_ipv4" in iso.docker(
    "network", "inspect", "veni_c23_" + lane + "_bridge"
)
dst = f / "supabase/migrations"
sql = iso.Session(container, "postgres")
try:
    assert sql.query("select count(*) from supabase_migrations.schema_migrations") == "23"
    old = {
        n: h
        for h, n in (
            x.split() for x in (root / "receipts/migrations.sha256").read_text().splitlines()
        )
    }

    def manifest():
        return {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(dst.glob("*.sql"))
        }

    assert len(old) == 23 and manifest() == old
    tables = sql.query(
        "select schemaname||'.'||tablename from pg_tables where schemaname in ('veni_billing','veni_orders','veni_finance','veni_payment','veni_entitlement') order by 1"
    ).splitlines()

    def fingerprints():
        return {
            t: sql.query(
                "select count(*)||':'||encode(sha256(convert_to(coalesce(string_agg((to_jsonb(x)-'provider_test_origin')::text,'' order by (to_jsonb(x)-'provider_test_origin')::text),''),'UTF8')),'hex') from "
                + t
                + " x"
            )
            for t in tables
        }

    pre = fingerprints()
    assert len(pre) == 63 and int(pre["veni_entitlement.entitlement_grant"].split(":")[0]) > 0
    (m,) = (test.parents[1] / "supabase/migrations").glob("*commercial_provider_test.sql")
    shutil.copyfile(m, dst / m.name)
    sp.run(["node", sys.argv[2], "migration", "up", "--local", "--workdir", str(f)], check=True)
    assert (
        sql.query("select count(*) from supabase_migrations.schema_migrations") == "24"
        and pre == fingerprints()
    )
    assert manifest() == dict(old, **{m.name: hashlib.sha256(m.read_bytes()).hexdigest()})
    assert (
        sql.query("select count(*) from veni_finance.entry where provider_test_origin is not null")
        == "0"
    )
    (root / "receipts" / (lane + "-c31-upgrade.json")).write_text(
        json.dumps(dict(previous=23, current=24, original_rows=pre, manifest=manifest()), indent=2)
    )
    print("PASS 23 to 24, preserved 63 tables")
finally:
    sql.close()
