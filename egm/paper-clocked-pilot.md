# Run a short, clocked synthetic paper observer

This is a **four-second operational pilot**, not the requested full-day rehearsal. It holds one local Linux observer across three slots, anchored at 0, 2, and 4 seconds, with an actual native proof at the terminal slot. Every slot runs the original finite reference, checkpoint, and resumed processes, and compares their exact outputs and terminal risk to the existing oracles. The fixture's 1.8-second authored quote span is separate from the observer's elapsed wall time. Nine subprocesses across three slots are not one continuous engine, three independent strategy trials, market latency, or paper profitability. A day-length command and automatic resume do not exist.

Use trusted x86-64 Linux code and an already checked Build Release and .NET 10 native runtime. The host executable and all files in exactly one installed hostfxr version and one Microsoft.NETCore.App runtime version are inventoried; this does not attest the OS, runtime provenance or dynamically loaded system libraries. Obtain and keep that digest through a trusted workflow independently of a receiving directory:

```sh
python3 -I ops/paper_clocked_pilot.py runtime-inventory "$trusted_absolute_dotnet"
```

Freeze the exact plan bytes and keep their SHA-256 and the selected existing paper Release pin separately:

```json
{"schemaVersion":1,"profile":"short-synthetic-paper-observer-v1","releaseSha256":"<trusted release manifest pin>","runtimeSha256":"<trusted runtime inventory pin>"}
```

Run in a new, empty trusted directory outside the checkout and retain the returned **completion** digest independently. Do not put the plan or keys into that directory.

```sh
python3 -I ops/paper_clocked_pilot.py run "$plan" "$plan_pin" "$release" "$trusted_absolute_dotnet" "$empty"
python3 -I ops/paper_clocked_pilot.py verify "$empty" "$plan_pin" "$saved_completion_pin"
python3 -I ops/paper_clocked_pilot.py inspect-prefix "$empty" "$plan_pin" "$independently_saved_slot_pin" 0
```

The fixed grid uses Linux boot ID, monotonic time, suspend-inclusive boot time and UTC independently. The bounded sample and discontinuity checks cannot prove activity between samples. A late slot, clock discontinuity, bad resource bound, unverifiable native process, changed runtime inventory, lost output directory identity, or interruption refuses completion; no catch-up or backfilling missed slots. Per-stage native child wall/output limits apply throughout, with wait4 direct-child CPU/RSS observations. Supervisor process CPU/RSS samples and stage logical bytes and filesystem headroom are separately reported, not whole-process-tree or kernel guarantees. Budget failures diagnosed from measurements do not provide real-time memory or total-system capacity enforcement.

The journal uses an exclusive directory lock and checks the directory inode before publication. It atomically links and fsyncs immutable header, observed slot files (exact child bytes and prior digest included), then writes a final completion record last. Failure can leave an unfinalized prefix or private pending file; never overwrite or continue one under a fresh owner. A parent-death signal protects the directly launched children in this trusted Linux workload only; this is not a general process-tree supervisor, cross-host lock, or protection from hostile same-user file operations. Verify requires every slot and the saved final pin, and will not promote a truncated suffix or reconstruct omitted data. Historical prefix verification requires your prior slot pin and never asserts completion even when its exact native bytes check out. A received hash detects substitution relative to the pin; neither timestamps nor resource metrics are authenticated by hashing. Final authorization checks already-observed INT/TERM after fsync of pending bytes and immediately before linking the completion record. A known stop before that check cannot complete. A stop racing after authorization may leave a linked completion file, but one observed before returning the receipt suppresses success. Preserve that uncertain file; do not recompute a missing trusted pin from it or retry into the same directory. A successful process exit with the intact receipt is the normal delivery boundary; this is not a promise to resolve every later signal race.

A future day profile still needs independently reviewed prerequisites and verified actual wall-time persistence, cadence and gaps, separate baselines with independent data, and predeclared exercise acceptance. Repeating these fixtures for more slots cannot substitute for those.
