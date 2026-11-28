# Synthetic event-window review

```sh
dotnet "$dll" synthetic-event-window-review fixtures/synthetic-event-window-v1.json
```

This is a bounded offline test of a **context-only veto** on new-risk review, not an entry decision, an actual calendar, a licensed source, news ingestion, or an execution control. It has one synthetic scope and three distinct evidence types: scheduled calendar coverage, observed actual release, and separately observed post-release input. All times, observation ages and pre/post durations are explicitly authored fixture parameters, not recommendations for sessions, news or markets.

## What can be known at the cutoff

- Source publication is distinct from local observation. Only a receipt at or before the chosen as-of tick can supply a fact. Equal receipt ticks follow the recorded physical sequence; they do not establish causal priority between systems. Future observation clocks, inventory, and hashes are not printed.
- A completely empty schedule is known only with an explicit, current **schedule-calendar** coverage record for the entire queried half-open interval. Partial interval coverage, missing, stale, incomplete, unavailable and conflicting evidence do not mean “no event.” A newer incomplete/unavailable revision cannot revive the earlier empty proof.
- Calendar revisions are immutable linked versions. A same-version replay cannot re-date the original observation, and a conflicting same-version claim records the first conflict but cannot substitute its schedule. That dispute stays visible and is not repaired by a later assertion in this narrow fixture. A same-ID altered receipt or incorrect predecessor fails the entire input, even for a second receipt of an already known version and even if the selected query is before that malformed suffix. This differs from a valid but not-yet-observed future fact, which is hidden.
- A complete schedule has the fixture's inclusive start and exclusive end relative to the **scheduled** tick. An independently observed actual release does not replace the schedule or prove quote readiness. After the scheduled window, the selected version still needs the actual release plus an independent, observed, fresh input stamped strictly later than that release. Old-version evidence cannot follow a schedule correction. An independently observed early release does not give clearance before the scheduled window.
- Required context can only veto or report **no veto from this context alone**. Optional context is always `unchanged`, even when unavailable, stale, inside the window or conflicted. It does not turn a blocked gate into a pass. Neither mode suppresses audit or reducing-evidence **review**, and neither executes anything or authorizes entries.

The worked correction was published at 15 but observed at 21: cut 20 still sees the original schedule for tick 20 and its fixture window [18, 23). At cut 21 the new schedule for tick 30 is observed; its fixture window is [28, 33). Release 30 is independently observed at 31. Tick 33 still lacks a visible post-event input. A source-33 input observed at 34 is fresh through 36 under the authored policy; at 37 it is stale. Smaller cases also exercise a missing side of the query interval, stale age despite retries, optional statuses, and old-version release evidence.

The offline tests compare the same chosen queries with the later facts attached and absent, and check exact boundaries, typed coverage, malformed scope/lineage/suffix, and legacy quote dispatch. At most 16 cases, 32 queries and 128 observations per case, 128 KiB total. The test demonstrates part of the original external-data quality acceptance only; it does not prove an actual calendar, data rights, telemetry, or entry safety.
