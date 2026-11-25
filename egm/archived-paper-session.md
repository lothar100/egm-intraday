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

## One-command local handoff

Use a trusted local Release built from the intended checkout, with its four files (`Egm.Replay.dll`, `Egm.Snapshot.dll`, the Replay deps file and the Replay runtimeconfig). The offline acceptance build places those under `$acceptance/build/bin/Egm.Replay/release`. With installed .NET 10 and Python 3.11+ on Linux:

```sh
acceptance="$(mktemp -d)/acceptance"
bash tests/run_offline.sh "$acceptance"
scratch=$(mktemp -d)
release="$acceptance/build/bin/Egm.Replay/release"
python3 -B ops/record_paper_session.py open "$release" "$scratch/session" > "$scratch/acknowledgment.json"
pin=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["recapSha256"])' "$scratch/acknowledgment.json")
dotnet "$acceptance/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll" \
  --paper-recap "$scratch/session/paper-recap.json" --sha256 "$pin"
```

The recorder accepts only the pinned `flat` or `open` synthetic fixtures and the 250 ms quote age. It copies the checked fixture and Release inputs to private scratch, runs the real paper simulator, exact ledger verifier and recap producer, then checks that the receipt and recap refer to those same bytes. Only after all three stages succeed does it create the new private archive directory outside the repository. It writes `paper-ledger.jsonl`, `ledger-verification.json` and `paper-recap.json` and publishes `archive-manifest.json` last. An existing or linked destination is not overwritten. The manifest records hashes of the copied build and artifacts but does not attest which source built those binaries or authenticate any sender.

Retain the successful acknowledgment **outside** the archive. Use its recap digest in the viewer, not a claimed digest read back from an unknown archive directory. A failed or interrupted run yields no acknowledged pin; if files remain without a trusted acknowledgment, do not treat that directory as a finished handoff. Publication is ordinary local file sync and rename, not proof of power-loss durability or automatic recovery. “Archive prepared” means the fictional replay and verification completed, not that exposure is flat. No account, provider, network transfer, deployment, or display is used by the recorder.

The offline suite drives both cases through the one-command recorder into both clients, verifies unchanged deterministic ledger/recap/view bytes, checks same-build repeatability across paths, and tests duplicate destination, tampered recopied archive, late recap failure and incomplete publication. Manifest hashes include the actual Release fingerprints and may differ between builds.

A Linux process-interruption regression kills the recorder after the pending manifest
is synced but before rename, and again after rename but before directory sync and
acknowledgment. Before rename, both whole-archive readers reject the incomplete
handoff. After rename, the running filesystem can expose complete bytes that a
reader verifies only with an independently held matching pin; the interrupted run
itself still emits no acknowledgment. Neither interrupted directory can be overwritten.
A new destination produces the same verified evidence and acknowledgment. This tests
process interruption on a running filesystem, not power loss or automatic resume.

## Open the whole archive and inspect its order lifecycle

Use the manifest pin from the successful acknowledgment kept outside the archive. This is separate from the recap pin used by the summary and static native windows:

```sh
manifest_pin=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["archiveManifestSha256"])' "$scratch/acknowledgment.json")
dotnet "$acceptance/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll" \
  --paper-archive "$scratch/session" --manifest-sha256 "$manifest_pin"
```

The headless client checks the expected manifest digest before parsing. It reads only the three fixed artifact names, bounds and matches their exact sizes and bytes, reconciles the receipt and recap to the saved ledger, and requires recorded target-order transitions and a terminal row that agree with the ordered actions. An incomplete archive, changed member, conflicting receipt or inconsistent lifecycle fails without a partial view. This is integrity and recorded-state consistency checking against an independently trusted manifest pin, not rerunning order admission or the original market-data replay, authenticating an archive sender, or attesting the executable. The client opens nothing as market or account state. Archive paths are ordinary local files in a recorder-owned directory; this is not a hostile filesystem or extraction sandbox.

The ordered timeline shows action index, quote line, requested side/units where recorded, action outcome, quote gate, simulated fill if any, held units afterward, and the state of that action's target order. A duplicate shows its original action index and does not add a fill. The quote-gate verdict and the action outcome are separate: on quote line 4 of the open fixture, the cancellation request is accepted even though the quote was a duplicate, and the separate fill attempt on that same line is rejected. Buy B remains pending with 3 outstanding and 2 held when replay ends. In the flat fixture a fill can occur while cancellation is pending; the later simulated confirmation changes the order to canceled and clears outstanding units. None of these states says that any live order exists, was canceled, or is safe to trade.

The offline tests run both recorder cases, exercise a separate simulator-generated duplicate in a test archive, and reject incorrect pins, missing publication, modified members, unsupported member names, non-regular test inputs, inconsistent receipt/recap, and forged or incomplete timelines. Whole-archive output includes its actual manifest pin, which depends on the specific Release build. The recap-only and native-plan fixture hashes above do not change. No display is opened by this mode.

### Native Order Lifecycle window

Use the same archive directory and **manifest** pin above. Print the window plan without needing GTK or a display:

```sh
preview="$acceptance/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
dotnet "$preview" --native-paper-archive-plan "$scratch/session" --manifest-sha256 "$manifest_pin"
```

