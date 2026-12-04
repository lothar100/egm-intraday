# Read recorded paper exceptions without replay

Use this historical synthetic workbench to find out why an entry was
blocked, whether a working buy was actually canceled, and which simulated
fills affected native holdings. It does not connect to or recommend
actions for a running account, order, or service. It has no controls.

## Open two saved captures

From a trusted checkout with ordinary Python 3.11+ on Linux, pass the
saved report, the recorded quote receipt, and their separately retained
SHA-256 digests. No .NET runtime, Git, network, desktop, or child process
is needed to read them. The existing offline suite produces both below.
The independently fixed digests for this supported synthetic profile are
shown so the known artifacts can be checked, not derived from an unknown
directory.

```sh
python3 ops/paper_exception_review.py \
  --gate "$evidence/reports/synthetic-account-entry-gate.json" \
  --gate-sha256 d816a63842cad8ba454d30bc51d8d7ac0e88331cc3859d3ceb8a0a2dac9acd3a \
  --quotes "$evidence/reports/recorded-quotes-receipt.json" \
  --quote-sha256 4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c \
  --arm unknown-early --action C4
```

Remove `--action C4` for an exception inbox. Use `--line 4` for
everything anchored to that physical quote line, including lines with
no recorded action or comparison. The other arms are `match-early`,
`other-id-early`, `other-side-early`, `other-leaves-early`, and
`other-held-early`. Add `--json` for a versioned view with exact decimal
prices as strings. It does not create or alter a file.

## How to read the distinctions

- **C4 on Ready L13:** The account comparison matched just before C4,
  with held 3 and no working order. In the originally frozen arms this
  did not remove the earlier exception or reopen entries. One unit was
  planned in the fixture, not submitted. Native Apply, cap evaluation and
  fill are absent. In `match-early` the same sealed slot actually submitted
  one unit; the submit was still not a fill.
- **Two accounts? No.** One sealed synthetic arm can compare different
  order IDs, sides, leaves or held quantities. In `unknown-early` no
  account-current state was available at the early comparison. High-water
  12 is recorded, but the reason for absence is not reconstructed. Native
  held 2 and outstanding buy leaves are separate observations, not a
  substitute for the missing account state.
- **Blank chart at a cancellation:** L4's duplicate quote is not drawn,
  but the recorded request C2 leaves two buy units reserved. The accepted
  F2 fill at L7 reduces that reserve to one. A1 at the L8 sequence gap
  confirms cancellation and removes the last remaining buy reserve,
  without a fill. This records the particular native outcomes, not a
  general rule about what a failed quote permits.
- **Separate physical and native order:** The late comparison at L13 is
  before C4. The early comparison at L3 is after F1. Quote receipt UTC,
  market sequence, account cursor and fixture ticks, sealed slot, and
  native Apply ordinal are separate. Some quote receipts repeat. An
  undispatched row has no native Apply ordinal. The reported Apply count
  is not a count of all calls to the authority.
- **Last account evidence is not terminal:** Its captured L13 observation
  was held 3/no working order. The historical fixture terminal after F4
  has zero native held units and no working order. The report does not
  observe another account state after L13 and establishes no current
  exposure, brokerage flatness, protection, or shutdown safety.

The reader checks the two independent pins, the exact known quote tape
and scope, all 23 quote rows and all six native/report arms before
rendering any selection. Non-Ready rows never receive quote prices, and
only actual recorded fills can have execution prices. The two inputs
are linked by the declared quote tape and market scope, not by a common order
run ID or a nearest-time match. The observer fields are from the report's
separately authored fixture, not a new account observation made by the
reader. Different archives sharing the quote tape are unsupported.

The separate `tests/paper_exception_review_guard.py` takes the two known
report paths and a new proof directory. It exercises the public reader
against the actual captures and independently checked raw fixtures,
checks that direct invocation does not write or spawn, and rejects
re-pinned contradictions including a price edited consistently in both
inputs. This is an opt-in historical read-only feature. It does not
change existing evidence producers, the ordered suite, or an app package.

## Compare two recorded arms

Use the same two pinned files and add `--arm unknown-early --compare-match-early` in place of the arm and action selectors above. The left column shows the selected arm and the right column shows `match-early`. Each row identifies one sealed scenario action. Add `--json` for the two recorded outcomes, observation placements and terminal native states. Any of the five alternate arms can be selected.

Three slots differ for `unknown-early`. In `match-early`, C4 submitted the planned one-unit buy, C7 requested cancellation, and A7 confirmed it. In `unknown-early`, C4 never reached native Apply and the two cancellation steps were never dispatched. Neither arm recorded a fill for C4. Both recorded fills F1, F2 and F4. The later sell submission C5 and fill F4 have different native Apply ordinals because three earlier slots were skipped.

Read the two observation sections separately. The selected arm lacks an early account observation. Its late comparison matched before C4 while its entry control remained paused. The terminal rows describe the simulator at completion. Neither arm supplies a later account observation.
