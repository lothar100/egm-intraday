# Synthetic exit attribution and timing stress

The frozen [synthetic strategy comparison](strategy-comparison.md) deliberately left one open long **in each independent trading arm** in `eval-halt`. It did not silently liquidate or use a future mark as return. For each arm, the buy occurs on quote line 4. The simulated exit intent targets 14:31:07Z, with an inclusive receipt deadline at 14:31:10Z. Lines 5 and 6 are halted, including one exactly at the target; line 7 reopens at 14:31:11Z. It can supply a modeled liquidation mark of +0.06 but not a fill. One unit remains, cash movement is −100.10 fictional quote units including the buy fee, realized net is 0 and resolved net is null. Arms are independent, not two units held by one strategy. No-trade stays flat.

## Reproduce without changing the model

```sh
dotnet run --project src/Egm.Replay -- strategy-exit-audit fixtures/synthetic-strategy-study-v1.json
dotnet run --project src/Egm.Replay -- strategy-exit-audit fixtures/synthetic-strategy-exit-stress-v1.json
```

The audit uses the same bounded synthetic manifest, gate, simulator state and executed fill branch as `strategy-study`. It is a separate versioned projection, not an input to the study, paper ledger, broker, cash verifier, or any live system. The frozen study protocol, original input and canonical report are unchanged. The audit includes input SHA-256, protocol SHA-256, explicit arm state and the post-entry rows up to and including the actual simulated exit, or all post-entry rows if the arm stays open. An empty trace can mean an already flat arm or an unresolved long with no observed post-entry packets; the terminal state and actual entry disambiguate. The entry quote may itself supply a mark, but never an exit.

Each observed row exposes the quote gate verdict, strict source-time and inclusive receipt-time predicates, the positivity of bid after sales slippage, and whether that row actually supplies a mark. The single decision label reflects rule precedence: gate block, nonpositive slipped sale price, after receipt deadline, source not strictly after target, or executed simulated sale. Multiple individual conditions can be true on one row; the first label is not a counterfactual explanation. A gate-ready positive bid can provide a mark after expiry without booking proceeds. A late event is not treated as evidence of a market outage, or that an order could have traded earlier.

## Prespecified stress cases

The stress manifest was fixed before evaluating its outcomes. Each repeated scenario is a separate 15-second window. In the three matched halt/reopen cases, normalized quote prices, source event time (+9.9900000 s), prior packet timings and rule parameters are held fixed. Only reopen receipt moves by one tick across the +10 s deadline. Times are explicit UTC literals with seven fractional digits, exactly representable at **100 ns** by the existing replay timestamp format. This is a software boundary check, not a claim about any feed's clock accuracy.

| Reopen receipt | Simulated exit, each trading arm | Units left | Cash movement | Resolved net | Last liquidation mark |
| --- | --- | ---: | ---: | ---: | ---: |
| +9.9999999 s | Yes | 0 | +0.06 | +0.06 | +0.06 |
| +10.0000000 s | Yes | 0 | +0.06 | +0.06 | +0.06 |
| +10.0000001 s | No | 1 | −100.10 | null | +0.06 |

Other cases exercise a gap followed by a stale snapshot and a still-gated update, a late good snapshot, a gate-ready but nonpositive slipped bid, silence after entry, an entry with no usable mark, and source time exactly equal to the exit intent versus one tick later. Quotes after an executed simulated sale do not modify its audit. The tests reconcile the audit against the original projection on both manifests and independently verify the timing predicates and booked cash.

| SHA-256 | Value |
| --- | --- |
| Prespecified stress manifest | `d00cbf16e7b499b51ee8d7c1ef967b4048a31e8341d895e35acd26c5d76b7311` |
| Frozen original report | `da7565ac97454054cb6534bdafbf0d1529364e5b8b0e20d3a3fb2c4eb068d67e` |
| Frozen manifest audit | `9305f182d1145ecad60439bf88bd12bc2f6c12c278b598f4ab1daf769ce1ad81` |
| Stress manifest audit | `48ae5036c13a5cc49da9b46338f6a439d42dfb451c7b08f23567562c1b99ef53` |

These fixtures verify simulator behavior only. They assume a one-unit top-of-book fill and fixed fictional costs. They provide no evidence about execution size, queue priority, real costs, profitability, readiness, brokerage access or live trading.
