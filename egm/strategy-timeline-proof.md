# Strategies: prove the rows before opening a window

This offline rehearsal produces and verifies one short, separately sealed
synthetic TEST scenario. It is not the one-hour recording, the stock and
crypto Explorer charts, an active strategy engine, live Jev or market
data, a return estimate, or a portfolio strategy roster. It also has a
separate native Strategies view of this short rehearsal.

Use a trusted checkout and its complete offline build:

```sh
native="$evidence/build/bin/Egm.PaperOrderTelemetryEvidence/release/Egm.PaperOrderTelemetryEvidence.dll"
preview="$evidence/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
dotnet "$native" capture-synthetic-strategy-timeline > "$scratch/strategies.json"
dotnet "$preview" --native-strategies-timeline-plan "$scratch/strategies.json" 5
dotnet "$preview" --native-strategy-timeline-detail "$scratch/strategies.json" 10 range
```

The reports accept a selected physical cut from 0 through 15. The list
starts with no selected row and no automatic Detail. An explicit full
strategy key, `momentum` or `range`, projects that row's Detail for the
same cut. Both strategies use TEST and the same five-second fixture
clock. These headless entries do not start a timer or open a window.

## Open the short Strategies rehearsal on Omarchy

After the trusted offline build has finished, keep the separate
Strategies-with-notifications manifest digest outside the evidence directory:

```sh
(umask 077; set -o noclobber; sha256sum "$evidence/strategies-notifications-build.sha256" | cut -d' ' -f1 > "$strategies_pin")
python3 -B "$checkout/ops/omarchy_paper_hour.py" "$evidence" "$(cat "$strategies_pin")" --strategies --gtk
```

Or add **EGM Strategies TEST** to the app menu without changing any
existing paper review, Hour or Explorer entry:

```sh
python3 -I -B "$checkout/ops/omarchy_paper_launcher.py" install --strategies \
  --checkout "$checkout" --evidence "$evidence" --saved-pin "$strategies_pin" --dotnet "$dotnet_root"
```

The pin binds the native scene, the completed graphical and notifications
guards, and their whole-suite transcript. A prior build cannot supply the
new notifications proof. If you deliberately keep a previous pin from
`strategies-timeline-build.sha256`, it still opens the earlier roster
without a bell. Installation does not overwrite a different existing
entry or config. Use GTK3 in your native Linux Wayland session.

Only **Strategies** opens initially. Click **Open Momentum Watch
Detail** or **Open Range Guard Detail** to open their independent Detail
window. Clicking a different row updates that window; closing Detail
doesn't reopen it until you choose a row again. **Playback** can pause,
resume or restart the 75-second TEST scene, with one cut per five
unpaused real seconds. This is a bounded short scene, not the one-hour
Explorer playback or a live strategy process.

Status and current-stage text are always shown. Healthy progress and
verified active quote faults use app-local green and red where GTK's
effective theme has adequate contrast. Expected native cap/slot vetoes
are labeled separately, without implying a quote-feed fault or a
warning. A blocked age uses recorded fixture time, not your desktop
clock or a heartbeat.
The fixed timeline labels mark only actual recorded stages, and the
Detail shows the actual native cap bar exactly where it was evaluated.
P&L is unavailable in this original profile. No Strategies profile displays Jev percentages.

**Notifications** shows the unread count for the chosen cut. Only accepted
native simulated fills (with their actual strategy) and verified quote
fault/recovery events (system-wide, not attributed twice) appear. Open the
bell for its newest-first snapshot. You can use normal keyboard navigation
and Enter, with Escape to dismiss. Opening or closing doesn't clear it.
Use **Refresh notifications** to see events that arrived while the popup
was open. **Mark all displayed read** acknowledges only the rows on that
displayed snapshot, not new arrivals. Read state survives restarting the
same playback and reopening the roster in the same process. It is not
stored on disk, and this does not send desktop, browser, or chat alerts.

