"""Prepare an unlinked rehearsal from the accepted Website/Arcana ledger and pinned Reserve SQL."""
import argparse
import hashlib
from pathlib import Path
import json
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BASE = "4f66ec6baea16e5bb40fc25b0b1a813391b84270"
RESERVE = "4fed5e5a253ee04dcdcd9d99f2b0844bede637de"
CANDIDATE = "20261125035248_reserve_canonical_product_admission.sql"
# External regression dependencies only. None enters the Website release ledger.
REGRESSION = """
20261121093212_reserve_practitioner_schedules
20261121100232_reserve_dated_exceptions
20261121110943_reserve_effective_service_day
20261122021851_reserve_no_preference_day
20261122024248_reserve_extra_availability
20261122105114_reserve_booking_window
20261123060707_reserve_appointment_foundation
20261123064233_reserve_atomic_appointment_commit
20261123074920_reserve_appointment_lifecycle
20261124081849_reserve_customer_booking_evidence
20261124091352_reserve_public_booking_actor
20261124181708_reserve_workspace_context
""".split()


def blob(repo, ref, path):
    return subprocess.check_output(["git", "-C", str(repo), "show", ref + ":" + path])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("arcana", type=Path)
    p.add_argument("reserve", type=Path)
    p.add_argument("stack", type=Path)
    p.add_argument("mode", choices=["website", "upgrade", "workspace", "disconnect"])
    args = p.parse_args()
    stack = args.stack.resolve()
    stack.mkdir(parents=True, exist_ok=False)
    db = stack / "supabase"
    dest = db / "migrations"
    subprocess.run([sys.executable, str(ROOT / "scripts/prepare-shared-release.py"),
                    str(args.arcana), str(dest), "--fresh-fixture"], check=True)
    # Prove that the shared-release preparer's historical pin matches PR #35.
    pins = json.loads((ROOT / ".github/staging-review/manifest.json").read_text())["sha256"]
    for f in dest.iterdir():
        if "fixture_account_foundation" in f.name:
            source = "20260903_001_veni_account_foundation.sql"
        else:
            assert hashlib.sha256(f.read_bytes()).hexdigest() == pins["ledger/" + f.name]
            source = f.name
        if "arcana_stage3" not in source:
            assert f.read_bytes() == blob(ROOT, BASE, "supabase/migrations/" + source)
    assert len(list(dest.iterdir())) == 17
    if args.mode in ("upgrade", "workspace"):
        for name in REGRESSION:
            f = name + ".sql"
            (dest / f).write_bytes(blob(args.reserve, RESERVE,
                "integration/veni-publishing/supabase/migrations/" + f))
    ledger = sorted(f.name for f in dest.iterdir()) + [CANDIDATE]
    assert ledger == sorted(ledger) and len({f.split("_")[0] for f in ledger}) == len(ledger)
    (stack / "expected-versions").write_text("".join(f.split("_")[0] + "\n" for f in ledger))
    candidate_dir = dest if args.mode != "upgrade" else stack / "pending"
    candidate_dir.mkdir(exist_ok=True)
    (candidate_dir / CANDIDATE).write_bytes((ROOT / "supabase/migrations" / CANDIDATE).read_bytes())
    config = blob(args.reserve, RESERVE, "local/practitioner-schedules/config.toml").decode()
    if args.mode == "workspace":
        config = config.replace("reserve_m32_local", "reserve_m61_local").replace("5942","5632").replace("59431","5193")
    elif args.mode == "disconnect":
        config = (ROOT / "tests/integration/real-auth-stack/supabase/config.toml").read_text().replace("veni_consolidation_1117","veni_disconnect_1118")
    (db / "config.toml").write_text(config)
    (db / ".temp").mkdir()
    (db / ".temp/gotrue-version").write_text("v2.198.0\n")


if __name__ == "__main__":
    main()
