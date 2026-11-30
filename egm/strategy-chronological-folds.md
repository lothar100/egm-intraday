# Keep synthetic paper evaluation days separate

This bounded, local scoring rehearsal fixes **one** two-ready-bid recipe: rising chooses trailing bid, flat chooses fixed entry, falling or unavailable abstains. It compares the chosen same-window native paper result with fixed entry and no trade, in that order. It does not compare trained models, choose a winner, validate a holdout, compound capital, infer real market behavior, or start a service.

## Run the sealed panel

Use trusted local Linux x86-64, Python 3.11+ and a physical .NET 10.0.14 root. Independently reproduce and pin its four-member Replay Release, then retain the manifest, executable and whole physical runtime pins as in [synthetic strategy family](strategy-candidate-family.md). Take the SHA-256 of the exact plan and save it separately before reading results. The strict plan shape is:

```json
{
  "schemaVersion": 1,
  "profile": "synthetic-chronological-native-folds-v1",
  "wrapperSha256": "<saved wrapper digest>",
  "sourceCommit": "<verified source commit>",
  "sourceTree": "<verified source tree>",
  "releaseSha256": "<saved four-member release digest>",
  "releaseManifestSha256": "<saved release-manifest.json digest>",
  "runtimeHostSha256": "<saved dotnet executable digest>",
  "runtimeInventorySha256": "<saved physical runtime digest>"
}
```

Get the trusted wrapper digest with `python3 -EB ops/strategy_chronological_folds.py wrapper-pin` from a clean checkout without cached Python bytecode. Use fresh absolute output directories outside it:

```sh
python3 -EB ops/strategy_chronological_folds.py seal "$plan" "$saved_plan_sha" "$new_seal"
python3 -EB ops/strategy_chronological_folds.py evaluate "$new_seal" "$saved_seal_sha" \
  "$verified_release" "$trusted_absolute_dotnet" "$new_evaluation"
python3 -EB ops/strategy_chronological_folds.py inspect "$new_evaluation" "$saved_seal_sha" \
  --terminal-sha "$saved_terminal_sha"
```

Save successful seal and terminal digests independently. An inspector without the terminal pin reports status only. The private reservation is durable local evidence of intent before native launch, not proof the child started. If the second date is interrupted, the bundle can contain the first date's pinned raw report but no complete comparison is delivered. Its status remains outcome unknown; it cannot be rerun in place. A new explicitly selected output is a distinct evaluation, not continuation with an assumed terminal. The verified inspector opens no runtime process; it recomputes the exact staged inputs and result from the pinned source panel and retained reports.

## Read the provenance and result

- March 2 is the strictly earlier native context sentinel. The native study API expects nonempty `dev` and `eval` inputs, so **each** of the two nonempty evaluation dates runs as a separate native child with that same earlier context window. The existing simulator resets its order/history for every window. The context is not fitted, a training sample, a comparator, or a new observation; its native result is excluded from all projected choices, counts and economics. The native input hash binds the entire ordered set of IDs, split labels, UTC starts and quotes (including context), not just the selected rows.
- March 3 is a protocol-excluded gap, **not** a tuned statistical embargo. March 4 and 5 have actual bounded native evaluation at their fixed UTC-date frontiers; March 6 is explicitly rostered with zero windows and no child. March 7 is future to this panel's evaluation range and is not opened by either native child. None of these is real venue-calendar evidence. The fixture has fresh authored window shapes; same relative event/receipt ticks, bid/ask values, physical row order, sequence and status with only a relabeled date or ID do not become new evidence.
- March 4 has three resolved pairs. Chosen minus fixed-entry is **+0.16** simulated units, including a true flat-ready prefix and a distinctly attempted-but-unfilled window. March 5 has one resolved pair of two; the fixed-entry contrast has paired-only **−0.06** and null complete difference. The held window is visible for the selected and fixed arms; no-trade holds none. An empty day has 0/0 with both sums null. Actual zero comes from comparable resolved values, not from missing evidence. Each day retains the attempted, attempted-but-unfilled, filled and genuine no-trade distinctions, plus paid fees, slippage, observed held IDs and cash movement. An open marked position is not closed P&L.
- The top-level comparison coverage is counts only. Both comparators show three declared dates, two nonempty, one empty, one complete (March 4), and **4/5** resolved window pairs. The selected side holds once for both comparisons; fixed entry also holds once, while no-trade holds zero. A window holding on both sides counts once in either-held coverage. The per-date comparisons remain authoritative; there is no cross-date sum of money, holdings or returns.
- Values are fictional fixture units. These three declared dates are not a one-day host test, independent market samples, a cross-date return or a claim of live fills. No rankings, confidence interval or empirical generalization follows.

## Recheck the separate proof

With two independently built matching Replay Releases and the local verified runtime:

```sh
python3 -EB tests/verify_strategy_chronological_folds.py "$origin_release" "$receiver_release" \
  "$trusted_absolute_dotnet" "$new_proof"
```

The guard independently calls the old public native selector, reconstructs both exact input rosters and compares every pair. It separately mutates the context and post-cutoff prices to distinguish causality from an all-case digest match. Existing native binary source, ordered main runner and all prior package profiles are unchanged.
