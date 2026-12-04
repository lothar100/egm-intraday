# Browse a verified paper strategy cohort on Omarchy

Open a historical strategy journal made with the [synthetic batch](strategy-batch.md) and [lifecycle](strategy-lifecycle.md) commands. Keep the **seal SHA-256** and the **head SHA-256 from the last successful journal operation** separately as those commands report them, rather than reading them back from the directory being checked. Use the genesis head only for a journal without a committed evaluation attachment. The browser requires the exact head at open and rejects the ancestor even though the lifecycle inspector accepts it.

From the trusted checkout, run the headless mode first (Python 3.11+ on Linux):

```sh
python3 ops/paper_strategy_browser.py "$journal" \
  --seal-sha256 "$saved_seal_sha" --current-head-sha256 "$saved_head_sha"
```

The plan contains all attempts in their original sealed order. It selects the first by default. Append `--attempt-id "$full_attempt_id"` to select one explicitly. An alias, truncated hash or version hash is not an attempt ID. The teaching cohort contains two attempts called `fixed`: one evaluated and one rejected for reusing the alias.

To open a **Paper Strategies** cohort list and a separate, movable **Strategy Detail** window, add `--gtk` to that same command on an eligible local Linux Wayland session with GTK 3. Click a numbered attempt to select it, reuse the Detail window, or reopen it after closing it. Closing Detail does not close Paper Strategies. Closing Paper Strategies closes both windows. These are separate from the existing paper replay, forecast playback and live-unavailable windows; opening them does not start an engine.

## What the evidence means

- **Admitted; not evaluated** and **deliberately skipped** do not imply a score or a run. A rejected attempt has no version of its own; when available, **Duplicate of version** points to an earlier admitted version. Selected detail shows identity, parent, hypothesis, recipe and the rejection or evaluation evidence.
- **Matched net difference** compares that attempt against no-trade under identical synthetic fixture costs. The resolved count is a denominator, not a number of wins. An unresolved observation with exposure remaining is not a zero or a loss. For example, the teaching `route` attempt has 3 of 4 matched `eval` sessions resolved, a `-0.02` resolved-only subtotal, no complete result and an unresolved `eval-halt`; a resolved session with a true `0.00` is shown as zero.
- The `dev` and `eval` labels belong to the fixture. `eval` is descriptive and not a blinded holdout. These are historical, synthetic observations, not active strategies, profit evidence, rankings or promotion decisions.

Opening verifies exactly one snapshot against the known seal and exact head under the existing writer's shared lock, without opening it for write, running the evaluator, syncing on behalf of the writer, or creating any files. The lock is released before the display opens; selections use the captured snapshot and will not change if the journal is updated while browsing. Reopen with a new independently kept head to inspect a later revision. This does not attest authenticity or guarantee the latest journal across computers. No credentials, provider access, service, orders, or trading controls.

The guarded offline test checks the official CLI, exact evidence and pins, a real exclusive writer lock, unchanged journal contents, and native selection/close/reopen callbacks through a GTK ABI double. It does not test actual graphics, tiling or input on an Omarchy desktop.

## See a version across queue receipts

To see what happened to the selected version across finalized historical paper evaluations, add
one to four `--queue-run DIR MANIFEST_SHA256 RECEIPT_SHA256` options to the existing command.
Use the independently retained manifest and receipt digests for each [queue run](paper-evaluation-queue.md).

```sh
python3 ops/paper_strategy_browser.py "$journal" \
  --seal-sha256 "$seal" --current-head-sha256 "$head" \
  --queue-run "$first_packet" "$first_manifest_sha" "$first_receipt_sha" \
  --queue-run "$second_packet" "$second_manifest_sha" "$second_receipt_sha"
```

Strategy Detail shows each supplied receipt in argument order. The same section is available
in the headless row's `detail`, with structured data in `queueHistory`. Each occurrence gives
its physical cohort and proposal ordinals. A receipt digest identifies exact content.
Separate executions can produce identical receipts, so the browser accepts a given digest once.
The order you supply does not establish execution time or a latest result.

The browser matches the selected attempt's full admitted version SHA-256. A receipt can have
multiple occurrences or explicitly have no match. A rejected attempt has no version to look up.
For each match, read the sealed proposal disposition alongside the cohort admission and outcome.
For example, a cohort can finish evaluation while one of its proposals was deliberately skipped.
A recorded failure tells you what the receipt reported. Its cause was not independently replayed.
A verified evaluation shows its evaluation ID, ledger and scorer pins, resolved counts, and open
session IDs. An unavailable complete result leaves open exposure visible. A measured zero remains
`0.00`.

All supplied packets are verified before any output or window opens. Selection uses those captured
records throughout the session. Browsing requires neither the original evaluator executable nor a rerun.

Maintainers can compare against the pinned pre-history checkout with the ordinary Release
producer and its .NET host on `PATH`. The check uses a temporary directory and a GTK ABI double.

```sh
python3 -I -B tests/verify_paper_strategy_history.py "$baseline_checkout" "$release_dir/Egm.Replay.dll"
```
