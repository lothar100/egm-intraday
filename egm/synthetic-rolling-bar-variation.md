# Measure the path of completed closes at a recorded cut

The rolling bar feature distinguishes paths that end at the same price.
It shares the [native bar visibility fold](synthetic-bar-availability.md)
rather than parsing the older JSON report. It only uses the invented
BAR-DEMO tape and does not run a strategy or select a market threshold.

The horizon is the number of adjacent returns, from 2 through 8. The
feature first selects the most recent horizon-plus-one **scheduled,
already-ended** slots from the most recently started session. During a
gap before the next session starts, that may still be the preceding
session's own as-of window. It never bridges sessions or substitutes a
different bar for a required missing, partial or retracted one.
A venue-wide coverage or data freshness claim does not follow.

Each pair contributes the exact signed simple return
`(next close - prior close) / prior close`. The reported feature is the
**sum of those squared simple returns**, an exact reduced fraction.
A flat complete path returns `0/1`. This is not centered/sample variance,
a square-root volatility estimate, annualized volatility, realized P&L
or intrabar movement. The separate endpoint return only compares the
first and last closes. When any required slot is unavailable, both the
endpoint return and every derived value are null rather than running on
a shortened selection.

## Run the sealed example

With a trusted x86-64 Linux .NET 10 SDK build:

```sh
dotnet build src/Egm.RollingBarVariation -c Release
dotnet src/Egm.RollingBarVariation/bin/Release/net10.0/Egm.RollingBarVariation.dll compute \
  fixtures/synthetic-rolling-bar-variation-v1.json b6e824b708ca98ea8b72ca7100afece7b8c8455fadc78ffc54f40fca253eb6da \
  52 4 3
```

These last arguments are the authored local receipt tick, the inclusive
physical ordinal at that tick, and the return horizon. At tick 52,
the same four-slot window changes only when a correction becomes
locally visible:

| Through physical ordinal | Visible closes | Sum of squared simple returns |
|---|---|---|
| 4 | 100, 110, 100, 100 | 221/12100 |
| 5 | 100, 100, 100, 100 | 0/1 |
| 6 | 105, 100, 100, 100 | 1/441 |

The older adjacent-close result remains zero for all three cuts because
the last two prices did not change. A later retraction makes the rolling
window unavailable; redelivering an earlier final or corrected version
does not restore it. An exact duplicate cannot refresh its first receipt
or ordinal.

The command verifies the supplied tape against an independently retained
pin, including all unseen suffix bytes, before returning anything.
The successful historical feature includes only selected slot operands,
their visible first-capture provenance and the requested cut; it carries
no full-input hash or future observation count. The pin establishes
fixture integrity, not external source authenticity. A malformed suffix
can cause the whole request to be refused; this is not an online
isolation/availability claim.
