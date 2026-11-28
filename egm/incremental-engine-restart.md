# Restart incremental paper execution from a verified prefix

This is an offline restart rehearsal for the portless Dot/Omarchy seam. Unlike the older report-suffix recovery, its receipt can be produced before processing the rest of the quote stream. Nothing here restores funding, submits trades, runs a service or claims durable cross-task recoverability.

`engine-checkpoint <quotes> --scenario <file> --policy <file> --after-actions <N> --max-quote-age-ms <age>` loads and hashes the bounded files, validates scenario action schema, and executes exactly N successful replay boundaries. It does not parse/execute the next quote or action or mark the run complete. N=0 and N=all specified actions are both valid. A fault encountered before the requested cut returns no receipt. The single canonical LF-terminated object binds protocol, effective risk and age, exact quote/scenario bytes (via run ID), cut, last processed quote line and verified snapshot digest at the deterministic verification epoch. No serialized positions, open order objects or balances are accepted.

`engine-resume <quotes> --scenario <file> --policy <file> --checkpoint <receipt.json> --restart-epoch <id> --max-quote-age-ms <age>` in a fresh process bounds the receipt to 4 KiB, checks pinned inputs and run/cut, executes only that prefix, and compares the full regenerated receipt byte-for-byte. Only then does it change the snapshot epoch and continue **the same** in-memory iterator. The fixture label must differ from the verification epoch. Use a distinct label for each modeled restore; no globally unique host-issued identity is allocated or verified here. A previous reader must explicitly reattach to see the new epoch. On a late fault after restore, the diagnostic report preserves prior validated state with a stale reader, no final digest and exit 1. Bad receipts or mismatched inputs emit no stdout. The receipt is not authenticated or anti-rollback: a valid older cut can intentionally be selected.

To view the saved prefix **without resuming**, use:

```sh
dotnet "$replay_dll" engine-inspect-checkpoint "$quotes" --scenario "$scenario" --policy "$policy" \
  --checkpoint "$receipt" --max-quote-age-ms 250
```

Inspection performs the same bounded replay and exact receipt comparison. It returns one JSON object with the original verified checkpoint frame and its unchanged epoch and digest, processed action count and last processed quote line. Look under `checkpoint.snapshot.state` for holdings, contingent buy units, potential and maximum potential units, working order ID, and the last observed action. The view is explicitly read-only and not current, and it never reports a verified terminal state, even at a cut after the scenario's final action. Inspection does not change the epoch, consume later records, overwrite the receipt, or determine whether any process is running. The exact quote bytes are still pinned, including an unprocessed tail. A valid checkpoint before its own malformed tail can be inspected, but changing that tail after checkpoint creation is a different frozen run. Invalid or mismatched input produces no view.

Use [`snapshot-resume-pipe`](snapshot-pipe.md#feed-a-fresh-reader-from-a-saved-checkpoint) instead of `engine-resume` when a new headless reader needs the verified restored frame and suffix as the same bounded length-prefixed binary stream used by `snapshot-pipe`. It does not read or convert the JSON resume report.

## Reproduction and independent tests

Run `bash tests/run_offline.sh` or `python3 tests/verify_engine_checkpoint.py /absolute/path/to/Egm.Replay.dll`. In separate process invocations every cut from 0 through 11 rebuilt the exact prefix and continued to the same final risk digest. At cut 4, a partially filled buy was cancel-pending with two units held and two reserved. After restart one more unit filled before cancellation acknowledgement; reserve stayed correct. A same-quote exact duplicate remained a duplicate. A receipt made at the last valid action before a malformed trailing quote successfully verified the prefix, then resumed to a late fault rather than fake completion. Unknown fields, missing/reformatted LF, altered pins, conflicts before cut, invalid/reused verification epoch and byte ceilings are tested.

The cut-4 receipt SHA-256 is `cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e`. Resume with the fixture epoch label incremental-restored-epoch yields SHA-256 `af18cf39edda214fd9f4895597429fc8df53ce44980c1f2bf3b22eb846e4883c`. The final synthetic risk report remains `86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025`. Fresh-context Astra review independently verified cut parity, strict byte handling and the need for distinct restore incarnations.

`tests/verify_exact_age_restart.py` also reconstructs a native
cancel-pending checkpoint on the pinned seven-row 100 ns quote tape.
It exercises a fill rejected on a future quote and a cancel request on
that same quote. A separate control confirms cancellation on a future
quote, so the main replay's next Ready quote isn't credited for allowing
the cancel. It verifies an exactly on-limit reduction, a just-stale entry
rejection and a later duplicate of that rejected command without revival.
Changing the configured age rejects the old checkpoint; unchanged inputs
match the uninterrupted native snapshots except for the explicitly rebound
epoch. This is historical prefix verification, not a persistent ledger or
a provider-clock test.
