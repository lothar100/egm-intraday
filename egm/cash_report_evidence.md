# Cash movement report evidence

Astra 6.2 led the [offline design](paper-cash-report.md) and its [fresh-context review](paper-cash-report-review.md). The new command checks a completed synthetic paper ledger and totals its accepted fills. It does not assume a funded balance or authenticate the execution prices.

## Verified results

| Check | Result |
| --- | --- |
| Release build | .NET SDK 10.0.401 on local Linux x64, zero warnings and errors, empty package source |
| Previously published quote and paper output | Byte-identical to the prior reference audits. Existing quote and paper verification ran successfully. |
| Worked paper scenario | Buy cost `300.11`, sell proceeds `300.27`, net movement `0.16`, three fills, zero units held, no working order |
| Reproducibility | Two processes in `UTC` and `America/New_York` produced byte-identical cash reports. Input object-member order did not affect the result. |
| Exact arithmetic | Verified at the largest supported decimal price and at a price of `0.0000000000000000000000000001` with maximum whole units. |
| Error cases | The verifier rejected 36 malformed, incomplete, conflicting or contradictory inputs without emitting a report. Additional probes rejected inconsistent readiness and prices for actions sharing a quote, and inputs one byte or one action above the ceiling. |
| Evidence limit | An internally consistent changed price on a distinct quote line produced an updated total. The report has no source quote input against which to check it. |

| SHA-256 | Value |
| --- | --- |
| Current source manifest | `1955193f924d019e01b4daa9ad8102c58da6f7f3ddda91c173c168cbdbeec29c` |
| Release assembly from the observed build | `fdeeb020ee09992ad50b9f510acc62384b0d85eb7e388c3bce68600929f1ba37` |
| Quote audit, unchanged | `3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755` |
| Paper ledger, unchanged | `6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b` |
| Both cash reports | `1a5a373f3f3d99d7cdf59aa065e9b4ac74aeba2faa2bf2542a73f09def767aa6` |

The source fingerprint is a SHA-256 of the path-sorted `sha256sum` manifest for `global.json` and all immediate source and project files in `src/Egm.Replay`. Older source and assembly hashes on the previous evidence pages are historical identifiers.

## Reproduce

From the project root, with SDK 10.0.401 and Python 3.11 or later, run both blocks from [quote replay evidence](replay_evidence.md) and the command block from [paper execution evidence](paper_execution_evidence.md) in the same shell. Then run:

```sh
python3 tests/verify_cash_report.py "$dll"
TZ=UTC LANG=C dotnet "$dll" cash-report "$evidence_dir/paper.utc.jsonl" > "$evidence_dir/cash.utc.json"
TZ=America/New_York LANG=C dotnet "$dll" cash-report "$evidence_dir/paper.ny.jsonl" > "$evidence_dir/cash.ny.json"
cmp "$evidence_dir/cash.utc.json" "$evidence_dir/cash.ny.json"
sha256sum "$evidence_dir/cash.utc.json"
```

The [verifier](../tests/verify_cash_report.py) uses real simulator output and creates its altered inputs in a temporary directory. The sample cash totals describe fictional quote currency units.
