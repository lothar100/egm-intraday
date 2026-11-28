# Pass verified synthetic continuity into the reservation rehearsal

```sh
dotnet "$dll" synthetic-reservation-preflight fixtures/synthetic-preflight-continuity-v1.json \
  matched fixtures/synthetic-preflight-sidecar-v1.json
```

The existing continuity rehearsal knows which same-scope fixture observation is current; the existing allocator knows how to validate attribution, all order versions and proposed reservations. The preflight joins those two code paths so a caller cannot simply assert `reconciled: true` or lift one historical view from a report. It produces only **counterfactual synthetic cohort results**. It authorizes no entries, sends no orders, releases no reservations, verifies no real account or provider, and does not consume quotes.

Both exact input byte sets are pinned independently in the program. The second file carries scoped order versions, attribution, and proposals (including deliberate negative proof cases). The caller can select a fixed case, not a frame, state, pin, or clock. Reformatting or re-pinning modified source, removed terminal rows, changed proposals, or a hand-authored reconciliation flag does not create a trusted proof. These hashes identify the fixtures, not the correctness of a future provider or real-time data.

## Three checks before a cohort is evaluated

1. **Use the terminal continuity result.** The original continuity evaluator runs over the complete captured input. Its final frame must be unlocked, have current state, and match the owned stream high-water. An earlier successful recovery does not override a later idle age lock. A blocked case reports only labeled historical exposure, with no allocation.
2. **Verify a complete same-cut sidecar.** Scope, epoch, cursor, source tick and evaluation cut must match. Held units come from the actual typed continuity state; the allocator checks attribution to those holdings and runs its original quantity, lifecycle, replacement lineage and ownership validation over **all** order versions, including terminal rows. No file is reopened and no serialized output is trusted to join the two validators.
3. **Match exact order identities.** Active ID, side and leaves must match one for one, not merely total exposure. Every working identity observed in an earlier complete stream row must appear in the complete version sidecar with the same side, including buffered rows never published as current. If absent from the current working set it must have valid terminal evidence. The join does not invent any history for unobserved gap cursors. When any check fails, allocation is null.

After those checks, the program calls the same allocator used by `account-reservation-rehearsal`. Proposal ticks are grouping labels for a counterfactual projection on that single frozen cut, not executable times on the continuity clock. The result includes each cohort's before/after quantities and cap decisions, not a schedule or permission to route anything.

The `matched` case recovers only C15, with 7 held, active buys with leaves 3 and 2, and an active sell with leaves 4. The allocator reproduces the separate fixture's projected-long/gross opening of 12/9, opposed cohort veto, +1 and +2 reservations, and both-cap rejection of the next unit. `reordered` proves presentation order is immaterial. `late-idle` and `locked-gap` give no allocation. `recovered-known-zero` has fully evidenced zero held and an empty working set; no release or actual flatness is inferred. Other fixed cases exercise wrong ID/side/leaves with equal aggregates, missing historical identity, wrong scope/time, invalid ownership, impossible quantity, and broken/forked replacement lineage. Offline verification checks both existing producers' original report bytes are unchanged.
