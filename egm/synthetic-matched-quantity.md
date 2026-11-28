# Match paper fill quantities across the same frozen intents

Build as in the [offline quickstart](../README.md), then run:

```sh
dotnet "$dll" synthetic-matched-quantity fixtures/synthetic-matched-intents-v1.json \
  fixtures/synthetic-matched-receipts-v1.json
```

This is the original strategy-plan §02 and §12 quantity/remainder acceptance
exercise. It is not a strategy comparison of economic outcomes, an order execution
interface, or a model of available volume, queue priority, slippage, fill rates in
the market, account capacity, or expected returns. The two streams are independent
authored lifecycle evidence, not claims of counterfactual execution in a market.

## Do not let execution outcomes change the denominator

- The Release independently pins one common authored manifest: fixed synthetic
  strategy ID, session identity, one intent and integer requested quantity per
  session, exact quote tape and intent quote line. Pair by **scenario, session and
  intent**, not by receipt, number of fills, order ID alone, or outcome. The supplied
  example deliberately reuses one intent and order ID in independent sessions.
- The separate bounded receipt tape identifies the common manifest and includes
  one reference and one stress stream for every pair, even if a stream is explicitly
  unavailable or has no terminal evidence. Its hash is reported, not used to relabel
  the common intents. It supplies only timestamp-anchor lifecycle evidence, never
  a new intent, quantity denominator, strategy or quote. Unknown extra streams,
  omitted pairs and scope mismatches fail without a report.
- Each arm starts a fresh actual `PaperOrderProcessor` at the same scoped quote
  and derived native submission. The same tape passes through the existing
  `QuoteReplayReader`/`QuoteGate`. Later distinct receipts must be in increasing
  physical quote-line order. A repeated identical receipt is inert; changing a
  receipt identity, an overfill, or submitting an orphan or out-of-window action
  fails the assay. No fill is inferred from a quote or modeled price alone.
- A cancel request preserves the working remainder. A separate confirmation of
  that original pending order must declare exactly the known outstanding units,
  then enter the native confirmation path. A later Ready quote does not imply an
  omitted confirmation; a recorded confirmation does not require a newly executable
  quote. The assay adds no fictional expiry to the native engine.

## Read the quantity proof

The complete case requests 3 units in each of three sessions in both arms. The
reference fills **9/9**. The stress fills **4/9**: 3 fully filled, 1 with 2 canceled
after confirmation, and 0 with all 3 canceled after a separate confirmation. The
same number of intents, requested units, and shared quote identities remain. The
matched final quantity difference is -5 fictional units, not a performance result.

In the unresolved case the same 9-unit denominator remains. Stress has one observed
filled unit, a two-unit cancel pending, one three-unit order with no terminal
receipt, and one stream with unavailable coverage. The count of accepted visible
fills is distinct from final fill quantity: final quantities and complete matched
differences remain null until both the explicit capture and native terminal state
support them. Native working leaves and cancel-pending fields record the isolated
processor state, not actual outstanding exposure or capacity. The report exposes
no ranking, P&L, risk authority, prices, or real provider evidence.
