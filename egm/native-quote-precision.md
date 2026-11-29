# Exact numbers at native quote intake

Schema-v1 native quotes use two independent UTC timestamps on a 100 ns
grid and .NET decimal bid and ask values. A wire value that cannot be
represented exactly is invalid input, not an observed future quote, a stale
quote, a crossed quote, or a repeated sequence. The native JSON decoder
checks this before the quote reaches the existing gate or the paper
processor. It does not change that gate's precedence, clock-age policy,
order/fill semantics, or wire fields.

- `eventAtUtc` and `receivedAtUtc` still use ISO 8601 with explicit `Z`
  or `+00:00`. Fractional digits beyond the seventh are allowed only when
  all are zero and the ordinary timestamp parser can read the spelling.
  Check the decoded text, so JSON escapes do not hide a meaningful digit.
  No rounding, timestamp rewriting, source-time sorting, or provider
  clock substitution is performed.
- `bid` and `ask` must be JSON numbers. Scientific notation, insignificant
  trailing zeros and signed zero are allowed when the value can be parsed
  without any mathematical change. Compare exact signed decimal digits
  and exponent to the parsed 96-bit coefficient and scale 0–28. Neither
  a value just above the largest decimal that would round down nor a
  tiny nonzero value that would underflow to zero is accepted. Retain the
  existing native decimal serialization for exact inputs; do not force
  a new decimal spelling, scale or tick size. A real negative or crossed
  representable price still goes through the ordinary gate.

The decoder versioned errors identify the affected native field:
`nativeQuoteTimestampPrecisionV1` and `nativeQuotePricePrecisionV1`.
The direct quote and paper commands also identify the physical failing
row. The contract applies specifically to the four raw `QuoteEvent`
properties, not to every timestamp or amount in every other fixture.

## What verification covers

In the generated two-action case, valid tape data first reserves a
one-unit buy. An L2 observation at exactly 250 ms can fill in the unchanged
paper model; at 250 ms plus one 100 ns tick the gate records stale and
the order stays working. The old decoder rounded a receipt one nanosecond
above 250 ms onto the boundary and actually accepted the simulated fill.
The unrepresentable input now stops the replay before that observation or
any fill. A similar guard applies to crossed quotes that used to round
onto the same price, subtick receive-order regressions, and distinct
source times that used to collapse into duplicate sequence evidence.
Tests preserve the valid integer-grid ties, duplicate, conflict latch
and later recovery.

Quote-only, raw paper, and snapshot pipes may have already published
the valid prefix; no invalid row, later action or completed watermark is
published on fault. A historical checkpoint before the fault remains
inspectable, but resuming into the same bad input cannot advance or
finish it. Buffered recorded quote projections, risk rehearsal and ledger
verification emit no successful report for that input.

This is a synthetic-only test of an existing parser boundary, not a
nanosecond-native feed, a conversion or authorization for historical
recordings, a recommendation for live freshness, or a measured venue
or execution property. The [neutral recording preparation](local-quote-recording-preparation.md)
continues to preserve caller-supplied values on their original research
grid; this change does not route those packets to a replay engine.
