# Dot cloud paper engine and Omarchy desktop

## Decision and boundary

Pietr selected Buddy/Dot cloud as the engine target on November 24, 2026. The .NET paper engine owns canonical run state independently of chat and independently of any Omarchy/Hyprland window. The desktop is a client. It never owns paper positions, does not stop the engine when the last window closes, and is not a route to live trading. Dot uptime, long-running process support, cross-task storage and reachability are acceptance criteria, **not established hosting capabilities**. This decision does not provision or deploy anything.

Four independent native top-level windows remain the starting UI: Explorer (run identity and data provenance), Paper (paper position and risk), Detail (observed action and diagnostics) and Live (explicitly unavailable during this phase). Roles can gain separate view instances later; normal Hyprland tiling/windowing must work. Closing a view or all clients must not reset the authority. No attempt to connect a desktop or claim native window behavior was made in this stage.

## Reuse decision

The earlier separate local prototype has GTK3 window roles, a chart shell, local views and a bounded loopback bridge. Use its view registry and independent top-level-window pattern as references for a later Omarchy spike. Do not reuse its local bearer/control token, mutating Pause/Drain route, command journals, or port-specific HTTP as the cloud seam: those assumptions do not match the current paper-only, read-only slice and would hide missing hosting and security work. The present project supplies the state from its unchanged, reviewed risk engine.

## Offline integration contract

A version-1 full snapshot carries an immutable run ID bound to the completed synthetic risk report, authority epoch, monotonic revision, frozen quote/scenario SHA-256 pins, held/reserved/potential exposure and cap, completion/working order, and last action. A digest over canonical snapshot content detects conflicting identity or damaged content; it is not authentication. Reconnect reads the latest full snapshot, not missed deltas. Read order never increments authority revision. One client callback generation prevents success or failure from an earlier attachment changing the new connection; newest read ticket wins within one attachment. Same-epoch lower revisions cannot roll back a view; a same revision with a different valid digest becomes stale. A different epoch requires explicit reattachment; until then retain visibly stale last-known state. A selected run must match even across reattachment. UI controls do not exist in this slice.

Validate the contract with synthetic JSON bytes passed through in-process loopback, zero ports/sockets. Four conceptual consumers see the same revision and digest. Then close every client, advance the same authority, and reconnect without replaying missing snapshots. Inject out-of-order, malformed, wrong-run, conflicting-revision and old-generation callbacks, a new authority epoch, and an impossible exposure whose digest is nevertheless correct. No server, token, transport authorization, infrastructure, provider, paid service or real data is involved.

## Gates before any networked or native rollout

1. Establish the supportable Dot run lifecycle and persistence/recovery envelope with explicit operational bounds. Test continuity between tasks, real reconnect, state independence from chat/desktop, shutdown behavior and observed availability before calling it always on.
2. Agree a supported read-only transport, explicit identity/authentication, endpoint discovery/authorization, confidentiality, expiry and revocation, reconnect and ownership/retention. This requires separate authorization before any persistent launch, port, tunnel or credentials.
3. Independently approve a native Omarchy trial of the four top-level windows and menu, keyboard/window-manager moves, disconnect/reconnect and closing all windows while the engine advances. This offline contract is not that test.
4. Recorded quote authorization and read-only live timing remain separate gates. Simulation never authorizes real orders.

## What this rehearsal verified

The risk run is fully generated and validated **before** any observer attaches. The independently advancing component under test is the authority's projection cursor over that completed report, not ongoing execution, a persistent process or a journal that can recover open positions. An engine processed incrementally while readers disconnect is a natural next offline test, still without network or a desktop. The simulated new epoch begins at revision zero and does not claim durable state recovery.

