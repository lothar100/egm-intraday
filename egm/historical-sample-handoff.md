# Authorize and inspect one historical quote handoff

The separate local inspector checks whether a bounded historical sample is faithfully handed off. It does **not** run the quote gate or any strategy. It inventories timestamps and prices at their original integer precision, on the original row order. A successful result always has `replayEligible: false`, `localReceiptAvailable: false`, and no strategy results. This is not a venue/source attestation, a coverage guarantee, or an authorization to use data.

## Smallest useful real sample, not obtained

Candidate frozen before any access: **Databento XNAS.ITCH, MBP-1, native AAPL, one Nasdaq publisher and instrument ID**, **2025-01-15 15:00:00 through 15:00:05 UTC, end exclusive**, selected on provider capture receipt (`ts_recv`), not source event time. Native MBP-1 depth-zero reflects the venue's top of book, **not** consolidated NBBO. `ts_event` is the recorded event clock and `ts_recv` is the provider's capture-server clock, not Buddy-local arrival. Their ordering/comparability must not be inferred from common UTC formatting. If a candidate has no rows, missing fields, or unavailable permissions, record that instead of changing windows after looking at outcomes.

Minimum authorization: an owner-provided file already obtained under terms that allow this **offline processing and authorized sharing with the selected workspace**, or permission to run the inspector locally without sharing the file. Approve opening this exact file plus deriving a private aggregate, not a provider login, API key, paid request, subscription, brokerage access, or order authority. Confirm permitted retention and deletion with the actual data rights before reading/copying. Keep the raw source and prepared CSV out of the repository, even though it is private; the repo fixture is entirely invented.

Obtain the smallest practical authorized export that includes the window and required fields. No claim is made that the provider portal can filter on `ts_recv`; if it cannot, prepare the selected rows locally using the documented capture-clock basis, without sorting, sampling, rescaling, resetting IDs, or rewriting timestamps. Keep original bytes, the preparation recipe, and the SHA-256 of the precise delivered CSV in the private handoff. If the export/rights prevent these checks, do not substitute `ts_event`, infer missing fields, or request broader access just to fill a gap. Provider-data access was not performed.

Official references consulted for scope: [XNAS.ITCH dataset](https://databento.com/datasets/XNAS.ITCH), [feed details](https://databento.com/docs/datasets/xnas-itch), [historical timestamps](https://databento.com/docs/api-historical/basics/), [common field conventions](https://databento.com/docs/conventions/common-fields-enums-types), and [direct API setup, not required for a user-file handoff](https://databento.com/docs/quickstart).

## Exact local profile

This is a small **project-owned interchange profile**, not a promise that every vendor CSV header or encoding matches. It accepts two explicit regular local files (not a symlink, named pipe, or device):

1. An ASCII CSV (LF or CRLF, no BOM), at most 2 MiB and 1–20,000 rows, with exactly the following header in this order. Losslessly project these columns from the authorized export; preserve projection tuple and row order. No decimal/exponent coercion.

   ```csv
   ts_event,ts_recv,publisher_id,instrument_id,sequence,action,side,flags,depth,bid_px_00,ask_px_00,bid_sz_00,ask_sz_00
   ```

   Timestamps are positive Unix nanosecond integers fitting signed Int64; prices are signed Int64 integers in units of 1/1,000,000,000 price unit. Specify the documented native undefined-price token; do not infer or replace it. Publisher and instrument IDs must match the supplied mapping (UInt16 and UInt32, respectively), sequence and bid/ask sizes are UInt32, and flags/depth are bytes. Action/side are single ASCII uppercase letters retained raw, not interpreted as snapshots, order timing or liquidity. This tool intentionally does not model full MBP-1 semantics.
2. A strict JSON manifest of at most 8 KiB, like the [synthetic example](../fixtures/synthetic-mbp1-handoff.json). Use the original source/dataset/venue/native symbol, a matching publisher and instrument ID covering the date, `origin: userSuppliedHistorical`, `rights: authorizedOfflineProcessing`, `retention: privateNoRepo` and a nonsecret label in `rightsReference` identifying the owner's offline-use/retention evidence. Set `scope: singleVenueTopOfBook`, `eventClock: sourceEventUtc`, `captureClock: providerCaptureUtc`, `selectionClock: providerCaptureUtc`, `rowOrder: asExported`. Set `startNs` and `endNs` as exact decimal strings; the candidate above is `1736953200000000000` to `1736953205000000000`. Sampling is explicitly `allExportedRows`, `sampled` or `unknown`. “All exported” does not establish venue coverage or absence of missing/revised observations. A missing or incompatible rights declaration fails before the CSV opens. The inspector does not verify licensing evidence.

```sh
python3 ops/inspect_mbp1_sample.py fixtures/synthetic-mbp1-handoff.json fixtures/synthetic-mbp1-handoff.csv
```

The shape can be validated even when source events predate the selected receipt-time interval, capture order regresses, or sequence changes are irregular. Report those issues without inventing order, dropping duplicates, or claiming packet loss. Exact timestamps finer than 100 ns or prices finer than eight decimal places are flagged for compatibility; never round them into the .NET intake. Each reported first/last capture value is the first/last row's integer timestamp, not a chronology or continuity claim. Counts of equal profile rows do not prove full source record identity. Undefined/empty/crossed observations are counted, not repaired. Market state, a usable snapshot and sequence-continuity evidence are not fabricated.

## Verified offline

The synthetic fixture includes observations at the start and one nanosecond before the end, provider capture ordering anomalies, distinct raw precision, an undefined book side, equal projected rows, locks and crosses. It produced five rows, detected the sub-100 ns and fine-price values, and withheld replay and strategy results. Diagnostics SHA-256 `ecd9c72db566a5f7976085449421359776faeeb924c5b8e8461438c46a379c1f` matched across time zones. The suite also rejects exact end equality, identity/scope mismatches, unsigned overflow, invented receipts, incompatible rights, reordered schema, bad digests, over-limit files and non-regular paths. Astra reviewed the exactness, rights-before-open, bounds and hazards. Only synthetic rows were used.

An exact accounting of one authorized export is the next evidence gate, if the owner elects to supply it. Only then design any separate historical provider-clock analysis compatible with the actual schema and rights. Such a lane must not assign Buddy-local latency/readiness, use fabricated execution, or be treated as validated profitability.
