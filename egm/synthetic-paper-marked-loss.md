# Rehearse the paper marked-loss stop

This opt-in Linux exercise runs the normal native single-instrument paper processor against a fixed synthetic session starting with zero holdings and zero booked cash. It adds an in-memory, one-way entry stop for that run only. It uses no provider, real account, authorization, model, fees, external funding, or real market data. The supplied threshold and age/cap in the worked example are authored test values, not policy choices for an account. The legacy Replay executable and portable demo profiles do not offer this command.

With the .NET 10 SDK and Python 3.11 or later on x86-64 Linux with procfs, run the offline suite to a new evidence directory outside the checkout. Use the separate tested executable and the independently retained fixture pins:

```sh
evidence="$HOME/egm-marked-loss-evidence"
bash tests/run_offline.sh "$evidence"
loss="$evidence/build/bin/Egm.PaperLossStopEvidence/release/Egm.PaperLossStopEvidence.dll"
dotnet "$loss" rehearse \
  fixtures/synthetic-paper-marked-loss-plan-v1.json 27a10ba3563dce63b45e60430a545d45c018716109b8420e10bce86ab1c0ceae \
  fixtures/synthetic-paper-marked-loss-quotes-v1.jsonl 16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2 \
  fixtures/synthetic-paper-marked-loss-scenario-v1.json 80ef7ff7eeb6dee4deba122e1bad139c7585bc7ab2b82f038e98eb4ec9c0ab1c
```

The three independently expected hashes bind the bytes, not the truth of a source claim. The plan binds the exact tape and scenario and declares one date, DEMO/synthetic scope, an explicit native quote-age and unit cap, and a positive exact canonical decimal stop magnitude in price units times lots of one whole unit. File input is bounded, regular and captured once; there are at most 128 physical quotes/actions. All rows, including trailing quote-only rows, and all action identities and anchors are structurally checked before the paper walk. Invalid inputs produce no partial report. A failed output sink can still interrupt delivery of a report already validated in memory.

### What counts at a cut

- **Booked gross trading cash** is the sum of actual typed paper fills: executed sell amounts minus executed buy amounts, at their actual native fill prices. Submit, reject, retry, cancel request, and confirmation never write fill cash. Working leaves are separate and never priced as if they filled.
- **Marked gross trading result** is booked gross cash plus current held units times the current physical **Ready bid**. It is not buying power, a cost-inclusive P&L measure, current account equity, a realized/unrealized split, a trailing maximum, or a valuation promise. With a positive holding and no current Ready quote, the result is unknown, never zero or the previous bid. A flat native position has known booked gross trading cash even when no mark exists; it may still have working orders.
- Evaluate the result on each physical quote before its actions, and immediately after each actual native fill before any next action, including another action on the same row. Equal receipt timestamps preserve physical row order. The stop is observed once when the marked result is at or below the negative threshold; it never reopens within the run. The report shows before and after state. No quote is invented or re-aged, no elapsed wall time counts, and no after-the-fact value leaks into an earlier decision.
- The one new call is the real native Drain entry-control transition. It closes new buys and requests cancellation of a working buy, leaving all pending leaves reserved; an already pending buy or working sell is not changed. An eligible fill may arrive while cancellation is pending. Only an actual native terminal fill or explicit confirmation releases the working leaves. Existing native quote, quantity and single-working-order constraints still apply to reducing sells and their fills. No automatic exit, broker acknowledgement, durable stop state, or verified flatness is implied.

### Worked result

| Native cut | What happened |
| --- | --- |
| Line 2, actual fill | 3 buy units at ask 101, booked cash −303, marked result −3; two buy leaves remain. |
| Line 3, quote only | Ready bid 94 gives marked result −21, exactly at the stop. Both leaves remain, now cancellation pending. |
| Lines 4–6 | One pending buy fills at ask 95; result −22. A stale quote cannot fill the last leaf. Actual cancellation confirmation releases it. |
| Line 7 | Ready bid 103 gives marked result +14; the native entry still rejects an otherwise admissible two-unit buy with `entriesDraining`. The separately run untouched native risk path accepts it. |
| Lines 8–11 | Native reducing sell fills in two parts at 92 and 90; stale fill attempt leaves state unchanged. The fixture ends with no holding or working order and gross trading result −34. |

