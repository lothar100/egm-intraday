# Limit active synthetic paper runs and retain terminal exposure

The [evaluation queue](paper-evaluation-queue.md) limits historical scoring,
not active synthetic runs. This separate Linux rehearsal owns the actual
native `snapshot-pipe` processes admitted during **one finite invocation**.
It does not start a persistent worker, queue work for later, or activate a
strategy with an external market or account. Each profile uses the existing
binary and a frozen synthetic input; there is no model or provider.

## Run one of the fixed comparisons

Use trusted local Python 3.11+ and an x86-64 Linux .NET 10 runtime with procfs.
Keep the release inventory pin, exact plan pin and executable host pin from
trusted sources, separate from the files being opened. The original Release
inventory orders the four runtime members as shown here:

```sh
( cd "$release_dir"
  sha256sum -- Egm.Replay.deps.json Egm.Replay.dll Egm.Replay.runtimeconfig.json Egm.Snapshot.dll
) > /some/new/private/location/release-inventory.txt
```

Supply the SHA-256 of that independently retained inventory, not a digest
first computed from a suspect Release. Supply the installed local runtime's
absolute executable path and its earlier host SHA-256. The original trusted
Python helpers and fixed fixture files are adjacent within the checkout.
Neither the pins nor a completed invocation attest the system or the host's
entire runtime installation.

```sh
python3 -I ops/paper_active_roster.py fixtures/synthetic-active-roster-cap-1-v1.json \
  5908541314c849ed66a5dd1e8df011046545d895508aca9a6de3b560f2816247 \
  "$release_dir" "$release_pin" "$dotnet_host" "$host_pin"
```

Use `fixtures/synthetic-active-roster-cap-2-v1.json` for the same attempted
sequence with two slots. Its pin is
`0d533e14e9e71338fede69edc5fb2105c53ab8fff4c9e2a548bc2836791d0bea`.

## Read the lifecycle, not a process count

- Admission reserves a slot **before** a native child is started. A cap
  refusal starts nothing and doesn't queue the request. Exact retries link to
  the earlier result and never start a child. A fresh request for a previously
  denied, never-admitted profile can start only if there is space and the
  roster isn't indeterminate. An already admitted profile is never started
  again in the same invocation, including after verified release.
- The optional Genesis step reads only the exact first native frame from
  its owned pipe. It doesn't verify the remaining tape or release a slot.
  The small local pipe can backpressure the child until explicit settlement;
  the observed frontier is not autonomous engine or service availability.
- A settlement verifies the entire distinct native transcript, frame order,
  run/epoch/input and terminal hashes, physical EOF on **both** pipes,
  the exact native diagnostic, and a clean owned process exit. Only a
  verified terminal with **zero held, zero buy leaves, and no working order**
  releases a slot. A confirmed local process exit, a Genesis frame, or a
  terminal-looking prefix alone releases nothing.
- In the one-slot comparison, the first attempt to start the working-buy
  profile is denied while the flat profile is in flight. After the native
  flat proof, that attempt is still denied on retry; a different sealed
  request starts it. It ends with zero held but five working buy units, so
  the next request remains blocked even though the child exited cleanly.
  In the two-slot run both native children can be outstanding together;
  settlement releases only the flat slot and the newly admitted held-only
  run retains it at verified terminal.
- Other fixed profiles end with held units alone, a cancel-pending buy, or
  a working sell and **zero buy leaves**. All retain occupancy. No
  simulated fill, cancel, sale, restart or order-management action runs
  outside the native fixture. Neither the terminal report nor cleanup
  verifies a real account is flat or managed.
- Process/pipe/proof failure and unsettled plan end keep the affected
  occupancy indeterminate and stop further admissions in the invocation
  after a fault. An observed nonzero owned exit latches the roster before
  the next planned step; a clean exit does not release on its own. This
  check cannot prevent a fault racing after it. The deterministic report separates the fault and returns
  nonzero, unlike a normal business refusal. Invalid setup is refused
  before any child or success output. Bounded cleanup kills and reaps
  only owned fixture children; no external protection or durable recovery
  follows. Interrupted delivery of an already verified result can leave
  partial bytes; only a complete result with its expected exit status is
  evidence.

The offline suite independently runs the exact native profiles, observes two
live children across the admitted Genesis cut, and distinguishes held-open,
truncated, excess, wrong-version and nonzero outcomes from normal settlement.
This is per invocation. It is not a machine-wide governor, production
strategy admission, cross-task persistence, a broker reconciliation, or
permission to deploy or trade.
