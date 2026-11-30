# C3.1 offline acceptance

**C3.1 passed local acceptance and is ready for independent review.** The candidate adds one private provider-test migration above C2 commit `7286329ebd36bb7370174de839fb6185c847eac1`. All 23 original input hashes match. The new SQL SHA-256 is `29842caa17eda511a1dd02a7db47fcf9f9dd3438941dea503e0398713594a6ff`. The complete 24-entry manifest SHA-256 is `a7c8313c7be0b3e200377124af8e86623131395b99c0d00ce27defb71aca8346`. [Migration manifest](migrations.sha256) · [Dependency and upgrade receipts](evidence/integrity.json)

| Gate | Result | Executed evidence |
|---|---|---|
| Source and installation | PASS | Five draft heads, ten reviewed/corrected commits, 265 previous evidence files and the original C2.6 archive. Empty-volume installation loaded 24 entries. Each populated 23→24 upgrade preserved fingerprints for all 63 prior commercial tables. |
| Offline provider contract | PASS | 65 rejected protocol or configuration cases, zero socket calls in the contract test, current and rotating timestamped signatures, lossless transaction IDs above 2⁵³ and five simulated refund states. [Contract receipts](evidence/contract.json) |
| Authority and isolation | PASS | Genuine direct billing checkout and idempotent reference recovery. Unrelated, delegated, wrong-account and client-supplied amount requests failed. Both registry directions denied shared simulator/provider-test books. Revoked dispatch authority and both unsupported financial isolation modes failed closed. Thirteen private tables had RLS, nine principal profiles had zero direct data privileges, and all 17 security-definer functions inspected had fixed search paths. |
| Collection and consumption | PASS | Each lane observed six lock dependencies across competing workers, cancellation orderings, economic verification, activation review and refund reservation. Two independently authenticated notices for one external transaction recovered one allocated effect. A database exception injected after effect insertion rolled back the write. |
| Recovery | PASS | A provider-committed lost response and an inactive original beneficiary coexisted at the backup boundary. A fresh same-cluster database matched 86 table fingerprints. An independent reviewer recovered the held line, and the verifier resolved the original payment reference without another submission. A second full restore matched 76 commercial table fingerprints, then replayed four original receipts with zero changed commercial rows. |
| Continuity | PASS | On the 24-entry cold installation, 14 supervised Account Worker gates, nine supervisor tests, 37 billing/order/finance regression groups, the simulator payment suite, entitlement suite and all 12 C25-R01 cases passed. The Website Node and Python suites passed 30 and three tests. A separate 17→24 replay preserved fingerprints for 82 operational tables and the four genuine Arcana private-row decisions for owner, unrelated and delegated sessions. The 23-entry clean and populated lanes also ran the accepted C2.6 lifecycle, conservation and authority checks before upgrade. [Regression receipts](evidence/regressions.json) |

## Financial and access receipts

The figures below describe each provider-test book independently. All amounts are integer ZAR minor units. The journals include synthetic invoice issuance and credit notes as well as collections.

| Per book | Amount or count |
|---|---:|
| Independently verified collections | 6 |
| Gross consideration | 299,999 |
| Allocated to three exact invoices | 150,000 |
| Unapplied liability for late, payer-mismatched and amount-mismatched collections | 149,999 |
| Journal debits / credits | 679,999 / 679,999 |
| Unbalanced entries / allocated events awaiting initial line decision | 0 / 0 |
| Simulated refund reservation against a 30,000 credit note | 20,000 |

Each original line receipt identifies the provider, environment, immutable collection, external transaction, invoice, purchased line, policy and purchased scope. Six operational table fingerprints stayed identical. A current Performance actor received the purchased access, an unrelated actor was denied, and an independently authorised manual source continued after both paid grants were revoked. A later simulated reversal returned an adverse-review result and retained its unacknowledged inbox item and original journal. [Clean receipts](evidence/clean.json) · [Populated-upgrade receipts](evidence/upgrade.json)

## Scope of the result

The test environment ran PostgreSQL 17.11, GoTrue v2.198.0, PostgREST 16.5 and Supabase CLI 2.122.0. The adapter has an injected peer and fake, separately scoped credentials. The TLS request policy and allowlisted origins were exercised at the transport boundary. External certificates, actual restricted-key permissions, provider field availability, webhook delivery, bank settlement, refunds and merchant classification remain unverified. Signed notifications wake the verifier. A 404, timeout or ambiguous initialisation retains the original reference. Actual refund submission and adverse-event adjudication remain gated.

The verifier is a trusted principal. Compromise of its process or the local database administrator is outside the tested boundary. Logical recovery requires the cluster roles, extensions and the independent provider record. These tests establish local behaviour only. Additional infrastructure expenditure was **R0**. [Local runbook](RUNBOOK.md) · [Cleanup receipt](evidence/cleanup.json)