The case loses more than 21: a stop is not an absolute maximum loss. The guarded suite compares the separate untouched native path, checks exact cash/marks with rational arithmetic, exercises a fill-time and same-row boundary, equal receipts, unavailable marks, pending buy/working sell branches, and runs a test-only observer proving a malformed late record cannot reach native Drain. No provider behavior, account policy, recovery across restarts, production controls, or actual trading is established.

### Checkpoint and continue in a new process

The same executable can stop at a historical physical cut and reconstruct that
cut in a new process. It does not read a stored portfolio or alter the normal
Replay engine's action-only checkpoint format. Use the same independently
retained fixture pins as above:

```bash
inputs=(
  fixtures/synthetic-paper-marked-loss-plan-v1.json 27a10ba3563dce63b45e60430a545d45c018716109b8420e10bce86ab1c0ceae
  fixtures/synthetic-paper-marked-loss-quotes-v1.jsonl 16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2
  fixtures/synthetic-paper-marked-loss-scenario-v1.json 80ef7ff7eeb6dee4deba122e1bad139c7585bc7ab2b82f038e98eb4ec9c0ab1c
)
work=$(mktemp -d)
(
  umask 077
  set -C
  dotnet "$loss" checkpoint "${inputs[@]}" beforeActionsAtQuote 3 2 > "$work/quote-3.json"
)
dotnet "$loss" resume "${inputs[@]}" beforeActionsAtQuote 3 2 "$work/quote-3.json" \
  066942f63974566c6eda83a274612d1f6352136f719432ad52a80cdaefd0cb32
```

The last two numbers are the **physical quote line** and the count of actions
finished. Keep the exact intended phase, line, action count and whole receipt
SHA-256 independently of the receipt file. Do not learn the expected hash by
hashing a file you do not trust. `beforeActionsAtQuote` is after the current
quote and any loss stop it triggers, before the first action on that row.
`afterNativeAction` includes the actual selected action, any fill and resulting
stop, but not the next action even if it shares the row. It includes rejected
and duplicate native actions; neither can book a fill. For the worked example
both `afterNativeAction 2 2` and `beforeActionsAtQuote 3 2` have two actions,
holding 3, working buy leaves 2 and booked gross cash −303. Only the latter
has the stop latched, the bid marked −21, and the buy cancellation pending.

Both commands capture pinned inputs and structurally check the entire tape
and scenario, including the suffix. That preflight does not apply an action
or give a future observation to the loss stop. A checkpoint then runs the
native walk only through the selected cut and emits no terminal state.
The `nativePrefixSha256` commits to compact native prefix observations and
actions, the independent input pins, the exact boundary, and the resulting
current quote, state and first trigger; it is distinct from the whole receipt
hash. Resume reconstructs the same native quote, ID-deduplication, order,
cash and stop state from the immutable prefix. It compares the complete
canonical receipt, including its final newline, **before** any later
observation, action or completion in that walk. It never hydrates the state
from the receipt or reuses a past price as a current mark.

The continuation report separates native work done to reconstruct history
from new observations and actions. When resuming after the stop, Drain is
reproduced in history and is not called again in the continuation; a
checkpoint before the stop can still trip it once in the continuation.
Existing buy leaves stay pending until a native fill or confirmation, the
later fresh buy still gets `entriesDraining`, and reducing sells still use
the native quote gate. This is local reconstruction of a synthetic fixture,
not an automatic restart, durable state, active ownership, authorization,
external deduplication or exactly-once execution claim.
