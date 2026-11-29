# Distinguish two native paper-control branches at the same snapshot

The existing v1 cursor carries the native paper action revision. Between
actions, changing entry mode or a working order's cancel-pending state
can leave every byte of that cursor unchanged. The [recorded Paper view](omarchy-paper-order-telemetry.md) still describes only its selected sealed
branch. This separate headless check observes the actual scripted branch
in the producer rather than joining a second recording.

A serial local producer captures the entire original native paper frame
and the full typed working order from **one** authority at each cut. A
separate observation sequence advances across the between-actions control
and across ordinary paper actions. The selected branch, three fixed input
pins, exact earlier observation and current native observation are bound
in each envelope. The two sealed scripts select either Pause or Drain at
r3; they are not an input channel for commands. Neither branch changes any
default route, historical order capture, v1 wire, or Preview mode.

## Run both endpoints locally

Use the trusted .NET 10 release, Linux with procfs, and Python 3.11+.
Obtain the producer from the complete local guard or build the existing
`src/Egm.PaperOrderTelemetryEvidence` project. The receiver uses the trusted
checkout's `ops` helpers. Supply the independently retained pin for the
specific fixture branch; do not hash an unknown pipe to select its pin.
For example, from a trusted checkout in a Bash-compatible shell:

```sh
set -o pipefail
dotnet "$telemetry_dll" capture-sequenced-control drain \
  fixtures/synthetic-quotes.jsonl fixtures/synthetic-risk-scenario.json \
  fixtures/synthetic-risk-policy.json |
  python3 -I ops/inspect_sequenced_paper_control.py drain \
    3a3122bd894186adc7f0bf4ab4a92a40972f800366699a1dfb5114c2ea2406fe
```

For Pause, select `pause` on both sides and use
`7a8d737505ddc0c02812fc05772be9f712dcc53f53c7f177df46815a158ad451`.
The emitter uses a complete immutable captured input and buffers the
ordered observations until it verifies all native actions and terminal
risk for that script. Its binary output isn't a terminal display. The
receiver accepts a dedicated anonymous Linux pipe, not a mutable file,
command input, or a socket. It waits for bounded physical EOF and
validates the entire selected transcript before writing any observation.
It validates content and EOF, not the emitter's exit status; check both
with the shell pipeline above. If result delivery itself is interrupted,
a reader might receive partial bytes; require a complete result and a
successful pipeline.

## What the two sequences show

- Both branches emit exactly fourteen observations. Sequence 3 is
  revision 3: held 2 and B with two buy leaves, not cancel-pending.
- Sequence 4 is **still revision 3**, with byte-identical v1 state.
  The actual Pause branch changed entry mode only. The actual Drain
  branch also set B cancel-pending without releasing its two leaves.
- At revision 4 a native cancel request is accepted in Pause and returns
  `alreadyPending` in Drain. In both branches the next genuine fill
  moves one working buy unit to held. The v1 bytes reconverge at revision
  5 and at the final revision, but the separately verified terminal
  native risk digests and observation heads remain different.
- The resulting receipt is historical after EOF, not a current account
  observation. There is no displayable last-known state on a missing,
  wrong-scope, stalled or corrupt transcript. A mixed tail, repeat,
  skipped ordinal, opposite valid branch or extra bytes cannot promote
  an earlier observation. Neither branch ends flat: each has 3 held
  and no working order in the fixed fixture.

The fixture pins verify exact bytes against independent expectations,
not the identity of a real sender, market, or account. This does not
add a control endpoint, authentication, live updates, device access,
provider access or trading authority.
