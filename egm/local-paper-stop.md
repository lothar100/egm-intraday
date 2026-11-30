# Pause or drain the same running local paper simulation

This finite synthetic operator session is separate from the ordinary app playback and from the preselected [Pause/Drain evidence](synthetic-paper-controls.md). It starts one sealed demonstration authority, which runs its **scripted** Buy B and F1 before displaying current revision 2. Opening that already-existing state for comparison, confirming a stop, or reading these docs creates no new order. After confirmation the same native authority continues the sealed tape; a later reducing sell may be admitted and filled by that tape. This is not a way to connect to, kill, pause or inspect another process, service, broker, account, live trading session or the existing Omarchy app.

## Before launch

Use a trusted clean checkout, locally verified physical .NET 10.0.14 and Python 3.11+, and the separately verified Release type for the existing `Egm.PaperOrderTelemetryEvidence` project. The deterministic frozen reply shape and checked command are under the new separate local scope. Use the closed offline SDK build (empty NuGet source, no network/fetch, `--artifacts-path` outside checkout, `--warnaserror -m:1 -nr:false -p:UseSharedCompilation=false`) from the exact reviewed checkout. The optional guard below exercises its actual binary and the unchanged earlier Replay control entry point.

Keep the exact build inventory digest independently before handing material around. Its format is five lowercase SHA-256 lines in this fixed order, two spaces then basename, ending in LF. Their digest is not a signature or attestation; calculate and retain it only from a genuinely trusted complete build:

```sh
(cd "$verified_telemetry_release" && sha256sum -- \
  Egm.PaperOrderTelemetryEvidence.deps.json Egm.PaperOrderTelemetryEvidence.dll \
  Egm.PaperOrderTelemetryEvidence.runtimeconfig.json Egm.Replay.dll Egm.Snapshot.dll)
```

Also retain the physical absolute dotnet executable digest and the [single physical runtime inventory digest](paper-clocked-pilot.md). In the initiating **foreground terminal**, with input and output on the same terminal device (not split, piped or redirected), start the local operator:

```sh
python3 -EB ops/local_paper_stop.py "$verified_telemetry_release" "$saved_build_pin" \
  "$trusted_absolute_dotnet" "$saved_host_pin" "$saved_runtime_inventory_pin"
```

The supervisor verifies the material and uses one owned child with anonymous pipes and no network/listener. Wait for its verified current preview. Then type `pause` or `drain`, and wait for the fresh displayed confirmation text for that exact choice and preview. Enter that text separately. Pasting a selection/confirmation ahead of the fresh challenge, wrong or expired confirmation, and EOF without confirmation do not send a command. The supervisor verifies the same foreground terminal device before launching and again immediately before sending the command. This local check does not authenticate a human or grant permission for a real system. The child has its own single-owner, 20-second monotonic command admission window; the terminal supervisor gives a separate conservative interval and separately bounds data collection/cleanup. A nonce and exact opening mode/run/epoch/revision/digest prevent replay from another launch. Only one canonical bounded command and physical command-pipe EOF are accepted.

## Read what happened

| Confirmed choice | At revision 2 | On the native tape | Completed synthetic revision 10 |
|---|---|---|---|
| Pause | Closes entries; no cancel request | F2 fills one more unit. The unsolicited cancellation is rejected; B remains working, so the reducing order is refused. | Unresolved: 3 held, 1 reserved buy with B working. |
| Drain | Closes entries; requests cancel without releasing the 2 reserved units | F2 still fills. Ordinary cancellation clears the final unit. The reducing sell is then admitted; stale-quote fill is refused, and a later eligible fill reduces the residual. | 0 held, no working order. This is synthetic-only. |

A successful view validates every opening and subsequent native row for the selected branch against the exact scenario, verifies the terminal, and waits for both physical output EOFs and clean exit before success. It neither guarantees protection nor establishes brokerage flatness or safe shutdown. If collection fails after a possible command write, the outcome is **unknown**: no automatic retry, no rollback, no stale success. Closing the local demo or starting a fresh instance is not recovery. No durable command store, restart authority, authenticated remote actor, shadow trading or receiving app control toggle is added. The command uses the same native authority seen in the preview, not a canned branch spool.

## Reproduce offline

```sh
python3 -EB tests/local_paper_stop_guard.py "$verified_telemetry_release" \
  "$trusted_absolute_dotnet" "$new_test_evidence"
```

This separate guard uses real owned PTYs for both confirmed branches, the actual native command and separate existing control oracle for opening/terminal rows, malformed/late/EOF/cross-launch refusals, and bad collection after a genuine application. It does not amend the ordered existing runner or publish an app.
