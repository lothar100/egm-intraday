# A synthetic bid stop is not an exit fill

This opt-in rehearsal uses an independent native paper simulator in each
arm, the same artificial quotes and common buys and cancels, and one
separately sealed exit. It compares two fixture sell limits. It cannot
connect to a broker, verify actual protection or authorize a trade.

A native Ready **bid** at or below the fixture stop can latch once, only
before a quote's actions when units are already held. The quote must be
physically later than the first real native buy fill, with source and
receipt strictly after that fill's receipt. The acquisition's own quote
cannot latch. A recovered snapshot can supply the first observed eligible
trigger without establishing what happened during a gap. Missing prices
do not imply the stop was never crossed, and a rebound does not undo the
one-way stop in this rehearsal.

The trigger starts the actual native Drain. It requests cancellation
without releasing buy leaves or changing holdings. A later accepted
buy fill can still change them. One independently sealed sell for an
exact quantity can reach native admission at its designated later Ready
cut after actual slot release. It does not resize or retry. A sell-limit
floor does not decide whether the order can rest. Only later sealed
callbacks can fill: the same working version must remain, quantity must
fit its leaves, the Ready source and receipt must follow the sell receipt,
and the rehearsal checks the current native bid against the fixture floor. The native fills
use that bid, not the stop, floor, midpoint or last mark. A quote alone
does not supply a fill, executable size or real liquidity.

## Run the sealed example

Use the .NET 10 SDK on a trusted x86-64 Linux checkout:

```sh
dotnet build src/Egm.PaperProtectiveLimitEvidence -c Release
dotnet src/Egm.PaperProtectiveLimitEvidence/bin/Release/net10.0/Egm.PaperProtectiveLimitEvidence.dll rehearse \
  fixtures/synthetic-paper-protective-limit-plan-v1.json 74711c2784addea43f67edf179fa67d7edd38da49278cc4886f4b412e6f172dd \
  fixtures/synthetic-paper-marked-loss-quotes-v1.jsonl 16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2 \
  fixtures/synthetic-paper-protective-limit-scenario-v1.json c6e6e12e8c741163aa70d562e2931296f245caca5e8932522650a5c962041799 \
  fixtures/synthetic-paper-protective-limit-exit-v1.json d9ceb66a3dda421d61d9bd45ad443817452e672ca170d51ad4d5d49964befdea
```

The native bid of 94 latches at physical quote 3 (ask 95). A pending
buy fills one more unit at quote 4. Only a later native confirmation
releases its last leaf. At quote 8 the bid rebounds to 96; both arms
accept the same resting sell for four. At quote 9 the bid is 92:
floor 90 allows a true native fixture fill of two, while floor 93
allows none even though the ask is 93. A stale callback cannot fill.
The last Ready bid equals 90 and fills the lower floor's final two.
The higher floor still has four units held and four executable sell
leaves. Neither a trigger nor a working exit establishes protection.
Even the zero-hold result only describes this synthetic fixture.

Four independently retained SHA-256 pins bind bounded regular-file
captures of the plan, tape, native common actions and separately sealed
exit roster. Scope, date, instrument and byte identities are checked
through EOF before native Apply. There is at most one callback per
physical quote; callback IDs cannot alias earlier actions or versions.
Thresholds, size and clock limits are authored fixture parameters, not
market policy. Ordinary paper replay, the marked-loss, holding-time and
session modes, and the historical protective-receipt inspector are
unchanged.
