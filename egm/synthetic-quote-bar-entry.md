# Join strictly earlier bar evidence to one synthetic native quote

This finite assay tests whether one sealed synthetic buy reaches the
unchanged native paper cap. The quote and revision tape concern the
same invented instrument, but they are independent streams. The sealed
plan declares a common **authored** UTC origin and 100 ns unit; this
is not evidence that live clocks are aligned.

At the named physical quote line, use its native Ready result and
exact relative spread, (ask minus bid) divided by bid. The rolling
feature uses only already-ended scheduled closes observed **strictly
before the quote's receipt**. It always uses bar ordinal zero at that
receipt, so neither the quote's ordinal or sequence nor its earlier
source timestamp can stand in for cross-source receipt order. An
independent correction tied with that receipt waits.

The native quote must be Ready, the spread must meet the fixture band,
and the complete [rolling close path](synthetic-rolling-bar-variation.md)
must meet its own exact rational bound. Unknown is not zero. Only
then does the unchanged native processor consider the buy, including
its single working slot and final unit cap. The result distinguishes
actual cap Block (0%), Pass (100%), and not evaluated. Waiting for a
working order to resolve is not a cap failure; a cap pass is only a
reservation here, never a fill. Independently sealed ordinary
management does not depend on the feature gate. There is no other
new buy after the candidate.

## Run the sealed example

Use the local .NET 10 SDK on a trusted x86-64 Linux checkout:

```sh
dotnet build src/Egm.RollingBarVariation -c Release
dotnet src/Egm.RollingBarVariation/bin/Release/net10.0/Egm.RollingBarVariation.dll rehearse-entry \
  fixtures/synthetic-quote-bar-entry-plan-v1.json 21a855bd8d0e27b4c355371f298703eeb632b0df55a2200376910570d89210b9 \
  fixtures/synthetic-rolling-bar-variation-v1.json b6e824b708ca98ea8b72ca7100afece7b8c8455fadc78ffc54f40fca253eb6da \
  fixtures/synthetic-quote-bar-entry-quotes-v1.jsonl baa6ae8d81de868aca30fc964b46281951b22d63c97bd63aa523bbb980489e6b \
  fixtures/synthetic-quote-bar-entry-scenario-v1.json 90b8706c8487d691f194a3633549957a2fdba91661675b617bdee1e98d6f1a18
```

The quote is received at tick 53. The correction observed at tick 52
is now strictly earlier, so the rolling sum is 1/441 and relative
spread is 1/100. Both meet the fixture bounds, and native paper reserves
four with zero held. A quote at tick 52 instead excludes both tied bar
corrections and sees 221/12100, which cannot reach native Apply.
A cut after a required close is retracted sees no value and does not
reach native Apply either.

The four independently retained pins bind the bounded local plan,
bar revisions, native quote tape and scenario. They are checked
through each suffix before any native action. The candidate includes
its visible operand provenance, native quote/action and state; its
evidence digest excludes the full input pins and any later response
or quote. This is a closed fixture test. It does not set user risk
limits, measure prediction, negotiate data rights, call a model,
or access a brokerage or market data.
