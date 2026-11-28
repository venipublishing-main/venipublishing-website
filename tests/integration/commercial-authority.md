# Commercial billing authority fixture

Run against two disposable, unlinked Supabase projects on local Docker. The shared Account baseline has 16 canonical migrations plus the local bootstrap. The Website main tree alone does not contain this assembled ledger. Use the reviewed Account release preparation script and manifest to materialize it; preserve the original files. The new migration is `20261128035823_commercial_billing_authority.sql`.

| Fixture | Project | Loopback gateway | Initial ledger |
|---|---|---|---|
| Populated upgrade | `veni_c21_upgrade` | `127.0.0.1:58121` | 17 baseline entries |
| Clean installation | `veni_c21_clean` | `127.0.0.1:58221` | Baseline plus the new migration, 18 entries |

Use fresh empty volumes and the accepted disposable Account configuration with PostgreSQL 17, GoTrue v2.198.0 and the existing Account token hook. Bind published ports to loopback. The reviewed Reserve checkout `756e25a8919eae41964ece4e836388fa0dbd3a8a` supplies the PKCE helper and Supabase CLI 2.122.0. Install its frozen lockfile with Node 24 and the package manager declared there. A trusted operator runs setup SQL inside the named local container. The script creates synthetic users, private fixtures and test registrations. Destroy each project and its volumes after use.

```text
node tests/integration/commercial-authority.mjs <upgrade-fixture> <reserve-checkout> upgrade
node tests/integration/commercial-authority.mjs <clean-fixture> <reserve-checkout> clean
```

The upgrade test establishes real direct and delegated sessions before applying the migration. It compares the held session IDs and hook definition afterward. The clean test starts from the fully installed ledger. Run the existing supervised browser/Worker regression suite on the clean fixture before the billing tests. Its migration manifest and count must include the new file, and its loopback guard must match the fresh fixture. The reviewed Worker bundle and its checks stay pinned.

## Review surface

- A billing account has exactly one durable owner and one customer. An organisation has one primary account. Auth deletion clears a login link. The customer, account, grants and history retain their commercial identifiers.
- Four authenticated RPCs support idempotent personal creation, scoped reads, bounded reference updates and authority changes. Owners manage grants. Managers can update the billing reference. Viewers can read. A direct verified live Account session is required for every RPC. Role changes additionally require a recent signed authentication method and the expected account revision.
- Ownership transfers and grant changes serialize on the same account row. Events and state commit in the same transaction. Transfers remove the incoming owner's redundant grant and the outgoing owner's implicit authority. The personal account owner is fixed.
- A trusted offline operator records the verified organisation and mandate, and provisions the initial owner. Recovery requires a detached organisational owner, fresh verification evidence and the expected revision. Production evidence collection, invitations and staff tooling are outside this change.
- Exact Reserve business and Performance organisation bindings support independently authorised members. The internal sponsorship view records commercial scope. Existing product evaluators continue to enforce operational permissions. Dependent beneficiary associations carry no guardian permissions.
- The private schema has RLS, explicit privileges and an executor with no login. The exposed functions fix their search paths. The authority history and supplier revisions reject updates, deletion and truncation. The migration seeds no supplier, price, account or entitlement.
