# Reconcile synthetic execution corrections without rewriting the paper ledger

The rehearsal takes one exact original synthetic paper run and a separate append-ordered tape of subsequent corrections and busts. It derives effective whole units and gross cash movement without submitting an order, rewriting a fill, changing order state or inferring released capacity. It verifies no actual account, position, short, cash, P&L, reserve or flat status.

```sh
dotnet "$dll" paper fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-paper-scenario.json --max-quote-age-ms 250 > "$ledger"
dotnet "$dll" synthetic-execution-amendments fixtures/synthetic-quotes.jsonl \
  fixtures/synthetic-paper-scenario.json "$ledger" fixtures/synthetic-execution-amendments-v1.json
```

The quote, scenario and exact original output pins are fixed in the rehearsal and repeated in the tape alongside the fixed quote age. The command reproduces and byte-compares the original ledger with the existing verifier. Its immutable root fills come from the same accepted rows of that canonical replay, not from arbitrary original-fill fields in the correction tape. Inputs are captured and not reopened to reconstruct the roots. Re-pinning an edited quote, scenario or ledger in the tape does not admit it.

## Amendment lineage

Each typed receipt has a unique logical amendment ID and sequence, an operation, immutable root fill ID/order/side, an explicit parent namespace (`rootFill` or `amendment`) and parent ID, and quantity/price fields. `correct` replaces the effective quantity (positive whole units) and price (positive integer cents, at most 1,000,000); `bust` clears the effective fill and requires both fields null. The original root and original order are not changed. A new receipt must link to that root's current effective version, not a predecessor, different root/order/side, unobserved future link or already busted head. No event can join solely by order ID or revive a busted fill. Source position in the tape is the physical receipt ordinal, not an execution timestamp.

A repeated amendment ID with identical typed contents (including its first logical sequence and original parent) is an explicit no-op, even after later corrections or after bust. It is recorded with the first receipt's ordinal and the unchanged effective state **at the retry**, not the stale state it originally produced. A different valid payload under an old ID fails the whole run with no report. Only newly applied IDs advance the contiguous logical sequence. Malformed, contradictory and unbound input does not yield partial stdout. The tape is strict JSON, at most 64 KiB and 128 physical receipts including all retries.

## Derived units and cash, not account state

The unchanged original shows buy order B canceled with original request 5 and canceled 2; original buy fills are F1 (2 × 100.03) and F2 (1 × 100.05). Sell F3 is 3 × 100.09. Original net movement is +0.16 fictional units of currency, and net units 0. In the separate synthetic tape:

- Correct F2 to 2 × 100.04: derived +1 unit, gross cash movement −99.87. The original cancellation remains as it was; summing historical canceled units with a new effective fill is not a current order-state calculation.
- Correct that new effective version to 1 × 100.04: 0 units, +0.17. Retrying the first correction does not reinstate its quantity.
- Bust the last effective F2 version: −1 derived unit, +100.21 gross movement. Retrying the bust adds nothing. The minus sign flags contradictory derived evidence under this long-only synthetic fixture; it is not a statement that the account is short, flat or reconciled.

Gross buy cost and sell proceeds use exact decimal arithmetic. Effective fills alone above an original request are shown and flagged as a discrepancy, not clamped and not rewritten into old order state. The report has no reserves, account freshness, P&L or authorization. A test restarts separate CLI invocations from fixed receipt prefixes and verifies the same history and unchanged old paper bytes; there is no live, persisted incremental execution checkpoint and no adapter semantics claim.
