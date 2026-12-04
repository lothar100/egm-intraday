# One synthetic paper run, two separate kinds of evidence

This opt-in panel shows an authored forecast and the actual deterministic paper unit-cap result **for the same fixed candidate**. It is a historical replay, not active Jev, market odds, real data, current risk, a permission, a recommendation, or an order. The forecast cannot change the candidate or influence the paper engine. The existing standalone demo and Jev illustration are unchanged.

From a trusted checkout, use the normal offline runner with .NET 10 and Python 3.11 or later:

```sh
evidence="$HOME/egm-same-run-evidence"   # A new directory.
bash tests/run_offline.sh "$evidence"
(cd "$evidence" && sha256sum -c demo-build.sha256)
preview="$evidence/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
receipt="$evidence/reports/synthetic-same-run-paper.json"
dotnet "$preview" --native-same-run-paper-plan "$receipt" too-large
```

Select `too-large`, `within-cap`, or `working-order` explicitly. The headless command gives a window plan without using a display. On a local Linux Wayland desktop with GTK 3, when you choose to try the window, use the same command with `--gtk-same-run-paper` instead of `--native-same-run-paper-plan`. No keys or connection are needed. Fake GTK process tests exercise the path; they do not verify actual Omarchy graphics.

| Selected candidate | Authored outcome distribution | Actual native paper hard-rule |
|---|---|---|
| `too-large` | 50% target first, 50% stop first, 0% timeout | 0% Block: 5 units would exceed cap 4 |
| `within-cap` | Receipt exactly at the exclusive deadline; no forecast bars | 100% Pass: 4 units reserved, not filled |
| `working-order` | 33.3333%, 33.3334%, 33.3333% | Not evaluated (working order already exists); no rule bar |

An exact forecast zero is a visible zero bar. An abstention has no probability bars. An actual rule 0% is a binary Block, not a probability. An earlier gate can leave that rule unevaluated, rather than report an invented 0% or 100%. None of the three actions fills. End of the replay is not proof of a flat account.

## Association, time and evidence boundary

The recorder invokes the existing native incremental paper engine once. It captures the immutable native frame **before** each advance, then matches the resulting native evaluated action, physical quote audit and post-action cursor from that same advance. It does not ask the engine to calculate a forecast, synthesize state from final positions, or feed forecasts into `Apply`. All three actions share physical quote line 2 and sequence 2, but differ in original action identity and prior native revision and digest. Even another tape row with identical prices is not the same observation.

The exact tape, scenario, policy and authored receipt fixture are independently pinned. Each response must bind to the canonical input SHA-256 (compact UTF-8 JSON with the shown field order, no trailing newline): fixture protocol and clock contract, frozen strategy and fixture build-contract identities, original request, previous native snapshot digest, risk policy digest, exact action and quote evidence, and declared timing/task/schema basis. The previous snapshot digest in turn binds its full native run/epoch/revision/state. The quote-line SHA-256 commits to the captured physical UTF-8 line excluding its newline; the whole tape is pinned separately. The report window verifies its own exact canonical artifact and selected candidate; it accepts no caller-supplied digest, arbitrary report, or implicit selection. The tested executable manifest is verified separately; a fixture build-contract label is not a hash or attestation of the loaded assembly, and self-reported provenance is not a signature.

The report associates a known native before/after state with authored observer cuts **retrospectively**. It makes no claim a model response was actually seen by the processor. Actual captured quote source and receipt timestamps are separate; offsets on the fixed synthetic tape receipt axis put each input cut, request, exclusive deadline and application cut in order before the next physical quote receipt. At the application cut a visible response is eligible only if received no earlier than request and strictly before the deadline, and the same fixture identity/format, age and versioned synthetic compatibility checks pass. No retry or capture rewrites original clocks. A future receipt and an absent receipt produce identical report bytes for the same cut: no hidden hash, timing or probability. These ticks, the observer receipt horizon and the label schema are frozen teaching values for this display, not a strategy timing policy, outcome labeling result, latency measurement or calibration.

The offline suite verifies the two builds separately, actual frame, full risk and hard-rule parity, old/typed incremental return behavior (including rebound, stale and fault), deadline and near-miss controls, future/absent equality, no outcome mutation for any receipt, verified headless plans and optional fake GTK process rendering before publication. It does not introduce a provider, persistent service, order control, bridge, market account, or active production model.

## Optional three-step playback

The same accepted report also supports one finite read-only playback. It opens on the first recorded candidate, then shows the next two in order at a local display interval of 1.5 seconds. It stops on **End of recording · 3/3** and leaves that historical row visible until you close the window. The interval is only for presentation. It is not an engine, market, model or authored observer clock.

```sh
dotnet "$preview" --native-same-run-paper-playback-plan "$receipt"
# Optional on local Linux Wayland / GTK 3, only when you choose to try it:
dotnet "$preview" --gtk-same-run-paper-playback "$receipt"
```

The player captures and verifies all three candidate rows from the same exact artifact before opening GTK. Each prior native frame must equal the preceding candidate's after-frame. It uses candidate revisions 0→1, 1→2 and 2→3; the separate completed native engine frame is not a fourth candidate. The authored forecast and separately recorded native rule change together with the chosen row. On the second row all three forecast bars disappear; on the final row the missing rule evaluation has no bar. An exact probability zero remains a real visible zero bar on the first row.

The headless plan prints the full ordered sequence without using a display. An actual fake-GTK process test checks visibility, values, final timer stop, early close, and artifact removal after the first paint. Those checks do not constitute a real Omarchy visual trial. The standalone static previews, default demo, and any existing playback remain unchanged.

Append `--quote-clock-detail` to either playback command to see the already
bound native quote's source event time, local receipt time, signed age in
100 ns ticks, and recorded quote-gate result on each frame. The three actions
share one native quote, but their request identities, prior native frames
and authored forecast cuts stay separate. This does not re-evaluate a
freshness threshold, identify a third provider clock, measure provider
latency, or change either bar. The default playback is unchanged.

At the last playback step, select **Show blocking order** to inspect the
earlier simulated submission in the same window. At revision 2, the
simulator accepted `within-cap` and reserved 4 buy units for `paper-y`,
with 0 held. At revision 3 that order still occupied the slot, so the
simulator rejected `paper-z` before evaluating its unit cap. Neither
submission filled. Opening the explanation leaves playback stopped and
keeps the final submission’s authored bars on screen.
