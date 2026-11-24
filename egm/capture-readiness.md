# Local quote capture readiness, v1

## What this establishes

This command inspects a **local, already available** bid/ask capture. It neither obtains access nor verifies license terms, synchronization, source identity, or market quality. The hash binds exact local bytes; source, rights, and clock provenance are declarations. An explicit missing timestamp is not the same as a disabled gate. Do not resample, relabel real input as synthetic, substitute source timestamps for receipt, invent continuity or infer open market from a nonempty quote.

The command `capture-readiness <manifest.json> --max-quote-age-ms <positive-int>` accepts 1 to 1,000 quote objects and at most 1 MiB. One source, instrument, capture ID, compatible sequence domain and clock relationship per manifest. Input order is original arrival order, not sorted by source time. Unknown availability must stay explicit. The command stages and prints exactly one deterministic JSON object plus LF. Invalid shape, inconsistent declarations, mixed identity, invalid original numeric/timestamp precision or receipt-time regression fails nonzero with no report. Valid but insufficient evidence is a report, not runnable replay.

## Schema

Required top-level fields are schemaVersion (1), captureId, source, instrument, origin, provenance and quotes. Identity fields are 1–64 ASCII letters/digits or dot, underscore, dash or colon. Quotes use the existing schema-v1 fields from QuoteEvent, but receivedAtUtc is required nullable. Source, instrument, marketStatus and eventAtUtc stay explicit. Sequence and kind are each required nullable: use null when not captured rather than inventing them. Explicit unknown market status remains a blocked quote. Bid and ask are exact numbers with a maximum of eight meaningful fractional digits and magnitude at most 1,000,000,000. Crossed or nonpositive quotes can be preserved and denied by the shared quote gate. Timestamps accept ISO 8601 UTC (Z or +00:00), with no rounding beyond the current 100 ns replay tick. A dataset with finer timestamps needs a new precision-preserving version or a documented conversion defined separately; do not silently truncate.

Provenance is a strict object with these fields:

| Field | Values |
| --- | --- |
| reference | Non-whitespace operator-supplied reference, at most 256 characters; use a capture/export label, not a secret or account ID. |
| replayRights | syntheticFixture, operatorAuthorized, unknown, prohibited |
| sequenceBasis | perInstrumentContiguous, other, unknown. Do not promote venue-, venue-partition-, or stream-wide sequence IDs to instrument-contiguous numbers. A contiguous domain can still have physical gaps. |
| snapshotBasis | sourceDeclared, unavailable. If unavailable, no row may assert a snapshot. |
| eventClock | syntheticUtc, sourceUtc, unknown |
| receiptClock | syntheticUtc, providerCaptureUtc, localObservedUtc, unknown, unavailable |
| clockRelation | declaredComparableUtc, unverified. A UTC-looking string alone establishes no clock relation. |

origin is syntheticStandIn or operatorDeclaredRecording. Synthetic claims require syntheticFixture rights and a synthetic event clock; their receipt clock is syntheticUtc or unavailable. Recorded claims prohibit synthetic labels and rights. An unavailable receipt clock requires null on every row; a known receipt clock with partial nulls can describe an incomplete capture. To claim comparable clocks both sides must be known. Known receipt timestamps may tie but cannot regress in input order, including across rows with null receipt.

## Decisions and metrics

Missing receipts, unknown/unasserted clock compatibility, unavailable snapshot semantics, incompatible or incomplete sequence domain, unobserved quote kinds or unconfirmed replay rights prevent the quote gate from running; the report has explicit ordered blocker codes and a null audit. Complete synthetic receipts give syntheticReplay; declared local receipts can give declaredLocalReplay; provider capture clock gives providerCaptureDiagnostic only, never local latency or replay-eligible classification. Where run, the unchanged gate consumes the entire capture and reports a histogram and readiness count. Synthetic or declared local clocks also return the quote-level audit; provider-only diagnostics intentionally omit replay rows so individual records cannot appear to be local entry signals. Replay eligibility is a clock/provenance statement and does not make a blocked quote executable. Provider diagnostics may run only if the other requirements pass. The existing synthetic strategy CLI still rejects real input and does not consume this report. No fill or market results are produced.

Astra design review recommended separating physical recording identity and clock semantics, retaining exact local hash and timestamp/price values, and ensuring partially available data cannot silently become an eligible subsequence.

## Verification with synthetic stand-ins

The complete fixture produced exactly the unchanged quote-gate decisions for 23 rows (seven ready). The source-clock-only fixture produced notReplayable, with zero receipts and no quote audit or fabricated ready count. A test-only declaration switch exercised provider clock diagnostics: the summary counted gate results under that clock, but returned no individual quote audit or replay eligibility. No provider data or permissions were used. Repeating in UTC and America/New_York produced identical complete report bytes, SHA-256 `f43f448172fed53cd3189e0499255c1c4baf923bc610ab483137c8a07f954271`. Missing receipt report SHA-256 is `24212b630bceb9cdf55ccc9cddaf9243e6b29b31e19cfb76713e76fb7d711c3e`.

Run `python3 tests/verify_capture_readiness.py /absolute/path/to/Egm.Replay.dll`. In the reviewed Release build (.NET SDK 10.0.403), malformed last rows, mixed sources/symbols, receipt regression across missing rows, incompatible clocks, missing required nullable fields, sub-tick timestamp and sub-detail decimal attempts, and size/count limits were covered. Before parsing individual quotes the tool checks the bounded JSON array length. The earlier quote, paper, risk and synthetic comparison outputs are unchanged.
