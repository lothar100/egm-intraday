# Reserve synthetic account capacity across strategies

Run the separate offline rehearsal with the local Release DLL:

```sh
dotnet "$dll" account-reservation-rehearsal fixtures/synthetic-account-reservation-v1.json
```

This is a whole-unit, long-only **reservation** example for one fictional DEMO instrument. It rejects proposed reservations before changing capacity. It produces no orders, fills, cancel or replace requests. It does not alter the single-working-order paper simulator. The caps belong only to the supplied fixture. There is no broker, real money, account freshness measurement, risk-policy recommendation or production service.

## How the opening state is known

The fixture supplies an explicit reconciled synthetic snapshot and two independent caps. Holdings are the snapshot's authoritative filled units. The sum of per-strategy and, if present, `manual` attribution must match those holdings; attribution is not additional exposure. Names are unique, and an order version must have an identified owner in that table (including a zero-unit attribution if it has no holdings). No observed account is implied.

Every order version conserves `requested = cumulative filled + canceled + leaves`. Terminal filled, canceled, expired or rejected versions have no leaves; pending cancel/replace and unresolved submission still count possible executable leaves. A replacement refers to a unique prior version of the same side and owner in the snapshot, without forks/cycles. Only states that can support replacement lineage are allowed. Both the old and new versions' open quantities count. Terminal state is a supplied synthetic fact, never inferred from a cancel request. The rehearsal does not replay external lifecycle transitions.

Let **H** be reconciled holdings, **B** outstanding buy leaves, **S** outstanding sell leaves, **R** newly reserved buys from earlier cohorts:

- `projectedLongUnits = H + B + R`
- `grossLeavesUnits = B + S + R`

Existing sells reduce neither measure. If aggregate sell leaves exceed holdings, the long-only account evidence is inconsistent, even if every individual sell is covered. Future buys cannot make those sells safe. Unavailable or unreconciled state, attribution or order inconsistencies, or an invalid replacement chain lock new reservations. In that case opening, terminal, before and after exposures are `null`, not zero. A confirmed empty account is different. If the snapshot is consistent but already above a cap, the report retains **actual**, unclamped exposures and blocks additional reservations.

## How cohorts are decided

Proposal rows use nondecreasing synthetic decision ticks. All rows at one tick belong to the same cohort; spelling or order cannot split a conflict. IDs are unique across the input. Reporting sorts the within-tick proposals by ID. New reservations do not cross runs.

For each cohort: first enforce account validity and existing cap status; then reject an opposing long/short group as `conflictNoEntry` without choosing a winner. A short-only group is unsupported. A short bias is a strategy's signal, not an executable sell or exit command. Sum an all-long group's units, test against **both** caps and either reserve the whole group or reserve none. Equality passes; the next cohort sees reservations already made. The report keeps the proposal rows, before/after measures and any blocking caps. If an allocation is denied, no earlier allocation is changed.

In the supplied case holdings are 7 (4+2+1 attributed). The partly filled old buy still has 3 leaves pending cancel and its replacement adds another 2. A working reducing sell has 4 leaves. The opening projected long is 12 and gross leaves are 9. The opposing tick adds nothing. Later +1 and +2 reservations reach both caps (15 and 12); one more is rejected by both. A definitive cancel of the old buy frees only its remaining 3; instead completing its remaining fill raises holdings to 10 and drops its leaves to zero, leaving the original opening projected long at 12, not 15.

The strict runner checks these cases on the actual CLI, plus independent caps, oversubscribed sells, malformed or missing evidence, lineage, large integer sums and input bounds. A valid report identifies the exact fixture bytes with SHA-256. Wire input is one strict versioned JSON object up to 64 KiB with no duplicate or unknown keys; attribution, order versions and proposals are each bounded to 128. Malformed input emits no partial report. These are synthetic state and arithmetic checks, not proof that any adapter's state can be reconciled.

For marked exposure across several fictional instruments without proposing or approving orders, see the [multi-instrument opening exposure preflight](portfolio-exposure-preflight.md).
