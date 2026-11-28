# Inspect a multi-instrument synthetic opening

This read-only replay command measures **held plus gross working-leaves notional at the fixture marks** for an explicitly complete fictional, whole-unit, long-only account cut with two through eight instruments. It is not peak long quantity, buying power, an executable price, a worst fill cost or maximum loss. It does not accept proposed orders, choose sizes, compare caps, reserve capacity or authorize action.

Run the selected local Release with four paths and their **independently kept** exact SHA-256 pins:

```sh
dotnet "$release/Egm.Replay.dll" portfolio-exposure-preflight \
  "$roster" "$saved_roster_sha" \
  "$truth" "$saved_truth_sha" \
  "$detail" "$saved_detail_sha" \
  "$marks" "$saved_marks_sha"
```

The [teaching roster](../fixtures/synthetic-portfolio-roster-v1.json), [account truth](../fixtures/synthetic-portfolio-truth-v1.json), [order detail](../fixtures/synthetic-portfolio-detail-v1.json), and [marks](../fixtures/synthetic-portfolio-marks-v1.json) constitute the runnable example. Use known local copies. Do not infer a trusted pin by hashing an artifact received from an unknown source and then accepting its claims. Pins bind bytes to evidence selected by the caller; they authenticate neither a market nor the completeness of any real account. Distinct declared observers are a fixture requirement, not proof that externally supplied records are independent. Each document has a strict v1 schema and a 256 KiB byte ceiling. An invalid document or pin produces no partial stdout.

## How the cut is joined

- The expected roster fixes symbol spelling, expected mark source and symbol-specific mark identity, exact positive multiplier when known, distinct account/detail observer identifiers (a change in case is not a second observer), and explicit age limits for account, scale and market evidence. Documents and each mark receipt name the same account, epoch, cursor, common evaluation cut, fictional `SYN` currency and `synthetic-utc-ticks-v1` clock domain. Per-instrument scale and mark receipts have their own source and receive times. Receipt after cut, source after receipt, and stale source or receipt are distinct evidence failures. Threshold equality is allowed. Timestamps finer than 100 ns are rejected rather than truncated. Different currency or domain is not converted or assumed equivalent.
- Account truth independently states reconciled holdings and the exact set of executable working version IDs, sides and leaves for each expected instrument. The separate detail must conserve those held quantities by strategy owner plus named manual attribution, and each positive-leaves version must agree exactly with the truth set. The original single-symbol logic validates filled/canceled/leaves quantities, order ownership, lifecycle and replacement chains per instrument. Within each validation phase this report checks versions by ordinal ID, so equivalent order permutations yield the same failure reason. All detail version IDs, **including terminal IDs**, are also unique account-wide. A successor cannot borrow a different instrument's predecessor, and sell leaves for one instrument cannot borrow another's held units.
- The marked exposure is `held × mark × multiplier`, with the same mark basis applied separately to outstanding buy and sell leaves. A pending cancel does not release leaves; an old replace-pending version and indeterminate successor may both still execute. Already-filled quantities are accounted for by the reconciled holdings, not added to leaves. Portfolio gross working-leaves notional sums both sides of each symbol before adding held notional; signed working-leaves notional is a separate audit amount, never an offset to gross. The arithmetic uses exact integer minor units and serializes monetary values as decimal strings.
- Missing, duplicate, foreign or incoherent account evidence cannot produce a value. An expected instrument with missing price cannot contribute an inferred zero unless complete fresh account/detail evidence independently establishes zero held and no executable leaves and the scale is valid. An absent mark and an explicitly null mark price are visible as different statuses. An ambiguous pair, wrong identity or stale mark is not discarded to choose a convenient value. If any expected row is not valued, the account-level totals are **null**, even if another instrument's individually scoped report is known.

For the fixture, A holds 7 and has 5 possible buy and 4 possible sell units at a mark of 25. B holds 4 and has 3 possible buys and 3 possible sells at a mark of 100 with multiplier 2. The report is 975 held, 1,425 gross working leaves (725 buys + 700 sells), 25 signed working leaves, and 2,400 held plus gross working leaves. No price forecast, fee, settlement, cash, margin, trade execution or correlation adjustment is implied. This does not replace the existing single-instrument reservation, ledger, or continuity commands.

The native offline test verifies all four pins, roster boundaries, source and receipt cut boundaries down to one 100 ns tick, mark identity, order/attribution mismatches, no portfolio roll-up when one member is unknown, exact true zero, and wide arithmetic beyond 64-bit minor units. No actual positions, external feed, account or desktop were used.

For a separate report using historical native quote tapes and a caller-pinned hypothetical batch, see the [synthetic scenario cap review](portfolio-scenario-cap-review.md). It does not turn this opening report into a cap or authorization.
