# Rehearse a synthetic holding-time stop

This is one offline native-paper exercise for a fictional long-only `DEMO`
position. It is not a timed service, venue time-in-force, unattended order,
real-time measurement, or live risk policy. The finite rule and threshold
are fixture settings. It does not contact a data, broker or model provider
and does not run on the user's computer.

With a local .NET 10 SDK, Python 3.11 and x86-64 Linux with procfs, use the
offline suite and the independently retained pins for the example inputs:

```bash
evidence="$HOME/egm-holding-time-evidence"
bash tests/run_offline.sh "$evidence"
time_stop="$evidence/build/bin/Egm.PaperTimeStopEvidence/release/Egm.PaperTimeStopEvidence.dll"
f=fixtures/synthetic-paper-holding-time
dotnet "$time_stop" rehearse \
  "$f-plan-v1.json" 3072674c061fe58992fb790d93d0db46cc11f4eda48ef74ebc10b39f6d97ea28 \
  "$f-quotes-v1.jsonl" f7d6a127c632eb2e1da5b707a2bf5bd33adf6d5a642bd258912ce1ee454197f3 \
  "$f-management-v1.json" 8b770a1e8cba149e2366487515459bbae13af86acfec1acc0381d1a671c4796d \
  "$f-clock-v1.json" 3383f953a993363fcac02f85a0479e16df6f0988d69d3d781c7405149703789e
```

The separate fixture contract fixes the source, instrument and UTC date. All
ticks are exact 100 ns increments from that date's midnight. Independently
expected hashes bind four bounded regular files; they do not authenticate a
recording or a clock. All physical quote rows, clock pulse positions,
management actions and callback identities are checked before the first
native action. The ordinary native replay, Marked Loss, and portable demo
modes do not use the new dispatcher.

## Timed holding, not order expiry

1. Start the holding duration from the **receipt of the first actual positive
   native buy fill** that creates the position. Intent, ask observation,
   later partial buy fills and duplicates do not start or reset it. There
   is no expiry without an acquisition.
2. Compare the scheduled due tick with the current observed cut. An authored
   clock pulse is independent of quotes and must fall strictly between the
   surrounding physical receipts (or after the final receipt if explicitly
   supplied). It follows all actions on the preceding row; pulses tied to
   a quote receipt are not allowed. An exact retransmitted pulse is inert.
   Native quote receipt is a separate observed cut. Without a due pulse,
   a later quote may first reveal the elapsed time; do not fabricate a
   timely stop during silence. EOF itself is not a clock observation.
3. At the first observed cut at or after due, the real native Drain closes
   new buys and requests cancellation if the buy is still working. It
   preserves pending leaves and actual fills; only a native confirmed
   cancel or terminal fill frees the remaining slot.
4. Check at most one reducing submit before the native actions of each
   physical quote. A timed stop or a cancellation on a quote cannot make
   that same quote a subsequent offer. A quote must be native Ready and
   physically later with a source and receipt after the observed stop.
   After a pending buy release, require a later physical quote whose
   source is also strictly after that native release receipt. A working
   order still occupies the slot. The fixture permits exactly one
   reducing submit for its independently prebound quantity; if actual
   held units differ, do not resize or submit.
5. Accept a separately authored simulated fill callback only after the
   accepted reducing submit: a strictly later physical native Ready
   quote with source and receipt strictly after the submit receipt.
   The callback uses the actual native sell-side price. A submit is not
   a fill; a skipped callback is not a new native rejection. Exact
   repeated callback IDs have no new effect, even if the first copy was
   withheld. There is no fill or quote inferred from market liquidity.

## What the worked example proves

The first native fill is three units at 14:30:02; one more fills at 14:30:03
without resetting the two-second hold. A pulse at 14:30:03.9999999 is too
early. The 14:30:04 pulse stops new entries in the interval between physical
quotes. Held units stay four and the last buy leaf stays pending. The next
Ready quote has source time exactly 14:30:04 and cannot supply a new offer.
The Ready row with the actual cancel confirmation cannot supply a
post-cancel offer on that row; an otherwise admissible buy there is denied.
The following native Halt still does not allow a reduce.

The recovered Ready quote at 14:30:04.20 submits an actual working four-unit
native sell, with no fill yet. A callback received at 14:30:04.24 cites a
quote whose source equals that submit receipt, so it is withheld. Only the
separately authored later callback fills four units at the native bid of
96, leaving no holding or working order **in that fixture**. If the tape
ends earlier, the last report can still show an open holding, a pending
buy, or an active reducing order. A stop limits new entries; it does not
guarantee a fill, real flatness, or a loss bound.

The suite verifies the actual ordinary native baseline, native call order,
strict tick equality and one-tick edges, late and absent pulses, pending
partial fills, unready and tied sources, deduplication, open ends and zero
native calls when a re-pinned late input is malformed.
