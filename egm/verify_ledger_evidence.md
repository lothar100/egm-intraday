# Saved paper ledger verification evidence

Astra 6.2 led the [design](verify-ledger.md) and [fresh-context review](verify-ledger-review.md). The verifier reruns the same offline simulator from the provided quotes, scenario and age setting. It reports success only for a byte-for-byte match of a completed replay. It does not prove who supplied those inputs or whether the quotes reflect an actual market.

## Verified results

- The local Release build used .NET SDK 10.0.401 with warnings as errors and zero warnings or errors. The quote audit, paper ledger and cash report retained their previously published digests.
- The saved fixture ledger was 3,173 bytes. UTC and America/New_York runs produced identical success receipts with the exact ledger size and digest.
- Replacing a fill price with another positive price was accepted by the ledger-only cash report. Source verification rejected the same edited ledger at the exact changed byte and line.
- The verifier rejected reordered fields and rows, changed formatting, missing completion, missing final newline, extra bytes and an empty ledger. It rejected a different scenario or quote-age setting, including an age change that affected only the final summary.
- An identical prefix could not verify if the original replay failed on a conflicting action or a later malformed quote. A scenario containing an invalid escaped surrogate produced an error. A candidate of exactly 8 MiB reached comparison, and a candidate one byte larger failed the size check.

| SHA-256 | Value |
| --- | --- |
| Current source manifest | `4455f9211c57ae7db246c77d65294c0c23367ef0e624afcff7b96494d7e3cb57` |
| Release assembly from the observed build | `893420595596d37dfb633f91664e4de7b2f4a6c9c863616cba34cf1f1fd74b55` |
| Quote audit, unchanged | `3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755` |
| Paper ledger, unchanged | `6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b` |
| Cash report, unchanged | `1a5a373f3f3d99d7cdf59aa065e9b4ac74aeba2faa2bf2542a73f09def767aa6` |
| Both verification receipts | `714af4ab46a02b6ca011205ace182445203f10d78a66d6912cd8299dd308cb74` |

The source fingerprint hashes path-sorted `sha256sum` output for `global.json` and the files immediately inside `src/Egm.Replay`.

## Reproduce

From the project root, run the command blocks from the [quote](replay_evidence.md), [paper](paper_execution_evidence.md) and [cash](cash_report_evidence.md) evidence in the same shell. Then run:

```sh
python3 tests/verify_ledger.py "$dll"
TZ=UTC LANG=C dotnet "$dll" verify-ledger fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-paper-scenario.json --ledger "$evidence_dir/paper.utc.jsonl" \
  --max-quote-age-ms 250 > "$evidence_dir/verified.utc.json"
TZ=America/New_York LANG=C dotnet "$dll" verify-ledger fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-paper-scenario.json --ledger "$evidence_dir/paper.ny.jsonl" \
  --max-quote-age-ms 250 > "$evidence_dir/verified.ny.json"
cmp "$evidence_dir/verified.utc.json" "$evidence_dir/verified.ny.json"
sha256sum "$evidence_dir/verified.utc.json"
```
