# Rehearse partial fills without assuming market liquidity

The normal paper scenario explicitly scripts each fill and its quantity.
This separate synthetic command instead **derives** the quantity by applying
an authored per-quote allowance, the order's remaining units, its side and
limit, and its receipt deadline. It passes each resulting nonzero fill
through the same native paper processor and records the actual native action,
price and ending working state. No allowance comes from a quote's price,
market depth or order book, and the examples are not estimates of execution
probability, impact, P&L, or live suitability.

## Run the exact example

Use the trusted Release Replay build from the
[offline quickstart](../README.md) on local Linux x86-64 with procfs. These
four fixture hashes are retained separately. A hash computed from an unknown
file alone does not establish that it is the intended input.

```bash
f=fixtures/synthetic-paper-match
dotnet "$dll" synthetic-paper-match \
  "$f-quotes.jsonl" d4c2bff77238a16fb7d1610b44dbf9642f36570e96d629a78e5601d57878c87e \
  "$f-allowances.json" d90b07dbf2d39f73e9a4514ca2f7c09c4419a39a23b121aed4b1ecf3ab49e947 \
  "$f-opening.json" ff8c3e3d9dc41857ccd0c003aa18c81b9c2a576f2c5a6e2a7fbf3e4d341bf086 \
  "$f-plan.json" e694a6ffe2ccc609565dd6fb120fc2698c428b6f8e29ffb02b2f8b2b25711670
```

Each role is captured once from a bounded local regular file. The plans bind
all the other roles. There is one allowance row per physical LF-delimited quote
record, in that exact order, with the SHA-256 of the row excluding its LF.
Allowances must be explicit whole numbers from 0 to 16, or JSON `null`
for unknown. No allowance is reused or carried past a row. The report uses
one independent single-order book per arm; it does **not** add or pool
allowances across arms. Only the exact synthetic `DEMO` quote scope is
accepted. The quote age (250 ms), position cap (eight whole units), clocks
and prices are authored fixtures, not account defaults or recommendations.

## What the native rehearsal separates

- Submit uses a named physical record; it cannot also fill there. A fill
  requires a later physical record, an effective native **Ready** quote,
  source time strictly after the submit receipt (when the intent was
  available), and quote receipt no later than the deadline. An equal receipt
  time keeps file order. An ineligible, duplicate, stale or gap-latched
  quote never earns an allowance.
- A buy matches at the quote ask only when the ask is at or below the buy
  limit. A sale matches at the bid only when the bid is at or above the sale
  limit. At bid 99 and ask 101 cents, neither order with limit 100 matches.
  Limits 101 on the buy or 99 on the sale produce actual native prices of
  1.01 and 0.99 fixture units, respectively. The standalone sale carries held
  units only from a separately pinned and exactly reproduced native buy
  ledger, not from a header balance or an implicit short.
- Known zero and unknown produce no fill but different reasons when the
  quote and limit would otherwise admit a match. With allowance four and
  leaves two, the fill is two. A narrower deadline with the **same** quote
  and allowance can change the result: the test's snapshot at the exact
  deadline fills, but setting the deadline one 100 ns tick earlier leaves
  two units working.
- A pending cancel may still take an otherwise eligible in-window match.
  Expiration here means only that later receipts cannot match; expiry or
  EOF does not cancel anything or remove outstanding reservations. An
  explicitly scripted native cancel request and later confirmation are
  separate from matching and occur after the fill opportunity on their
  record. A cancellation confirmation releases the remaining reservation
  without adding a fill. The report keeps working sales visible even when
  reserved **buy** units are zero.

All quote, scope, raw identity, opening and arm validation is complete before
the modeled arms run. An invalid final input does not yield a prefix report.
The offline suite checks the native entry point, coherent re-pinning of
malformed fixtures, and a same-allowance native Halt counterexample. This is
a local finite scenario, not risk policy, trading authority, a connected
engine, or a verified real flatness or liquidity claim. The original
paper, study and quote commands and output formats are unchanged.
