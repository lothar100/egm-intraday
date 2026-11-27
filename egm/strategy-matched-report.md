# Matched synthetic strategy evidence

Use this when two arms have different-looking totals and you want to find the exact session and recorded event behind the difference. It is a projection of the same execution that produces the [frozen strategy study](strategy-comparison.md) and [exit audit](strategy-exit-audit.md), not a new simulator, economic test, ranking, or change to the frozen rules. It does not compare or import the separate scripted user paper archives.

```sh
dotnet run --project src/Egm.Replay -- strategy-matched-report fixtures/synthetic-strategy-study-v1.json
dotnet run --project src/Egm.Replay -- strategy-matched-report fixtures/synthetic-strategy-exit-stress-v1.json
```

Within each session, read the arms' simulated intent, entry and exit by recorded quote line, their terminal state, booked cash, costs, held units, resolved net, observed drawdown, and last hypothetical liquidation mark. For an unresolved arm, the compact exit evidence counts actual post-entry observations and groups their applied blockers and quote-gate verdicts, retaining first/last line anchors. The time-window count requires both source time strictly after the intent target and receipt at or before the deadline. A time-window observation may still be gated or lack an executable price. No post-entry quotes means silence, not a gate rejection. Read the exit audit if you need individual row timing and secondary predicates. Cash, resolved net and marks are distinct.

For a portable exact-byte copy of either original fixture and all three reports, use the [frozen evaluation packet](evaluation-packet.md).

Each pair uses one session's exact shared quotes, environment assumptions and protocol. The three fixed orientations are **fixed entry minus no trade**, **trailing bid minus no trade**, and **trailing bid minus fixed entry**. `firstDifferentRecordedEvent` describes the first unmatched observation of an intent, entry or exit, ordered by quote line. A null side line means the corresponding event was not observed by session end, not that the arm made a decision at the other side's line. Identical recorded events do not resolve an open position.

`resolvedNetDifference` is candidate minus reference **only if both end resolved**, including flat with no trade or with an unfilled intent. Each split/pair shows its full session count, count with both resolved, list of unresolved session IDs, and complete net difference only if every paired window resolved. There is no partial-cohort subtotal, pooling across pairs, continuous equity curve, winner, or claim of profitability. Each window and arm starts independently.

## What the frozen fixtures show

- Only **eval-chop** has different recorded events between trailing bid and fixed entry. Fixed entry emitted an intent at quote 3 and closed a simulated round trip at −0.08 fictional units after modeled costs. Trailing bid recorded no intent and ended flat; that window's paired difference is +0.08. This is a specific recorded contrast, not an overall result.
- Both trading arms followed the same recorded path in **eval-halt** and independently ended one unit long. Each booked −100.10 in fictional cash. Two later observations were halted and the next ready quote arrived after the exit deadline. Its +0.06 mark is hypothetical, not a fill or booked result. The paired difference is absent, not zero, even though the paths and marks match.
- The trading pair resolved **three of four** eval windows together. It has no complete eval difference. The separate 100 ns stress fixture yields resolved fixed-vs-no-trade differences before and exactly at the inclusive reopen deadline, but none one tick after. None of these synthetic observations tests provider timing or financial returns.

## Worked example: one quote inside the window, no exit

In the frozen report, find session `eval-halt`, arm `fixedEntry`, and its `unresolvedExitEvidence`. The summary counts three post-entry quotes. It groups lines 5 and 6 as `quoteGateBlocked` / `marketHalted`, and line 7 as `receivedAfterDeadline` / `ready`. To see why only one quote counts as inside the time window, find the same session and arm in the [exit audit](strategy-exit-audit.md) and read `postEntryRows`:

| Quote line | Source strictly after target? | Receipt by deadline? | Why it did not fill |
| --- | --- | --- | --- |
| 5 | No | Yes | Market halted; source also equals the target |
| 6 | Yes | Yes | Market halted even inside the window |
| 7 | Yes | No | Market ready, but receipt was late |

Line 6 is the only one counted inside the window, not evidence of a missed fill. Line 7 supplies the hypothetical mark but books no sale, so `exitQuoteLine` and `resolvedNet` stay null. This example uses the frozen fixture, not the separate one-tick deadline stress fixture.

The offline suite reconciles every pair and arm to both legacy outputs using exact decimals, checks same-case determinism across time zones, and covers different intent times, one-sided unresolved outcomes, no post-entry observations, late invalid data, and unchanged legacy commands. The new bare token `strategy-matched-report` is reserved; to replay a quote file with that name, pass an explicit path like `./strategy-matched-report`. Run it through `bash tests/run_offline.sh`, or use `python3 -B tests/verify_strategy_matched.py /path/to/Egm.Replay.dll` after a Release build.

| Deterministic report SHA-256 | Value |
| --- | --- |
| Frozen matched report | `b6b9b6215356afaa86a94b852f3d0a4ec774a37801a82cac29e54313e82fc341` |
| Exit stress matched report | `f81e42b3eb676c88fc72400736ab0b0e3662a5bfb45cfc37b613d2fff9ab87d8` |
