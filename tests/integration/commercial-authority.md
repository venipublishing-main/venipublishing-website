# Commercial billing authority fixture

Use two dedicated local Docker projects with empty volumes, loopback-only ports and genuine Supabase Auth/PostgREST. Reconstruct the reviewed Account ledger from its pinned Git blobs before applying commercial migrations. Website main alone does not contain the full historical ledger.

| Fixture | Project | Gateway | Initial entries |
|---|---|---|---|
| Populated upgrade | `veni_c21r_upgrade` | `127.0.0.1:58321` | 16 canonical, one local bootstrap, original billing migration |
| Clean installation | `veni_c21r_clean` | `127.0.0.1:58421` | Same 18 plus the verified-transfer migration |

Use PostgreSQL 17, GoTrue v2.198.0 and the existing Account token hook. The pinned Reserve checkout `756e25a8919eae41964ece4e836388fa0dbd3a8a` supplies the OAuth PKCE helper and Supabase CLI 2.122.0. Install the frozen lockfile with Node 24 and the declared pnpm version. Run the accepted supervised Account browser/Worker regressions on the clean 19-entry fixture before adding billing test data.

```text
node tests/integration/commercial-authority.mjs <upgrade-fixture> <reserve-checkout> upgrade
node tests/integration/commercial-authority.mjs <clean-fixture> <reserve-checkout> clean
```

The upgrade creates synthetic accounts, a manager grant, a billing reference, audit history and genuine direct and delegated sessions before applying the follow-up migration. The suite lets a genuine password authentication age past five minutes and signs in again to exercise the freshness check. Allow several minutes. Destroy only the dedicated fixture projects and their volumes after testing.

## Organisational transfer

1. An independent offline verifier checks evidence of the organisation’s mandate and the intended recipient. Its attestation binds the exact account and commercial organisation, current revision, outgoing and incoming durable parties, receiving login, purpose, distinct reviewer, evidence digest and expiry. The database records the originating SQL principal and time. The private, no-login verifier role has column-limited insertion privileges. The migration assigns no application principal to this role. Only synthetic attestation is exercised locally.
2. The current owner uses a recent direct session to call `commercial_propose_transfer`. The account lock serializes competing proposals. An identical pending request returns its existing proposal ID. A pending proposal carries no read, write or product permissions. An operator can convey its ID to the recipient out of band.
3. The recipient signs in directly and calls `commercial_resolve_transfer` with the exact account, proposal ID and `accept` or `reject`. The outgoing owner can `cancel`. Either named party can request `expire` when the database deadline has passed. At resolution the database rechecks the mandate, parties, live identity, freshness, owner, revision and expiry under the account lock. An invalidated proposal yields a terminal outcome. A later proposal can record an expired, stale or unavailable predecessor and claim the slot atomically.
4. Successful acceptance replaces the owner, removes a redundant recipient grant, advances the account revision and records the authority event and immutable outcome in one transaction. After a lost response the same fresh recipient may repeat `accept` for the same account and proposal to retrieve the original receipt. The recorded outcome, revision and timestamp identify the completed operation. Old mandate IDs cannot start a second transfer. Personal accounts retain fixed ownership.

Mandates, proposals and terminal outcomes are append-only. Join them on mandate ID to recover both parties, the evidence digest and verifier, the proposal time, the acting party, the terminal outcome and its time. An expired proposal cannot be accepted even before an interaction records its terminal outcome. Billing manager/viewer assignment and revocation continue through the existing authority RPC. It rejects `transfer`.

## Recovery and production gate

The private recovery command can open a proposal only for an organisational owner whose login link has already detached. It requires an independently recorded `detached_recovery` mandate for that account, exact recipient login and revision. The recipient must still personally accept through a recent direct session. Supplying a UUID alone cannot reset ownership.

**Production recovery for a linked owner is closed.** Banned, suspended, absent and otherwise unreachable linked owners retain their commercial ownership. The detached-only predicate is enforced at proposal and acceptance. Billing operators must not unlink an identity, delete a user or bypass the mandate to make a case eligible. Production rollout of any recovery service requires separate approval of organisational verification, verifier enrolment and separation of duties, evidence custody and retention, disputed claims, notification and audit. No production verifier credentials, recovery service, invitation UI or email delivery are provisioned here.

## Product isolation

The private sponsorship view remains scoped to a verified environment and active operational membership/role. The two-school test binds both schools independently to different payers, suspends membership in A and removes a role in B, checks the other school each time, and compares actual operational rows across transfer. An organisational transfer grants billing responsibility only. The existing Auth hook, product access policies, personal beneficiaries and entitlement issuance are outside the migration’s changes.
