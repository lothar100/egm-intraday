# Synthetic strategy comparison: results and validation

The protocol and input manifest were hashed before calculating outcomes. There was no optimization or rule selection after inspecting results. All amounts below are fictional quote units; the tiny fixture was built to exercise state transitions and cannot measure real strategy quality.

| Split | Arm | Entries / exits | Resolved sessions | Subtotal of resolved sessions | Complete net | Worst observed session drawdown |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Dev | No trade | 0 / 0 | 2/2 | 0.00 | 0.00 | 0.00 |
| Dev | Fixed entry | 2 / 2 | 2/2 | −0.12 | −0.12 | 0.17 |
| Dev | Trailing bid | 2 / 2 | 2/2 | −0.12 | −0.12 | 0.17 |
| Eval | No trade | 0 / 0 | 4/4 | 0.00 | 0.00 | 0.00 |
| Eval | Fixed entry | 3 / 2 | 3/4 | −0.10 | Unresolved | 0.08 |
| Eval | Trailing bid | 2 / 1 | 3/4 | −0.02 | Unresolved | 0.07 |

Both simulated trading arms remained long one unit in the halt case. An eligible quote arrived after exit expiry and permitted a valuation mark, not a fill. Those rows have no resolved net; their paid cash and latest observed P&L marks remain visible. Do not rank the arms by resolved-only subtotals. Max exposure is filled units in this study, not the held-plus-reserved measure from risk rehearsal. The strategy-study report is not a paper ledger or a valid input to the ledger verifier or cash report.

## Repeat and verify

Build Release with .NET 10. From the project root:

```sh
dotnet path/to/Egm.Replay.dll strategy-study fixtures/synthetic-strategy-study-v1.json
python3 tests/verify_strategy_study.py path/to/Egm.Replay.dll
```

| SHA-256 | Value |
| --- | --- |
| Frozen protocol | `e260a8dbbc9d8cd593b1fa7eca54214dd72e7baa1684a300a36f853a1976f634` |
| Frozen manifest | `ac8206d56a0c1ec25d408e20b68902397b20e35f6243b4499f096aa2ab7a24c3` |
| Canonical report in UTC and New York | `da7565ac97454054cb6534bdafbf0d1529364e5b8b0e20d3a3fb2c4eb068d67e` |

A fresh-context Astra reviewer independently reproduced the fixture arithmetic and identified two precision hazards in inherited parsers. This study validates exact original cent values and 100 ns timestamp precision before permitting analysis, without changing legacy quote or scripted paper output. The regression suite exercises tied arrivals, gate-ready delayed packets that predate an intent, exact and over deadlines, stale/gapped input, after-expiry marks, nonpositive slipped sales, prior decision stability under future input changes, malformed manifests and limits. Flat bid/ask at 100.00/100.02 shows a round trip of −0.06 after spread, slippage and fees. The existing offline verification suites run independently and retain their frozen hashes.

## Next evidence gates

For strategy validation, first replay a small licensed or otherwise authorized recording of real bid/ask with documented market status, sequence/reset behavior and point-in-time event and receipt timestamps. Do not silently substitute candle bars or invent receipt times. Freeze realistic cost and fill assumptions and a separate evaluation split before analysis. A separately approved read-only live feed can test timing, gaps and reconnects; keep execution paper-only. This milestone did not obtain such data, connect a provider, place any order or test an operational live system.
