# Historical synthetic trading-status and quote evidence

Build as in the [offline quickstart](../README.md). Run the Release replay executable with either of these authored fixtures:

```sh
dotnet "$dll" synthetic-trading-status-review fixtures/synthetic-trading-status-timeline-v1.json
dotnet "$dll" synthetic-trading-status-review fixtures/synthetic-trading-status-scope-v1.json
```

This bounded rehearsal covers part of the original external-data outline §5 and replay checklist:
halt/pause, display-only quoting, observed trade resumption, exhausted freshness, scope, and recovery
from interrupted status coverage. It is a historical context veto or **no veto from this context
only**. No output is trading or account authority, a risk-policy decision, a protection/cancel
decision, or an instruction to entry, submit, route, or retry. It never suppresses an independent
reducing-evidence or audit review. Both the observations and deliberately tiny timing values are
authored, not real venue events, a venue-specific interpretation, a latency measurement, or
recommendations for an eventual adapter. There is no access to an actual venue, clock, provider,
entitlement, host, broker, account, market session, model, or order.

## Evidence lanes and cutoffs

- Each case selects one required **synthetic** status lane: the exact instrument and venue, or the
  exact instrument's security-wide lane with no venue key. Quotes always need the exact case
  instrument and venue. Foreign scope, source, or instrument cannot establish, replace or clear
  evidence. The second fixture intentionally evaluates venue and security scopes separately; it
  does not combine authorities or claim that one lane is sufficient on a real venue.
- Each physical row binds a receipt ID and stable physical ordinal and contains one status fact
  or one quote. A query includes all rows through its observer tick, with tied receipts processed
  in recorded order, not sorted by source time. The status and quote source axes each explicitly
  declare whether comparable to that shared observer axis. Without the needed proof there is
  no cross-clock inference. A known scope/status veto remains a veto even if the quote source
  axis is unproven. A comparable quote can be shown descriptively even when the status axis
  is unproven, but not used for a no-veto result.
- A same-ID identical receipt or same-cursor exact fact alias is inert. It cannot change first
  observation, cursor, logical phase, quote epoch or freshness. Changed reuse of a receipt ID
  and other malformed tape shape/order reject the complete request, including a malformed
  suffix. A structurally valid future observation cannot appear in, alter, or be counted by a
  report for an earlier cutoff; there is no future-dependent inventory/digest.
- Fixture tick fields count 100 ns units on an authored axis; mapping to one arbitrary UTC origin
  only lets the existing typed `QuoteGate` evaluate the quote. The inclusive age bound is measured
  from source time at receipt and at the historical cut. One tick beyond either configured
  bound is stale. No empirical time synchronization, real feed clock semantics, or precision
  is assumed.

## Status and quote decisions

1. The first in-scope current authority needs an admissible fresh snapshot; deltas recorded
   before it do not replay across the boundary. Trusted status deltas must be contiguous in that
   source epoch, have strictly progressing source time on the declared comparable axis, and
   arrive before preceding status evidence expires. If coverage is unestablished, faulted,
   or stale, later deltas cannot heal it. A gap, novel older cursor, conflicting same-cursor
   content, source regression, future source, and stale receipt evidence are retained as a
   first fault and revoke current quote proof. Last accepted status stays explicitly historical.
2. Only a fresh scoped snapshot strictly beyond all seen scoped status cursors (ordered by
   declared source epoch then sequence), and with strictly newer source time than the last
   accepted status, clears a fault. This conservative fixture rule does not discard known faults
   by retrospectively accepting an older snapshot or restore buffered deltas. The snapshot's
   own phase may still veto. Initial/recovery/periodic tradable snapshots all start a local
   quote-evidence epoch; a newly observed `tradingResumed` delta after a non-trading phase does
   so as well. A contiguous delta repeating the same trading phase is a status update, not a
   fresh resumption.
3. `halted`, `paused`, `displayOnly`, `closed`, and `unknown` always veto. A structurally valid
   two-sided quote may be **descriptively Ready** in display-only and does not turn it into
   tradable evidence. Explicit trade-resumption status alone still vetoes. The epoch-specific
   gate is new; only a matching quote with **both** source tick and observer receipt strictly
   after the observed status barrier can qualify. Same-tick and in-flight quotes cannot
   qualify. Snapshot requirements, invalid prices, stale/future timestamps, not-open quote
   status, and quote gaps exercise the actual typed `QuoteGate`.
4. Recorded quote cursors remain monotonic across these local proof epochs in this fixture
   contract. Known exact aliases do not re-age proof, changed same-cursor and unseen lower
   cursor evidence cannot replace it, and source time must move strictly forward from the last
   epoch-ready quote. A new bad scoped quote revokes previously usable proof, requiring a fresh
   admissible quote snapshot rather than an update or older previously cached result. The
   descriptive and proof results have independent gate histories. A historical `ready` row
   cannot survive current expiry: the output gives the actual explicit veto if either required
   lane has aged out without another receipt.

The timeline fixture checks immediate halt and pause, Ready yet blocked display-only, tied
and in-flight quotes after an explicit resumption, a qualifying new snapshot, snapshot-recovery
and tampered continuity, and actual quote gate rejection/recovery. The scope fixture separately
checks venue vs. security reach, independent clock comparability, stale authority and quote ages,
retries, and expired/invalid snapshots. These cases do not verify real statuses, real recovery,
protection of existing exposure, or the full original acceptance matrix.
