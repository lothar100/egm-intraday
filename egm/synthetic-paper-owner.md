# Keep a synthetic paper sell within its owner's units

This opt-in rehearsal checks a single fictional instrument starting flat. The native paper processor owns the aggregate position and working order. A separate controller tracks claims for each declared strategy and an explicit manual bucket. It books a claim only from an accepted native fill, against the owner pinned to that order version. It never infers ownership from names, credits a working buy as a holding, or treats the manual bucket as another strategy's sellable inventory.

The owner guard checks a sell against that owner's held units minus that owner's currently executable sell leaves. If the sell fits, the **unchanged** native processor may still refuse it, for example when another order occupies the single working slot. A cancel request does not release leaves. A real fill or terminal native cancel confirmation can resolve only the affected version; neither can take another owner's units. The sum of owner holdings must match the native aggregate book at every cut. Unknown or contradictory binding evidence aborts the whole rehearsal rather than inventing a zero or manual attribution.

Exact redelivery of a known input action points to the original decision; it does not call Apply again, reserve again or re-evaluate a refusal after more units become available. Changed reuse of an action or order version is refused. A callback for a prebound version that never came into existence is explicitly withheld, not described as a native fill or unresolved order. The report retains both the input ordinal and the actual native Apply ordinal, with the hash of only the native dispatched ledger. Its ordinary paper counterpart remains owner-agnostic and unchanged.

Run with the local .NET 10 SDK from a trusted x86-64 Linux checkout:

```sh
dotnet build src/Egm.PaperOwnerEvidence -c Release
dotnet src/Egm.PaperOwnerEvidence/bin/Release/net10.0/Egm.PaperOwnerEvidence.dll rehearse \
  fixtures/synthetic-paper-owner-plan-v1.json b98179a4e2fc67f005e1651b95766818eae1f1bf0cf83e49a1fb6b5427fd757a \
  fixtures/synthetic-paper-marked-loss-quotes-v1.jsonl 16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2 \
  fixtures/synthetic-paper-owner-scenario-v1.json 4ddc9ba33f832ff6f0248e4998eb1a3ef6ea42f9c8ed4d6e83f13b522c2c27a9 \
  fixtures/synthetic-paper-owner-roster-v1.json e27c11e0ae47016d1c2c805253fbb6dbbcc5eef10fdf47481365b096b2976cb5
```

Three actual native buys create Alpha 2, Beta 3 and Manual 1. A three-unit Alpha sale is withheld before native processing, even though aggregate holdings are six. Alpha's next sell for two is accepted. A real one-unit fill leaves one pending sale; requesting cancellation does not release it. Beta's otherwise owner-valid sell still hits the native working-order gate. After Alpha's actual cancel confirmation, a new Beta sell for three is accepted. Its stale callback cannot fill, and the final Ready callback fills all three. The remaining two units are Alpha 1 and Manual 1.

Four independently retained pins bind bounded regular-file captures and the entire quote, scenario and ownership evidence. The roster binds every row's physical line, action/attempt identifier, order version, exact action payload and named owner. The original submit fixes the owner and side for that version. Pin agreement is byte integrity for authored fixtures, not actual provenance or account reconciliation. All bytes through the last quote and binding are checked before any native Apply. There is no external order source, actual ownership lock, release of real funds, cost or tax lots, replace/bust handling, cross-process concurrency or broker guarantee.
