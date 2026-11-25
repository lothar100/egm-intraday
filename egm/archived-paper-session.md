# Reopen a verified saved paper session

The finite snapshot pipe shows engine state and its last action. This separate local path opens a completed scripted paper run after its engine exits. It is an archive, not a feed, execution surface, superseding checkpoint, or reconstruction of account balances.

## Reproduce the end-to-end fixture

Use installed .NET 10. Run from the repository root with a fresh scratch folder. Do not deploy or connect an account.

```sh
evidence=$(mktemp -d)
q=fixtures/synthetic-quotes.jsonl
s=fixtures/synthetic-paper-recap-open-scenario.json
dotnet run --project src/Egm.Replay -- paper "$q" --scenario "$s" --max-quote-age-ms 250 > "$evidence/paper.jsonl"
dotnet run --project src/Egm.Replay -- verify-ledger "$q" --scenario "$s" --ledger "$evidence/paper.jsonl" --max-quote-age-ms 250
dotnet run --project src/Egm.Replay -- paper-recap "$q" --scenario "$s" --ledger "$evidence/paper.jsonl" --max-quote-age-ms 250 > "$evidence/recap.json"
dotnet run --project src/Egm.Omarchy.Preview -- --paper-recap "$evidence/recap.json" --sha256 d37624a64ef4f87f3d8bfc28c6d4f863ec585a9518d06e9617adcb20536c425e
```

The recap command snapshots bounded ledger bytes once, replays the supplied local quotes and actions through the existing paper execution path, and compares every byte, including the completion row, with the saved ledger. The same replay counts each quote verdict once, including unanchored quotes, captures executed simulated fills and rejected actions, and retains any final working order. It emits no partial recap after mismatch or failure. No earlier receipt or self-asserted ledger digest substitutes for replay. The scenario SHA-256 describes the reproduction input supplied to this command, not proof that the exact scenario serialization originally produced the ledger.

The headless Omarchy view opens a canonical v1 recap of up to 512 KiB, verifies the expected whole-file SHA-256, and checks bounds, gate counts, ordered fills, position, cash and working-order consistency. Use an independently retained pin from the trusted run or the frozen fixture pin above; hashing an unknown file and trusting that value does not establish provenance. The client does not replay the ledger, authenticate the sender or inspect running state. The view is always labeled ended and non-current; live and controls are unavailable.

## Paper results

| Fixture | Recorded fills | Booked cash movement | Ended exposure |
| --- | ---: | ---: | --- |
| Existing paper scenario | 3 | +0.16 | Flat in replay; no working order |
| Open/cancel-pending fixture | 1 | −200.06 | 2 held units; working buy B has 3 outstanding with cancel pending |

Both report 23 observed quote verdicts. The second has a rejected fill on quote 4: the gate reported a duplicate; the action recorded `quoteNotReady`. An accepted cancellation request is not a confirmed cancellation. The complete artifact does not invent a closing fill, erase outstanding exposure, or mark the working order live. Cash is signed simulated buy/sell cash movement in fictional quote units, **not** P&L, mark, starting balance, or account value. This scripted paper ledger has no valuation.

| SHA-256 | Flat case | Open case |
| --- | --- | --- |
| Ledger | `6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b` | `d5f8602fcb00c3cb769eddf13f8414d112b5f5012403f92a2c6e541be3eeb962` |
| Recap | `cc0ee65bda7bca5b07b1fcbf6795b1c15aaa67452966669cfef7a6563d9d08d7` | `d37624a64ef4f87f3d8bfc28c6d4f863ec585a9518d06e9617adcb20536c425e` |
| Headless view | `d7285cd2c1d259c34d6dc2c1e7cada4cc7965002f7d212d2af9127342a7ef554` | `0a080320d073dbd7ed038f3d77a79e16502090d18009c55a9a12c5bf28e0979f` |

The offline suite covers both real command chains, byte parity across timezones, booked-cash parity with the separate cash report, missing/trailing completion, tampered positive fill price, different scenario/age, wrong pin, noncanonical and oversized input, and contradictory reports even when rehashed. No display was opened for this headless check. No fees, fills from real liquidity, account access, trading, models or deployment were tested.

## Optional static native windows

Use the same recap file and independently recorded pin. Inspect the exact window plan without opening a display:

```sh
pin=d37624a64ef4f87f3d8bfc28c6d4f863ec585a9518d06e9617adcb20536c425e
dotnet run --project src/Egm.Omarchy.Preview -- --native-paper-recap-plan "$evidence/recap.json" --sha256 "$pin"
```

Where a local Linux Wayland display and GTK 3 are available, the optional `--gtk-paper-recap` flag in place of `--native-paper-recap-plan` uses that exact plan. It opens standalone read-only Provenance, Cash and Exposure, Details, and Live Unavailable windows. It loads and validates the archive before initializing GTK; no display path is required by the plan command. The native archive mode uses no snapshot cursor, stream, timer, input pipe or order controls. The labels remain static and mark the session as ended and non-current. Local visual acceptance is separate; the cloud tests do not open a display.

The plan uses exact simulated cash text without inventing a currency, value or P&L. It shows all recorded gate counts. To keep the selectable native text readable, the Details window shows at most the first six fills and the first six rejected actions, in recorded order, with omitted counts. The original `--paper-recap` JSON retains the full lists. The real-replay stress checks cover a longer history, an empty run, and a partially filled sell left outstanding. The deterministic plan hashes are `9fb5028fefed48e04b13257972fa8a3e41bed15aa6e4cc61c5c9d834ed225e28` (flat) and `ce8a67bd4816e5c6267cf3272fdf1fdafcd5dbde6f9645428db29791f5367c03` (open).
