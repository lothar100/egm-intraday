# Offline paper execution evidence

The [approved design](paper-execution-simulator.md) was corrected and [verified by Goldfish](paper-review/review_verification.md) before implementation. This record covers executable verification on the local Linux x64 workstation with .NET SDK 10.0.401. The simulator uses the existing [synthetic quote fixture](../fixtures/synthetic-quotes.jsonl) and a [frozen scenario](../fixtures/synthetic-paper-scenario.json). Its input is fictional and has no broker dependency.

- The Release build passed with zero warnings and errors, using an empty local package source.
- The shared quote reader passed the prior quote replay checks both before and after paper mode was wired. The quote fixture and audit matched their original hashes. The three-argument invocation still reads a local quote file named `paper`, and `--help` is unchanged.
- Two paper processes produced byte-identical ledgers with `TZ=UTC` and `TZ=America/New_York`. Both completed with 23 quotes, seven actions, and three fills. Buy order B filled three units and canceled two. Sell order S filled three. The final position was zero with no working order.
- The [independent verifier](../tests/verify_paper.py) checked ledger fields, quote anchors, fill prices, quantities and position by folding accepted events. It rejected deliberately altered fill prices and quantities. It also checked bad quote gating, pending cancellation, duplicates and conflicts, open exposure at EOF, malformed inputs, exact failure prefixes, quantity boundaries, and equality and one-over cases for all four file and record limits.

## Fingerprints

| SHA-256 | Value |
| --- | --- |
| Source manifest for this milestone | `7c7015edff7316c34f803c34963ccdc48d00fad1560b168c2d9f98ed37915704` |
| Release assembly from the observed build | `8c99749f7444a18abce070db78fcab5790c907f4d3813a982988d7d3070c3f75` |
| Quote input, unchanged | `4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e` |
| Quote-only audit, unchanged | `3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755` |
| Paper scenario | `fb7f73c99eab63d457c423608bc03e60aaf21b4d6ed102607be30f7b05cb2aa5` |
| Both paper ledgers | `6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b` |

The source fingerprint hashes lines of `sha256sum` output in path order for `global.json` and all immediate source and project files in `src/Egm.Replay`. The older source and assembly hashes in [quote replay evidence](replay_evidence.md) identify the previous revision. Assembly hashes can depend on build location and toolchain.

## Reproduce on Linux

From the project root, use SDK 10.0.401 and Python 3.11 or later. Run the two shell blocks in [the quote replay evidence](replay_evidence.md) in the same shell to build and verify the original mode. Then run:

```sh
TZ=UTC LANG=C dotnet "$dll" paper fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-paper-scenario.json --max-quote-age-ms 250 \
  > "$evidence_dir/paper.utc.jsonl"
TZ=America/New_York LANG=C dotnet "$dll" paper fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-paper-scenario.json --max-quote-age-ms 250 \
  > "$evidence_dir/paper.ny.jsonl"
cmp "$evidence_dir/paper.utc.jsonl" "$evidence_dir/paper.ny.jsonl"
python3 tests/verify_paper.py "$dll" "$evidence_dir/paper.utc.jsonl"
sha256sum fixtures/synthetic-paper-scenario.json "$evidence_dir/paper.utc.jsonl"
```

Use both the process exit and final `complete` row to distinguish a full run from a prefix. Working orders or a nonzero position can remain after a successful scenario. The final summary reports them explicitly.
