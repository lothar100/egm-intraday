# Audit whole-block omissions on native matched synthetic evidence

This assay shows what happens to a **fixed matched scope** when a complete authored group of windows is set aside. It only reconciles the exact existing synthetic paper-study outcomes. It does not rank or select anything, estimate uncertainty, create independent market days, run a model, or establish a strategy result for real data. Nothing is sent, traded, trained, or promoted.

```sh
dotnet "$dll" synthetic-paired-block-omission \
  fixtures/synthetic-strategy-study-v1.json fixtures/synthetic-session-block-roster-v1.json frozen

dotnet "$dll" synthetic-paired-block-omission \
  fixtures/synthetic-strategy-exit-stress-v1.json fixtures/synthetic-session-block-roster-v1.json stress
```

The exact study and independently authored roster are sealed as separate inputs. Each member must bind to the original study window identity, split, and its exact UTF-8 JSON quote-array bytes (brackets and original inner whitespace included; no newline outside the array). Every native window is assigned exactly once; a known identical membership receipt copied within its own block is inert. The same evidence with another ID or another owner block is refused, not counted twice. The separately sealed `frozen-copy` case produces byte-identical output. Deliberately invalid case specimens exercise missing windows, reassigning original evidence, and wrong-split claims without letting callers replace either pin.

Each group is a contiguous sequence in original window order. The groups are **diagnostic partitions**, not independent trial clusters. The original 15-second windows in each study are on one synthetic UTC date. A declared empty group is retained in the topology but contributes no matched window, observed result, or extra day. The output includes a normalized roster digest (compact canonical UTF-8 JSON of protocol, study SHA, and ordered groups after exact-copy suppression). The raw roster and chosen copy case are not new observations.

## What the projection reconciles

The native quote reader, three paper study arms, exit audit and matched evaluator run once, as in the existing matched command. The new projection then uses their typed per-window paired results, with no second execution, chosen timestamp experiment, invented fill, reused liquidation mark, or independent rollup of arms. It keeps the same three orientations within each original dev/eval split.

For each pair, show original full scope and, for each predeclared block, the exact omitted and retained membership denominators, resolved counts, unresolved IDs and complete net differences. A subtotal is only available when its named scope is nonempty and every pair resolves. `fullMinusRetained` requires both original full and retained complete totals. If both exist, it reconciles the actual omitted contribution. For a declared truly empty removal it is exactly zero, but the omitted empty scope's own total is **null**, not a resolved zero. If no windows remain, retained contrast is null, never zero.

- In the frozen **eval**, trailing bid minus fixed entry has **3/4** paired outcomes and no full total. Removing the halt block leaves a complete **3/3** retained contrast of **+0.08** fictional units, but the full total and omission effect stay **null**. Removing chop leaves **2/3** with halt still unknown; neither retained contrast nor the omission effect is available.
- In the frozen **dev**, fixed entry minus no trade is **−0.12** across two resolved windows. Removing rise retains **−0.17** and reconciles an omitted contribution of **+0.05**. Removing gap retains **+0.05** and reconciles **−0.17**. Removing the authored empty group contributes no window and changes nothing.
- In the stress **dev**, removing the one native window leaves no contrast. It does not turn the absent denominator into a zero effect.

These are deliberately narrow omission and missingness mechanics, not confidence intervals, resampling, performance evidence, a strategy comparison winner, an edited primary sample, or a way to rescue an incomplete result. The ordinary matched reports remain unchanged. The offline suite independently reconstructs every block cut from those native reports, checks hard pins and copied-member parity, and checks nonzero, unknown, zero-window and singleton cases.
