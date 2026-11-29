# Strict-prior synthetic benchmark context

Compare two **authored synthetic** native quote tapes at two exact target
receipts. This is a descriptive, bid-to-bid endpoint comparison. It does not
decide entry eligibility or verify an uninterrupted window, observable market
coverage, clock synchronization, causal attribution, or execution prices. The
paper engine, model routing, fills and live provider paths do not use it.

Run from the checkout with a trusted local .NET 10 SDK on x86-64 Linux with
procfs. For the checked-in example, use these retained exact byte pins:

```sh
dotnet run --project src/Egm.Replay -- synthetic-benchmark-context \
  fixtures/synthetic-benchmark-plan-v1.json \
  f7b7eb8e219d847781eeddb065e63c4a3359364f7333d7a1fb2bfeb7b322c509 \
  fixtures/synthetic-benchmark-target-v1.jsonl \
  0ca21824b8eb259c062c9e0318c8bb5a3d97580599e54c5746edb4d08e754848 \
  fixtures/synthetic-benchmark-reference-v1.jsonl \
  17fdda1ec0703e6235e3e792abd1688a2e9c01bcef268c50234eae0fd4db00aa
```

The target moves from 100.25 to 98.75 (−6/401). The benchmark moves from
80.125 to 85.50 (+43/641). Target minus benchmark is −21089/257041 in
**simple-return units** (multiply by 100 for percentage points), not a hedge,
alpha, or P&L.
The adverse 50.13 and favorable 95.125 benchmark rows tie the reference and
decision target receipts, respectively, and are not visible at those cuts.
The 50.13 row is no longer the newest effective benchmark at decision.

## Input and exact clocks

- The separately pinned [plan](../fixtures/synthetic-benchmark-plan-v1.json)
  binds both independently retained tape SHA-256 pins, their distinct exact
  source and instrument labels, native arrival age in milliseconds, endpoint
  age limits in 100 ns ticks, and both target anchors by one-based physical
  line, native sequence, source time and local receipt. Target line, sequence
  and receipt must strictly advance. Labels must not alias even across case
  or roles; they describe fixture scopes, not proof of real source independence.
- A plan is at most 16 KiB, and each tape is at most 256 KiB, 512 physical rows
  and 2 KiB per row, strict UTF-8 LF-terminated NDJSON. Each capture is a local
  regular single-link file with no symlink component. All three byte pins
  must be correct and retained independently; recomputing a pin from an
  unknown file just before use is not verification. The hashes prove bytes
  against the pins, not trust, rights, provenance, or capture completeness.
- Exact roles and native quote schema are checked for every row, including
  ignored retransmits or rows after the decision. Clocks require explicit UTC
  (`Z` or `+00:00`) and at most seven fractional digits. Bid and ask must
  be exactly representable base-10 native prices, with no exponent, up to 24
  total digits and 12 fractional digits. Nonpositive and crossed prices that
  meet the lexical envelope still run through native validation.
- `authoredSharedUtc100ns` is a coordinate of this fixture, not a measured
  or verified synchronization between real feeds. Native replay preserves
  physical order at an equal receipt within one tape; separate tapes have
  no cross-stream tie resolution. A benchmark row must have been locally
  received **strictly before** the corresponding target receipt. An old
  source stamp on a row received later cannot make that row visible earlier.

## Reading the output

A successful report is one JSON line. Each side exposes two separately
typed endpoints, including the visible native physical anchor and verdict
when available. The target uses the exact nominated native row, never an
older Ready substitute. The benchmark uses the latest effective native
verdict strictly before each target receipt. Native duplicates and old
sequences never promote a value or refresh its age. In particular, a gap or
conflict cannot be healed by a retransmit (a higher valid snapshot can);
later updates may recover an ordinary halted update under the native rules.
Only a Ready verdict supplies prices, additionally subject to the benchmark
policy at that endpoint. Source-to-cut age and receipt-to-cut age are
independently reported and bounded; equality passes, one tick older does
not. The native arrival age check is separate from these endpoint limits.

An unavailable benchmark does not erase a usable target movement. A benchmark
anchor usable at both cuts but reused is not evidence of zero movement; two
distinct usable rows with equal bids are a genuine zero (`0/1`). Fractions
use reduced signed integer numerator and positive denominator strings; no
rounding or position weighting. Target minus benchmark is null unless both
movements were computed.

No file path, plan/tape digest, or suffix count is emitted. A valid differently
pinned later suffix does not change earlier output. The *entire* finite
capture is validated first; an invalid suffix refuses with no report, which
is not an online prefix or invalid-input noninterference guarantee.
