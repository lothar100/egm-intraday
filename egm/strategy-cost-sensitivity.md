# Synthetic strategy execution-cost sensitivity

This command answers a simulator question: what changes if the **same** synthetic session, rule and quote tape run with different modeled fees and slippage? It executes each case through the [frozen strategy engine](strategy-comparison.md). It does not reprice a fixed set of completed trades. No real market data, provider, broker or model is used. The numbers are fictional quote units, not realistic cost estimates. Cases, arms and sessions are not independent evidence of edge. No winner, cost recommendation, promotion or execution authority follows.

## Reproduce the supplied example

Use an x86-64 Linux .NET 10 build with procfs, or run the standard guarded offline tests. The new command captures each bounded regular file from one verified inode; symlinked parents or leaves, FIFOs, hard links and oversized inputs are rejected. These checks do not change any older CLI. Use independently retained digests for known **invented** inputs. The source label, plan and hashes do not establish origin, time of registration or authorization to use other data.

```sh
dotnet run --project src/Egm.Replay -- strategy-cost-sensitivity \
  fixtures/synthetic-cost-sensitivity-study.json \
  37ced1429d668690857e8860eae6edba104c757155a92c98362e106ddef5fd55 \
  fixtures/synthetic-cost-sensitivity-plan.json \
  2a1dc25f1f5e63fca7bf5c0b1734ad29f759faf83433170639dcc74287c77a47
```

The [study](../fixtures/synthetic-cost-sensitivity-study.json) uses the same validated study v1 shape: 2–32 non-overlapping chronological 15-second windows, both dev and eval, and 1–128 native quotes per session. The [plan](../fixtures/synthetic-cost-sensitivity-plan.json) binds the exact study bytes and names a unique reference case at 1 fictional cent fee and 1 cent slippage per fill. It contains 2–8 unique IDs and unique cost pairs; cents are exact integers from 0 through 10,000. Each case reruns the same noTrade, fixedEntry and trailingBid arms. Cases are shown in ID order regardless of plan entry order; the report preserves the exact, possibly different raw plan hash. The byte limits are 16 KiB for the plan, 1 MiB for the study and 2 MiB for the single JSON report. Malformed inputs, including an invalid last session, produce no report.

## How to read a comparison

- Each session's quote tape is the exact UTF-8 JSON array within the pinned study. Anchors identify a physical quote by line, sequence, source time, receive time and exact raw quote-object digest. Changed fees or modeled prices at the same quote do not imply that the fill event moved.
- Costs apply only through the simulator: purchase at ask plus slippage, sale at bid minus slippage, fee charged on each fill. A slipped sale price must remain positive, **before fees**. At exactly zero price a ready quote does not fill or mark a sale; positive sale price does not guarantee positive after-fee proceeds. Trigger logic, quote freshness, timing windows and source ordering are unchanged. No fees are booked on missing fills. The reported mark is a hypothetical liquidation at a recorded row distinct from a booked exit. An observed mark after the deadline does not close a position.
- Compare one case to the reference for the same session and arm only. Both must end resolved to have a delta. Flat/no intent and flat/unfilled intent are resolved zero; an outstanding unit is unresolved and stays null even in reference-vs-reference. The `dev` and `eval` splits are kept separate; neither is blinded. A matched subtotal names its denominator; it is null with no matches. The complete delta is null if any session in the cohort is unmatched. Do not subtract separate incomplete subtotals or read a matched subtotal as the full result.

In **fills-later**, both trading arms enter at quote 4. Reference fees/slippage of 1/1 cent close on quote 5 at −0.06. A higher fee of 2/1 closes on the **same quote** at −0.08. Slippage of 1/2 makes quote 5's slipped bid zero, so the arm actually takes quote 6, at −0.07. In **expiry**, that next usable quote arrives one 100 ns tick too late: the 1/2 arm has −0.07 booked cash and a separate −0.07 hypothetical mark, but no sale or resolved net. A lower-cost case can resolve a window the reference did not; that window still has no paired delta. The model does not quantify real spread behavior, order queues, market depth, impact, provider-to-order latency, or broker pricing.

The deterministic report SHA-256 for this invented example is `9e34f1d30ff891d22d0c7a531a6bd67efa4ab6bc4269469402c9e36ca66c6b64`.
