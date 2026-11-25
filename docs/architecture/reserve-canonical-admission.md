# Reserve client admission on the Website #35 ledger

## Decision for review

The dependency is Website #35 at `4f66ec6baea16e5bb40fc25b0b1a813391b84270`. Reserve #59 at `4fed5e5a253ee04dcdcd9d99f2b0844bede637de` supplies the independently accepted operation inventory and denial tests. The change for Website is one forward SQL file, `20261125035248_reserve_canonical_product_admission.sql`.

Website provisions exact confidential OAuth client IDs in `reserve_internal.oauth_clients`. The private M3 predicate reads that registry. The existing Reserve session verifier calls the predicate while binding the verified JWT subject and client to a live user, provider session, undeleted confidential client and current consent. The M3 actor delegates to the verifier. Both the existing M2 settings read and save delegates call the settings actor, which now returns the admitted subject after checking legacy claim agreement.

| Operations | Database enforcement |
| --- | --- |
| Bootstrap and setup list (2) | The #35 session verifier, actor-bound durable bootstrap receipt, tenant lifecycle and list capability. |
| Settings read and save (2) | The settings actor checks claim consistency and live product admission for direct callers and public wrappers. Existing settings capability, wire validation, optimistic revision and immutable audit remain in the same paths. |
| Private themes (5), locations (2), services (2), staff (2), eligibility (2) | The 13 delegates already consult the #35 session verifier and retain their existing tenant, policy and operation-specific capability checks. |
| M1 metadata | Tenant, membership, user, role, role assignment, permission mapping and audit policies require the Reserve-scoped business subject. Only an admitted operator receives rows allowed by their tenant permissions. A direct Account session and sibling product receive empty results. |
| Onboarding and catalogue receipts | Owner-scoped reads, saves, entitlement review and activation reuse the same actor. Catalogue creation checks tenant capabilities and binds the receipt to tenant, actor, key, kind and payload. A stale revision and a changed-payload retry are rejected. |
| Publication and public customer | Account controls the organization/business grant, validity and revocation. Publication eligibility does not confer staff authority. The local public booking transport uses its own transaction-scoped principal and authorization. The canonical migration grants it no privileges. |
| Website, Arcana and Performance | Direct Website profile and Arcana policies and Performance routing retain their own authorities. The Performance role and publication registries serve different contracts from Reserve operator approval. |

Fifteen of the 17 scoped M2 entry points already enforce the #35 product check. The two remaining settings delegates retain tenant protection through #35 RLS and now explicitly verify admission at actor resolution as well. The #59 bulk delegate rewrite and its six executor memberships are unnecessary here. The candidate neither grants nor revokes role membership. Its sole new executor permission allows the settings executor to call the existing subject verifier. The replay compares the complete role-membership catalog on both sides of the transaction. Restricted functions keep their owners and the original public wrappers and data policies stay intact.

A committed withdrawal visible to a new operation denies it, including a settings write following a successful workspace read. An overlapping transaction can complete against its existing snapshot. Retries take a new authorization decision. No global lock or token-expiration grace period is added.

## Dependency-ordered migration manifest

The historical pins are recorded in `.github/staging-review/manifest.json`. The preparer verifies the Website files against the #35 Git blobs and the Arcana file against its accepted hash. It rejects duplicate versions. The synthetic clean-install version for the pre-ledger Account foundation is for local replay only.

| Order | Versions, applied left to right |
| --- | --- |
| Account, RPC restriction, Arcana pilot | `20260903070000` (fixture foundation), `20260903071048`, `20260903072229` (Arcana `ae1c4929`) |
| Reserve tenant core, roles/audit, RLS | `20261117160650`, `20261117160716`, `20261117160729` |
| Settings, bootstrap, themes, locations, services, staff/eligibility | `20261117160741`, `20261117160759`, `20261117160810`, `20261117160831`, `20261117160843`, `20261117160855` |
| Website #35 onboarding, Performance foundation and role, Account decisions and direct-session policies | `20261119075047`, `20261119090000`, `20261119091000`, `20261120024423`, `20261120025136` |
| Combined regression only, from Reserve #59 | `20261121093212`, `20261121100232`, `20261121110943`, `20261122021851`, `20261122024248`, `20261122105114`, `20261123060707`, `20261123064233`, `20261123074920`, `20261124081849`, `20261124091352`, `20261124181708` |
| Website forward candidate | `20261125035248` |

The Website-only rehearsal has 18 versions. The combined regression rehearsal has 30, including the 12 external Reserve migrations needed by the test workloads. The Reserve standalone #59 migration `20261125030438` is superseded on this ledger. A future adoption of the M3 scheduling tables must retain the Website-owned actor and predicate when reconciling that new forward migration. Reinstalling the historical M3 deny-all placeholder after this file would disable valid clients.

## Rehearsal and return to #58

The CI jobs exercise a populated forward upgrade, clean combined install, and Website disconnection on the Website-only ledger. The test patch applies exclusively to a checkout of the pinned #59 fixtures. It replaces their substitute approvals with real registration rows, uses the installed Account publish adapter, and expects HTTP 401 when #35 withdraws the Reserve identity on consent revocation. The localhost-only publication reader receives a fixture RLS policy for decisions on its explicitly published sample. No publication transport or fixture policy is part of the migration.

The Performance check evaluates the installed hook using a real OAuth session and executes the resulting claims under the dedicated database role. The Auth hook remains disabled. The production decision about routing Performance traffic is separate.

1. Record independent acceptance of the exact Website candidate SHA and its CI evidence.
2. In Reserve #58, pin that accepted SHA. Materialize the complete #35 baseline, add the 12 external regression migrations and apply the Website candidate last, each once. Omit the superseded #59 SQL. Adapt the fixtures to use the canonical registry and Account decisions.
3. Rerun the populated matrix, clean install, customer and operator journeys, workspace and disconnection browsers, and all affected CI jobs. Submit the resulting #58 SHA for the M6.2 resumption decision.

Until that review, the Website candidate is a local development baseline. Rehearsal rollback discards the disposable database. A future shared rollout needs a separate approved plan and a forward repair that preserves fail-closed admission.
