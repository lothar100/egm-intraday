# Qualify a finite Dot task restart, not an always-on host

This operator runbook chooses one frozen synthetic paper run and verifies that its checkpoint survives a **real task/turn boundary in the same selected Dot cloud workspace**. Each command starts a short local process, waits for it to exit, and leaves no listener or background work. No broker, funds, provider, desktop or remote path is involved. This complements the same-invocation engine restart regression; it does not add another trading engine.

## Procedure

1. Verify the intended private source commit and an offline Release result, then use the directory containing the built Egm.Replay DLL, its Snapshot DLL, runtimeconfig and deps files. Leave the exact build files and frozen fixtures in place. Use installed .NET 10 and Python 3.11+ on Linux; use a network-denied execution context if required. Existing fixture and build bytes are pinned in the handoff. The supplied source SHA is an operator declaration, not an executable attestation.
2. In one task, reserve a new private state directory in the selected workspace and run:

   ```sh
   python3 ops/dot_restart_rehearsal.py checkpoint "$state" "$release_dir" "$verified_source_sha"
   ```

   This advances through four actions, exits the child, and publishes a single bounded checkpoint envelope by file flush/fsync, same-filesystem rename and directory sync. The new directory prevents accidental clobber by another harness invocation. It is a cooperative local experiment, not a tamper-proof or crash-durable storage guarantee. Record `checkpointEnvelopeSha256` outside the state directory. At the end of this task **nothing is running**: the held and working exposure is stale/unresolved; there is no verified terminal state, even if a read-only client can show last-known values.
3. End that task. In a separate turn or invocation, select the same cloud workspace; do not recreate the envelope or silently rebuild/repoint the binaries. Compare the original out-of-band SHA, then run:

   ```sh
   python3 ops/dot_restart_rehearsal.py resume "$state" "$release_dir" "$saved_envelope_sha"
   ```

   A fresh child reconstructs the prefix, verifies the exact embedded receipt, changes its fixture epoch and continues. It must preserve the buy reservation and accept the scripted fill before cancellation is acknowledged, then reach the exact final risk digest and exit. The envelope is not changed. A missing, partial, tampered or mismatched handoff fails, not “flat.” Stop at stale/unresolved rather than generating a different handoff and calling it recovered.

### Inspect without resuming

```sh
python3 ops/dot_restart_rehearsal.py inspect "$state" "$release_dir" "$saved_envelope_sha"
```

Use the saved out-of-band SHA, not a new digest from an interrupted or untrusted directory. A finite inspection verifies the same exact fixture and Release bytes, rejects any cut or quote line other than 4 before launching the replay, and compares the envelope again before printing. The view identifies the original checkpoint frame and its provenance, including exact build fingerprints and the operator-declared source commit (not an attestation). For the frozen fixture it shows two held units, two reserved buy units and working order B; the last recorded action is the accepted cancellation request, not a cancellation acknowledgment. The view remains stale/unresolved before and after a separate resume because it describes the same historical prefix. It writes no state files, does not advance to the next action and does not check service liveness. Missing, pending-only or wrong-pinned evidence gives no view.

### Resume into one verified headless view

Use engine and preview Release directories from the same previously verified offline run. When preparing the handoff, save the preview bundle SHA outside both the state and Release directories, separately from the envelope SHA:

```sh
set -o pipefail
(cd "$preview_release_dir" && LC_ALL=C sha256sum \
  Egm.Omarchy.Preview.deps.json Egm.Omarchy.Preview.dll \
  Egm.Omarchy.Preview.runtimeconfig.json Egm.Snapshot.dll | sha256sum)
```

The bundle digest hashes exactly those four lines in basename order: lowercase ASCII SHA-256, two spaces, basename, and LF. Supply only the digest field from the final line. Keep those files in place and do not substitute a digest recomputed from suspect files or a different build.

```sh
python3 ops/dot_restart_rehearsal.py resume-view "$state" "$release_dir" "$preview_release_dir" \
  "$saved_envelope_sha" "$saved_preview_bundle_sha"
```

The host validates the exact cut-4 handoff and engine/preview bytes before launch, then connects the existing resumed engine directly to one headless observer over an OS pipe. It leaves the envelope alone, waits for both children with one deadline covering drain and exit, and reports nothing on stdout unless both processes succeed, the producer's exact revision-12/risk diagnostic matches, and the observer's exact terminal JSON matches the frozen report. It rechecks the envelope, fixture and executable fingerprints before emitting a single historical result. These before/after checks detect drift; they do not authenticate the checked files, attest the supplied source revision, or make execution race-proof.

