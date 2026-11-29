# Rehearse a synthetic paper session close versus hold

This finite offline example compares two policies on the same fictional
`DEMO` session, quotes, calendar observations, and native order management.
It does not set an actual exchange's hours, select a strategy policy, use a
wall clock, carry a position into another session, or claim any overnight,
reconciliation, protection or shutdown readiness.

From a trusted x86-64 Linux checkout with procfs, a local .NET 10 SDK and
Python 3.11+, use a new evidence path with the offline suite. Supply the
four exact expected SHA-256 pins retained independently of the files:

```sh
evidence="$HOME/egm-session-boundary-evidence"
bash tests/run_offline.sh "$evidence"
run="$evidence/build/bin/Egm.PaperSessionBoundaryEvidence/release/Egm.PaperSessionBoundaryEvidence.dll"
f=fixtures/synthetic-paper-session-boundary
dotnet "$run" rehearse \
  "$f/plan-v1.json" 5ca054d4dd7bb24a8048c8071d2cfc39dfcdead2c97e83648dcd800049261b24 \
  "$f/quotes-v1.jsonl" ab7ba346e39d00d3b7c4bd814c6e96beef6270786f178310ffb48c6e1d16734f \
  "$f/management-v1.json" 7b8343258b3cbe69eaac5168ec6e7e7ab601cc943e195a96b68d4ec27137dca8 \
  "$f/calendar-v1.json" 8bc6b349ad041a25a22c841aaaac75d3389480e171d615a5475b6aef43317e19
```

## Schedule versus observed cut

- One date, scope and explicitly authored open, entry cutoff and session end
  are bound across the inputs. They are strict increasing UTC ticks of
  100 ns since the fixture's midnight. A quote's native source and receipt
  are distinct. A separately authored pulse is placed strictly between
  physical receipts (or outside the first/last quote with the same ordering
  checks). A retransmission cannot supply a new pulse. Equal-time physical
  quote rows have their original file order. EOF is not a clock event.
- The **first observed** quote receipt or pulse at or after the entry cutoff
  closes entries before that cut's actions, even with no fills or holding,
  no open order, or a halted or stale quote. Pre-open price actions are
  withheld without starting Drain. If the first observed cut is at or after
  session end, both transitions are recorded at that actual observed cut;
  the report does not backdate either event.
- The real native Drain preserves held and working leaves, requesting cancel
  on a working buy but not a working sell. A pending buy may still get a
  real native paper fill on a qualifying in-session quote. Only a native
  terminal fill or confirmation releases the remainder. Existing authorized
  fixture management, including working sell fills before end, is
  independent of the close policy. New ordinary sells in this fixture are
  pre-cutoff only. A bound request or confirmation can be processed after
  end; no new price action or modeled fill can use a quote received then,
  even when its earlier source time and native quality are otherwise valid.
  That is a fixture restriction, not evidence that an order cannot fill
  outside this rehearsal.

## What the example shows

At 14:30:04 UTC the exact pulse closes entries in both arms: four units
remain held and the last buy leaf is cancel-pending. The native confirmation
cancels that last leaf, then the same Ready row's otherwise eligible new
buy is denied. The **hold** arm never attempts the sealed automatic reduction
and reaches the end with four open units.

The **close** arm has one sealed sell offer on physical row 7, before the
row's actions. A fresh Ready quote must be physically and temporally later
than the observed cutoff and any native working-slot release, with its source strictly
after those events. The slot must be empty and actual held units must match
the sealed quantity. A same-row cancel cannot make the offer eligible. A
failed offer is not silently repriced, resized or retried. Once the native
sell of four is accepted, only a separately sealed, later physical callback
with Ready market data and source strictly after the sell receipt can record
an actual native paper fill. The same row and a later row with equal source
are withheld. The final eligible callback is one 100 ns tick before the end
and fills four at the native bid of 96. The close result therefore has zero
modeled held units or working leaves; this is **not** a verified flat account.
With a missing/late callback it can end with all or part of the sell still
working. End observations are reported separately from final post-end cancel
observations. Neither arm promises a fill or reports a protection badge.

The separate executable uses the unchanged native quote parser, gate, paper
processor and fill calculation. It captures bounded ordinary local files
without links. Complete pin, scope, calendar/pulse, physical quote and
action/callback preflight occurs before either arm invokes a native control
or writes evidence. A structural refusal has no partial report. The
deterministic report contains actual typed outcomes and separately labeled
withheld actions; it is not a durable order journal. Independent legacy
native policy/fill and actual call-trace checks enforce the distinction
between native transitions and displayed flags. Ordinary Replay commands,
checkpoints, the holding-time stop and portable UI formats are unchanged.
