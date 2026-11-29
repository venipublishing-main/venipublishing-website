# C2.4 local simulated payments

The fixture takes an authorised payer from a C2.2 order and its issued C2.3 invoice through simulated collection, refund, accounting and restore. All amounts are synthetic ZAR minor units. Apply the single C2.4 migration after the corrected 21-entry C2.3 fixture at `26bd1032bc0abae5b6e8d56098da91d4d3219c54`. The migration installs an empty registry. Fixture setup provisions the merchant, its book and two separate random signing keys.

The corrected, never-hosted C2.4 candidate replaces the reviewed migration at the same version. The earlier SQL, receipts and hash remain at commit `1aa70038cc231ab04e6e28c5fb4ebb1fdc35133f` (SHA-256 `74a107b39ce7340e6977fe74d7d80e32b096d0d21cf80b37648c8d0fe60987d5`). Recreate disposable databases that installed that version from the accepted 21-entry baseline.

## Trust and transaction boundaries

Only a direct billing owner or manager can call `commercial_payment_intent` and `commercial_cancel_payment`. Admission derives the amount from the outstanding receivable under the C2.3 book lock. One transaction persists the intent, its single attempt reference, and dispatch work. Listing work returns an identifier. Immediately before dispatch, `claim_dispatch` checks current financial worker authority, the merchant and book, the invoice and its outstanding balance, intent expiry and cancellation, or the source and reserved refund payable. Its transaction stores the exact request and grants a short submission lease. The worker closes the transaction before provider lookup or submission. Competing workers may look up the same reference. Only the lease winner may submit on a miss. A recovery worker can renew an expired lease for the identical request while admission remains valid. This relies on the simulator atomically binding the reference to the request and economic event. A real provider would require independent proof of equivalent semantics. The simulator durably binds it to one request in SQLite. A transport timeout leaves the original work recoverable.

A notification authenticates raw bytes, the merchant, environment and delivery identity, and queues verification. The worker obtains an independently signed provider lookup. Only verified economic evidence can create a financial effect. The book mutex serializes the fresh authority, invoice, credit, source and reservation reads under READ COMMITTED. Accepted evidence, journal, durable receipt and typed local outbox event commit together. A duplicate economic observation can recover the original journal identity even under a new delivery ID.

Late, excess or otherwise unallocatable verified ZAR cash for a known merchant is credited in full to an unapplied liability. Unknown or conflicting evidence enters quarantine. An exception remains historically visible after resolution. Source-linked fees, net settlement, refunds and disputes have distinct postings. The application and ingress roles cannot write financial records.

A separately provisioned reviewer with book-scoped reconciliation authority attests the source collection and economic ID, the originally observed payer (possibly unknown), the verified payer, invoice, durable customer, whole amount, currency, evidence digest, reason and validity window. The database records the reviewer from the authenticated database principal. Known-payer mismatches are denied. A separate worker consumes the immutable instruction by ID under the book lock. The original suspense and exception remain. The outcome binds the historical source, receiving invoice and both journals. `unapplied_allocated` carries that outcome to an idempotent local consumer. Generic `payment_recorded` events include suspense, expenses and refunds and cannot establish entitlement eligibility.

Cancellation before the first claim returns `cancelled`. Cancellation after the first claim returns `cancel_requested` while the outcome is unknown. A provider lookup miss after that cancellation leaves the original work pending. The worker cannot retire a submission through the generic event acknowledgement API. Verified terminal evidence completes the submission atomically with its financial result. A definitive decline is retained independently of subsequent observations. If a contradictory capture nevertheless arrives as signed evidence, the financial engine holds the money in suspense; an inconsistent refund enters review.

Refund admission requires a matched source capture, issued credit note and available headroom. A reservation survives timeout or ambiguous provider status. A verified decline releases it. A verified success converts it into one journal refund. The recorded-event consumer receives a durable local event ID and reference and must deduplicate by ID.

## Running the acceptance fixture

Use the existing C2.3 disposable harness and its pinned Reserve checkout, loopback Auth/PostgREST, local Docker daemon, and PostgreSQL cluster roles. The clean lane installs all 22 entries before running the existing commercial suite in `c24` mode. For upgrade, populate the corrected 21-entry database using the C2.3 suite, take the original commercial row fingerprints, then apply only the additive migration locally. Run the C23-R01 suite on both paths. The commercial log records the order and finance receipts for restore verification.

Run once per newly provisioned lane from the Website checkout. The arguments identify the fixture directory containing `supabase/config.toml`, the Reserve checkout with the pinned local CLI installed, and the log from the earlier commercial suite.

```text
python -I -B tests/integration/commercial-payments.py clean <clean-fixture> <reserve-checkout> <clean-commercial-log>
python -I -B tests/integration/commercial-payments.py upgrade <upgrade-fixture> <reserve-checkout> <upgrade-commercial-log>
```

The runner creates synthetic principals over genuine Auth, exercises direct and delegated tokens through PostgREST and operates on disposable logical database copies. Its observer checks PostgreSQL backend IDs, snapshots and actual blocking dependencies. It also injects a posting failure, restarts the simulator, exercises the normal worker drain loop and replays a receipt after restore. The runner deletes the test databases, archives and local simulator store on exit. Take the inventory snapshot before provisioning. Run the read-only ownership and inventory checks immediately before and after each scoped teardown, using a path outside the checkout. A changed unrelated inventory, shared fixture volume or unexpected bridge member requires investigation before further teardown.

```text
python tests/integration/commercial-docker-inventory.py snapshot <inventory.json> veni_c23_clean
python tests/integration/commercial-docker-inventory.py before <inventory.json> veni_c23_clean
# Stop only the verified fixture using its explicit project ID and remove its verified private bridge.
python tests/integration/commercial-docker-inventory.py after <inventory.json> veni_c23_clean
```

Repeat the before and after checks for `veni_c23_upgrade` using the same snapshot. Keep merchant keys and dumps private.

For a local worker using Python DB-API, construct separate `PostgresTransport` instances with worker and ingress connection factories and the driver's database exception type. Pass those transports to `Database`, then call `Worker.drain()` against the loopback simulator and an idempotent local consumer. Each transport closes its database transaction before the HTTP request. Work that fails transiently remains due for retry with bounded backoff. A signed provider statement independently compares economic IDs and financial amounts, including missing, mismatched and duplicate rows.

## Docker inventory observation from the reviewed run

The first C2.4 inventory included six containers, two volumes and a bridge for the separate `veni_cold_auth_1124` project. Docker Desktop backend records show port-exposer removal for all six exact container IDs between 06:18:29 and 06:18:31 SAST on 29 November 2026. The C2.4 final cleanup receipt was written at 06:39:25. The Performance M6.1 handover in the delivery archive timestamped 06:19:10 records its disposable stack teardown and points to the M3.1 fixture instructions that name this project. This supports a concurrent Performance teardown as the likely explanation. Available records do not identify the caller or the exact volume and network deletion commands. The inventory guard checks for unrelated changes on both sides of each future task teardown.

## Review limits

This fixture handles one whole reviewed allocation per unapplied event. Partial manual distributions, cash returns from suspense and non-capture events against unallocated sources require further review. Statements use a bounded 4 KiB signed envelope. The fixture does not exercise production throughput, key rotation or cross-cluster role provisioning. The logical restore reuses cluster roles and excludes publications and subscriptions. A production recovery procedure would also need independently verified provider state, evidence custody and controlled resumption of dispatch. No external provider, production grant, payment instrument, entitlement or real money is involved.
