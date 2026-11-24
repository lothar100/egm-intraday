# Advance the paper engine while observers are detached

This extends the [portless Dot/Omarchy snapshot seam](dot-cloud-omarchy-roadmap.md). The earlier snapshot rehearsal advanced through a precomputed completed report. This one advances the actual simulated quote gate and order processor, one action at a time, without a precomputed outcome. There are no sockets, timers or autonomous background task: the harness drives each step in one process from already frozen fixture bytes. No real data, provider, account, desktop or service is involved.

Both modes freeze bounded quote/scenario/policy bytes and preflight the schema of all scenario actions up front. Quote lines are split and UTF-8-decoded in preflight. Quote JSON validation and paper execution are deferred until the step that needs them. Multiple actions on one quote produce separate revisions without consuming a later quote. The engine only flags completion after the entire stream validates and all anchors are present. Reading snapshots does not run the engine. Paused/stale observers are separate from the authority's simulated holdings and working orders.

## Contract

- `engine-rehearsal <quotes> --scenario <scenario> --policy <policy> --max-quote-age-ms <positive Int32>` starts at revision zero. Publish one validated revision per action and a separate completion. Use the existing caps, quote gate, fills, cancellation rules and provenance pins. A new run identity binds protocol, quote and scenario SHA-256, effective cap, and max quote age; whitespace in an equivalent policy does not identify a different run. This identity is available before executing any action and differs from the completed-report hash used in the older projection-only rehearsal.
- The test client attaches for the initial snapshot and briefly between steps. It is detached during each actual advance. Reattaching at completion returns the latest full frame without replaying intervening snapshots. Advancing after completion has no effect. Completion means input processing finished, not that a position is flat, exited, or protected.
- A failed step does not publish: the order processor can stage a conflict diagnostic before throwing, but the last validated revision remains unchanged. Once faulted, new and returning observers cannot obtain a live snapshot; an existing one retains visibly stale last-known state. The run cannot be advanced or falsely marked complete. In this rehearsal only, a detected late fault exits 1 and emits **one diagnostic report** labeled faulted with earlier validated frames; it contains no final report digest. A preflight error exits 1 with no stdout. Other commands retain their original output rules.

Astra led the design and separate code review. The implementation uses the same step iterator for existing batch commands, preserving their byte output and all earlier verifications.

## Evidence

Run from the checkout using an installed .NET 10 SDK and Python 3.11+ with `bash tests/run_offline.sh`. The focused checks also run as `python3 tests/verify_incremental_engine.py /absolute/path/to/Egm.Replay.dll`.

The canonical report SHA-256 is `46356e9a7643cfde759b4d1abaed6ab4b1881653de95f4ac7f4cff38365611c9` in UTC and America/New_York. Eleven actions occupied eleven distinct revisions; the first two both read quote 2, and later quotes were not parsed before those actions. Completion at revision 12 reached quote 23 and matched the existing risk report byte digest `86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025`. Independent per-action assertions covered held and reserved units, working IDs and last actions. A late malformed quote, same-ID conflict, missing anchor and empty quote stream all left the last good revision nonterminal and observer stale. Zero-action and 1,000-action bounds and Int32.MaxValue reservation were included.

## What this did not establish

The architecture still needs a separately approved, supported Dot process lifetime and storage/transport pilot to verify cross-task reachability, persistence, and recovery. There is no always-on watcher or endpoint. Separate offline replay and broker/market-data/desktop permission gates are unchanged.
