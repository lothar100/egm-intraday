# Verify retained paper history after local publisher loss

This separate Linux fixture tests recovery of **historical observer evidence**, not the engine. It does not resume paper execution, persist an account ledger, provide a live service, choose a trading action, or prove power-loss durability. The existing latest-only reader and volatile retained handoff are unchanged.

The two supported artifacts share the original native revision-4 floor and end at either revision 5 (actual authored fill F2) or revision 6 (actual authored cancel confirmation A1). The fourth member of the trusted local Release is verified along with its three companions; matching an assembly version string is not enough.

## Capture and retain independent expectations

From an already trusted offline Release, capture a finite artifact at the chosen exact head. This is the only step below that uses the original fixture inputs or executes the paper replay. Use a different writable filename for each capture.

```sh
dotnet "$dll" synthetic-retained-artifact-capture \
  fixtures/synthetic-quotes.jsonl fixtures/synthetic-risk-scenario.json fixtures/synthetic-risk-policy.json \
  5 > "$capture5"
dotnet "$dll" synthetic-retained-artifact-capture \
  fixtures/synthetic-quotes.jsonl fixtures/synthetic-risk-scenario.json fixtures/synthetic-risk-policy.json \
  6 > "$capture6"
```

Retain three things independently of the store: the existing four-file Release pin (per the [portable checkpoint recipe](portable-paper-checkpoint.md)), the exact SHA-256 of the capture from that trusted origin, and the expected **ordered native history** SHA-256 for the chosen head. Do not derive expected pins from a store or an untrusted artifact you are trying to validate. The separate original `engine-rehearsal` binds each ordinal; for these exact existing fixtures its history receipt pins are:

| Head | Ordered native history SHA-256 |
|---|---|
| 5 | `cfa0ef2085e80cfaa88d636116aade9f17a750c03a5906f1a5232d02ca12a0b5` |
| 6 | `cf556ee38e4929db022fafb744a75dc890a5f8209306f4961d2a836dc694892b` |

The history hash binds the independent native run, epoch, floor, each ordered target including r5, and selected head. It hashes the receipt's compact UTF-8 JSON in its recorded field order without a final newline. The separate exact artifact hash covers the whole outer canonical JSON including its final LF. A genuine r6 alone does **not** authenticate the earlier F2 evidence.

## Publish, then inspect by the exact expected cut

Choose a new private local store directory, owned by the current user, with mode 0700. Use an empty store for r5 or the exact independently retained r5 predecessor for r6. The publisher validates the entire candidate and the actual old head using the same captured Release and only then writes a temporary file and atomically replaces the known committed name. It never reports a usable success receipt before replacement and subsequent directory sync. The store is not a public or hostile-filesystem interface.

```sh
mkdir -m 700 "$store"
python3 ops/retained_history_artifact.py publish "$store" "$capture5" 5 \
  "$archive5_sha" "$history5_sha" "$release" "$release_sha"
python3 ops/retained_history_artifact.py publish "$store" "$capture6" 6 \
  "$archive6_sha" "$history6_sha" "$release" "$release_sha" \
  --previous-artifact-sha256 "$archive5_sha" --previous-history-sha256 "$history5_sha"
```

In an unrelated directory, use the known helper and its portable checkpoint module (they can both be copied there), independently verified Release, and the original pins:

```sh
python3 retained_history_artifact.py inspect "$store" 6 \
  "$archive6_sha" "$history6_sha" "$release" "$release_sha"
```

Inspection opens only the committed file, never a temp file. Before output it validates the exact bytes, Release, scope, floor, ordered native stamps, patch chain and watermark. It requires the **exact** expected head, not a subset, last-known fallback, newest-head inference or replacement pin. The source files and author process are unnecessary; the native inspection entry point neither accepts them nor replays the instrument. No current projection or controls are returned. If a publisher disappears without a success receipt, inspect using the independently retained expectations rather than retrying or assuming the replace did or did not occur.

The test actually stops and kills the local publisher on each side of `os.replace`. Before replace, a fresh detached inspector accepts r4→r5 only; the fully written private pending r6 is not committed. After replace but before acknowledgment, it accepts r4→r5→r6 only, even when given the independently authentic earlier pins. A malformed or missing member, a foreign scope, or a self-consistent invented r5 with an unchanged authentic r6 head and recomputed wrapper hashes produces no result under the original history pin. A modified Release never starts the native inspector. These are process-loss/atomic visibility checks on the local fixture, not a claim about storage after power failure, network recovery, actual holdings, or safe shutdown.
