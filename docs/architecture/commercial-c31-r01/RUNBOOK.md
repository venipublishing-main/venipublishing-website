# Local C31-R01 replay

Use the C3.1 runbook, the C2.6 evidence archive and the same pinned local runtime dependencies. Start in a new disposable evidence directory with empty `clean`, `upgrade`, `matrix` and `receipts` directories. Keep the reviewed checkout at `44795d71c09540b43231016fed704e02629a1f50` separate from the correction at `website`. Keep real provider secrets out of both. The provider peer uses injected transport and temporary SQLite state. [Reviewed runbook](../commercial-c31/RUNBOOK.md)

1. Verify the reviewed 24-entry manifest digest `a7c8313c7be0b3e200377124af8e86623131395b99c0d00ce27defb71aca8346`. Prepare the two C2.6 lanes through the final 23-entry audit and retain their local session seed files. Run the Website suites and Account Worker gates as in the frozen runbook. Run the original C2 audit against the six accepted C2 commercial files. The two provider-test inputs are subsequent stages.
2. Run the contract vectors and upgrade each lane to entry 24. The populated upgrade must contain actual commercial rows before the correction. Exercise the reviewed adapter on that lane using the reviewed checkout and its synthetic test setup. This step creates immutable C3.1 collection, financial and entitlement receipts before entry 25.
3. Apply entry 25 in each labelled fixture. The upgrade test compares all 76 inherited commercial table fingerprints, validates all 25 source hashes and checks that both adverse tables start empty. Previously lost verifier responses cannot be inferred from old notices or journals. A fresh authoritative poll is required.

```powershell
$tests = (Resolve-Path website/tests/integration).Path
$reviewed = 'E:/Dev/veni-c31-20261130/website'
$pythonDependencies = 'E:/Dev/veni-c31-20261130/local-sql-tools'
$reserve = 'E:/Dev/veni-c20-20261127-a/reserve'
if ((git -C $reviewed rev-parse HEAD) -ne '44795d71c09540b43231016fed704e02629a1f50') { throw 'Unexpected reviewed checkout' }
$cli = Join-Path $reserve 'node_modules/supabase/dist/supabase.js'
python -IB "$tests/provider-test-contract.py"
foreach ($lane in 'clean','upgrade') {
  python -IB "$tests/provider-test-upgrade.py" $lane $cli
  if ($LASTEXITCODE) { throw 'Entry 24 failed' }
  if ($lane -eq 'upgrade') {
    python -IB "$reviewed/tests/integration/provider-test-lane.py" upgrade $reserve $pythonDependencies
    if ($LASTEXITCODE) { throw 'Original provider acceptance failed' }
  }
  python -IB "$tests/provider-test-adverse-upgrade.py" $lane $cli
  if ($LASTEXITCODE) { throw 'Entry 25 failed' }
}
```

4. For the corrected upgrade lane, run the following four commands from the outer evidence directory. For the clean lane, first run `python -IB "$tests/provider-test-cold.py"` from the outer directory. It guardedly replaces the owned clean volumes, starts all 25 migrations from empty storage and replays the prior Account and commercial suites. Run the same four commands from `cold25` with `$lane = 'clean'`. Stop on any nonzero exit code. The dependency path points to the approved local psycopg 3.2.13 installation.

```powershell
python -IB "$tests/provider-test-lane.py" $lane $reserve $pythonDependencies
python -IB "$tests/provider-test-audit.py" $lane
python -IB "$tests/provider-test-final-restore.py" $lane
python -IB "$tests/provider-test-adverse.py" $lane $reserve $pythonDependencies
```

5. Compare the lane receipts in the respective `receipts` directories. The targeted test creates a separate school, book and integration, leaves its webhook inbox empty, and verifies real PostgREST access using genuine disposable product sessions. One observer records the backend blocking pairs. A new fully restored database must recover the same observation IDs, matched source IDs, open cases and original line receipts. The archive excludes publications and subscriptions and requires the existing SQL roles. The test removes its stores, restore databases and dumps.
6. From the outer directory run `bindings.py` and the guarded `close.py`. Run `python -IB "$tests/provider-test-early.py"` to verify the 17-entry historical Account and Arcana fixture through entry 25. Compare final inventory with the original. Remove only the six generated `local-merchant.json` and `entitlement-private.json` files in the two outer lanes and `cold25/clean`. Preserve the redacted receipts and previous evidence.

## Verification and review boundaries

A verifier can call `poll_collections` with a bounded page size and the cursor returned by the previous successful page. Start at the beginning again after a full sweep. A failed page can be retried from its previous cursor. The database rechecks the integration duty, financial authority and isolation contract. A book reviewer can page `veni_entitlement.provider_adverse_cases` to inspect the claimed fields, response digest, authenticated verifier identity, observation time and any independently matched event.

Missing or malformed fields in a successfully retrieved reversal are retained as null alongside the immutable response digest. Malformed API envelopes fail at the adapter boundary. Exact matches require equality on integration, book, test domain, original lookup and reported reference, lossless transaction identity, durable payer, ZAR amount and currency. A later financial collection can establish a previously unavailable exact match. Both the original observation and any match remain immutable. The synthetic policy holds the affected paid source while the review remains open. Adjudication, release, provider settlement and financial correction require separate design and authorisation.
