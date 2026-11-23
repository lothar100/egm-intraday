# One-way graceful drain in a frozen synthetic replay

## Purpose and limits

Roadmap A7 / T3 calls for blocking new entries without dropping residual exposure or assuming cancellation succeeded. This CLI rehearses one drain signal after a caller-selected count of scenario actions (0 through the total, inclusive). The count is an ordinal, not a clock or market schedule. This does not operate a service, contact anyone, place real orders, infer liquidity, flatten, or certify management/protection. The fixture has a single known instrument and at most one working order.

## Contract

`drain-rehearsal <quotes> --scenario <scenario> --policy <policy> --after-actions <N> --max-quote-age-ms <age>` uses the same frozen snapshots, quote admission, quantity checks and exposure cap as risk rehearsal. Stage the whole report before stdout. Bad CLI numbers/shape exit 2; a boundary beyond the actual scenario, broken input, or conflicting action exits 1 with no report. The valid zero-action case still emits a start and final state.

Emit unchanged-shaped riskAction rows for the original scenario actions. At the boundary, emit precisely one drainStarted event before the next action (or after the last): reflect the actual current working order, side, outstanding quantity, cancel-pending flag, held units, contingent buy and potential units. A working buy transitions to cancel-pending without releasing its reservation or inventing an acknowledgment. If it was already pending, leave it there. Leave working sells untouched and keep distinguishing no working order. The control event has no operator or execution ID and cannot collide with a fixture ID.

Exact action retries keep existing idempotency; a reused accepted order ID remains orderIdUsed. A fresh buy after drain is then rejected with entriesDraining, even when the working slot, quote or cap would also block it. Sells follow the ordinary admission checks. Fills, explicit cancellation requests/acknowledgments, and reducing sells still use ordinary gates. A later fill can win the outstanding-cancel race. Never execute an exit solely because drain started.

Write the regular riskComplete audit, followed by a distinct drainComplete which gives the cut and reports the final held units, contingent buy, potential units, working order/side/outstanding/cancel-pending state. Report flatNoWorkingOrder only when both position is zero and working slot empty. Otherwise report unresolvedExposure, even if a sell is working. These labels describe this synthetic snapshot, not a safe production shutdown. Reports with the extra control rows are not valid inputs for the risk cursor or paper cash checker. All previous commands must retain their output hashes.

## Acceptance

Use the existing fixture at cut 3 and independent synthetic fill/cancel/sell/race cases. Check the cancellation event itself, unchanged reservations, a fill after the automatic cancel request, a late acknowledgment, duplicates, a reducing sell with an ineligible quote, an already-pending order, a working sell, held-only exposure, and no false flat at EOF. Prove a flat completion only through eligible scripted exits; test start/end/empty boundary and failed late replay. Preserve the independent caller-visible file and output boundaries of all previous milestones.

## Independent review and evidence

A fresh-context Astra 6.2 design review identified idempotency/precedence, explicit control disposition, retention of reservations, separation of control from scenario IDs and failure staging as the important boundaries. A distinct fresh-context Astra 6.2 implementation review found no material issue with these behaviors or legacy routing. The implementation shares the same order state, cancellation transition, exposure calculation and replay writer; it does not construct a second matching engine.

Cloud Linux x64, .NET SDK 10.0.403: a Release build with warnings as errors produced zero warnings or errors. All eight suites passed using local reference packs without network access. Run `python3 tests/verify_drain.py /absolute/path/to/Egm.Replay.dll` from the project. The frozen cut-3 report SHA-256 is `aaef6e602470d38c6fa8a165f8117dced8c535faa20a3ab1ce4fcd08598dd1d6`, asserted in the test and identical across UTC and America/New_York. After the automatic cancel request, another unit filled and the fixture ended with three held units/no working order, explicitly unresolved. A separate synthetic case reached flat only when its scripted reducing sell filled on an eligible quote. All earlier reference hashes were unchanged.
