# Local catalogue and order acceptance

C2.2 is an additive migration over the exact 19-entry C2.1 fixture at `bdad69b50c4961d79c7d8121925d1270025870d4`. Reconstruct the 16 canonical sources and local bootstrap with the accepted preparation workflow, then append the two reviewed commercial migrations in version order. Check SHA-256 against the accepted manifest before starting. On Windows, use the Git blob bytes for SQL when a checkout translates line endings. The migration creates an empty private catalogue.

## Catalogue and order contract

The database owner provisions synthetic catalogue records offline. The stable offer code belongs to a supplier, product and plan. Each immutable numbered revision records one capability, price, terms, cadence, beneficiary type, inclusive tax fixture and half-open effective window. Schedule adjacent finite windows when a price will change. Overlapping windows for a plan are rejected. Visibility follows the effective release history. Retirement permanently closes an offer. The monthly and annual labels describe commercial terms only. This milestone generates no renewal dates.

Use `commercial_available_prices(p_account,p_beneficiary)` with a direct billing session to discover eligible revisions. A personal account can order for its durable owner or an active verified dependent. An organisational order names the exact active C2.1 environment bound to that payer and product. A shared coach is not a billing target. The commercial registry supports Reserve, Performance and Arcana product identifiers.

Owners and active managers submit the account, operation UUID, supplier, currency and an ordered array of one to twenty lines to `commercial_place_order`. Each line contains a price revision UUID, beneficiary UUID, integer quantity (1–1,000) and optionally one promotion UUID. Use lowercase canonical UUID strings. The ordered line sequence is meaningful. Field order inside a JSON object is immaterial. Prices, discounts, tax rates, totals and payment status come from the database.

A submitted draft becomes a committed payable or no-charge order in one transaction. The same account, key and canonical request recover the same receipt after response loss, including after retirement. A different payload conflicts. The caller must still hold live ordering authority on retry. Direct billing viewers may read existing account orders through `commercial_order_receipt`. There is no editable saved cart or buyer catalogue administration.

All amounts are ZAR cents. For each line, multiply quantity by unit price, round the discount to the nearest cent with half ties up, subtract it, then extract the included synthetic tax from that total with the same rounding rule. The remainder is net. Sum line amounts to obtain basket totals. The gross basket cap is 1,000,000,000,000 cents. A promotion is fixed to one payer and price revision, valid in a finite window, and redeemable on one committed line. The recorded amounts preserve full consideration without a processing surcharge. The rule `synthetic_inclusive_v1` supplies a test rate and has no approved VAT interpretation.

## Reproduce

Use two dedicated empty projects with loopback-only Docker bindings and genuine Auth/PostgREST. The accepted private Worker, driver and source pins are required for the cross-product runtime evidence. The integration program checks the local project, Kong port, Docker endpoint and absence of a linked project before creating synthetic users.

| Lane | Project | Gateway | Initial ledger |
|---|---|---|---|
| Upgrade | `veni_c22_upgrade` | `127.0.0.1:58521` | 19 accepted entries |
| Clean | `veni_c22_clean` | `127.0.0.1:58621` | 19 accepted entries plus C2.2 |

Run the accepted Account Worker regression on the clean candidate and allow its cleanup to finish. Run the commands below from the candidate checkout against fresh fixtures. Use the pinned Reserve checkout and dependencies described in the C2.1 integration runbook. Allow the genuine session freshness check to run for five minutes.

```text
node tests/integration/commercial-authority.mjs <upgrade-fixture> <reserve-checkout> upgrade c22
node tests/integration/commercial-authority.mjs <clean-fixture> <reserve-checkout> clean c22
```

The upgrade lane applies C2.2 after provisioning genuine sessions, personal and organisational billing accounts, manager authority and history. Each lane exercises order and authority tests together. Run `commercial-orders-check.sql` with `psql -X -v ON_ERROR_STOP=1` on each populated local database. Dump one complete database and restore into a separate empty database on the disposable cluster. Compare the 20 migration versions/names and ordered row counts/content hashes for all 11 billing and nine catalogue/order tables. Run the same SQL checks on the restore, verify a detached buyer's orders, then remove the temporary archive, restore database and both dedicated project stacks.

Synthetic supplier, prices, offers, promotions and tax settings exist only in fixtures. Any future real catalogue release requires approved supplier, prices, tax, terms and operational release controls. Payment, invoicing, fulfilment, recurring billing, Reserve appointment payments and entitlements remain outside C2.2.
