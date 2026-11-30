"""Prepare fresh synthetic invoices on an existing disposable lane and exercise the offline adapter."""

import json
from pathlib import Path
import runpy
import subprocess
import sys

here = Path(__file__).resolve().parent
lane = sys.argv[1]
assert lane in ("clean", "upgrade")
reserve = Path(sys.argv[2]).resolve()
cli = reserve / "node_modules/supabase/dist/supabase.js"
if len(sys.argv) > 3:
    sys.path.insert(0, str(Path(sys.argv[3]).resolve()))

seed = (Path(lane) / "entitlement-private.json").read_bytes()
proc = subprocess.run(
    [
        "node",
        str(here / "provider-test-setup.mjs"),
        lane,
        str((Path(lane) / "fixture").resolve()),
        str(reserve),
    ],
    input=seed,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
)
if proc.returncode:
    # Supabase fixture helpers can include raw CLI output in a thrown exception.
    raise RuntimeError("synthetic invoice setup failed (exit %d)" % proc.returncode)
docs = json.loads(proc.stdout)
assert set(docs) == {"account", "book", "integration", "target", "binding", "price", "docs"}
(Path(lane) / "c31-docs.json").write_text(json.dumps(docs))
sys.argv = [str(here / "provider-test-runtime.py"), lane, str(cli)]
runpy.run_path(sys.argv[0], run_name="__main__")