Astra's fresh review found that alternate valid caps and empty scenarios must still work and distinguished same-revision conflicting action data from a change to frozen inputs. The revised check rejects both and additionally checks that a consecutive completion cannot change exposure. `python3 tests/verify_snapshot_bridge.py /absolute/path/to/Egm.Replay.dll` runs the independent cross-check against the real risk CLI, including the canonical four-reader projection, an open two-unit position plus two reserved units, an empty run, a distinct cap, alternate time zones and legacy filename routing. The canonical report SHA-256 is `1a1dbc22eba42294ad7c96dfb6b6698d9cb39acb27104ec8343f1ba91a608a78`.

The follow-on [incremental paper-engine rehearsal](incremental-engine-rehearsal.md) exercises real simulated advancement (not just precomputed report projection) while the observer is detached. It still runs in a single finite process with no endpoint.

The [incremental restart rehearsal](incremental-engine-restart.md) additionally recovers a verified action prefix in a separate local process with a fresh fixture epoch. It is not storage or runtime recovery across Dot tasks.

The standalone [headless Omarchy preview](omarchy-headless-preview.md) now consumes actual versioned producer frames with a shared package-free codec/cursor and shows the data and stale behavior for the four planned views. It does not verify real GTK or a Dot connection.

The optional [GTK native projection](omarchy-native-projection.md) uses actual validated fixture data and provides four fresh independent view roles and local navigation. Managed plan and ABI symbol checks passed without initializing a display; local Wayland window behavior still needs its own acceptance.

The [native finite-pipe projection](omarchy-native-pipe.md) joins the two read-only seams without a listener. Its managed headless models follow actual snapshots and close with an upstream writer still open; native visuals/interaction have not yet been tried on Omarchy. The opt-in two-pipe mode further verifies that an explicit reattachment of the same view can apply a newer snapshot for a pinned run and epoch after EOF. It does not qualify a remote transport or native window interaction. The separate restart attachment proves a matching incomplete predecessor and successor state across a deliberately selected epoch change. The producer exit and canonical risk digest are checked independently of the viewer.

The [local latest snapshot rehearsal](local-latest-snapshot.md) publishes one independently readable historical projection without requiring a viewer or waiting on the publication subprocess. It does not establish a fresh connection or any remote access.

The [persisted epoch transition](persisted-epoch-transition.md) lets a fresh offline inspector validate the exact restored anchor and accept the latest historical successor from a single coherent file, without replay or a remote connection.

The opt-in [synthetic Jev window](omarchy-jev-playback.md) plays local option-weight bars next to separate binary demo-rule bars without changing the paper roles or calling a model. The display itself has not been tested on Omarchy.

The opt-in [recorded paper unit-cap pane](omarchy-recorded-paper-rule.md) places real evaluator evidence from completed synthetic paper replays beside, but independent of, synthetic Jev playback and its demo rules. It distinguishes cap block, cap pass/reservation and an earlier gate that prevents evaluation. It does not activate an external model, a live rule feed, or trading.

The opt-in [Recorded quotes chart](omarchy-recorded-quotes.md) shows Bid/Ask from actual synthetic-replay Ready decisions while preserving physical record gaps and distinguishing chart history from a live feed, Jev and paper actions. Its plot and symbols are tested offline; no Wayland device or data provider is used.

The [saved Omarchy opener](omarchy-saved-transition.md) opens the committed persisted transition in the four historical views without replay or a running publisher. It distinguishes recorded incomplete r11 from complete r12 even when their paper exposure and last fill match. Native visual acceptance still needs a future manual check.

The [archived quote chart overlay](omarchy-archived-quote-chart.md) joins a separately pinned whole paper archive and complete quote receipt. It plots accepted simulated fills at their exact Ready Bid/Ask coordinates, while the full timeline keeps distinct non-fill, rejected and duplicate diagnostics. Neither archive is used as live state.

A [two-invocation Dot host rehearsal](dot-host-rehearsal.md) verified same-workspace file retention and exact finite restart after the first engine child exited. It did not demonstrate continuous execution, automatic recovery, or private inbound reachability.
