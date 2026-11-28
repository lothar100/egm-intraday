# Historical synthetic account precheck

This optional read-only Omarchy window distinguishes the **known exposure at the recorded fixture cut** from the **allocator's counterfactual outcomes**. One does not establish the other. The viewer opens no account, reads no market quotes, submits or cancels no orders, and applies no rules, controls, reservation changes or inferred exit coverage.

With the existing .NET 10 offline build, produce one whole report from the [reservation preflight rehearsal](synthetic-reservation-preflight.md):

```sh
dotnet "$replay_dll" synthetic-reservation-preflight fixtures/synthetic-preflight-continuity-v1.json \
  late-idle fixtures/synthetic-preflight-sidecar-v1.json > recorded-preflight.json
dotnet "$preview_dll" --native-recorded-preflight-plan recorded-preflight.json
```

To explicitly open the static, scrollable GTK window on a local eligible Linux Wayland session with GTK 3, use `--gtk-recorded-preflight recorded-preflight.json` instead. Viewers without the required display inputs stop before GTK initialization. The command accepts one input only. The viewer derives the case from a compiled exact raw byte count and SHA-256 pin, not from a filename, a control, a flag, or a caller-supplied hash. Reformatting, excerpts, and other successful cases from the producer do not match one of the four supported receipts.

| Case | Continuity evidence | Counterfactual allocator evidence |
| --- | --- | --- |
| `matched` | At fixture C15, 7 held; buy leaves 3 and 2, sell leaves 4 | Opening projected long 12 / gross leaves 9; subsequent groups reserve 1 and 2, then the next is blocked by both caps. Terminal projection 15 / 12. |
| `late-idle` | Recovery is locked at the cut. Current fixture exposure is unknown; C15 is labeled stale last-known only. | Not evaluated; there is no cap verdict or allocation quantity. |
| `recovered-known-zero` | At fixture C15, known 0 held and an empty working set | Opening is genuinely 0 / 0; later groups project 4 / 4. Neither number describes real flatness or released orders. |
| `proof-history-missing` | C15 exposure is known at the recorded cut | Not evaluated because historical order proof is incomplete. Known continuity is not a passed allocator. |

Displayed decisions are categorical. Cohort group labels are not executable times. Opposing or unsupported proposals do not imply that caps were reached. No probability or percentage bars, forecast values, Jev output or live authority are mixed into the window. The separate recorded paper unit-cap and Jev modes are unchanged.

The offline tests produce all four reports from the real replay executable, compare exact projected fields, and check that modifications or a different valid case are refused before native initialization. On Linux with a local `cc`, a fake-ABI test starts the actual GTK command and checks the read-only text buffer, callback exit, no bars and no timer. It is not acceptance on actual Omarchy, Hyprland, or a device.
