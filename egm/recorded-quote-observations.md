# Inspect observed timestamps in a private quote recording

Use this report to answer: Where did the supplied rows land in their declared window? Which clock fields are present together? Where did directly adjacent physical timestamps tie, go backward or move forward the most? The report describes the supplied bytes, not feed quality against an external benchmark. A bin with no observed rows might reflect a quiet stream, missing records or missing timestamps. It does not establish market silence, capture completeness, clock accuracy, receipt availability, freshness, or replay eligibility.

Start with a [prepared quote packet](local-quote-recording-preparation.md) and the exact original declaration and recording. Keep the SHA-256 pins for all three separately from the files. An independently pinned plan binds that packet and fixes the decimal integer nanosecond bin width:

```json
{
  "schemaVersion": 1,
  "kind": "recordedQuoteObservationPlan",
  "packetSha256": "bb6e41ab69552fabf68e0c7b1c4aefb58b7ebf55f82c8dd2f14ed43ade798a98",
  "binWidthNs": "1"
}
```

That is the [invented plan](../fixtures/synthetic-quote-observation-plan.json), whose expected SHA-256 is `ec5a9bf323a2f3b80761b11f4511370d19bb27bf4b6c3aa35098c7ce56bbc513`. It uses the six-row synthetic packet from the preparation example. No plan timestamp or claim about when the plan was chosen is recorded. Plan labels and hashes are integrity evidence, not attestations. The original explicit gates for reading, deriving and private retention still apply before the recording opens. Separately establish authorization for this exact processing before using any real file; nothing here interprets rights or licenses.

## Read the report

- **Window observations:** One grid on the declaration's selected clock. A positive whole nanosecond width must divide the declared `[startNs,endNs)` into 1–128 whole bins. Bin 0 starts at the declared start, not at the first observed row; shared boundaries are in the later bin. `observedRowsByBin` counts physical rows, including duplicates, without sorting them. Missing selection-clock rows remain in the report denominator but cannot be assigned. `binsWithObservedRows` over `totalBins` describes occupancy, not coverage. Empty runs report zero-based `firstBin` and `endBinExclusive`; an entirely empty grid is one `wholeWindow` run. In the invented packet 5 of 6 rows can be assigned, 3 of 19 bins have observed rows, and bin 1 contains three physical rows.
- **Separate clock diagnostics:** The declaration's slot label and clock relationship are kept, even if a slot is declared `unknown` and has recorded numeric tokens. Each clock has present/missing counts, first/last physical positions, numeric min/max, and the longest consecutive run of missing values. Physical ordinals are one-based. Adjacent increases, ties and decreases partition the count of physically adjacent row pairs with both values present; a missing row is a break, not a bridge. The biggest positive adjacent change and the longest missing run use the first physical occurrence on a tie and are null when there is none. No differences between clock domains are computed; the report has no provider-to-receipt delay metric.
- **Joint presence:** Eight disjoint three-bit masks in `clockOrder` (source event, provider capture, local receipt) count rows with the exact pattern of numeric presence. `000` is retained. Present means a token was supplied, not that the corresponding clock was trustworthy.

## Create or verify a report

Use a trusted checkout on Linux with procfs and Python 3.11+. Create the canonical private report in an owner-only directory outside any checkout. The packet and report must be regular owner-only single-link files. The inspector rederives the prepared packet from the two pinned originals and compares it with the separately pinned packet before deriving any diagnostic. It neither edits that packet nor produces another raw market data file. The report omits quote prices, original rows, and the permission reference. It still contains private derived metadata; do not add it to any repo or distribute it.

```sh
python3 ops/inspect_quote_recording.py inspect \
  "$declaration" "$saved_declaration_sha" "$recording" "$saved_recording_sha" \
  "$prepared_packet" "$saved_packet_sha" "$plan" "$saved_plan_sha" "$new_report"
python3 ops/inspect_quote_recording.py verify \
  "$declaration" "$saved_declaration_sha" "$recording" "$saved_recording_sha" \
  "$prepared_packet" "$saved_packet_sha" "$plan" "$saved_plan_sha" "$report" "$saved_report_sha"
```

Stdout contains only the digest receipt and its schema/type markers. Verification checks the supplied report pin and independently reconstructed canonical bytes, so rehashing a modified report does not make it pass. Never derive a new expected pin from an uncertain or untrusted output. Publication is create-only and mode 0600, with no partial report for bad inputs. On late I/O/cancellation/receipt failure the report name may already exist; do not overwrite it.

This is separate from native capture-readiness. It does not invoke that tool, create replay input, call providers or models, run a strategy, or expose execution controls. The guarded tests use invented samples only.
