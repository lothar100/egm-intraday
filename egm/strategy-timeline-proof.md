# Strategies: prove the rows before opening a window

This offline rehearsal produces and verifies one short, separately sealed
synthetic TEST scenario. It is not the one-hour recording, the stock and
crypto Explorer charts, an active strategy engine, live Jev or market
data, a return estimate, or a finished graphical Strategies feature.
It delivers a list-first presentation contract for future native windows.

Use a trusted checkout and its complete offline build:

```sh
native="$evidence/build/bin/Egm.PaperOrderTelemetryEvidence/release/Egm.PaperOrderTelemetryEvidence.dll"
preview="$evidence/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
dotnet "$native" capture-synthetic-strategy-timeline > "$scratch/strategies.json"
dotnet "$preview" --native-strategies-timeline-plan "$scratch/strategies.json" 5
dotnet "$preview" --native-strategy-timeline-detail "$scratch/strategies.json" 10 range
```

The reports accept a selected physical cut from 0 through 15. The list
starts with no selected row and no automatic Detail. An explicit full
strategy key, `momentum` or `range`, projects that row's Detail for the
same cut. Both strategies use TEST and the same five-second fixture
clock. There is no timer or graphical installer in this proof.

- A row's fixed nodes are **Quote**, **Decision**, **Native admission**,
  **Hard rule**, **Paper order**, and **Fill receipt**. Only observed
  stages from that cut have a state. An unavailable quote does not make
  a decision. If the native working slot is occupied, the observed
  rejection stops at admission. A native cap veto stops at the hard
  rule. Neither reject means an order was created. A working order is
  not a fill. The deterministic fixture's declared action is not a model
  decision.
- A native ledger callback supplies the accepted fills. Each one
  matches the strategy that opened that exact order, and owner holdings
  must add up to the native book. A cap pass/block can be shown as
  100%/0% only when that check actually ran. Jev probabilities are absent.
- Ordinary waiting and no-trade are not faults. At cut 4 a real
  fixture sequence gap blocks the native reader. Cut 5 is still
  waiting for a recovery snapshot. The fault is then five fixture
  seconds old, not five seconds of cloud downtime. A Ready native
  snapshot at cut 6 records one recovery linked to that fault. A
  separate later stale-quote episode is independently recorded.
- P&L is explicitly unavailable: this sealed scene does not bind
  per-owner cost basis, fees or valid marked values. No assumed
  realized or unrealized zero is entered. The report does know the
  owner-held units, working leaves and terminal flat/closed state.

The guard verifies this native producer, its actual explicit list and
Detail entries, ordering, cut-bound health, ownership, future exclusion
and refusal of tampered data without UI. Older Hour, Symbol Explorer and
portable releases retain their own launch routes and proof scopes.
