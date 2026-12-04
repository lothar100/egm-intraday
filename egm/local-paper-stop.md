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

A successful view validates every opening and subsequent native row for the selected branch against the exact scenario, verifies the terminal, and waits for both physical output EOFs and clean exit before success. It neither guarantees protection nor establishes brokerage flatness or safe shutdown. If collection fails after a possible command write, the outcome is **unknown**: no automatic retry, no rollback, no stale success. Closing the local demo or starting a fresh instance is not recovery. The command uses the same native authority seen in the preview, not a canned branch spool. The optional record below retains a local observation, not a durable command store for an authority. No restart authority, authenticated remote actor, shadow trading or receiving app control toggle is added.

## Save and inspect a local Stop Case

Add `--record NEW_CASE_DIR` to the same operator command to reserve one case
in an existing owned local directory outside the checkout. The parent cannot
be writable by others; neither the parent path nor the case may be a symlink.
Nothing opens an existing case for execution. Keep the case until you have
reviewed the result and do not start another case to recover it.

With `--record NEW_CASE_DIR --print-reservation-sha`, the recorder also prints
and flushes the committed reservation envelope's SHA-256 before starting the
child. Retain it separately to identify this case's starting bytes after an
interruption. Publication can succeed just before the recorder stops, leaving
a reservation on disk whose digest never reached the console.

The reservation is committed before starting the native child but does not
say a child started. The recorded revision-2 preview is saved before the
prompt. Only after the fresh TTY confirmation is there an intent to send
that exact command. It is committed before any command byte may leave the
supervisor. The decision clock continues to run while saving; terminal
custody and the deadline are checked again before sending.

Later, without a terminal session, build, SDK, or runtime, read it:

```sh
python3 -EB ops/inspect_local_stop_case.py CASE_DIR
python3 -EB ops/inspect_local_stop_case.py CASE_DIR --expected-terminal-sha SAVED_SHA
```

To check that starting reservation, add `--expected-reservation-sha SAVED_START_SHA`
to either inspector invocation. The reader validates all committed phases. If
both pins are supplied, both must match. A matching reservation pin identifies
only the original reservation bytes. Child start, dispatch, fills, and later
exposure each require their own evidence.

If you need to compare independent provenance, keep the **terminal envelope**
SHA-256 from the original console separately. It is the digest of the entire
versioned final file, not of the native command, its LF-terminated pipe
bytes, or a snapshot. A matching independent pin compares bytes from a
trusted earlier observer; it does not authenticate a person, process, or
historical runtime. Without a pin the view is explicitly local recorded
content. The inspector does not start a process, resume an authority, or
repair a case.

- No terminal or intent: **no recorded conclusion**. An available opening is
  historical r2 only; the absence of an intent is not a no-send receipt.
- An intent with no terminal: **may have been sent, outcome unknown**.
  Nothing reruns. Saved r2 is the same last observation whether the
  supervisor stopped just before the write or lost the result after real
  application. It is not current exposure.
- An explicit no-write terminal: the original supervisor recorded that it
  never attempted the command write and reaped its owned child. This does
  not rule out earlier scripted actions.
- A synthetic terminal: reports the recorded command, cancellation state,
  later simulated fills and historical r10 exposure separately, after the
  original observer verified both pipe EOFs and a clean exit. Even the
  completed synthetic Drain with zero held/working says nothing about a
  current account, protection or safe service shutdown.
- Missing reservation, invalid evidence or a wrong independent pin:
  **outcome unavailable**. No fallback to a convenient branch.

Fixed owner-private files are bounded and published no-clobber after local
file sync; pending files do not form part of an inspection. A committed
file may be readable on the same running OS after interruption without
the original console having acknowledged it. These are local observations
under stable cooperative custody, not authentication, OS/power-loss
durability, disk-full recovery or continuity of a running authority.

## Reproduce offline

```sh
python3 -EB tests/local_paper_stop_guard.py "$verified_telemetry_release" \
  "$trusted_absolute_dotnet" "$new_test_evidence"
```

This separate guard uses real owned PTYs for both confirmed branches, the actual native command and separate existing control oracle for opening/terminal rows, malformed/late/EOF/cross-launch refusals, and bad collection after a genuine application. It does not amend the ordered existing runner or publish an app.

The separate recorded-case guard uses the same verified Release and actual
native branch results, then inspects process cuts and rejects invalid saved
records without starting a child:

```sh
python3 -EB tests/local_stop_case_guard.py "$verified_telemetry_release" \
  "$trusted_absolute_dotnet" "$new_case_test_evidence"
```
