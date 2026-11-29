# Prepare a pinned local quote recording without replay

This tool creates a private, **preparation-only** evidence packet from one vendor-neutral recording and its declaration. It keeps every supplied physical row and three separate clock fields, original exact integer quotes, and explicit unknowns. It does not contact a provider, infer authorization, normalize the recording into the native replay schema, score it, or call capture-readiness, Jev, a broker, or a strategy. The existing [MBP-1 inventory](historical-sample-handoff.md) and [native-shaped capture-readiness diagnostic](capture-readiness.md) remain separate.

Before doing anything with a real recording, separately establish that its owner authorizes this precise file to be read here and permits deriving and privately retaining this packet. This program checks only the declaration and expected hashes, not source authentication, legal rights, or actual synchronization. The supplied repo examples and tests are invented. Do not add private recordings, derivatives or actual source declarations to any repo, even a private one.

## Inputs and clocks

The [invented declaration](../fixtures/synthetic-prepared-quote-recording.json) and [invented recording](../fixtures/synthetic-prepared-quote-recording.csv) illustrate the exact `egm-neutral-quote-integer-csv-v1` shape.

- Supply both independently retained SHA-256 pins. The declaration also identifies the exact raw file. A fresh checksum of an unknown received file is not a trusted expected pin. Authorization assertions for reading, derivation, and private retention are all required before the CSV is opened. Use a nonsecret reference label, never an account ID or credentials.
- The declaration identifies one source and recorded symbol, a supplied symbol mapping valid over the named half-open selection window, and exactly one venue scope: single-venue top of book, declared consolidated NBBO, or unknown. Single-venue requires a venue ID; NBBO and unknown use a null venue field. None of these descriptions is independently inferred. The window is at most one day; no row sampling, completeness or live-session claim follows.
- The CSV is bounded ASCII, final LF required, literal comma separators, exact header and declared count (1–1,000 records, 512 KiB total, up to 512 bytes per record). No quoting, whitespace coercion, or locale conversions. Source and raw symbol match in every row. Missing scalar fields use the literal token `null`. Times are positive decimal Unix nanosecond strings fitting signed 64-bit. Sequence is an unsigned decimal 64-bit string or null; zero and decreases are retained, not rewritten. Kind is snapshot/update/unknown/null; market status is open/halted/closed/unknown/null.
- Source-event, provider-capture, and local-receipt timestamps are distinct. A known timestamp on the selected clock must lie inside `[startNs,endNs)`. Any such violation refuses the **entire** recording, not just that row. Missing selection timestamps keep their rows and withhold the overall window assessment. Physical order, ties, regressions and duplicates stay as supplied. Claiming comparable clocks does not verify them, promote provider time to local arrival, or establish any timing metric.
- Bids and asks retain signed integer strings or null with the declared positive denominator (up to 1,000,000,000) and a separately declared optional signed integer sentinel. Each side records whether it was missing, the declared sentinel, a recorded zero, or a nonzero value. No rounding, decimal conversion, time-grid coercion, bid/ask "repair" or substitution occurs.

## Create and verify a packet

Use the local Linux tool with procfs and Python 3.11+. Choose a new file in an owner-only directory (for example, create one with `mktemp -d`) outside any repo checkout. The tool does not follow links or overwrite an existing file. The packet is a canonical deterministic JSON file, created mode 0600, with the exact declaration, input hashes, one-based physical ordinals and row hashes (excluding each LF delimiter), typed raw values, and preparation-only findings. It stores derived values, not a second copy of the original CSV. Do not distribute it without separate permission.

```sh
python3 ops/prepare_quote_recording.py prepare \
  "$declaration" "$saved_declaration_sha" "$recording" "$saved_recording_sha" "$new_packet"
python3 ops/prepare_quote_recording.py verify \
  "$declaration" "$saved_declaration_sha" "$recording" "$saved_recording_sha" "$received_packet" "$saved_packet_sha"
```

The small success receipt contains only the packet hash and counts. Use the independently retained packet hash for verification, which rederives canonical bytes from both independently pinned originals and checks exact equality. The manifest is integrity evidence, not an attestation or standalone replay package. If late publication, cancellation, or receipt delivery fails, the destination may already exist. Do not overwrite it or derive a new expected pin from an uncertain result.

The guarded tests use generated fixtures for the exact nanosecond boundaries, all-row retention, missing local availability, conflicting declarations, malformed final rows, tampering, filesystem races and privacy failures. They do not obtain a real recording or validate any source, clock, coverage or licensing assumption.
