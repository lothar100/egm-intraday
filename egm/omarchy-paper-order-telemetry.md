# Read sealed Paper order and position telemetry

The opt-in Paper view shows which order was working, its side and remaining
units, and the difference between a native cancel request and confirmation.
It shows separately recorded holdings, buy reservations, and actual simulated
fill deltas. This is a finite Linux local replay projection. It is not
a trading status endpoint, subscription, watchlist of real symbols, or
claim of a real account, service, market or working order.

## Build the exact synthetic evidence

From the trusted checkout with the local .NET 10 SDK, Python 3.11, and a C
compiler, choose a new offline evidence directory:

```sh
evidence="$HOME/egm-paper-order-telemetry"
bash tests/run_offline.sh "$evidence"
native="$evidence/build/bin/Egm.PaperOrderTelemetryEvidence/release/Egm.PaperOrderTelemetryEvidence.dll"
dotnet "$native" capture fixtures/synthetic-quotes.jsonl \
  fixtures/synthetic-risk-scenario.json fixtures/synthetic-risk-policy.json \
  > "$evidence/paper-order-attachment.json"
```

The sealed attachment is exactly 12,894 bytes with SHA-256
`f4ac01aa8658e0adf29bbb2a243ce3d8e4ddff9aecdd131ee565981fa6630807`.
The command captures three exact independently compiled input pins and
reads each genuine frame and typed working state from the native replay
authority. It emits all 13 rows after successful terminal verification.
The UI checks the entire regular file and exact receipt pin before reading
a frame or initializing GTK. It holds verified bytes in memory for
menu/reopen, and only joins an exact selected run, epoch, revision, digest
and decoded state. No future evidence appears before its own observed cut.

The existing checkout-only Preview accepts
`--native-paper-order-telemetry-plan <first-read-fd> <spare-read-fd> <attachment>`,
or `--gtk-paper-order-telemetry` with the same arguments for the explicit
Wayland preview. A trusted launcher supplies two distinct inherited
anonymous pipe readers, numbered above standard I/O. The first streams
the existing `Egm.Replay.dll snapshot-pipe` framing using the same three
fixture files and max quote age of 250 ms; the dormant reader can carry a
later frame from the same branch after explicit reattach, or EOF. Headless
test drivers can pace individual native frames to observe each revision;
the GUI shares one latest-state mailbox and may skip a paint. This is not
included in any portable capsule. The runner's
`reports/paper-order-telemetry.json` contains a captured successful native
headless traversal; the tests also drive the real GTK callbacks through
a test ABI double, not the user's compositor.

## Read the state changes

| Cursor | Matching recorded synthetic evidence |
| --- | --- |
| r3 | Held 2; B is a partially filled buy with 2 leaves, not cancel-pending. |
| r4 | Same held and reserved quantities; B is now cancel-pending. The cancel did not release its leaves. |
| r5 | A further native buy fill raises held to 3 and leaves 1 buy unit cancel-pending. |
| r6 | The recorded confirmation removes the last working buy leaf, without changing held 3. |
| r10 | Held 4; buy reserve is zero, but S is a working sell with 4 leaves and no fill on that action. |
| r11 | A recorded native fill sells 4; no working order at this cut. |
| r12 | Completed recorded replay, not a live account or shutdown claim. |

If a valid frame has no exact sealed match, there are no detailed values.
An attached repeated or older frame alone cannot clear stale state.
After EOF or disconnection, any previously matched values are visibly
marked as historical, not current; absence of evidence is not zero or
no working order. Opening, closing and re-opening Paper does not make
a replay or engine call.

**The snapshot cursor does not attest these extra fields.** The current
v1 native wire can stay byte-identical if a separate control changes
entry mode or sets cancel-pending between snapshots. The added detail
describes only the specifically sealed no-control fixture recording that
matches that cursor; it is not a reading of such another branch. The
tests demonstrate the real byte-identical control change. Existing native
wire, other window roles, commands and portable profiles are unchanged.

For a separate headless proof that distinguishes actual Pause and Drain at the same v1 cursor, see [sequenced paper control observations](sequenced-paper-control-observations.md). It does not change this recorded view.
