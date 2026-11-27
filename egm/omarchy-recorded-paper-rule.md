# Recorded paper unit-cap verdicts alongside synthetic Jev

The synthetic option weights and Demo Hard Rules are unchanged. A separate opt-in **Recorded paper-simulator rule | Unit cap (historical)** pane shows what the existing paper simulator actually decided at its unit-cap gate on an already-completed local replay. Its rows are not Jev decisions, are not synchronized to Jev timestamps, and are not probabilities, approval to trade, or live risk state. No broker, model call, order fill, or control is triggered by the window.

## Reproduce both frozen cases

From the repo root, use the existing offline build and verified local trace. These commands use only synthetic input files:

```sh
dotnet "$replay_dll" paper-unit-cap-receipt fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-risk-scenario.json \
  --policy fixtures/synthetic-risk-policy.json --max-quote-age-ms 250 > "$evidence/paper-cap-main.json"

dotnet "$replay_dll" paper-unit-cap-receipt fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-paper-unit-cap-competing-scenario.json \
  --policy fixtures/synthetic-paper-unit-cap-competing-policy.json --max-quote-age-ms 250 > "$evidence/paper-cap-competing.json"

main_sha=709bfe7a98649c0f1a170513a99685ed5a33c9bd703d99e1904306695e5dc2fb
competing_sha=936a2700ec1a290bbbc25804fae2bba863e973b5197948c72955ca28dcf83ec8
dotnet "$preview_dll" --native-jev-playback-plan "$local_trace" \
  --rule-evidence "$evidence/paper-cap-main.json" "$main_sha" \
  --rule-evidence "$evidence/paper-cap-competing.json" "$competing_sha"
```

For the optional fifth GTK window, replace `--native-jev-playback-plan "$local_trace"` with `--gtk "$local_trace" --synthetic-jev` and leave the receipt flags unchanged. One or two local trusted ordinary receipt files may be supplied, for at most twelve visible buy actions. The native pane is read-only and separately scrollable. The original four-window path and the synthetic Jev-only mode do not open or need any receipt file. The [native Wayland runbook](omarchy-native-projection.md) still applies; these tests do not open a display.

| Recorded replay action | What the original gate saw | Shown status |
|---|---|---|
| Action 7 C3/Y, physical quote line 13, quote sequence 11 | Buy 2; held 3, reserved 0, cap 4 | **0% Block** with `potentialUnitCap` |
| Action 8 C4/Z, same quote | Buy 1; held 3, reserved 0, cap 4 | **100% Pass**; paper accepted and reserved one unit, no fill on this action |
| Competing replay action 2 X/other | Rejected by `workingOrderExists` before cap evaluation | **Not evaluated**, no number or bar |

The narrow report covers buy submits only. A pass means the unit-cap check was reached and passed, not general approval. The processor records the original predicate result rather than re-running admission in the UI. The receipt is emitted only after all quotes and actions complete, applies the normal report unchanged, and records exact loaded quote, scenario and policy digests, input age bound, maximum units, and exact completed risk-report digest. The separate preview compares a caller-supplied expected SHA-256 with the bounded receipt bytes before parsing and rejects noncanonical or inconsistent content. Use a SHA-256 obtained independently from trusted evidence, not a value supplied by an untrusted receipt or computed from it to decide whether to trust it. A digest comparison detects a mismatch, not authentication, freshness, or replay of the inputs by the viewer.

The offline suite checks each row against the original risk ledger, covers earlier-gate precedence and a malformed late quote that emits no receipt, and proves the historical pane is independent of synthetic ticks and close/reopen in the managed window plan. It checks GTK's no-display guard but does not verify native rendering, actual Omarchy behavior, or a private-host connection.
