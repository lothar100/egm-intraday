# Reconcile synthetic account equity without mistaking deposits for gains

Run the local Release DLL:

```sh
dotnet "$dll" account-equity-rehearsal fixtures/synthetic-account-equity-v1.json
```

This separate offline command checks a synthetic accounting bridge. It folds declared accounting components and checks them against independent fixture claims. It does not calculate cost basis or P&L from fills, verify a real account or currency, issue a risk decision, recommend reserves, make transfers, or change any existing paper cash report. The projected number never becomes account authority. `SYN` is a fictional unit; amounts use integer minor units called cents.

## Arithmetic

The fixture begins flat and unmarked, with opening equity supplied separately from any checkpoint claim. Sequence numbers are contiguous from 1, and event IDs are unique. The event row always contains `sequence`, `id`, `kind`, `amountCents` and `unrealizedAfterCents`. These are distinct event types:

- `mark`: replace the current unrealized level with `unrealizedAfterCents`. The amount field is null.
- `tradePnl`: book the signed **already net** realized delta in `amountCents` and replace the unrealized level in the same event. Both fields are required. Do not subtract trading fees again.
- `deposit`, `withdrawal`, `otherIncome`, `accountCharge`: use a positive magnitude in `amountCents` and null in the mark field. The charge is a **separate non-trade charge**, not a second entry for a cost already included in net realized P&L. No trade-cost add-on, reserve, or transfer-operation event is accepted.

At every prefix, projected equity = opening equity + deposits − withdrawals + realized net trading P&L + current unrealized mark + other income − account charges. The fixture's mark moves from 0 to +150. Closing realizes +120 and resets the mark to zero; the projection becomes 10,120, not 10,270. Depositing 5,000 and withdrawing 2,000 change the projection by net 3,000 without changing trading gain. By the final checkpoint, the projection is 13,128, realized trading net is 80, and the remaining mark is +25 cents. The report also shows the purely descriptive level obtained by subtracting cumulative net external flows from the projection. This is not a return calculation, flow-adjusted high-water methodology, reserve threshold, or policy.

## Evidence and historical gaps

Each separately asserted checkpoint has a unique claim ID, `afterSequence`, the exact `synthetic-flat-opening-cents-v1` basis, and `observedEquityCents`. Prefix 0 means before the first event. A checkpoint never seeds or changes arithmetic. A missing checkpoint has null observed equity and residual, not zero. Distinct agreeing claims are retained and can establish one observed value. If they disagree the report retains all claims but chooses none; observed and residual are null. With one unambiguous observation, the signed residual is **observed minus projected**. Any nonzero value is a mismatch; no reconciliation tolerance is inferred.

Every prefix reports its own checkpoint status as well as whether all prefixes through it verified. Any earlier gap, conflict or mismatch keeps the overall result `unreconciled` even if the final observation matches. The report includes the first missing/conflicting index and the first nonzero residual's index. Missing claims and inconsistent observations are reviewable evidence; malformed data is rejected with no partial report.

Input is a single strict JSON object bounded to 64 KiB, with at most 128 events and 256 claims. All cents are canonical base-10 strings: at most 32 ASCII digits per input amount, optional minus for signed fields, no exponent, decimal point, plus, whitespace, leading zeros or negative zero. Calculations use unrounded arbitrary-precision integer cents; derived output can be wider than an individual input amount. Fixture SHA-256 identifies the exact input bytes, not the truth or source of their claims. The offline suite tests later matches after earlier gaps and differences, a changed-flow run with identical trading P&L, large sums, strict parsing and unchanged legacy routing.
