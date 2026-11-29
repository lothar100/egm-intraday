# Size a hypothetical paper buy before the original unit cap

This fixed, offline exercise takes one synthetic buy template, sizes it from four independent constraints, then passes that whole-unit amount to the existing paper processor. It does not measure buying power or liquidity, approve capital, bound actual loss, place an order, or drive a UI. All money is fictional cents. The existing [account reconciliation exercise](synthetic-account-entry-gate.md) still returns its original bytes and still submits its authored one-unit candidate.

With a local .NET 10 SDK on x86-64 Linux with procfs:

```sh
dotnet run --project src/Egm.PaperOrderTelemetryEvidence -- rehearse-entry-sizing \
  fixtures/synthetic-quotes.jsonl \
  fixtures/synthetic-account-entry-gate-scenario-v1.json \
  fixtures/synthetic-account-entry-gate-policy-v1.json \
  fixtures/synthetic-account-entry-gate-observations-v1.json \
  fixtures/synthetic-entry-sizing-policy-v1.json \
  fixtures/synthetic-entry-sizing-buying-power-v1.json \
  fixtures/synthetic-entry-sizing-participation-v1.json
```

The candidate is always template C4, a buy on physical quote 13. The separately recorded account observation for this cut shows three units held and no working order. The executable synthetic ask is 10,009 fictional cents, not the bid of 10,007. All seven inputs are captured and compared with independent compiled fixture pins before any simulated action. Missing, swapped or changed bytes refuse the whole run. The separately authored policy, remaining buying-power and participation envelopes must also match the fixture account, instrument, epoch and currency; their sources and receipts must be no more than 20 fixture ticks old and received strictly before tick 11,000. Each tick is 0.1 ms. These are test timing assumptions, not measured response limits.

Calculate four **exact rational bounds**: remaining risk divided by (ask minus the lower stop plus stress per unit); remaining notional divided by ask; remaining buying power divided by ask; and the separately supplied participation ceiling in units. Monetary allowances already represent remaining fixture limits, so held exposure is not deducted twice. Report every bound truly tied for smallest, floor the minimum to a multiple of the whole-unit lot, then enforce the minimum tradable amount and native integer range. A missing or stale required role never becomes zero, even if a different known bound is zero. The native cap is a separate final decision, never an extra sizing term. A hypothetical size is not an execution or a guaranteed fill price.

| Synthetic contrast | Result at the same ask |
| --- | --- |
| Risk 19 vs 20 cents; stop 10,000 and stress 1 cent | Risk per unit is 10 cents. The 19-cent case sizes one unit and reserves it without a fill. The 20-cent case sizes two, which the original cap of four refuses with three already held. |
| Notional or buying power 20,017 vs 20,018 cents | One cent changes the floor from one to two. Using the bid would incorrectly size the lower case at two. |
| Two integer floors both equal one | Only the smaller raw fraction is binding. A separate case demonstrates a genuine four-way tie. |
| Missing buying power plus zero risk | Unavailable, with no calculated quantity; all-known zero, a positive amount below lot, and a rounded quantity below minimum each have distinct reasons. |

A prior account mismatch or gap stays paused even after the later account observation matches. No withheld candidate calls the paper processor. Only an actual reservation enables subsequent management for that candidate. Every valid fixture branch continues its already-scripted independent reducing sell, which fills three on the bid of a later eligible quote, physical line 23. Its price happens to match the earlier ask; the earlier ask did not guarantee this fill. No sizing rule releases exposure, authenticates an account, upgrades the canned participation input to measured order-book depth, or qualifies an entire trading system.
