# C2.4 local simulated payments

The fixture takes an authorised payer from a C2.2 order and its issued C2.3 invoice through simulated collection, refund, accounting and restore. All amounts are synthetic ZAR minor units. Apply the single C2.4 migration after the corrected 21-entry C2.3 fixture at `26bd1032bc0abae5b6e8d56098da91d4d3219c54`. The migration installs an empty registry. Fixture setup provisions the merchant, its book and two separate random signing keys.

## Trust and transaction boundaries

Only a direct billing owner or manager can call `commercial_payment_intent` and `commercial_cancel_payment`. Admission derives the amount from the outstanding receivable under the C2.3 book lock. One transaction persists the intent, its single attempt reference, and dispatch work. A scoped database worker with current book authority sends the reference to the simulator after commit. A retry first looks up that reference. The simulator durably binds it to one request in SQLite. A transport timeout leaves the original work recoverable.

A notification authenticates raw bytes, the merchant, environment and delivery identity, and queues verification. The worker obtains an independently signed provider lookup. Only verified economic evidence can create a financial effect. The book mutex serializes the fresh authority, invoice, credit, source and reservation reads under READ COMMITTED. Accepted evidence, journal, durable receipt and typed local outbox event commit together. A duplicate economic observation can recover the original journal identity even under a new delivery ID.

Late, excess or otherwise unallocatable verified ZAR cash for a known merchant is credited in full to an unapplied liability. Unknown or conflicting evidence enters quarantine. A separately authorised reconciliation decision can apply one whole unapplied event to an eligible invoice. An exception remains historically visible after resolution. Source-linked fees, net settlement, refunds and disputes have distinct postings. The application and ingress roles cannot write financial records.

Refund admission requires a matched source capture, issued credit note and available headroom. A reservation survives timeout or ambiguous provider status. A verified decline releases it. A verified success converts it into one journal refund. The recorded-event consumer receives a durable local event ID and reference and must deduplicate by ID.

## Running the acceptance fixture

Use the existing C2.3 disposable harness and its pinned Reserve checkout, loopback Auth/PostgREST, local Docker daemon, and PostgreSQL cluster roles. The clean lane installs all 22 entries before running the existing commercial suite in `c24` mode. For upgrade, populate the corrected 21-entry database using the C2.3 suite, take the original commercial row fingerprints, then apply only the additive migration locally. Run the C23-R01 suite on both paths. The commercial log records the order and finance receipts for restore verification.

Run once per newly provisioned lane from the Website checkout. The arguments identify the fixture directory containing `supabase/config.toml`, the Reserve checkout with the pinned local CLI installed, and the log from the earlier commercial suite.

```text
python -I -B tests/integration/commercial-payments.py clean <clean-fixture> <reserve-checkout> <clean-commercial-log>
python -I -B tests/integration/commercial-payments.py upgrade <upgrade-fixture> <reserve-checkout> <upgrade-commercial-log>
```

The runner creates synthetic principals over genuine Auth, exercises direct and delegated tokens through PostgREST and operates on disposable logical database copies. Its observer checks PostgreSQL backend IDs, snapshots and actual blocking dependencies. It also injects a posting failure, restarts the simulator, exercises the normal worker drain loop and replays a receipt after restore. The runner deletes the test databases, archives and local simulator store on exit. Tear down the two surrounding disposable stacks after collecting receipts. Keep merchant keys and dumps private.

For a local worker using Python DB-API, construct separate `PostgresTransport` instances with worker and ingress connection factories and the driver's database exception type. Pass those transports to `Database`, then call `Worker.drain()` against the loopback simulator and an idempotent local consumer. Each transport closes its database transaction before the HTTP request. Work that fails transiently remains due for retry with bounded backoff. A signed provider statement independently compares economic IDs and financial amounts, including missing, mismatched and duplicate rows.

## Review limits

This fixture handles one whole reviewed allocation per unapplied event. Partial manual distributions, cash returns from suspense and non-capture events against unallocated sources require further review. Statements use a bounded 4 KiB signed envelope. The fixture does not exercise production throughput, key rotation or cross-cluster role provisioning. The logical restore reuses cluster roles and excludes publications and subscriptions. A production recovery procedure would also need independently verified provider state, evidence custody and controlled resumption of dispatch. No external provider, production grant, payment instrument, entitlement or real money is involved.
