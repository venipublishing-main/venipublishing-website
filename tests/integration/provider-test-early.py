"""Extend the verified C2.6 historical upgrade harness through the adverse-observation migration."""

from pathlib import Path
import json
import subprocess
import sys

root = Path.cwd()
original = root / "verification/early.py"
candidate = root / "verification/early-provider-test.py"
assert not candidate.exists()
source = original.read_text()
pins = json.loads((root / "receipts/upgrade-adverse-upgrade.json").read_text())["manifest"]
assert len(pins) == 25
(root / "receipts/provider-test-migrations.sha256").write_bytes(
    "".join(h + "  " + n + "\n" for n, h in sorted(pins.items())).encode()
)
for old, new in [
    ("receipts/migrations.sha256", "receipts/provider-test-migrations.sha256"),
    ("len(scripts)==6", "len(scripts)==8"),
    (
        'glob("*_commercial_*.sql"))',
        'glob("*_commercial_*.sql")) + list((root/"website/supabase/migrations").glob("*provider_test_adverse_observations.sql"))',
    ),
    (
        "'veni_payment','veni_entitlement')",
        "'veni_payment','veni_entitlement','veni_provider_test')",
    ),
    ("len(commercial)==63", "len(commercial)==78"),
    ("'verification/early.py','advance'", "'verification/early-provider-test.py','advance'"),
]:
    assert old in source
    source = source.replace(old, new)
candidate.write_bytes(source.encode())
subprocess.run([sys.executable, "-IB", str(candidate)], check=True)