- A row's fixed nodes are **Quote**, **Decision**, **Native admission**,
  **Hard rule**, **Paper order**, and **Fill receipt**. Only observed
  stages from that cut have a state. An unavailable quote does not make
  a decision. If the native working slot is occupied, the observed
  rejection stops at admission. A native cap veto stops at the hard
  rule. Neither reject means an order was created. A working order is
  not a fill. The deterministic fixture's declared action is not a model
  decision.
- A native ledger callback supplies the accepted fills. Each one
  matches the strategy that opened that exact order, and owner holdings
  must add up to the native book. A cap pass/block can be shown as
  100%/0% only when that check actually ran. Jev probabilities are absent.
- Ordinary waiting and no-trade are not faults. At cut 4 a real
  fixture sequence gap blocks the native reader. Cut 5 is still
  waiting for a recovery snapshot. The fault is then five fixture
  seconds old, not five seconds of cloud downtime. A Ready native
  snapshot at cut 6 records one recovery linked to that fault. A
  separate later stale-quote episode is independently recorded.
- In the original profiles, P&L is explicitly unavailable: the original sealed scene does not bind
  per-owner cost basis, fees or valid marked values. No assumed
  realized or unrealized zero is entered. The report does know the
  owner-held units, working leaves and terminal flat/closed state.

The guard verifies this native producer, its actual explicit list and
Detail entries, ordering, cut-bound health, ownership, future exclusion
and refusal of tampered data. The graphical guard drives the actual
managed GTK callbacks through a controlled local ABI and tests the
separate GIO entry through real native preflight without a compositor.
This is not visual acceptance on your Omarchy desktop. Older Hour,
Symbol Explorer and portable releases retain their own launch routes
and proof scopes.


## Optional Strategies P&L TEST menu

The same 75-second TEST playback can additionally show owner-bound paper
P&L. The **Strategies** roster shows total, realized and unrealized for
each owner at the current cut; explicit row selection opens Detail with
actual booked basis, modeled paid fees, and the source of the current mark
(or why none was used). The Bell is still local and unchanged. This is a
separate entry and does not replace **EGM Strategies TEST**.

From a checkout with this profile and a freshly completed trusted
`bash tests/run_offline.sh` build, save its distinct digest in a new
file **outside** the evidence directory. As above, use absolute paths for
`checkout`, `evidence`, `dotnet_root` and `pnl_pin`:

```sh
(umask 077; set -o noclobber; sha256sum "$evidence/strategies-pnl-build.sha256" | cut -d' ' -f1 > "$pnl_pin")
python3 -I -B "$checkout/ops/omarchy_paper_launcher.py" install --strategies-pnl \
  --checkout "$checkout" --evidence "$evidence" --saved-pin "$pnl_pin" --dotnet "$dotnet_root"
```

Open **EGM Strategies P&L TEST** from your native Wayland app menu. For a
headless preflight, leave off `--gtk` in the direct entry:

```sh
python3 -B "$checkout/ops/omarchy_paper_hour.py" "$evidence" "$(cat "$pnl_pin")" --strategies-pnl
```

All values are **fictional quote units**, not USD, real returns or
account balances. Only accepted, owner-bound native fills change
holdings, booked fees or realized P&L. A current native Ready bid can
change unrealized and total P&L even when there is no new fill. Each
executed unit incurs a modeled 0.01-unit fee on either side. Realized
values match chronological acquired lots and include the fees already
booked on their buys and sale. Unrealized value uses only the current
native Ready bid, less remaining booked acquisition basis;
it does not assume a future sale or exit fee. If native quote readiness
fails with an open position, total and unrealized are unavailable, not
zero. A flat owner has no open value to mark, so unrealized is 0.00 and
the total remains the realized result even at a stale quote.

The P&L transcript is independently pinned alongside the older
timeline, Bell, full offline suite and exact launcher binaries. Before
opening GTK it reruns a short native producer through EOF: the first
record is the exact existing timeline, and the second adds the marks and
owner accounting from that same native invocation. Controlled GTK
callbacks and actual GIO preflight do not establish real Omarchy visuals,
provider data, automated forecasts or a live trading process.
