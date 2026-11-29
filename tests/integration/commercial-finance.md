# C2.3 local financial contract

Apply the financial migration to the complete 20-entry C2.2 baseline at `99c825574dd9bf53ca6e477944d32ce87c082318`. The migration installs an empty private finance schema. It makes no existing purchase payable, paid, invoiced or earned by itself.

## Authority and inputs

Each book belongs to one legal supplier and uses ZAR integer cents. An offline custodian provisions the book, its fixed chart, nonoverlapping dated periods, verified legal-name/address revisions, and synthetic source facts. The custodian also provisions scoped SQL principals for the five capabilities: invoice issuance, pre-service credit, simulated financial facts, reconciliation and closure. The migration grants no login the operator role. The tests use a separate synthetic database principal and actual PostgreSQL session authorization. The private commands check the session principal, capability and book. Browser roles have no private schema or table privileges.

The authenticated `commercial_financial_documents(p_account,p_document)` RPC reuses C2.1 direct-session billing reads. Its result contains only documents for the accessible payer. Billing owners, managers and viewers receive no journal, reconciliation or invoice-issuing powers. Keeping this RPC read-only also preserves the authority of the current payer after ownership changes.

## Synthetic accounting

`execute_fact(book,evidence,operation_key)` accepts an immutable, externally provisioned fixture fact. Identity, amount, effective date, book, order, reviewed reason, environment and proof digest are part of the fact. Source reference and proof reuse are constrained within the book. Replaying the same fact/key returns the stored receipt after checks for current authority, including after period closure. A changed fact conflicts. All writes for an operation share one transaction. A book lock protects serials, source consumption, available allocations and period closure.

Invoice issue requires the affirmative synthetic unconditional-right attestation, verified legal revisions and exact matching order amounts, creation event, currency, policy, line totals and scope. Supported inclusive fixture rates are zero and 2,000 basis points. Invoice terms are a synthetic 30 days. The invoice retains the complete original lines, original beneficiary verification and commercial snapshots; its legal parties use the verified revisions effective on the issue date. The journal debits receivables and credits deferred obligation and applicable synthetic tax control. Fulfilment evidence is required to recognise service revenue. The payable order status has no recognition effect.

A pre-service credit names an original line. It first reduces outstanding receivables and then creates refund payable for the remaining amount. Cumulative half-up tax allocation uses the original line proportions and prevents rounding drift across split credits. Credit notes retain the invoice legal and source snapshots. Refunds, unallocated returns and disputes require an identified, already-posted source in the same book and order. Each compensation is capped by its relevant source and outstanding allocation. A note records a correction; moving cash requires a distinct simulated fact.

Receipts, fees, settlements, returns and post-fulfilment dispute losses are local accounting fixtures. Provider clearing uses gross consideration. Fees debit a separate expense account. An expired-order receipt credits an unallocated liability and opens an exception. Complimentary use records the attested reason and validity in the evidence and audit receipt, with no journal entry. No product grant, provider call or payment-state write occurs.

Entries and documents are appended with immutable detail. Posting amounts are bounded at 1,000,000,000,000 cents per side. Each posting and chart account shares the entry's book. Commit-time checks require at least two postings and equal debits and credits. Historical entries and document lines are sealed. Document numbers advance in a transaction per book and document kind. Each supplier has at most one ZAR book. An immutable closure record closes a period. A correction in an open period adds a linked document or event.

A statement batch carries an independent digest and observed reference, amount, kind and currency per line. `reconcile(book,batch,key)` compares those observations with the booked bank/clearing postings for the period. It records exact matches and exceptions on both sides, including duplicate statement references. A reconciled batch is sealed. A corrected statement uses a new batch and preserves prior exceptions. No live import, dispute workflow or production accounting policy is implied.

## Financial transaction isolation

Financial commands support PostgreSQL `READ COMMITTED`. The shared book-lock routine checks the active transaction setting and raises SQLSTATE `25000` before acquiring the mutex in any other mode. Fact execution locks the book before resolving evidence and capability. Closure, reconciliation, the period-entry guard, statement sealing and authority changes use the same transaction-scoped lock. The volatile routines read authority, current allocations, closure, statement lines and operation keys in subsequent SQL statements. PostgreSQL supplies a fresh statement snapshot for those reads. Authority rows can be granted or revoked by the custodian under the lock. Use row-level changes for revocation. A table-wide truncate is rejected.

An unsupported transaction must be rolled back. Submit its original fact and key in a new READ COMMITTED transaction to recover a committed receipt or execute an operation that rolled back. Replay still requires current authority. Duplicate keys with different meanings are rejected.

C23-R01 revises the never-hosted C2.3 candidate in place. The original 21st migration at `5418e452fca9a9453da01d991e74cf8e52838bc9` had SHA-256 `ca64b6fbb6c54feb7a3c8e728e75bf6b6b51f48411fc58e0c69dc1ab2e5e5d60`. Build a fresh disposable fixture from the accepted 20-file baseline for the revised candidate. An existing database that recorded the original 21st version needs its own migration strategy before adoption.

## Local verification

Use the accepted private C2.2 replay tooling and source manifests to prepare two projects with empty volumes and loopback-only bindings. Use project `veni_c23_upgrade` on gateway port 58921 and `veni_c23_clean` on port 59021. Install 20 entries for upgrade and 21 for clean. Run the accepted browser/Worker matrix with the 21-entry manifest on the clean lane first. Then run the following commands in the candidate Website checkout.

```text
node tests/integration/commercial-authority.mjs <upgrade-fixture> <pinned-reserve-checkout> upgrade c23
node tests/integration/commercial-authority.mjs <clean-fixture> <pinned-reserve-checkout> clean c23
```

Upgrade populates C2.1 and C2.2 through genuine Auth/PostgREST and creates its R500 synthetic source orders before applying C2.3. Both suites exercise L01â€“L08. They emit signed account balances (positive for debits), reconciliation counts and a synthetic restore receipt. Run `commercial-orders-check.sql`, `commercial-finance-check.sql` and `commercial-allocation-check.sql` with `psql -X -v ON_ERROR_STOP=1` after the suites finish.

Run `python tests/integration/commercial-finance-isolation.py clean` and repeat with `upgrade`. The runner copies the source orders, books, authorities, legal revisions and periods to a uniquely named local database. Its financial history starts empty. Two SQL sessions establish transaction snapshots, and a third observes the advisory wait edge before the holder commits or rolls back. The runner checks economic limits and receipt recovery and removes the clone and archive. It verifies snapshot retention separately on a nonfinancial revision marker.

Dump the full populated database and restore to a separate empty database with equivalent local cluster roles. Compare the complete migration ledger, per-table ordered contents and per-book account balances. Verify the five C2.2 receipt fingerprints and both C2.3 document fingerprints. Replay the recorded invoice command as the recorded synthetic principal on the restored closed book and compare its receipt and resulting state. Remove the restore database, dump and both dedicated fixture stacks.

Production requires approved legal data, tax treatment, recognition policy, chart and close controls, operator enrolment, document numbering/retention rules and exception handling. This slice implements one synthetic policy, pre-service line credits and an approved-loss dispute fixture. Collection, settlement, refunds and fulfilment are simulated evidence only.
