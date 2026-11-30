# C31-R01 adverse provider evidence

**Local acceptance passed on 30 November 2026. Independent re-review is pending.** The clean install and populated upgrade each passed all 12 targeted scenarios using a private injected provider and genuine disposable PostgreSQL, Auth and PostgREST.

The reviewed parent is `44795d71c09540b43231016fed704e02629a1f50` on draft PR #54. This correction adds entry 25 after the reviewed C3.1 migration. The original 23 C2 inputs, entry 24 and the previous C3.1 evidence retain their original bytes. [Complete manifest](migrations.sha256) · [Original acceptance](../commercial-c31/ACCEPTANCE.md)

| Migration integrity | SHA-256 |
|---|---|
| Frozen C2 manifest, entries 1–23 | `96165a0ed1c8f8de2511c481d9c2a45cc3299a92ff60e2ed68febe3d71c92531` |
| Reviewed C3.1 migration, entry 24 | `29842caa17eda511a1dd02a7db47fcf9f9dd3438941dea503e0398713594a6ff` |
| Reviewed C3.1 manifest, entries 1–24 | `a7c8313c7be0b3e200377124af8e86623131395b99c0d00ce27defb71aca8346` |
| Additive adverse-observation migration, entry 25 | `24df4c8a637dd62be38c41fea4914820dd7a9dcbfc03578c7f8ca53a1f16462e` |
| Corrected manifest, entries 1–25 | `b33cc3b290e677bf9f7782c5271916348caf66f888b627ec18af337055f1a193` |

## Payment and entitlement behaviour

An independently retrieved reversal creates an immutable, book-scoped review case, including the lookup reference, reported fields, response digest, protocol, verifier and database observation time. A separate immutable association identifies the exact original financial effect once all identity and monetary fields agree. If collection arrives after reversal, the collection transaction performs the same comparison. The billing account alone cannot establish a match.

An exact association holds only a paid grant funded by that collection for the original invoice. New activation, reviewed recovery and current access decisions use the same READ COMMITTED book lock. Replaying an original activation command returns its historical receipt. A fresh access decision evaluates the hold. Later success can acknowledge a notice while the adverse case remains open. The private reviewer query exposes matched and unresolved cases independently of webhook delivery.

## Targeted scenarios

| # | Executed assertion | Receipt field |
|---|---|---|
| 1 | A matched polling-only reversal withheld the first grant for a funded line. | `before_activation_and_review` |
| 2 | A currently eligible paid grant became ineligible immediately after the adverse write committed. | `active_paid_source_held` |
| 3 | Authoritative polling covered already collected references. The targeted book received zero webhooks. | `independent_sources` |
| 4 | Duplicate reversal returned the same case. Subsequent success retained the hold. A complete reversal received before collection matched only when the exact effect arrived. | `active_paid_source_held`, `reversal_before_collection` |
| 5 | Wrong transaction, integration, test domain, reference, amount, currency and payer stayed unassigned. | `unattributed_mismatches` |
| 6 | Missing payer or transaction and malformed minor units produced durable, reviewable cases without a collection link. | `unattributed_mismatches`, `restored_review_and_replay` |
| 7 | A different paid source and an independently authorised manual source remained eligible for the same school. | `independent_sources` |
| 8 | Revocation of either verifier or finance authority denied recording. Application, wrong-duty and foreign-book access failed closed. Both unsupported isolation modes were denied. | `authority_and_isolation` |
| 9 | A separate observer identified backend blocking pairs against initial activation, reviewed activation after original scope restoration, and a live product decision. | `observed_dependencies`, `review_with_restored_scope` |
| 10 | An exception after match insertion rolled back both the case and match. The previously active grant remained eligible. | `rollback` |
| 11 | Repeated success and reversal preserved the original collection, effect, journal, postings, grant and activation receipts. Immutable-history mutation attempts were denied. | `active_paid_source_held`, `financial_conservation` |
| 12 | A fresh logical restore recovered all cases and matches, held only the affected paid source and replayed the original receipts with identical commercial fingerprints. | `restored_review_and_replay` |

[Empty-volume receipts](evidence/clean.json) · [Populated-upgrade receipts](evidence/upgrade.json) · [Prior regressions and historical replay](evidence/regressions.json)

## Executed results

| Independent run | Empty-volume install | Populated upgrade |
|---|---:|---:|
| Installed migration entries | 25 | 25 |
| Open adverse cases after restore | 14 | 14 |
| Exact financial matches / unresolved cases | 4 / 10 | 4 / 10 |
| Webhooks delivered to the adverse fixture | 0 | 0 |
| Observed adverse-recording lock dependencies | 3 | 3 |
| Independently eligible sources after the affected paid source was held | 2 | 2 |
| Adverse-fixture journal debits / credits, ZAR minor units | 600,000 / 600,000 | 600,000 / 600,000 |
| Commercial tables fingerprinted on restore / changed by replay | 78 / 0 | 78 / 0 |

In each lane the existing offline provider suite retained six events and six financial effects. Gross collection was 299,999 minor units, of which 150,000 was allocated and 149,999 remained unapplied. Journal debits and credits were each 679,999. The suite observed six additional lock dependencies. Adverse recording added zero financial postings.

PostgreSQL 17.11, GoTrue 2.198.0, PostgREST 16.5 and Supabase CLI 2.122.0 supported both runs. The cold install repeated the 37 commercial regression groups, the simulator, entitlement and activation-recovery suites, and genuine product session tests. The Account Worker passed 14 gates, its supervisor passed nine tests, and the Website passed 30 Node and three Python tests. The offline adapter passed 65 negative contract vectors with zero socket calls. The provider schema audit covered 15 private tables, 20 fixed-search-path definer functions and nine role profiles.

The 24-to-25 upgrade preserved the row fingerprints of all 76 existing commercial tables. The populated lane included provider collections and receipts created by the reviewed parent before the correction. During the first upgrade-lane test run an open synthetic SQLite handle prevented Windows directory cleanup. The test now closes the handle explicitly. A fresh fixture passed the entire suite and the earlier temporary store was removed.

The historical 17-entry Account fixture advanced through eight migrations to entry 25 and preserved all 82 operational table fingerprints. The Arcana owner could read all four private records. An unrelated direct user and a same-person delegated session could each read zero. [Historical replay](evidence/regressions.json)

Guarded teardown restored the original Docker inventory of 10 containers, 16 volumes and four networks. The fixture ports were released and six private synthetic seed files were removed. All provider responses were generated locally. Additional infrastructure expenditure was **R0**. [Cleanup receipt](evidence/cleanup.json)

## Limits

The synthetic policy keeps cases open. Adjudication, releasing a hold, refund or chargeback accounting, and provider settlement require separate authority and policy. The verifier and privileged operating system/database administrators remain trusted. Malformed API envelopes cannot establish a provider observation. Incomplete fields in an independently retrieved reversal remain available for review through their redacted projection and digest.

Existing installations of the reviewed candidate contain no reliable historical record of reversals that it only returned in memory. The migration starts both adverse tables empty. An authorised new polling sweep is required to obtain current evidence. Paging is caller-driven and has no background scheduling guarantee.

Recovery used new databases on the same disposable cluster with existing roles and extensions. The provider was a local injected peer with fake credentials. External Paystack behaviour and production recovery remain unverified. [Runbook](RUNBOOK.md) · [Guarded cleanup and cost](evidence/cleanup.json)
