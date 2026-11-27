# Read-only snapshots across a real local process pipe

The finite synthetic producer and standalone client can now communicate over a local OS pipe without a port or listener. The only binary output is snapshot frames from actual incremental paper steps. No request or control channel runs back to the engine. The producer exposes no broker, account, desktop or provider route. This is neither an always-on transport nor a default plan for connecting cloud and Omarchy.

`snapshot-pipe <quotes> --scenario <file> --policy <file> --max-quote-age-ms <age>` loads the frozen scenario, advances the existing engine, and writes bootstrap/action/complete frames. It uses an unsigned four-byte big-endian length followed by exactly that many UTF-8 snapshot JSON bytes (1–2048). Successful processing produces a terminal revision and risk report hash on stderr, separate from the binary stream. This is evidence of work completed, not delivery acknowledgement or subscriber detection. A local stdout write failure, if detected, latches output closed while the finite paper calculation finishes; a real late input failure still exits 1 and never emits a completion frame. A synchronously open but stalled consumer can backpressure this finite command; nonblocking publication is future work.

`Egm.Omarchy.Preview --snapshot-stream <selected-run-digest>` consumes stdin frames for one explicitly selected run and one attachment, using the same portable codec as the offline trace. It limits 1002 frames plus a one-byte EOF probe and never allocates for an oversized announcement. It does not attempt to resynchronize after malformed bytes. Clean EOF is still offline and marks the last validated projection stale. Exit 0 requires clean EOF and a validated completion frame for the selected run; this is not proof of continuous history or authenticated origin, because a client may attach at the latest snapshot. An EOF before completion, malformed/partial frame, or changed epoch reports non-success while retaining last-good values (null if none). Use a fresh client attachment to accept a deliberate epoch change. Fixture epochs do not identify physical process lifetimes.

Use `bash tests/run_offline.sh` to exercise a real process pair and save `reports/snapshot-pipe.json`. The producer run ID is also in the frozen incremental rehearsal report. A local shell can use the resolved test DLL paths and the run ID to pipe one executable into the other; the runner checks both exit statuses independently. The binary stream is not for direct display in a terminal.

## Feed a fresh reader from a saved checkpoint

`snapshot-resume-pipe` joins the same finite snapshot producer to the [incremental restart contract](incremental-engine-restart.md). Use the exact frozen inputs and an existing canonical receipt. Obtain the intended run ID from the verified receipt or its inspection. In Bash with `pipefail`:

```sh
set -o pipefail
dotnet "$replay_dll" snapshot-resume-pipe "$quotes" --scenario "$scenario" --policy "$policy" \
  --checkpoint "$receipt" --restart-epoch paper-restore-1 --max-quote-age-ms 250 |
  dotnet "$preview_dll" --snapshot-stream "$run_id"
```

The producer emits **zero binary bytes** until rebuilding the prefix, verifying the exact receipt and rebind, and checking preserved state. Its first frame is that re-epoched checkpoint at the same revision, not a new genesis; later frames come from the same authority as the remaining actions execute. At the last action cut a valid run still needs a distinct completion frame. A completed replay can end with a working order, held units, and reserved buy exposure; it does not liquidate them. A late fault returns failure with a valid partial stream, no completion frame, and a stale/incomplete result from the reader. Read producer stderr separately for its executed revision and final risk digest, if complete, never as reader acknowledgement.

Use a fresh attachment for the same selected run and a distinct fixture restart epoch; mixing epochs under an existing attachment requires another explicit attachment. A fresh reader selects by run ID, not by independently certifying the epoch. Even successful EOF is historical/stale last-known state. The offline test drives a real process-to-process pipe and saves `reports/snapshot-resume-pipe.json`. This does not establish hosting, a live data connection, checkpoint authentication, or durable operational recovery.

## Opt in to a nonblocking observer

The untouched `snapshot-pipe` and `snapshot-resume-pipe` commands are still lossless while the reader remains attached, including when it pauses. For the frozen fresh-start fixture only, `python3 ops/observe_snapshot_detach.py RELEASE_DIR` is a Linux rehearsal of the opposite guarantee: the finite paper authority can complete when a local observer stops draining.

An embedding caller must supply an **exclusive write end** of an ordinary **anonymous OS pipe** as stdout, already nonblocking (for example, use `os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)` in a Python harness and pass its writer as the child's stdout). Keep an independent stderr diagnostic sink. A normal shell pipe is usually blocking; redirection to a file, socket, terminal or unsupported pipe is not a fallback. The relay does not reopen or change the caller's descriptor flags. The offline harness `tests/verify_observer_detach.py` demonstrates both full-capacity and deliberately stalled pipes.

The relay forwards one whole frame per atomic nonblocking write, with no queue. On the first full pipe or closed reader, it permanently stops forwarding while draining the original producer to its exit. A stalled observer sees only a proper prefix and must not infer completion; a genuine producer fault still returns failure. Unsupported or torn transport is an error, not a lossless handoff. Producer diagnostics and the explicit detached/not-detached count are written to stderr after the engine exits. A terminal revision and risk digest describe the authority only; neither a successful write nor the producer's success acknowledges reader processing.

This is a bounded, single-process-pair synthetic proof, not behavior of a running service or remote transport. A relay failure or deadline can abort the direct child. The caller owns its descriptor lifetimes; the rehearsal does not bound a blocked diagnostic sink after the engine exits, model OS scheduling guarantees, authenticate a channel, or establish continuous Dot/desktop operation.

## Verification

The same 13 canonical snapshot bytes were observed across the real process pipe as in the independent incremental rehearsal. Separate writes fragmented header and body. Empty/unfinished EOF, partial header and payload, oversized/zero-length, invalid payloads, count ceiling, older revisions, new or old epoch frames, and genuine producer failure were exercised. Closing the read descriptor before starting the producer still yielded the exact final risk digest and revision 12 on stderr. This .NET console runtime did not positively detect/report Linux EPIPE; no reader detection is claimed.

Fresh-context Astra reviewed framing, bounds and process distinctions and independently ran the closed descriptor test. The complete-client report hash is `a686eeb6c769b400d0ec438a7013ec60d72ce07224d25167feb3833e8b21ed99` in UTC and America/New_York.
