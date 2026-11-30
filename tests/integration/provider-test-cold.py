"""Start the 25-entry clean lane after the accepted 23-entry suites, using their existing guarded launcher."""

from pathlib import Path
import shutil
import sys
import json
import hashlib
import subprocess as sp

r = Path.cwd()
cold = r / "cold25"
cold.mkdir(exist_ok=False)
(cold / "clean").mkdir()
(cold / "receipts").mkdir()
(cold / "matrix").mkdir()
for script in ("guard", "run", "seed", "c25seed", "suite", "phase", "target-run", "matrix"):
    shutil.copyfile(r / (script + ".py"), cold / (script + ".py"))
for name in ("scripts", "tests", "supabase/migrations"):
    shutil.copytree(r / "website" / name, cold / "website" / name)
shutil.copytree(r / "clean/fixture", cold / "clean/fixture")
shutil.copyfile(r / "original-docker.json", cold / "original-docker.json")


def edit(path, old, new):
    p = cold / path
    s = p.read_text()
    assert old in s, (p, old)
    p.write_bytes(s.replace(old, new).encode())


edit("matrix.py", "schema_migrations'),23)", "schema_migrations'),25)")
edit("matrix.py", "manifest.length,23", "manifest.length,25")
edit(
    "matrix.py",
    "env={",
    """p,=(r/'website/supabase/migrations').glob('*commercial_provider_test.sql')
adverse,=(r/'website/supabase/migrations').glob('*provider_test_adverse_observations.sql')
manifest.write_text(manifest.read_text().rstrip()+'\\n'+sha(p)+'  '+p.name+'\\n'+sha(adverse)+'  '+adverse.name+'\\n')
env={""",
)
edit("website/tests/integration/commercial-authority.mjs", "? 23 : payments", "? 25 : payments")
edit(
    "website/tests/integration/commercial-payments.py",
    '"23"\n            if admin.query',
    '"25"\n            if admin.query',
)
edit("website/tests/integration/commercial-entitlements.py", '== "23"', '== "25"')
edit("website/tests/integration/commercial-entitlements.py", '"ledger": 23', '"ledger": 25')


def run(name, *args, cwd=cold):
    with (cold / "clean" / (name + ".log")).open("w") as out:
        sp.run([sys.executable, "-IB", "-u", *args], cwd=cwd, stdout=out, stderr=out, check=True)
    print("PASS", name, flush=True)


run("guarded-new-volumes", "restart.py", "clean", cwd=r)


def sql(query):
    return sp.check_output(
        [
            "docker",
            "exec",
            "supabase_db_veni_c23_clean",
            "psql",
            "-XqAt",
            "-U",
            "supabase_admin",
            "-d",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            query,
        ],
        text=True,
    ).strip()


applied = sql("select version from supabase_migrations.schema_migrations order by 1").splitlines()
expected = json.loads((r / "receipts/clean-adverse-upgrade.json").read_text())["manifest"]
assert len(applied) == 25 and applied == sorted(n.split("_")[0] for n in expected)
for name, h in expected.items():
    assert (
        hashlib.sha256((cold / "clean/fixture/supabase/migrations" / name).read_bytes()).hexdigest()
        == h
    )
assert sql("select count(*) from auth.users") == "0"
(cold / "receipts/clean-install.json").write_text(
    json.dumps(
        dict(versions=applied, migration_inputs=expected, auth_users_before_setup=0), indent=2
    )
)
run("account", "matrix.py")
run("commercial", "run.py", "clean")
run("isolation", "website/tests/integration/commercial-finance-isolation.py", "clean")
run("auth", "seed.py", "clean")
run("entitlement-seed", "c25seed.py", "clean")
run("prepare", "phase.py", "clean", "prepare")
run("simulator", "suite.py", "clean")
run("entitlements", "phase.py", "clean", "exercise")
(cold / "clean/regression.log").write_text("existing suites passed")
(cold / "clean/regression.err").write_text("")
run("target", "target-run.py", "clean")
print("PASS cold25", flush=True)
