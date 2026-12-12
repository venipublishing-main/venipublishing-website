# S01 diagnostic continuation

This change implements the owner's revised test plan on top of credential-entry review commit `94787f0827836300389c536868d36c6a51f2531a`. It does not admit checkouts. The original A remains interrupted, with one initialization reserved, zero verification requests and no provider outcome. Its four lookup slots are retired. Abandonment is deferred.

| Named case | Prerequisite | Expected verified result | Maximum calls |
| --- | --- | --- | --- |
| SUCCESS | Reviewed and released successor | success | One initialization and four same-reference lookups |
| DECLINE | SUCCESS has verified success | failed | One initialization and four same-reference lookups |

The successor can reserve at most two initializations and eight lookups. A new reference to the original A invoice is ineligible. The two distinct remaining invoice identities are taken in order from the approved S01 proposal. A payer, invoice, binding, amount or reference discrepancy stops the experiment.

## Private state and restoration

The approved merchant-to-book pairing and local credential custody remain unchanged. The launcher checks the stopped predecessor, seal bytes and SQLite control, the absence of any attempt files, the signed-off local pairing and the operator's fixture verification record. The custodian checks live historical claims, financial fingerprints, exact expired checkout identities, the logical archive and all 25 source inputs. If any evidence is unavailable or contradictory, preparation stops.

Run `python -IB scripts/provider_sandbox/prepare_s01.py` for read-only inspection. The `--restore` option restores the verified pre-admission archive into a separate database with matching cluster roles. It checks the original three invoice identities, R30 receivable, protected commercial tables, zero checkout references and the scoped SQL dispatcher. It may install the approved synthetic registry and local read-only checkout view in the successor. It does not issue invoices, post to the journal or admit references. The restore uses a one-time private target file. Never delete it or reinitialise a failed registration to try again. Inspect partial restore failures separately.

The fixed S01 authority directory is a sibling of the run directories and separate from the PostgreSQL archive. An exclusive directory creation registers exactly one successor. The private mandate binds the plan, build, book, custody binding, source seal, fixture identity, destination and two invoices. Its digest must match the owner's approval, manifest and experiment database. A per-experiment Windows lock serialises preparation and commands. SQLite commits the immutable run binding, retired A and current reservations outside the restorable run. A restore cannot create another budget. A crash with a reserved outstanding operation stops for review. A missing authority database, receipt rollback or altered mandate fails closed. The fixed workstation root requires the continuation even if the authority directory is missing. Ordinary baseline behaviour is tested separately.

This is a trusted single-workstation boundary. Keep the authority directory on verified encrypted storage with its existing owner-only custody; do not copy or restore that directory alongside run data. Administrators can roll back the entire workstation. No offline software can provide an anti-rollback guarantee against that action. The logical restore uses roles from the same disposable cluster. It establishes no independent cluster disaster-recovery claim.

## After independent review only

At workstation readiness, use the accepted checkout admission interface for the two approved invoice identities in their approved order. Leave the first invoice unadmitted. Use fresh references and dedicated idempotency keys. Verify the returned rows locally. The window must end before both references expire and within one hour. Keep both references, their payer, all digests and owner approval files private.

Use the existing standard-key manifest and approval formats, each extended with the `continuation` digest of the private mandate. Include exactly two claims and pin the exact build, disposable database port, run and book. First use `readiness_only`, `preflight` and `prepare`. Only an explicit owner release enables `initialize SUCCESS`, `verify SUCCESS`, `initialize DECLINE` and `verify DECLINE`. Old case labels are denied. The database scope check on initialization verifies both exact admitted invoice rows and their expiries. Never mark an interrupted case complete. The usual stop, seal, masked entry, restricted transport and evidence boundaries remain in force.

## Offline review

Run the continuation, standard exception and restricted readiness suites under `tests/integration/provider-sandbox-*.py` with the isolated Windows interpreter. The continuation tests use synthetic fixtures and an injected transport. They exercise the positive sequence, full budgets, competing processes, durable stops, credential cancellation, recovery, invoice scope checks and tamper detection. Results for the review are in `evidence/continuation-tests.json`. No external provider verification is claimed.
