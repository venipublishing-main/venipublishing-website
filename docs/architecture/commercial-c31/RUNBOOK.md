# Reproduce the offline C3.1 gate

Use a fresh Windows evidence directory, local Docker Desktop Linux, the accepted C2.6 evidence harness and its pinned runtime assets. The original C2.6 archive SHA-256 is `997cc65e9784511db51c2bd04af16881158ba1348efedcafd3e84ec6dd278ed2`. Its RUNBOOK documents the accepted Node, browser, workerd, CLI, source checkouts, fixture guard and original 23 migration inputs. The provider bridge uses Python 3.14 and psycopg 3.2.13. The injected peer uses Python SQLite. The protocol vectors require only the standard library.

1. Follow the C2.6 runbook through the two primary lanes and both final-lane PASS receipts. Leave those labelled projects running. Use the original C2 checkout at `7286329ebd36bb7370174de839fb6185c847eac1` for the source freeze and previous byte-count assertions. Preserve both lane receipts and the original Docker inventory. Create a separate checkout of this PR for the following commands. Set `$tests` to its absolute `tests/integration` directory and `$reserve` to the pinned C2.0 Reserve checkout. Run from the fresh evidence root.
2. Before installing the candidate, check the original 23 hashes against the packaged manifest. Both populated lanes must have 23 installed versions and the accepted entitlement fixture. Keep the private local JSON seed files in the lanes. Exclude them from shared evidence. Store psycopg in a local dependency directory or install it in the test interpreter. When using the separate directory, pass its absolute path as the final argument to `provider-test-lane.py`.
3. Execute the standard-library contract vectors and both populated upgrades. Each upgrade fingerprints 63 populated commercial tables, applies the candidate through the CLI's local migration route, checks all 24 source bytes and compares the inherited rows. Check each process exit code before advancing.

```powershell
$cli = Join-Path $reserve 'node_modules/supabase/dist/supabase.js'
python -IB "$tests/provider-test-contract.py" > receipts/contract.json
foreach ($lane in 'clean','upgrade') {
  python -IB "$tests/provider-test-upgrade.py" $lane $cli
  if ($LASTEXITCODE) { throw "Upgrade failed in $lane" }
}
python -IB "$tests/provider-test-lane.py" upgrade $reserve $localPythonDependencies
python -IB "$tests/provider-test-audit.py" upgrade
python -IB "$tests/provider-test-final-restore.py" upgrade
```

4. For the empty-volume run, put the reviewed checkout at `website` in the disposable evidence root after preserving the accepted source checkout. The local fixture launcher expects that path. Run the cold harness once. It uses the C2 positive teardown guards for the clean project, starts an empty volume with all 24 manifest entries, and makes scratch copies of the previous regression runners. Only the expected ledger length, manifest input and corresponding receipt labels change in those copies. The C2 migration bytes and the original regressions in Git remain frozen. Allow the genuine recent-session scenario to age naturally.

```powershell
python -IB -u "$tests/provider-test-cold.py"
if ($LASTEXITCODE) { throw 'Cold regression failed' }
Push-Location cold24
try {
  python -IB "$tests/provider-test-lane.py" clean $reserve $localPythonDependencies
  if ($LASTEXITCODE) { throw 'Cold provider fixture failed' }
  python -IB "$tests/provider-test-audit.py" clean
  if ($LASTEXITCODE) { throw 'Cold privilege audit failed' }
  python -IB "$tests/provider-test-final-restore.py" clean
  if ($LASTEXITCODE) { throw 'Sealed restore failed' }
} finally { Pop-Location }
```

5. Inspect the resulting JSON under `receipts` and `cold24/receipts`. Each provider book is an independent synthetic exercise. Verify gross equals allocated plus unapplied, debit equals credit, and the pending activation count is zero. For concurrency, the observer records the backend pair only after the holder appears in `pg_blocking_pids(waiter)`. For the mid-flight restore, verify the original held line, independently reviewed activation, original checkout reference and zero additional submissions. The sealed restore compares all commercial row fingerprints before and after four receipt replays.
6. From the outer evidence root, run the accepted `bindings.py` and `close.py`. Compare the original and final inventories. Remove the generated `local-merchant.json` and `entitlement-private.json` from each of `clean`, `upgrade` and `cold24/clean` using exact paths. Keep receipts, hashes and sources. The runner closes its own SQLite stores, drops its restored databases, deletes its logical dumps and removes its fixture-only product probes.

7. After guarded primary cleanup, run `python -IB "$tests/provider-test-early.py"` from the outer root. This extends the archived 17-entry Account and Arcana replay through all seven commercial migrations, checks the 82 operational fingerprints, and guardedly closes that labelled fixture. Compare Docker inventory again.

## Repeatability and custody

The C2 replay requires the pinned private Account Worker bundle and earlier fixture directories. This PR contains the adapter, SQL, tests and redacted evidence. The local test connection factory checks the project and loopback port, uses the disposable CLI status in memory, and assumes one synthetic SQL identity per duty. A real deployment would need independently held database credentials and secret custody. The bridge accepts a fresh psycopg connection per operation and commits before it returns to the provider transport. Contract tests block socket construction. Integration tests use the local Docker database and genuine loopback Auth/PostgREST. All provider exchanges use the injected peer.

Both recovery exercises restore into a fresh database on the same local cluster. Database roles, role membership, selected extensions and the injected provider's independent SQLite state are prerequisites. The exercised recovery point for a lost response includes a durable provider commit. Rotation, certificate chains at the remote peer, dashboard scopes, merchant classification, actual transaction response fields, external retry, settlement and banking finality require separate evidence at the appropriate later gates.
