# Rehearse losing an engine child after an observed paper partial fill

This is the finite Linux fixture test for the original emergency recovery
requirement (§03 and §12): the engine actually applies a partial fill and
then dies before durable engine state reflects it. It is separate from the
[checkpoint wrapper interruption](dot-host-rehearsal.md), which stops the
writer after the finite engine child has already exited.

Build and run [offline acceptance](acceptance-runbook.md), or focus the test
on its trusted existing Release:

```sh
python3 tests/verify_partial_fill_loss.py /absolute/path/to/Egm.Replay.dll /existing/evidence-directory
```

The separate package-free test executable is built with the existing local
.NET SDK, with an empty NuGet source list. It is not an entry point of the
ordinary Replay CLI. The test is for the supported Linux SIGSTOP/SIGKILL
process ABI; it launches only private finite test children. No credentials,
broker, actual model, user workstation or long-running service are used.

## Observe the exact execution boundary

1. The actual original checkpoint CLI produces the known r4 receipt.
   The supervisor separately pins and syncs it in the engine directory.
   Checkpoint r4 has held 2, working buy B with 2 reserved, and a recorded
   cancel request; it is historical, not current or a confirmation. The
   unchanged Release files and all tape inputs are captured into private
   test directories and separately bound by exact byte fingerprints.
2. The separate test host calls the existing verified Release's native
   checkpoint/resume path with a **test-only synchronous Stream**.
   It loads the captured Replay assembly and checks the actually loaded
   Snapshot dependency against the trusted Release index. After emitting
   actual restored r4, the unchanged incremental authority applies scripted
   F2. The native framing path writes r5 to a real stdout pipe. Only in
   this test Stream's r5 `Flush`, after the whole frame reaches the pipe,
   the child stops itself. If externally resumed, it throws rather than
   returning to another native Advance.
3. The independent supervisor owns only the read ends. It observes the
   actual PID's SIGSTOP status via `waitpid`, validates exactly framed
   r4/r5 and the gate trace, and syncs/rereads a separate copy before killing
   the child. It sends SIGKILL and reaps that same PID, then requires EOF
   with no trailing data. Only then does it retain the process-loss
   evidence. A timeout, early exit, wrong frame or stop position, extra
   frame/trailing bytes, or missing durable capture cannot qualify. The
   original engine directory still contains only byte-identical r4.
4. A separate fresh verifier calls the unchanged native **inspection**
   path, which reconstructs only r4's historical prefix. It independently
   validates the pinned observer capture and process-loss record, same
   source/rebound epoch, exact typed successor, action F2 at quote line 7,
   and held 3/reserved 1. It does not apply F2 a second time or use the
   retained observation as an engine checkpoint. A stale, wrong, missing
   or changed proof is not accepted. The verified observation itself also
   cannot unlock: `current` stays null and the fixture `RecoveryLock`
   stays set. The witness does not contain a later cancellation
   acknowledgment or a refreshed market/account state.

These observations prove a real child loss inside a **test-only** Flush
barrier. Normal stdout backpressure and the ordinary resume CLI don't
provide this barrier. The evidence does not authenticate a producer, prove
power-loss durability or a real broker fill, or authorize automatic
recovery, flatness, shutdown, or more orders.
