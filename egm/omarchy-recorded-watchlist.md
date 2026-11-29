# Inspect two recorded symbols at one Watchlist cut

This separate Explorer view shows the recorded bid, ask and spread available
for each of two synthetic instruments by one selected local receipt cut.
A blocked, stale, or unobserved symbol has no prices. One symbol's failure
does not erase or refresh the other's observations. The view is historical
and read-only, with no market connection, account state or trading controls.

## Build the four exact native witnesses

Run this only from a trusted local source and offline build:

```sh
evidence="$HOME/egm-recorded-watchlist"
bash tests/run_offline.sh "$evidence"
replay="$evidence/build/bin/Egm.Replay/release/Egm.Replay.dll"
preview="$evidence/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
f=fixtures/synthetic-recorded-watchlist
for a in a b; do
  dotnet "$replay" recorded-quote-receipt "$f/quotes-$a-v1.jsonl" \
    --max-quote-age-ms 250 > "$evidence/watch-$a-receipt.json"
  dotnet "$replay" recorded-quote-clock "$f/quotes-$a-v1.jsonl" \
    --max-quote-age-ms 250 > "$evidence/watch-$a-clock.json"
done
dotnet "$preview" --native-recorded-watchlist-plan 2026-02-03T12:00:00.0000100Z \
  "$evidence/watch-a-receipt.json" "$evidence/watch-a-clock.json" \
  "$evidence/watch-b-receipt.json" "$evidence/watch-b-clock.json"
```

To deliberately open the one independent GTK Watchlist window on a local
Linux Wayland session, use `--gtk-recorded-watchlist` with the same five
arguments. It is a static scrollable view with no timer or market
subscription. Presenting it again through its menu reuses the same captured
view. Closing it exits this preview; a new preview verifies its four input
files again. The automated test exercises native callbacks through a GTK
ABI double, not a real Omarchy screen. This opt-in mode isn't in the
existing portable capsules.

## What is available at the selected cut?

Use an explicit UTC timestamp with seven fractional digits and a literal
`Z` from `2026-02-03T12:00:00.0000000Z` through
`2026-02-03T12:00:00.0000180Z` inclusive. The window is a sealed
teaching fixture, not coverage before, after or even throughout this
interval. The two native producers each validate one instrument and source.
The viewer checks the complete four size/digest pins and verifies the
clock-to-receipt pairing for every row before output or GTK. It does not
infer a common source clock, cross-source sequence, or venue simultaneity.

- The prefix of each tape includes the entire physical receipt bucket
  at or before the cut. If two rows in one tape share the cut's time,
  their original file order applies. Rows later than the cut contribute
  no visible price, state, time or aggregate.
- The latest physical receipt and the latest effective native verdict are
  separate. A repeated or lower sequence can be the newest physical row,
  but cannot refresh the older accepted source or receipt time or erase a
  blocked effective verdict.
- Native Ready at receipt and the two cut-age limits must all pass. These
  fixture limits are **32 source ticks** and **20 local receipt ticks**,
  each 100 ns, inclusive. They are not native's existing 250 ms
  event-to-receipt check, provider latency, or a real trading policy.
  Display both age facts but keep bid, ask and spread unavailable when
  either fails or the effective native verdict is blocked.

At cut .0000100, A has a recorded 99/100 quote; B's two tied physical
rows end with a halt, so the earlier 199/200 is not shown. The A repeat
at .0000120 leaves its original receipt in place; one tick later its
receipt age fails. B's later snapshot at .0000130 independently recovers;
at .0000148 its source age alone fails. A's later conflict remains
blocked through an exact duplicate and then a lower sequence. Only the
higher valid snapshot at .0000170 recovers A. At .0000171 B's newly
received quote reports a source time in its future; reaching that
source time one tick later does not repair the original native verdict.

This report does not compute a cross-symbol book, position, price
prediction or fill. Existing single-symbol history, current paper and
portfolio risk views use their previous evidence and behavior.
