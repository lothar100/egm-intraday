# Contribution-neutral observed paper drawdown

This finite diagnostic answers: what was the largest drop **among the known marks** in one fixed-style synthetic paper session, excluding authored contributions and withdrawals? It reuses the native paper processor and quote gate. It does not stop entries, execute orders, reconcile an account or change any paper policy.

At opening, each physical quote before its actions, and immediately after each genuine accepted native fill:

- Booked gross fill cash is native sell proceeds minus native buy cost, with no modeled fees.
- The raw fixture level is opening fixture cash + net fixture transfers + booked fill cash + held units × the **current native Ready bid**. If there are no held units it is known from cash, even without a Ready bid. Working and cancel-pending units are shown separately, never treated as fills.
- The flow-neutral level subtracts net fixture transfers from a known raw level. Unknown stays unknown. An authored transfer at a physical quote is applied by physical line before that mark and its actions, including at an unknown mark; it changes the raw path only.
- An observed high updates only on a strictly higher known level; the largest drop updates only on a strictly greater known difference. Ties retain the first physical cut. A held position without a current Ready bid has no level or current drawdown, even on a duplicate, stale or blocked row. The one-sided historical maximum remains visible from actual known cuts; the complete-declared-cuts result is null if any declared cut is unknown. Even when all declared cuts are known, the report never claims continuous coverage between them.

“Current marked cut” identifies the last declared marking point, not a wall-clock observation. A later nonfill action on the same physical row may change the separately shown ending order book but does not create another mark. Figures are exact, gross, additive amounts in synthetic fixture units, not a percentage, return, loss bound, brokerage balance, tax or actual cash-flow record.

## Run the sealed example

From a trusted local checkout with the .NET 10 SDK on x86-64 Linux:

```sh
dotnet build src/Egm.PaperFlowDrawdownEvidence -c Release
dotnet src/Egm.PaperFlowDrawdownEvidence/bin/Release/net10.0/Egm.PaperFlowDrawdownEvidence.dll rehearse \
  fixtures/synthetic-paper-flow-drawdown-plan-v1.json 7701575ae213620f91caf92b5cc2f3b1500cc9e8777fed4fb8901aefc637ace6 \
  fixtures/synthetic-paper-marked-loss-quotes-v1.jsonl 16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2 \
  fixtures/synthetic-paper-marked-loss-scenario-v1.json 80ef7ff7eeb6dee4deba122e1bad139c7585bc7ab2b82f038e98eb4ec9c0ab1c \
  fixtures/synthetic-paper-flow-drawdown-transfers-v1.json 6991ca9a4b67d58565447900bacb5b2660eac3e3d74e77d6f292151c6cf80d1c
```

The contribution at physical quote 7 makes the raw level **11,014** and leaves the flow-neutral high at **10,014**. Withdrawing the same amount at quote 8 leaves a flow-neutral level of **9,986**, a drop of **28**. The largest observed drop is **48**, first reached before the last sale at quote 11; the sale does not move the mark because it is booked at that bid. Quotes 5 and 10 are unknown while units are held. The complete-declared-cuts result is therefore null, not 48. The separate marked-loss stop is not enabled.

Four independently supplied SHA-256 pins bind a versioned local plan, the complete one-symbol synthetic quote tape, native action scenario and transfer schedule. Pins establish integrity relative to those retained bytes, not the truth or authenticity of a broker/account. Each capture uses a bounded, nonlinked regular file and the exact captured bytes thereafter. The plan binds the other three pins; the transfer schedule binds the quote digest and each transfer requires a unique ID, an increasing physical line, matching sequence and exact seven-digit UTC receipt. Same-tick rows remain physically distinct; at most one transfer per row. An explicit empty schedule is known zero; a missing or malformed schedule is not. UTC fixture scope, action identities and the whole physical quote tape, including tail rows, are checked before the action walk. Up to 128 quotes, 128 actions and 128 transfers are supported. Positive input money uses canonical decimal text (up to 40 integer digits and 28 fractional digits); direction is determined by the flow kind. An authored withdrawal is not restricted by actual cash or solvency. The output is one complete diagnostic after native EOF, not a streamed assertion over an unverified suffix.
