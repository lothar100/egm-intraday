# Generate a small synthetic paper strategy family before checking results

This offline workflow freezes a bounded set of hypothetical bid-routing policies, then shows how each would route the **same** synthetic sessions and what each selected native paper arm recorded. No optimizer, model, broker, market data, ranking, recommendation, approval or trade is involved. Both fixture cases are public regression cases, not blind holdouts, and not evidence that any strategy works in a market. This is separate from the manual [strategy batch](strategy-batch.md), the [evaluation queue](paper-evaluation-queue.md), and the [active paper roster](paper-active-roster.md).

## Freeze a plan

Use a clean trusted local checkout without cached Python bytecode, Linux x86-64, Python 3.11+ and the existing [reproducible Replay Release](reproducible-paper-release.md). Build it from independently verified commit/tree/toolchain pins, in two separate clean source/build roots when reproducing this proof. Compare all four binary members and the manifest across those builds. Keep the SHA-256 of the manifest and the separately kept `releaseSha256` four-member inventory digest. Use a vetted absolute physical `.../dotnet` with the fixed physical .NET 10.0.14 host/runtime. Keep both runtime pins independently (the SHA-256 of the dotnet executable and the existing [physical runtime inventory](paper-clocked-pilot.md)). One local inventory command in a trusted checkout is `python3 -EB ops/paper_clocked_pilot.py runtime-inventory "$trusted_runtime"`; use the exact physical executable argument accepted by that existing command. Use `python3 -EB ops/strategy_candidate_family.py wrapper-pin` in the trusted source checkout to retain the wrapper inventory digest. A digest printed from untrusted material is not authority. Build/source metadata is provenance compared to independent pins, not a signature or remote attestation.

Prepare the following strict JSON (replace placeholders) and save SHA-256 of its exact bytes independently before any results are opened:

```json
{
  "schemaVersion": 1,
  "profile": "synthetic-strategy-candidate-family-v1",
  "case": "frozen",
  "seed": 0,
  "proposals": 12,
  "attemptBudget": 10,
  "admissionCap": 6,
  "parentVersionSha256": null,
  "sourceCommit": "<verified commit>",
  "sourceTree": "<verified tree>",
  "wrapperSha256": "<saved wrapper inventory digest>",
  "releaseSha256": "<saved four-member release digest>",
  "releaseManifestSha256": "<saved release-manifest.json digest>",
  "runtimeHostSha256": "<saved dotnet executable digest>",
  "runtimeInventorySha256": "<saved runtime inventory digest>"
}
```

```sh
python3 -EB ops/strategy_candidate_family.py seal "$plan" "$saved_plan_sha" "$new_seal_dir"
python3 -EB ops/strategy_candidate_family.py evaluate "$seal_dir" "$saved_seal_sha" \
  "$reproduced_release" "$trusted_absolute_dotnet" "$new_evaluation_dir"
python3 -EB ops/strategy_candidate_family.py inspect "$evaluation_dir" "$saved_seal_sha" \
  --terminal-sha "$saved_terminal_sha"
```

Use new private absolute output directories outside source. Save `sealSha256` from a successful seal and `terminalSha256` from a successful evaluation separately from their bundles. Use those pins at readback; do not repin changes. The two saved bundle pins detect mismatch, not who made them. The inspector uses trusted source, never starts a native child and does not need the completed Release or runtime. With no terminal pin it reports status only, not score results.

The ordered grammar is thresholds 1, 2 and 3 integer bid cents, each with `fixedEntry` then `noTrade` below that threshold. Rotate this order left by seed modulo six (seed 0–1,000,000); repeat it to the requested number of physical proposals (0–12). Reject in this order: past attempt budget (0–12), repeated semantic recipe, then admission cap (0–6). Every in-budget first encounter is remembered, even if the cap rejects it; duplicates link that first physical attempt. No backfill or search after scoring. The independently pinned raw plan, immutable material and semantic version digests, and all rejections are frozen before opening any observations or results. The original parent is always absent, not an asserted follow-up relationship.

## What a result means

Generation never opens a fixture/report, and the policy receives only the last two consecutive ready observations strictly before +2 seconds (same-tick physical order). Missing or blocked last observations and a falling bid abstain. A positive or flat delta at least as large as the threshold selects `trailingBid`; any other nonnegative delta uses the declared below-threshold arm. The one-cent/fixed recipe matches the ordinary native selector. The one-cent/no-trade recipe differs at exactly flat, which these two pinned fixture receipts do not contain as a consecutive ready pair. Identical recorded choice sequences therefore share the same observed sequence digest while preserving the two distinct recipes. This is not six different observed choice paths or six independent experiments.

The evaluator runs the unchanged native selector once per nonempty cohort, staged using four captured verified Release files and the exact synthetic fixture. The Python family scorer routes each variant and reads the selected **same-session native constant-arm** result; it does not run a new simulator for each policy. Subtract the native resolved net for each independent comparator, `fixedEntry` and `noTrade`, using exact decimals. Unresolved positions are distinct from zero, fees are separate from slippage and paper cash movement, and abstention means selecting `noTrade` rather than every attempt with no fill. Each split/baseline includes the paired denominator, unresolved IDs, paired-only subtotal and complete difference if all pairs are resolved. Empty subtotal/complete differences are null. In the `stress` case, the 3-cent/no-trade recipe's evaluation pairs versus fixed entry resolve **3/9**: paired-only −0.18 fixture units, complete difference null. The numbers are descriptive simulated units, not dollars earned.

The new private evaluation bundle reserves its destination without clobbering, writes the seal and flushes `evaluationReserved` before any native launch. This is intent, **not proof that the process physically started**. An interruption, failed attempt, or missing completion pin must not become a score, zero, permission or assertion that no child started. The same output directory is never reused. Another explicitly chosen output directory is a distinct local evaluation; this is not a global one-time admission or cryptographic execution proof. A verified completion reconstructs all rows from the immutable seal, reservation and exact native report after clean bounded native output; zero admissions yield a finished zero-child record without opening the Release. Same-UID malicious mutation, hardware failure and crash durability beyond the local filesystem contract are out of scope.

## Check this workflow independently

Build the two clean local Release roots following the reproducible Release guide, then run this separate guard. It does not change the ordered main-suite or previous package profiles:

```sh
python3 -EB tests/verify_strategy_candidate_family.py "$origin_release" "$receiver_release" \
  "$trusted_absolute_dotnet" "$new_guard_evidence"
```
