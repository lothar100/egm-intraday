# Read synthetic bar revisions at a historical cut

This offline fixture tests what is visible when a bar is partial, finishes late, is corrected, or is withdrawn. It exposes only explicitly completed prices already observed at the requested historical cut. It also calculates one exact close-to-close change from adjacent scheduled bars when both are available. It does not feed a strategy, infer the order of an interval's high and low, price a fill, or establish data coverage, source rights, freshness or trading readiness.

## Run the pinned example

Use a trusted local x86-64 Linux .NET 10 build with procfs. Capture the known invented tape against an independently retained SHA-256; the tool accepts one bounded single-link regular file and rejects symlinks, FIFOs and oversized files.

```sh
dotnet run --project src/Egm.Replay -- synthetic-bar-availability \
  fixtures/synthetic-bar-availability-v1.json \
  b4fc2e34ffcd42e6aae2047dc2397817fec7b8d403489d12e2d23a24d08efb1d \
  33 5
```

The last arguments are an authored local receipt tick and an inclusive global physical observation ordinal **within that tick**. Ticks are 100 ns in one invented coordinate, not measured wall time or verified real clock synchronization. All earlier receipts are visible regardless of their ordinal. At the requested tick, 0 means before all rows tied at that tick, and a higher ordinal allows the rows through it. Using a bounded ordinal higher than any row at that tick remains valid. Its validity does not depend on tape length. The separate source publication tick is preserved for visible revisions but does not make a version available locally.

## Read the projection

- The [tape](../fixtures/synthetic-bar-availability-v1.json) declares one fictional scope and price denominator, and up to eight ordered, nonoverlapping sessions of contiguous half-open slots, up to 64 slots total. Session gaps and boundaries are not interpolated. It carries up to 256 append-ordered observations (128 KiB). Regenerated JSON, if intentionally changed, needs independently established pinning of the new bytes. A hash is integrity evidence, not an attestation.
- A bar may be unobserved, partial, explicitly closed, corrected after close, or retracted. A partial bar has no published final prices or digest of its hidden prices; crossing the slot end does not change that. A closed version cannot declare publication before the slot ends. Positive raw integer OHLC values have coherent extrema. An immutable revision must link to the current version for that slot; a repeat of the same logical version does not refresh its original local receipt or ordinal. A retraction leaves no current prices, even after a replay of either an old final or correction. In this fixture a retraction is terminal. Changed reuse of an ID, broken lineage, mixed scope, regressing receipt order and malformed late records fail closed.
- The change selects the last two **scheduled, already-ended** slots in the most recently started session, even if that session has since ended. It is historical, not a freshness judgment. It never bridges sessions or substitutes older observed bars for a missing slot. With both prices, the raw delta is latest close minus prior close and the exact simple return is that signed numerator over the positive previous close, unreduced. Missing, partial or retracted input makes the result null; a known unchanged close is a real zero numerator.
- Validate the full capture before any success output, including structure and lineage in the suffix. On success the projection exposes only started slots and visible revision identities and clocks; it includes no full-tape hash, count or path. A valid later revision can be removed or replaced without changing bytes at an unchanged earlier cut; an invalid suffix is refused. This is a finite fixture check, not an online endpoint, privacy guarantee, or access-control boundary.

In the example the prior close is 100 raw units. The second slot ends at tick 30, but its first final version is not observed until tick 33 at ordinal 4: the result then becomes `5/100`. At the same receipt tick, ordinal 5 exposes the correction and gives `2/100`. Later corrections give a genuine `0/100`, then `-4/104` when the older operand changes. The retraction makes the pair unavailable; repeated old messages never restore it. During a later missing slot the numeric feature stays absent even if older bars are visible.

The deterministic report SHA-256 for cut `33 5` is `635b255b8c8d3c509fa59689274db5e6c383b5f2e5af2efdfffb32aa97bc4f06`. Nothing here calls a provider, uses real observations, or controls execution.
