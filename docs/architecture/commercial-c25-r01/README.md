# C25-R01 paid activation recovery

**Local operator PASS. Independent re-review pending.** The never-hosted 23rd migration was corrected on the existing C2.5 draft. Reviewed commit `7bf8a64b7ff86efad670d038a1a2d828e11c4da9` and its acceptance evidence remain available. Its migration SHA-256 was `fb589a940d0cf803a293fd62dd3b7c14e4c108fea09855baa95ad75711bc483f`. Both final lanes ran `763b579b718e9bce14e6ad5b240565d56864802caf3bc85ed453db793525923a`. All 22 C2.4 baseline entries match, including all five accepted commercial migrations. The populated 22-to-23 upgrade preserved all 53 prior commercial table fingerprints and created ten empty entitlement tables.

## Executed recovery receipts

| Lane | Original mixed consumption job | Recovered paid grant | Waiter → blocker PIDs for deactivation, competing reviews and revocation |
| --- | --- | --- | --- |
| clean | `4063d71e-3af5-4786-aaf2-8b8ff912d3c8` | `8ca5181e-ae60-4582-b551-244745d6b795` | 6033 → 5990, 6040 → 6033, 6040 → 6033 |
| upgrade | `dcd451d5-4f76-4121-a2ed-9e30f0ebd46a` | `d76381db-fe89-446f-9875-ec8dc8b207a8` | 7095 → 7053, 7102 → 7095, 7102 → 7095 |

1. A genuinely ordered and invoiced R1,000 two-line purchase was funded by one verified capture. The inactive original school binding held the Performance line.
2. Restoring the exact verification, organisation, environment and payer allowed a reviewed recovery on the original policy. The recovered grant retained the order position and the original economic and journal references.
3. Substituting another environment and verification left the original case held. The command accepts only the case, operation key, evidence digest and reason.
4. A fully funded line without a policy remained visible to the book reviewer. Provisioning a policy afterward left the original case unresolved.
5. The other R500 line of the mixed invoice received its Reserve grant during original consumption. Both positive lines had immutable outcomes under the same job.
6. An originally held policy expired before recovery. The reviewed disposition retained its policy and sources and issued zero grants.
7. Separate credit, confirmed refund and dispute checks retained the adverse journal entries and denied recovery.
8. A committed revocation preserved the paid grant ID and lifecycle. A fresh review returned `existing_revoked`. Replaying the earlier successful command returned its original receipt.
9. Two authorised reviewer principals contended for one purchased line. They recorded `activated` and `already_granted` with the same grant ID. Changed inputs under a used key were rejected.
10. Independent SQL sessions observed a row lock during deactivation and book advisory locks during competing recovery and revocation. The waiting reviewer observed the committed outcome. Three unsupported isolation levels, revoked authority, a foreign book and the payment consumer were denied.
11. An injected fault after grant insertion and before recovery-receipt persistence rolled back all activation writes. After retry, financial entries, postings, payment events, effects and contributions matched their before-recovery fingerprints. Six operational relation fingerprints matched across the targeted suite.
12. Each full logical restore matched 63 commercial table fingerprints, replayed the five original consumption receipts and two independent review receipts, and preserved grant and lifecycle history.

The reviewed path issued **one paid grant per lane** with zero new payments or financial postings caused by recovery. The targeted fixture issued synthetic payments and financial adjustments to test eligibility. Combined C2.5 fixture reconciliation recorded R4,501.00 gross, R4,000.00 allocated at capture, R500.00 subsequently allocated, R15.50 in fees, R1,984.50 settled, R200.00 refunded and R100.00 disputed. Journal mismatches totalled zero.

## Regression and cleanup

Both lanes passed the original 19 C2.5 scenarios, with eight synthetic grants, twelve consumption receipts, four distinct economic contributions and 40 access decisions before the targeted suite. Both reran 37 preceding commercial groups including L01–L08, 22 C23-R01 waits and 18 unsupported-isolation denials, all 19 payment scenarios and both C2.4 remediation suites with 12 waits and nine isolation denials. The Account Worker passed 14 gates and nine supervisor tests. Website tests passed 30 Node and three Python cases. Arcana private reading, journal and card boundaries passed. Both security advisors returned zero findings after fixture RPC removal. Runtime was PostgreSQL 17.11, GoTrue v2.198.0, PostgREST 16.5 and Supabase CLI 2.122.0.

Teardown removed 12 task containers, four volumes and two networks and released ten fixture ports. The original inventory of 10 containers, 16 volumes and 4 networks matched afterward. Direct and delegated credentials, simulator data and local dumps were removed. Additional infrastructure expenditure was **R0**.

## Limits

The updated candidate is intended for clean installation or upgrade from accepted C2.4. The prior C2.5 candidate and receipts are preserved at their reviewed commit. Missing original policy and irreversible scope changes remain visible unresolved cases. Only the exact original relationship and still-valid pinned policy can recover a paid line. Policies and review evidence are synthetic. Logical restore uses existing cluster roles and excludes publications and subscriptions. Production integration and C2.6 remain separate gates.
