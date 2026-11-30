"""Apply entry 25 to the labelled, unlinked local project and fingerprint all 76 inherited tables."""

from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

here = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("isolation", here / "commercial-finance-isolation.py")
iso = importlib.util.module_from_spec(spec)
spec.loader.exec_module(iso)
lane = sys.argv[1]
assert lane in ("clean", "upgrade")
project = "veni_c23_" + lane
container = "supabase_db_" + project
fixture = (Path(lane) / "fixture").resolve()
assert (
    iso.docker("context", "show") == "desktop-linux"
    and iso.docker(
        "inspect", container, "--format", '{{index .Config.Labels "com.supabase.cli.project"}}'
    )
    == project
)
assert (
    not (fixture / "supabase/.temp/project-ref").exists()
    and f'project_id = "{project}"' in (fixture / "supabase/config.toml").read_text()
)
manifest = (here.parents[1] / "docs/architecture/commercial-c31/migrations.sha256").read_bytes()
assert (
    sha256(manifest).hexdigest()
    == "a7c8313c7be0b3e200377124af8e86623131395b99c0d00ce27defb71aca8346"
)
pins = {n: h for h, n in (line.split() for line in manifest.decode().splitlines())}
files = fixture / "supabase/migrations"
assert {p.name: sha256(p.read_bytes()).hexdigest() for p in files.glob("*.sql")} == pins
s = iso.Session(container, "postgres")


def fingerprint():
    tables = s.query(
        "select schemaname||'.'||tablename from pg_tables where schemaname in ('veni_finance','veni_payment','veni_entitlement','veni_orders','veni_billing','veni_provider_test') order by 1"
    ).splitlines()
    return {
        t: s.query(
            "select count(*)||':'||encode(sha256(convert_to(coalesce(string_agg(to_jsonb(x)::text,'' order by to_jsonb(x)::text),''),'UTF8')),'hex') from "
            + t
            + " x"
        )
        for t in tables
    }


try:
    assert s.query("select count(*) from supabase_migrations.schema_migrations") == "24"
    before = fingerprint()
    assert len(before) == 76
    if lane == "upgrade":
        assert int(before["veni_provider_test.collection"].split(":")[0]) > 0
    (p,) = (here.parents[1] / "supabase/migrations").glob("*provider_test_adverse_observations.sql")
    shutil.copyfile(p, files / p.name)
    subprocess.run(
        ["node", sys.argv[2], "migration", "up", "--local", "--workdir", str(fixture)], check=True
    )
    pins[p.name] = sha256(p.read_bytes()).hexdigest()
    assert {x.name: sha256(x.read_bytes()).hexdigest() for x in files.glob("*.sql")} == pins
    assert s.query("select count(*) from supabase_migrations.schema_migrations") == "25"
    after = fingerprint()
    assert len(after) == 78 and all(after[t] == v for t, v in before.items())
    assert all(v.startswith("0:") for t, v in after.items() if t not in before)
    Path("receipts", lane + "-adverse-upgrade.json").write_text(
        json.dumps(dict(before=24, after=25, original_rows=before, manifest=pins), indent=2)
    )
    print("PASS 24 to 25. All 76 previous table fingerprints preserved.")
finally:
    s.close()
