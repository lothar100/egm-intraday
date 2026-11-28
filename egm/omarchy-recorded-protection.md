# Historical protective-exit incident evidence

The optional read-only **Protective exit evidence** window keeps three questions separate: what the recorded quotes established about crossing a fixture stop, what was independently observed about an exit, and what working or uncovered quantity was knowable. An observed trigger, acknowledgment, execution, or zero derived residual is not verified flatness, confirmed price or protection, or permission for service shutdown.

With the existing .NET 10 offline build, save the whole canonical output from the [synthetic protective-exit inspector](synthetic-protective-exit.md):

```sh
dotnet "$replay_dll" synthetic-protective-exit fixtures/synthetic-protective-exit-v1.json > protective-report.json
dotnet "$preview_dll" --native-recorded-protection-plan protective-report.json loss
```

For the explicit local GTK 3 window on an eligible Linux Wayland session, replace the final command's flag with `--gtk-recorded-protection`. The case ID is exact, required and case sensitive. The viewer reads the supplied artifact once, requires the exact 25,486-byte report with SHA-256 `0430aa88a8ca19fb4287fff2424acb4a3c94e6a9728f61308d82aa8979013f35`, and rejects replacements, snippets, reformatting and caller-supplied pins before drawing. The report digest is distinct from the published source fixture's identity.

## Try these cases

| Case | What the evidence shows |
| --- | --- |
| `partial-cancel` | Submit and working acknowledgment are different facts. One observed fill reduces the residual to 3. Physical row 4 repeats row 3 without a new effect. Confirmed cancel leaves 0 observed working and 3 uncovered. |
| `loss` | The one observed fill and 3 derived residual remain. Last-known working leaves 2 are historical only; observed working and uncovered units are both unknown. A later identical retry does not restore visibility. |
| `quote-gap` | The recorded crossing is a candidate, not proved to be first. Independently recorded fill evidence remains visible. |
| `full-no-ack` | Four observed filled units leave a derived residual of 0. No working acknowledgment or verified coverage is shown; flatness and shutdown are still unverified. |
| `trigger-only` vs. `receipt-feed-missing` | Both have the same first-crossing evidence. Known fixture receipt capture with no rows gives observed working 0 and uncovered 4; missing receipt visibility leaves those values unknown. |
| `receipt-tie`, `quiet`, `halted` | Equal receipt ticks do not prove inter-feed order. A covered no-crossing window is distinct from no crossing evidence in a gap. |

The view only has the report's quote **summary**, not a quote history to reconstruct or merge with the receipt rows. It shows receipts in captured physical order, including duplicates. A provably later submit is an ordering observation, not a causal link. All clocks and quantities are fixture values. No forecast, provider, real position or order action joins this display. Existing demo, risk and Jev views are separate.

The offline suite regenerates the exact report with the real Replay executable, checks all 17 cases against it, and exercises refusal before native initialization. When Linux and local `cc` are available, it tests the actual GTK command against a fake ABI, including a read-only buffer and close callback. That does not establish actual Omarchy visuals or behavior on a device.