On a local Linux Wayland session with GTK 3, substitute `--gtk-paper-archive` for `--native-paper-archive-plan`. Both commands verify the same three saved artifacts and lifecycle before opening any windows. The **Order Lifecycle** window is read-only and scrollable; it shows every recorded scripted action (up to the archive's 1,000-action limit), not just fills or rejections. Its text separates the action outcome from the quote gate and shows whether outstanding units are still pending cancellation or were canceled on a later confirmation. It is a static archive, with no stream, engine controls, or live state.

The offline suite tests the plan, corrupt-artifact rejection in the GTK command before display initialization, and no-display exit. Use `dotnet "$preview" --gtk-paper-archive-probe` to check the GTK library exports without opening a display. These checks do not establish visual usability. For local visual acceptance, open the two synthetic archives separately in an existing Wayland session: check scrolling/text selection in **Order Lifecycle**, reopen it from **Views** after closing it, and compare the pending order in the open archive against the later confirmation in the flat archive. Closing every window should exit the viewer. Hyprland tiling, appearance, keyboard/scroll behavior and close/reopen have not been accepted on a real desktop by these headless tests.

### Compare two saved archives on the same tape

Use this when reviewing two previously recorded paper runs. It opens each directory with its own trusted manifest pin, then compares them only if their saved quote digest, quote count, quote-age setting and gate counts agree. Where both archives anchor an action to the same quote line, the recorded gate must also agree. Their combined distinct anchors cannot claim more verdicts of a given kind than the shared gate counts allow. `jointlyAnchoredQuoteCount` and `combinedAnchoredQuoteCount` show that coverage; a match does not establish verdict equality on unanchored lines. Missing, incomplete, tampered or incompatible archives produce no comparison.

From the Release build above, record both synthetic examples locally with separate acknowledgments:

```sh
pair=$(mktemp -d)
preview="$acceptance/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
python3 -B ops/record_paper_session.py flat "$release" "$pair/flat" > "$pair/flat-ack.json"
python3 -B ops/record_paper_session.py open "$release" "$pair/open" > "$pair/open-ack.json"
pin_of() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["archiveManifestSha256"])' "$1"; }
dotnet "$preview" --compare-paper-archives \
  "$pair/flat" --baseline-manifest-sha256 "$(pin_of "$pair/flat-ack.json")" \
  "$pair/open" --candidate-manifest-sha256 "$(pin_of "$pair/open-ack.json")"
```

The report separates matches in recorded scenario digest, recorded build fingerprints and verified content digests of the three artifacts. It does not read the original quote tape, reproduce the ledger, verify sender identity, or attest the producer's build binaries. The lifecycle comparison is by **recorded action index**. It counts the common prefix and gives the first different row from each run. A null row means that archive's validated replay ended before that index. This is not a causal or wall-clock alignment of two different scripts.

The example shares three recorded actions. At action 4, the flat archive records a simulated fill on quote 7 while its cancellation is pending; the open archive records a rejected simulated fill on duplicate quote 4. They end with separate recorded cash movements and exposures: flat with 0.16 booked simulated cash movement versus two held and buy B still pending cancellation with three outstanding and −200.06 booked simulated cash movement. Those are separate run facts, not a performance difference. There is no valuation, gain ranking, market connection, display or action control.

The offline suite also checks identical archives, recorded build metadata changes without execution changes, a strictly shorter valid action prefix, zero shared action anchors, a different independently replayed tape, conflicting histograms, shared anchors or combined counts, and no partial result when either input fails. Like the single-archive view, this expects ordinary trusted local directories and independently obtained pins.

### Native comparison windows

The same two independently pinned archives can feed a managed window plan or static GTK3 windows.
Use the same ordered arguments as `--compare-paper-archives`, replacing only the command flag:

```sh
dotnet /path/to/Egm.Omarchy.Preview.dll --native-paper-comparison-plan \
  /path/to/baseline --baseline-manifest-sha256 "$BASELINE_PIN" \
  /path/to/candidate --candidate-manifest-sha256 "$CANDIDATE_PIN"
```

The plan is JSON and needs no display. On an approved local Wayland session, substitute
`--gtk-paper-comparison` to open the static windows. The two archive pins and shared gate evidence
are checked before any GTK initialization. Provenance shows the two manifest pins and shared
quote evidence. Cash and Exposure keeps the sides separate, including open units and pending
cancellations. First Difference shows the matching action prefix and the first different rows;
a missing row means no action was recorded at that ordinal. There is no mark, P&L, ranking,
live data, order control, or rerun of the quote gates. The offline suite checks the window plan
and fail-closed launcher behavior; it does not verify actual Wayland rendering.

For a visual acceptance pass on an approved Wayland session, use the flat archive as
baseline and the open archive as candidate. Check that **First Difference** shows the
baseline fill on quote 7 and the candidate rejection on duplicate quote 4. In **Cash and
Exposure**, confirm that only the candidate has two units held and three outstanding with
cancellation pending. Close **First Difference**, then reopen it from **Views → First
difference** in another window. Resize and scroll the reopened window, and confirm that
closing the last window exits the viewer. Record the display/compositor and the observed
result separately from the headless pass.
