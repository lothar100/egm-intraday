# Reconcile native synthetic paper fills to FIFO cost basis

The existing paper cash and recap reports show simulated money spent and
received. An open purchase is booked cash out, but is not by itself a
realized loss. This opt-in command independently reproduces one retained
paper ledger with the unchanged simulator and reports the realized FIFO
result and the remaining unmarked acquisition cost **separately**. It
does not simulate a new strategy, attach a mark, estimate a liquidation
price, or measure actual market performance.

## Reproduce the authored example

Use a trusted checkout on x86-64 Linux with procfs and a local .NET 10 SDK.
Generate the example's complete native ledger into a new private scratch
directory before comparing it with the independently retained pins below.
The ledger is not checked in.

```sh
scratch=$(mktemp -d)
quotes=fixtures/synthetic-paper-cost-basis-quotes-v1.jsonl
scenario=fixtures/synthetic-paper-cost-basis-scenario-v1.json
plan=fixtures/synthetic-paper-cost-basis-plan-v1.json

dotnet run --project src/Egm.Replay -- paper "$quotes" --scenario "$scenario" \
  --max-quote-age-ms 250 > "$scratch/ledger.jsonl"

dotnet run --project src/Egm.Replay -- synthetic-paper-cost-basis \
  "$plan" d038d92711426f7923e20e07088c84d559f739c034228719b0bb445d2a34efbe \
  "$quotes" 83a13f916bc99ecb021350923ceb295d37b11419c624f682efc679be9f154c53 \
  "$scenario" 4764c41881dbeab5fb51285fcbd6b0e662ea63dade9ebd1192625bb80655e5fe \
  "$scratch/ledger.jsonl" eb03405a7689c349977b41886a6cc9cd1882cef0c52bdae308e1c6f7c8a29657
```

The tape buys two units at 10, then three at 12, and sells three at 11,
with a fixture fee of 0.50 per accepted filled unit on each side. The sale
consumes the first two units and one unit of the second lot. Gross realized
gain is 1, matched buy and sell fees are 1.50 each, and the realized net is
**−2**. The two remaining units carry acquisition basis 25, including one
unit of fee money. Total paid fees are 4 and net cash movement is **−27 =
−2 − 25**. The rejected fill attempt and exact replay of the accepted sale
ID have no economic effect. The working sell was cancel-pending when the
sale filled; later confirmation cancels its leaves, not the already filled
units. Two units remain held after confirmation.

## Boundaries and interpretation

- The closed plan specifies the fictional `synthetic` / `DEMO` tape scope,
  authored UTC date, native quote age and an explicit, nonnegative
  per-filled-unit-per-side fee. It binds separately retained quote,
  scenario and ledger digests. All four pins are independently supplied.
  They establish exact bytes against trusted expectations, not source
  authenticity, permissions, real session coverage or market freshness.
- This mode begins flat because that is the existing native simulator's
  starting state. It captures local single-link regular inputs without
  symlink components. The plan is at most 8 KiB, the tape and scenario
  at most 1 MiB each and the ledger at most 8 MiB. Native bounds of
  1,000 quote rows and 1,000 actions apply. Both quote clocks must be exact
  explicit UTC with at most seven fractional digits and on the declared
  date; each quote price must be a fixed-point exact .NET decimal. These
  checks include unanchored final records. A UTC date is not an assertion
  about real exchange session times.
- The native processor replays once from the captured bytes. The
  report uses only new accepted native execution callbacks and is emitted
  after reproducing the entire retained ledger, including EOF and the
  completion row, byte for byte. Republishing a fabricated positive fill
  price with a new checksum does not establish a matching native replay.
- Inventory order is native action order, including when fills share a
  quote line or receipt timestamp. Buy fees are allocated with consumed
  units; unconsumed fees remain in the acquisition basis. Sell fees are
  recognized once at the sale. Arithmetic uses exact base-10 scaled
  integers; the report explicitly tests `net cash movement =
  realized net − remaining basis` at each fill prefix. It lists actual
  allocations and final remaining lots, not every open lot at every
  action. There is no FX, currency designation, percent return, market
  value, or taxable accounting claim.
- The realized subtotal is known even when open exposure remains. The
  separate `fullSessionNet` is null whenever any unit is held **or** any
  order remains working, including a flat run with an unfilled or
  cancel-pending buy. A no-fill, flat, no-working run is known zero.
  Pending leaves never count as fills or basis. Final working state is
  the native terminal order, including side, remaining units and
  cancellation state.
- Adding a valid quote-only suffix cannot change earlier fill economics,
  but the full input fingerprints and quoted coverage counts will change.
  This is a retrospective whole-ledger comparison, not a caller-controlled
  as-of view, multi-session reconciliation, estimate of profit, capital or
  drawdown model, executable cash/account balance, protection guarantee,
  or permission to act.