The terminal view marks the disconnected observer stale, selects the same run under the fixture epoch `pipe-restored`, and keeps Live unavailable. The observer report pin verifies that final JSON with its frame counters, not a digest of every intermediate frame; [direct wire parity is tested separately](snapshot-pipe.md#feed-a-fresh-reader-from-a-saved-checkpoint). Check `producer` and `observer` independently; neither is proof of a running engine. No service, native window, remote connection, production account or continuing process is started. `reports/dot-restart-view.json` in the offline evidence contains the build-dependent combined result.

## Observed result

During one Dot cloud rehearsal, the first task ended after the cut-4 child completed and the private 1,309-byte envelope was published. A separate invocation of the work later saw the same selected workspace and matched the out-of-band envelope SHA-256 `d4ea5abec7d97a5cecb6a18d0f35c944f0303dd1e018bb327cb59156ba7e61bd`, before running the recovery child. The earlier command and freshly started recovery ran with external network sockets denied; no persistent process ran between them. The recovery used .NET 10.0.14 and the unchanged tested release of `a1cc81a783441bc7ddf9df47ad52c796e5026081`.

Restored revision 4 showed two held units and two reserved on buy B, with the cancellation request already accepted. The next fill raised holdings to three and left one reserved. Revision 12 matched the independently pinned final risk report SHA-256 `86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025`. The recovery process exited and the saved envelope was unchanged. Controlled copies proved wrong/missing pins, duplicate publication, pending-only output, altered build bytes and an internally rehashed invalid receipt fail without successful output. A separate fresh-context Astra review checked the private/atomic handoff and the distinction from service availability.

## Same-running-OS process-kill regression

`tests/run_offline.sh` includes a bounded Linux regression, also runnable as `python3 tests/verify_dot_publication_crash.py /absolute/path/to/Egm.Replay.dll`. A test-only pipe barrier stops the real host wrapper after the finite checkpoint child has already exited. In separate scratch directories the supervisor sends SIGKILL at two stages: after the file fsync but before rename, and after rename but before any directory sync. Both writer processes are reaped; neither emitted a success acknowledgment. No background worker, service, connection or listener is started.

- **Before rename:** one pending file exists and normal recovery rejects it despite having the correct independent pin. Recovery never promotes the pending bytes; another prepare cannot overwrite that directory or the earlier good receipt. Treat the interrupted run as unconfirmed, not flat.
- **After rename, before directory sync:** immediately on the same running OS, the expected committed filename is visible, but the interrupted writer did not acknowledge publication. A wrong pin fails. For this deterministic control only, a matching digest obtained from a separately completed reference run permits a fresh resume of exactly those bytes: the previous cancel request remains pending, the next scripted fill raises holdings from 2 to 3 and leaves 1 reserved, and the final risk digest matches. This does not authorize inventing an expected pin from an interrupted file.
- The handoff reader now rejects non-regular final path components, including symlinks and FIFOs, and preserves the byte bound. This protects the cooperative local rehearsal from waiting on a pipe or reading a link in place of the receipt; it is not a tamper-proof store, ancestor-path attestation or a guarantee against concurrent edits.

The report records semantic states and pinned synthetic receipts, not process IDs, elapsed times, temporary paths, or the build-dependent envelope digest: `dot-publication-crash.json`, SHA-256 `8792876a8c1c4bc3459da758cf8bac4c693bc78e43a443251b0a4d7f33f76275`. This checks process-death visibility and bounded recovery, not OS crash, power-loss, remote storage durability, automatic restart, or feed behavior while stopped. The existing stale-reader, stale-quote and reconnect suites cover their own synthetic boundaries separately.

## Remaining acceptance gates

- **Persistence scope:** this demonstrates retained files between two observed invocations of the same selected workspace, a fresh finite process, and the above local process-kill outcomes on a still-running OS. It does not establish uptime, automatic restart, cross-worker or cross-host retention, storage across a kernel/host crash, continued processing while no task is running, or available inbound routes.
- **Dot runtime:** identify a documented supported lifecycle for the intended paper worker and the allowed persistence bounds. Then separately authorize a bounded availability/recovery trial with explicit stop rules. Do not use a shell job or heartbeat as a substitute for a supported host.
- **Private Omarchy connectivity:** choose and authorize a documented, authenticated read-only path before any endpoint, tunnel, or device access. An independently authorized local Wayland check can verify native window behavior without a Dot endpoint.
- **Market data and real orders:** unchanged; no connector or credentials were used. Synthetic state never grants market-data or order authority.
