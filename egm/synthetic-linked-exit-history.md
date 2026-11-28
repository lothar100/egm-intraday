# Inspect separately observed linked exit legs

```sh
dotnet "$dll" synthetic-linked-exit-history fixtures/synthetic-linked-exit-history-v1.json
```

This finite historical fixture checks a failure case for a stop and target that refer to the same holding reference: even independently acknowledged sibling legs can both execute before either cancellation is confirmed. They are linked by a fixture group identity, **not** by an assumed atomic one-cancels-other guarantee. The observer sends no requests or orders, invokes no engine or broker, and verifies no actual held quantity, short position, protection, flatness or shutdown authority.

Both predeclared sell legs have distinct order identities and positive bounded quantities no greater than the stated holding reference. Working acknowledgment must explicitly bind the same case, scope, group, leg and order. It reports that leg's initial executable leaves. A new execution must be attributable to its own acknowledged working leg, provide a unique execution ID and reconcile positive delta, cumulative filled and remaining leaves. Filling one leg, including a full fill, never cancels or changes the sibling. A pending cancel is not terminal; only the separate observed terminal cancellation for one leg, with its exact remaining quantity and cumulative fills, resolves that leg's leaves without additional execution.

| Authored fact | Stop leaves | Target leaves | Gross leaves | Observed sells / signed residual / excess |
| --- | ---: | ---: | ---: | --- |
| Stop ACK | 4 | Unknown | Unknown | 0 / 4 / 0 |
| Both acknowledged | 4 | 4 | 8 | 0 / 4 / 0 |
| Stop fills 3 | 1 | 4 | 5 | 3 / 1 / 0 |
| Target fills 2 before either terminal cancellation | 1 | 2 | 3 | 5 / −1 / 1 |
| Pending cancellations | 1 | 2 | 3 | 5 / −1 / 1 |
| Definitive stop then target cancellations | 0 | 0 | 0 | 5 / −1 / 1 |

The negative residual is reference held minus observed sells, not a verified short position. A separate fixture shows a full stop fill leaving four working target leaves through pending cancel. Another loses receipt visibility after the stop fill. It preserves previously seen leaves as historical and later attributable execution amounts as recorded facts, but keeps current-cut leaves null. A late acknowledgment or duplicate cannot restore visibility. A predeclared leg without an acknowledgment is unknown, even on an otherwise quiet fixture; it is not evidence of zero.

The command binds input bytes and retains physical receipt order. Equal ticks do not imply a causal linked action. Identical retries of the same typed receipt are inert after a terminal event or visibility loss; reusing a receipt or execution identity in a changed observation, crossing group/leg scope, wrong cumulative amounts, or a malformed late case aborts the complete report. The fixture has at most 16 cases, 128 physical receipts per case and a 64 KiB input cap. All semantics and limits are deliberately narrow and authored. The original one-attempt protective exit inspector and its outputs remain separate.
