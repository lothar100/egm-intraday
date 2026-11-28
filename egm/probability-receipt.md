# Validate a captured synthetic probability response

Run the offline command against its versioned fixture:

```sh
dotnet "$dll" probability-receipt-rehearsal fixtures/synthetic-probability-receipts-v1.json
```

This rehearses the response-validation boundary for one fictitious DEMO-long forecasting task. It does not call Jev or a provider, compute probabilities, label an outcome, measure calibration, change the existing illustrative UI, choose an action, pass a risk gate or send an order. Even `eligibleSyntheticEvidence` is not trading authorization.

## What is bound

The outer input pins the exact UTF-8 bytes of one synthetic snapshot. It lists unique request IDs and per-request synthetic clock ticks (source available, request, exclusive deadline, as-of and optional observer capture). Every case belongs to the same predeclared task, instrument and side, model artifact, prompt, horizon, origin and mutually exclusive labels: target first, stop first, timeout. Recorded fixture payloads are opaque UTF-8 strings inside the outer capture envelope. Identity in a response must match the request and every frozen field. A sender timestamp is not accepted as an observer receipt.

Historical as-of observation is inclusive: on a given tick only a captured payload with observer receipt at or before that tick is visible. Future packets and no capture are intentionally indistinguishable at the same as-of. The report never includes unseen timestamps, hashes, metadata, or response-derived values. It includes a digest of the pinned snapshot and, for actually observed responses only, a digest of the exact payload bytes. It does not hash the whole future-bearing fixture into this report.

A response must arrive at or after request, but **strictly before** the decision deadline. The difference between source availability and receipt is independent from request-to-receipt latency. Source age of 15 ticks passes; 16 does not. The labeled fixture-only compatibility profile must match and be within its fixed `[100, 115)` receipt window. The profile is not a calibration estimate and none of these ticks are live timing recommendations.

## Validation and abstention

Within the visible response, `distributionPpm` contains exactly three canonical nonnegative integer millionths that sum to 1,000,000. Decimal, exponent, string, duplicate, extra, negative and out-of-range forms cannot substitute. Exact zero and one million are legal; tied top values are legal because this tool does not rank or choose an action.

The report separates `distributionState` (`not-observed`, `invalid`, or `valid`) from evidence eligibility. A valid vector can still be unusable. In order, the first failure is no visible response, receipt before request, late receipt, stale source, malformed payload, mismatched identity, incompatible fixture profile, or invalid vector. All failures abstain, with `evidencePpm: null`. No previous vector can be substituted. Missing by deadline is not the same as a visible late receipt. A malformed recorded response is a case-level abstention; malformed outer input, changed snapshot, invalid fixture clocks or duplicate request IDs reject the whole input without partial stdout.

The fixture shows a valid response one tick before deadline, an otherwise valid response exactly at deadline, delayed receipt, stale input, synthetic profile boundary and an invalid sum. The strict runner checks actual response eligibility, precedence, clock and numeric edges, whole-report invariance under mutations of invisible captures, and legacy CLI routing. File size is bounded to 128 KiB and 64 requests; each observed payload has a 4 KiB limit.
