# Reconcile a finite synthetic paper campaign

This read-only command reconciles **projected book cash** over independently
verified synthetic paper sessions that each start flat. It keeps authored
deposits and withdrawals separate from native, fee-net fill economics.
It does not establish actual balances, successful transfers, chronological
account continuity, performance in a live market, or authority to trade.

## Run the two-date example

From a trusted x86-64 Linux checkout with procfs and a local .NET 10 SDK,
copy the checked-in synthetic inputs to new scratch and generate the two
complete native ledgers. Their exact retained pins are in the separately
pinned `child-pins.json`; do not replace a saved pin to make a mismatch pass.

```sh
scratch=$(mktemp -d)
cp -R fixtures/synthetic-campaign-v1/. "$scratch/"
for day in day-one day-two; do
  dotnet run --project src/Egm.Replay -- paper "$scratch/$day/quotes.jsonl" \
    --scenario "$scratch/$day/scenario.json" --max-quote-age-ms 250 \
    > "$scratch/$day/ledger.jsonl"
done
dotnet run --project src/Egm.Replay -- synthetic-paper-campaign \
  "$scratch/campaign-plan.json" 0adc94ca6b277d7dbbfcd5a993430030e520be7b685d09cc5c2d9fe8593707a8 \
  "$scratch/external-flows.json" 737bd163db8abca12c0dde11f6d0a051ef53a88d0e706d4aad13399e08d31e4a \
  "$scratch/book-observations.json" eb71c185e65ff10b485f49c4de6d237222605ec5dd1064d2ebc4e8f5f91b5568 \
  "$scratch/child-pins.json" d0de117ff6356ed98b75e3e03a7a44fcd2f381ce04c0197a3b263b172a0e052e \
  "$scratch"
```

Opening projected book cash is 100. The first day has a 500 contribution
and +6 verified simulated trading net, so the end projection is 606. The
second day has a 50 withdrawal and −2 simulated net, so it ends at 554.
The cumulative net contributions are 450, and trading net is **4**, not
454. The separately authored opening and end observations match in the
example; that is not confirmation of any real account or flow.

## Inputs and evidence

- The [campaign plan](../fixtures/synthetic-campaign-v1/campaign-plan.json)
  declares the opening amount, fictional quote units and two to eight
  distinct ordered UTC dates and session IDs. It binds the separate flow
  tape, checkpoint tape and independently retained child inventory hashes.
  Supply all four expected document pins independently. Each child's four
  expected pins must match both the campaign declaration and child inventory.
  Each child accounting plan also binds its exact quote, scenario and
  ledger pins. No amount is taken from a supplied cost-basis report.
- Day files use distinct canonical relative paths below the explicitly
  trusted root. Absolute child paths, empty/dot/traversal components,
  aliases, symlinks, special files and multiply linked files are refused.
  The new reader never walks directories or globs. Control documents have
  fixed byte ceilings (24 KiB plan, 32 KiB flows, 12 KiB checkpoints and
  16 KiB child pins). Each child inherits the same FIFO capture bounds
  (8 KiB plan, 1 MiB quote tape, 1 MiB scenario and 8 MiB ledger; eight
  children comprise an aggregate ceiling below 81 MiB). Quotes must decode
  to at least one exact native record on the child's declared date.
- Every native child reruns the existing [FIFO ledger verifier](synthetic-paper-cost-basis.md)
  from one immutable capture, with its own predeclared fee convention.
  The actual retained ledger must match the complete native replay byte for
  byte. A malformed or forged child refuses the **whole** report, including
  any earlier valid rows, even if an earlier ending already had withheld
  the combined calculation. File hashes bind expected bytes, not source
  authenticity, actual account structure or independent observers.
- The [flow tape](../fixtures/synthetic-campaign-v1/external-flows.json)
  has exactly one group for each ordered date, even for known zero flow
  (`events: []`). Flow IDs are unique; amounts are positive exact
  decimal strings and their declared deposit/withdrawal kind sets the
  sign. Groups are assigned before that day's session in the book model.
  There is no inferred intraday ordering, transfer execution or solvency.
- The [observations](../fixtures/synthetic-campaign-v1/book-observations.json)
  are compared at opening **before** flows or after one entire session
  and its date's flows. An observation is either present once or absent.
  Nulls, duplicates, out-of-order or foreign observations are invalid.
  Authored amounts use exact canonical fixed point; arithmetic uses
  scaled integers so the resulting totals and residuals are never forced
  back into floating point or into the input decimal's range.

## Read the report

One JSON line distinguishes observed book cash, projected book cash and
their signed difference (`observed minus projected`). Missing or
mismatched checkpoints leave independently computable arithmetic visible,
but verification is sticky: a later checkpoint match does not erase the
first unresolved comparison. Opening book cash comes from the plan, not
from the opening observation.

Any held unit **or working order** at a native ending prevents linking that
ending to the campaign projection. This includes zero held with a
cancel-pending buy. Starting at that row, combined book cash and complete
native net stay null; a later independently flat run has its own verified
standalone result, not a new opening or a carry resolution. Authored flow
totals and any observation still appear, but the observation's difference is
null because there is nothing proven to compare it to. Missing-observation,
mismatch and unresolved-exposure positions are separately reported.

The evidence is limited to net simulated fills and contributions at fixed
endpoints. It does not calculate equity, returns, drawdown, intraday value,
reserves, FX, fees outside the modeled fill fee or capacity to spend.
