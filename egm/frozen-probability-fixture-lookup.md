# Frozen synthetic probability response lookup

```sh
dotnet "$dll" synthetic-probability-fixture-lookup \
  fixtures/synthetic-probability-fixture-catalog-v1.json fixtures/synthetic-probability-fixture-queries-v1.json
```

This command proves the **offline fixture lookup** seam separately from probability quality, selection, a persisted cache, or model integration. It searches only a compiled-pin synthetic catalog. It cannot call a provider, route to a model, issue a request, choose a strategy, certify calibration, or make an order. The fixture route, model revision, options, strategy and build identifiers are authored test identities, not supported live routes or claims about an actual engine build. The [original probability receipt rehearsal](probability-receipt.md) is unchanged.

## The whole identity matters

An original request binds all of the following: fixture route, model revision and artifact, prompt version, output schema, explicit inference-options fingerprint, run, strategy revision and build fingerprint, input snapshot fingerprint, task, label basis, horizon origin, instrument, side, horizon, request ID, original source-available tick, original request tick and exclusive deadline. The lookup binds those fields in that order; the identity is SHA-256 over ASCII `egm:frozen-probability-request:v1`, one NUL byte, then their compact camel-case UTF-8 JSON. Comparing the digest is not enough: the complete typed identity must also match exactly. Options have no implicit default or alias. The catalog rejects duplicate full keys and conflicting digest reuse. A changed field never falls back to a prior response with the same request ID.

The query's historical as-of tick is separate from that identity. It cannot replace the original source, request, deadline or observer receipt clock. An exact but not-yet-visible response is indistinguishable from a missing response: no hit, stored payload digest, later receipt, catalog identity, membership, or probability values are revealed. A second exact catalog omits the future entry, so the same query before the receipt gives identical output. Raw payload bytes are never printed.

## The same validator still gates every visible response

Lookup and eligibility are independent. A visible matching response goes through the existing receipt validator with its original observer tick and exact recorded payload. The example valid response is eligible; exact-deadline and later lookups of the old late receipt abstain; malformed and invalid-distribution hits also abstain. Missing evidence, a context mismatch, or a future receipt never borrows another vector. No output from this command authorizes any simulated or real action.

The offline suite checks each immutable field as a near miss, same-query future-versus-omitted report bytes, attached no-capture parity, the unchanged legacy report, and unrecognized or modified catalog and query shapes. Files are bounded to 128 KiB each, both inventories to 64 rows. The caller cannot re-pin a modified table. These are deterministic synthetic checks, not a measurement of hit rate, model latency, or financial results.
