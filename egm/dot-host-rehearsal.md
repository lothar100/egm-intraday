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

## Observed result

During one Dot cloud rehearsal, the first task ended after the cut-4 child completed and the private 1,309-byte envelope was published. A separate invocation of the work later saw the same selected workspace and matched the out-of-band envelope SHA-256 `d4ea5abec7d97a5cecb6a18d0f35c944f0303dd1e018bb327cb59156ba7e61bd`, before running the recovery child. The earlier command and freshly started recovery ran with external network sockets denied; no persistent process ran between them. The recovery used .NET 10.0.14 and the unchanged tested release of `a1cc81a783441bc7ddf9df47ad52c796e5026081`.

Restored revision 4 showed two held units and two reserved on buy B, with the cancellation request already accepted. The next fill raised holdings to three and left one reserved. Revision 12 matched the independently pinned final risk report SHA-256 `86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025`. The recovery process exited and the saved envelope was unchanged. Controlled copies proved wrong/missing pins, duplicate publication, pending-only output, altered build bytes and an internally rehashed invalid receipt fail without successful output. A separate fresh-context Astra review checked the private/atomic handoff and the distinction from service availability.

## Remaining acceptance gates

- **Persistence scope:** this demonstrates retained files between two observed invocations of the same selected workspace, and a fresh finite process. It does not establish uptime, automatic restart, cross-worker or cross-host retention, storage after an abrupt crash, continued processing while no task is running, or available inbound routes.
- **Dot runtime:** identify a documented supported lifecycle for the intended paper worker and the allowed persistence bounds. Then separately authorize a bounded availability/recovery trial with explicit stop rules. Do not use a shell job or heartbeat as a substitute for a supported host.
- **Private Omarchy connectivity:** choose and authorize a documented, authenticated read-only path before any endpoint, tunnel, or device access. An independently authorized local Wayland check can verify native window behavior without a Dot endpoint.
- **Market data and real orders:** unchanged; no connector or credentials were used. Synthetic state never grants market-data or order authority.
