# C2.5 local entitlement acceptance

**Operator PASS. Independent engineering and security review pending.** Both disposable lanes ran the candidate migration with SHA-256 `fb589a940d0cf803a293fd62dd3b7c14e4c108fea09855baa95ad75711bc483f`. The first 22 manifest entries matched the accepted C2.4 fixture byte for byte. The populated upgrade preserved every row in all 53 existing commercial tables and created eight empty entitlement tables. The manifest covers 16 canonical sources, the local bootstrap and six commercial migrations.

| Lane | Ledger | Grants, consumption receipts, economic contributions | Audited decisions | PostgreSQL waiter → blocker PIDs for duplicate delivery, expiry and revoke | Logical restore |
| --- | --- | --- | --- | --- | --- |
| clean | 0 → 23 | [8, 12, 4] | 40 | 5706 → 5698, 5733 → 5698, 5733 → 5713 | 61 tables, 3 receipts |
| upgrade | 22 → 23 | [8, 12, 4] | 40 | 6776 → 6769, 6802 → 6769, 6802 → 6783 | 61 tables, 3 receipts |

## Grant and payment receipts

A verified R500 capture produced a grant for school A. A separate R500 personal purchase produced a direct personal grant. Original suspense events issued zero grants. The independently reviewed R200 allocation for school B left access denied. The reviewed R300 remainder activated the exact original school B purchase. Both reviewed amounts retain their original economic IDs and journal references. A second delivery of the same economic capture recovered the original receipt. A failure injected before receipt insertion rolled back the grant and contribution together.

The five independently evidenced grants comprised a scheduled personal grant, a Reserve pilot, separate Reserve complimentary and manual grants, and a Performance complimentary grant. Evaluations recorded policy version, original scope, validity, lifecycle state and relevant adverse journal IDs. The future and expired sources were denied. During a credit hold, an independently reviewed complimentary source continued to permit access until its own revocation.

Both lanes recorded R1,501.00 gross in the entitlement fixture, R1,000.00 allocated at capture, R500.00 allocated after review and R1.00 remaining in suspense. Separate fees totalled R15.50, settlement R984.50, confirmed refunds R100.00 and disputes R50.00. The fixture posted 20 entries and 40 postings, with R6,251.00 on each side. Journal mismatches totalled zero.

## Product isolation and continuity

The same coach held independent operational roles in two schools. The tests exercised both genuine delegated sessions and the existing direct-session guard. Billing ownership, incorrect client, missing membership, revoked consent and revoked session were denied. Suspension in school A preserved school B access. Reassociating a commercial environment withheld both the original and redirected access. The six operational relation fingerprints include existing Website entitlements, Reserve publication grants, memberships and product roles. All six matched across commercial changes.

Each lane passed 37 prior commercial groups including L01–L08, 22 C23-R01 observed lock waits and 18 isolation rejections, and the 19 C2.4 payment scenarios and both remediations including 12 observed waits and nine unsupported-isolation rejections. C2.5 observed three additional lock dependencies per lane, denied all three unsupported isolation levels, and recovered three original paid receipts after full logical restoration. The 61 restored table fingerprints include all grant, decision, entitlement instruction, billing, order, finance and payment records. The earlier payment recovery also recovered its in-flight R490 request and five order receipts. Genuine Account Worker coverage passed 14 gates and nine supervisor tests. Website coverage passed 30 Node tests and three Python tests. Both local security advisors returned zero findings after the disposable adapter routes were removed.

Runtime used PostgreSQL 17.11, PostgREST 16.5, public.ecr.aws/supabase/gotrue:v2.198.0 and Supabase CLI 2.122.0. The original sources and Worker bundle are pinned in the provenance record.

## Acceptance coverage

| Scenario | Executed check | Receipt or assertion |
| --- | --- | --- |
| 1 | The R500 verified school capture issued one grant for the purchased capability and beneficiary. | `concurrent_direct_capture`, `immutable_lineage` |
| 2 | Malformed ingress was rejected. Pending and declined observations had no allocation job. Original unapplied notifications were consumed without a grant. | Prepare observations and `not_verified_allocation` assertions |
| 3 | R200 of a R500 invoice left school B denied. | `partial_reviewed` |
| 4 | The reviewed R300 remainder unlocked only the original verified school B beneficiary. | `fully_reviewed`, `immutable_lineage` |
| 5 | Concurrent delivery and a distinct notification for the same economic capture recovered the same job, receipt and grant. | `concurrent_direct_capture`, `economic_replay_and_mismatch` |
| 6 | Replaying the original activation receipt after revocation left access denied. An in-flight Reserve decision evaluated expiry after the lock cleared. | `revoke_vs_adapter`, `expiry_vs_adapter` |
| 7 | Scoped reviewers attested independent complimentary, pilot and manual instructions. Replaying consumption recovered the original grant. Journal counts stayed fixed. | `independently_attested` |
| 8 | A separate Reserve grant survived revocation of its companion. An independent school grant worked during a financial hold until it was expressly revoked. | Reserve and Performance `adapter` decisions |
| 9 | Future, suspended, expired and revoked sources were denied. A changed operation key payload and attempted terminal resumption were rejected. | Lifecycle assertions and `expiry_vs_adapter` |
| 10 | Reassociation denied the old and replacement environment while preserving the purchased scope. | Performance `adapter` decisions and `immutable_lineage` |
| 11 | Before funding school B, school A's paid grant allowed only school A. | Performance `adapter` decisions |
| 12 | Suspending the shared coach's A membership preserved B access. | Paired Performance `adapter` decisions |
| 13 | The genuine bursar session had billing authority and product entrance, and was denied workspace access. | `adapter` with actor `bursar` |
| 14 | Incorrect client, direct coach, outsider, revoked consent and revoked Reserve session were denied. | Product `adapter` decisions and six unchanged operational table hashes |
| 15 | A credit, confirmed refund and settled dispute preserved source lineage and enforced the reviewed hold. Separate fees and settlement left customer grant value intact. | `financial_review`, `entitlement_fixture_journal` |
| 16 | Observed advisory waits serialized duplicate consumption and lifecycle decisions. A failure before the receipt insert rolled back every grant and contribution from that transaction. | `concurrent_direct_capture`, `rollback_and_personal`, both adapter wait receipts |
| 17 | A complete logical database restore recovered direct, reviewed and personal receipts and matching fingerprints across 61 tables. | `logical_restore` |
| 18 | Genuine Account and product regressions covered Reserve, Performance and Arcana, including Arcana reading, card and journal isolation. | Account Worker, supervisor, Website and prior commercial logs |
| 19 | Billing, catalogue, L01â€“L08, C23-R01, all 19 payment scenarios and both C2.4 remediation suites passed. | Prior, isolation and payment logs for each lane |


## Cleanup and review limits

The final teardown removed 12 task containers, four volumes and two networks, released ten fixture ports and preserved all 10 pre-task containers, 16 volumes and 4 networks. The guards also checked each preliminary teardown. Local test credentials, simulator stores and logical dumps were removed. Additional infrastructure expenditure was **R0**. The GitHub handover is a stacked draft for review.

Policies, prices, providers and grants were synthetic. The rule requires whole-invoice coverage and holds paid access on any booked credit, refund, dispute or linked return. The product adapters are local probes. Production integration and policy approval remain separate gates. The full logical restore assumes existing cluster roles and excludes replication publications and subscriptions. During development an intermediate personal adapter lacked schema access, the nonpaid review query had an ambiguous parameter, and an attempt to rewind an intermediate disposable default database was interrupted. Both final lanes were rebuilt from empty volumes after those findings. Only final candidate results are used above.
