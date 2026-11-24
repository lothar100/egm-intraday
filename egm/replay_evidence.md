# Offline replay baseline

Observed November 23, 2026 on the local Linux x64 workstation. This run establishes an exploratory baseline for the scaffold already in the workspace. It had no broker, model, or network dependency. The recorded fixture covers 1.8 seconds of synthetic receive time. Process duration includes startup and only measures these short local runs.

| Item | Observation |
| --- | --- |
| Toolchain | .NET SDK 10.0.401, .NET 10.0.12 runtime |
| Release build | Exit 0, zero warnings and errors, local empty package source |
| Run 1 | UTC, exit 0, 23 audit rows, 0.067 seconds elapsed |
| Run 2 | America/New_York, exit 0, 23 audit rows, 0.063 seconds elapsed |
| Audit comparison | Identical bytes with zero differences from the expected result sequence |
| Data gate | Seven rows ready, sixteen blocked or skipped |
| Error handling | Nine invalid inputs exited 1, and a zero age limit exited 2 |

A follow-up run on the same source verified the echoed quote on every audit row. The regression cases specified below repeat the invalid-input categories with explicit mutations, expected diagnostics and allowed audit prefixes. The intentionally shortened, otherwise valid fixture exited 0 with 22 rows and a different input digest.

## Fingerprints

| SHA-256 | Value |
| --- | --- |
| Built source manifest | `d7668de682ec63f350f7355a6944ee2ee56f0964892e8a1595ebda5a8f763ccf` |
| Synthetic quote fixture | `4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e` |
| Release assembly from this build | `a262d9395ffa7197ad2c78a2ad6e53434be0bf19de022b64dce4b0fa5aaa676a` |
| Both audit files | `3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755` |

The source fingerprint hashes the `sha256sum` manifest of `global.json` and the four files in `src/Egm.Replay`, in path order. The assembly hash identifies the observed build. Build paths and toolchain versions can affect a rebuild's assembly hash.

## Reproduce on Linux

Run from the project root. The fixture's explicit 250 ms age limit exercises the boundary. It has no provider or strategy meaning.

```sh
evidence_dir=$(mktemp -d)
mkdir "$evidence_dir/empty-feed"
dotnet build src/Egm.Replay/Egm.Replay.csproj -c Release --warnaserror \
  --artifacts-path "$evidence_dir/artifacts" \
  -p:RestoreSources="$evidence_dir/empty-feed" -p:NuGetAudit=false

dll="$evidence_dir/artifacts/bin/Egm.Replay/release/Egm.Replay.dll"
TZ=UTC LANG=C dotnet "$dll" fixtures/synthetic-quotes.jsonl --max-quote-age-ms 250 > "$evidence_dir/utc.jsonl"
TZ=America/New_York LANG=C dotnet "$dll" fixtures/synthetic-quotes.jsonl --max-quote-age-ms 250 > "$evidence_dir/new-york.jsonl"
cmp "$evidence_dir/utc.jsonl" "$evidence_dir/new-york.jsonl"
sha256sum "$evidence_dir/utc.jsonl" fixtures/synthetic-quotes.jsonl
sha256sum global.json src/Egm.Replay/Egm.Replay.csproj src/Egm.Replay/Program.cs \
  src/Egm.Replay/QuoteEvent.cs src/Egm.Replay/QuoteGate.cs | sha256sum
```

## Check decisions and error cases

After running the build and replay above, run this command in the same shell. The expected sequence below is the reference for this fixture. Each result is tied to the input line and the rule it exercises. The command also checks readiness, the echoed fields and the specific errors. Python 3.11 or later is sufficient.

```sh
python3 tests/verify_quotes.py "$dll" "$evidence_dir"
```

The receive-regression case substitutes fixture line 1 as the second input line. A failed input can leave an audit prefix. Check both the process status and the intended fixture's digest and row count before treating an audit as complete.
