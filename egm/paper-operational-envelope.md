# Run a bounded native paper rehearsal and retain its limits

This finite Linux supervisor is a **test of the local operational envelope**,
not a one-day rehearsal, supported host qualification, persistence claim,
availability check, service, market-latency benchmark or financial analysis.
It starts no listener or background job. It uses the existing synthetic
native paper engine and the already established restart fixture, without
changing the engine, risk report, wire, or earlier restart tools.

## Freeze one local test profile

Use Python 3.11+ on Linux, a trusted installed .NET 10 runtime, an already
checked Release bundle, and the saved SHA-256 of its four fixed checksum
lines from the [Release protocol](reproducible-paper-release.md#2-build-verified-git-inputs-independently).
Use the direct absolute regular executable named `dotnet` (not a symlink)
from your vetted local runtime. Keep its executable SHA-256 independently.
Pinning this one host file checks that file's bytes, **not** attestation
of the runtime installation or protection from a hostile same-user writer.

An illustrative **synthetic test-only** plan, not a recommended operator
threshold:

```json
{
  "schemaVersion": 1,
  "protocol": "synthetic-paper-operational-envelope-v1",
  "purpose": "syntheticTestOnly",
  "trials": 2,
  "childWallMs": 12000,
  "stdoutBytes": 8163,
  "stderrBytes": 119,
  "combinedStreamBytes": 8282,
  "stagedPayloadBytes": 8388608,
  "retainedPayloadBytes": 28884,
  "trustedRuntimeHostSha256": "<separately retained host executable digest>"
}
```

Keep the reviewed plan's exact bytes and SHA-256 separately. Pick a new
private location outside the checkout; an existing destination, including
a symlink, is never overwritten.

```bash
python3 -B ops/paper_operational_envelope.py run "$plan" "$saved_plan_sha" \
  "$release_dir" "$saved_release_sha" "$trusted_absolute_dotnet" "$new_output"
python3 -B ops/paper_operational_envelope.py verify "$new_output" \
  "$saved_plan_sha" "$saved_release_sha" "$saved_receipt_sha"
```

The plan allows one or two serial trials and whole-number bounded limits.
No field can supply a command, runtime path, arguments, environment,
dataset or unrecognized option. The fixed native build and exact synthetic
fixtures are captured and staged once; no SDK, Git, internet access or
other application is needed to run the locally trusted executable.

## What the envelope verifies

Each trial runs an uninterrupted native worker, a new cut-4 checkpoint
worker and a fresh resume worker, in that order. A revision-12 diagnostic
must match the published synthetic terminal risk digest independently of
the complete stdout transcript. Exact native raw oracles, strict frame
length/canonical JSON, revisions, contents and epoch-only handoff are
checked. The restored historical cut retains 2 held and 2 reserved on a
cancel-pending buy; the next actual synthetic F2 fill moves those to 3
held and 1 reserved. The native fixture has 23 quote rows, 11 authored
actions and a 1.800-second first-to-last receipt span. That last duration
describes the **authored tape**, not observed operating duration.

- **Owned limits:** Start with a fixed staged payload cap and apply
  individual stdout/stderr and combined pipe byte caps and a monotonic
  wall deadline to each direct child. A cap allows exact equality; a
  next byte proves a stop without being retained. Drain the two pipes
  fairly in bounded reads; while observing direct child status, check time
  even if a child stalls, stops or closes both pipes. Stop on the first
  observed reason, signal only the still-owned unreaped direct child if
  necessary and reap with `wait4`. A deadline **triggers** a stop;
  it cannot promise a kernel reap deadline, descendant cleanup or cleanup
  after the supervisor itself is killed. The exact trusted workload has
  no child-process tree. An ordinary child exit must have been observed
  strictly before its deadline; cleanup after observation is separate.
  When the combined and named stream limits tie for the next byte, the
  named stream limit is reported.
- **Empirical accounting:** Report launch-to-reap wall and separate
  supervisor elapsed time per invocation, plus Linux `wait4` user/system
  CPU microseconds and that child's peak RSS in **KiB**. RSS peaks are not
  additive; parent and descendants are not recorded. CPU and memory are
  observations, not enforced limits. Do not conflate them with tape time,
  broker latency, or an estimated percentile with these few samples.
  Stage counts are ordinary file **logical payload bytes** written by this
  wrapper, including the 299-byte checkpoint when staged. Retention counts
  only independently checked kept stdout/stderr, not fixed bounded
  metadata, disk allocation, file-system caches or arbitrary process
  writes. Observed pipe bytes exclude the one-byte cap probe; total child
  production after a stop is unknown. Unchecked child text is not exported.
- **First-stop evidence:** On a controlled stop, no later stage or trial
  starts. `run` emits status `incomplete` and returns nonzero, with no
  completed equivalence/risk claim. Previously checked stages are kept
  as historical evidence only. On an unexpected publication failure,
  there is no finalized receipt; a partial directory is not reusable or
  a successful run. There is no disk-full, crash durability or restart
  guarantee for the supervisor itself. The marker is created last.
- **Separate evidence:** `semantic.json` is derived again from pinned
  raw native artifacts, while `measurements.json` reports local empirical
  observations (not recreated by verification). `verify` checks its
  bounds and cross-accounting, artifact membership and exact pins. It
  can verify an `incomplete` artifact without calling that a completed
  rehearsal. It does not validate who supplied the bytes or independently
  authenticate empirical timings.

The offline suite uses actual native children plus closed test-only
process scripts for SIGSTOP, closed-pipe hangs, stdout/stderr floods,
signal and publication faults. It retains one empirical sample outside
the deterministic report-checksum directory. Actual day-long
qualification remains **not run** and still needs an independently
supported worker lifecycle, a separately approved profile, and authorized
inputs. None of the test amounts or timings establishes live readiness.
