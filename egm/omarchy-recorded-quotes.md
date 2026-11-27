# Recorded Bid/Ask in Omarchy

The optional **Recorded quotes** window is a read-only view of one completed local paper quote replay. It shows Bid and Ask only when the existing quote gate returned Ready, with an empty position for every other physical record. It also breaks the line when two adjacent Ready records have discontinuous sequence numbers. The horizontal axis is the physical record number, not elapsed time. The chart does not infer missing prices, match quotes to paper actions or Jev scores, start an engine, connect to a provider or place trades. It is historical, not a live chart.

The source/instrument, configured age limit, SHA-256 of exact quote-file bytes and independently pinned receipt SHA-256 accompany the chart. The headless plan includes the actual physical record, sequence, UTC receive time and recorded result for every row. No price is copied into a rejected/skipped row. Points stand on their own even when isolated; Bid is a blue solid line with filled circles, and Ask an orange dashed line with hollow circles. Equal prices retain distinguishable marks. A run with only non-Ready quotes displays **No ready quotes**, not zero prices or a flat market.

## Local synthetic fixture

From the repo root, run the existing [offline acceptance](acceptance-runbook.md) in a new evidence directory. Use the verified trace and the built DLLs from that run:

```sh
replay_dll="$evidence/build/bin/Egm.Replay/release/Egm.Replay.dll"
preview_dll="$evidence/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
local_trace="$evidence/reports/omarchy-trace.json"

dotnet "$replay_dll" recorded-quote-receipt fixtures/synthetic-quotes.jsonl \
  --max-quote-age-ms 250 > "$evidence/recorded-quotes-local.json"
expected=4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c
dotnet "$preview_dll" --native-recorded-quotes-plan "$local_trace" \
  "$evidence/recorded-quotes-local.json" --sha256 "$expected"
```

For a future user-run GTK check on an eligible Linux Wayland session, replace `--native-recorded-quotes-plan` with `--gtk-recorded-quotes`. The other four roles are unchanged and the chart is independently reopenable from Views. The separate `--gtk-recorded-quotes-probe` checks GTK and Cairo exports without initializing a display. Chart and Jev launch options are separate in this version.

Only use trusted, ordinary local input and receipt files. The opt-in producer reads bounded input bytes once, applies the same gate and emits nothing until clean EOF. The viewer checks the byte bound and external digest before parsing the strict canonical receipt. The digest must come from trusted evidence, not from the file itself. This is not an authentication scheme, a claim about who recorded the file, or verification of any exchange or brokerage data.

The frozen fixture at 250 ms has 7 Ready out of 23 records. Independent physical segments are **2–3**, **7**, **13**, **18–19**, **23**. Physical line 13 is quote sequence 11, Bid 100.07 and Ask 100.09. Offline acceptance checks the same managed plot consumed by GTK, complete-vs-prefix behavior, receipt refusal, bounded plots, no-data/singleton/flat cases, adjacent Ready sequence jumps, unchanged prior modes and required ABI. It does not claim actual native rendering, window-manager behavior, access to Omarchy, or external data.

To match these quotes to an independently pinned whole paper archive, use the separate [archived quote chart overlay](omarchy-archived-quote-chart.md). It plots only accepted simulated fills proven to match the corresponding Ready side and preserves all other actions as unpriced diagnostics.
