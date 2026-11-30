# EGM intraday trading prototype

The offline .NET 10 prototype validates synthetic quotes, replays scripted paper orders, reports cash movement, and verifies saved ledgers against their original inputs. A synthetic comparison and a report-reconstruction rehearsal are also available. Funded account balances, real strategy validation, operational recovery and the desktop bridge are future work.

## Getting started

From this directory, with a .NET 10 SDK installed:

```sh
dotnet run --project src/Egm.Replay -- fixtures/synthetic-quotes.jsonl --max-quote-age-ms 250
```

The project uses the .NET standard library. The fixture's `250` ms limit exercises the age boundary and is required on the command line. It is a fixture setting only. The synthetic `DEMO` symbol has no connection to any instrument or provider.

The exploratory scaffold built locally on Linux x64 with .NET SDK 10.0.401 and zero warnings. The fixture matched all 23 expected results in two runs with byte-identical output. Nine invalid input cases returned a failure status. See the [baseline evidence and reproduction commands](egm/replay_evidence.md).

The [synthetic replay technical report](egm/synthetic-replay-technical-evidence.md) adds exact captured ages, receipt cadence, and arrival gaps without changing the gate. Optional local decode/gate timing is measured and reported separately.

### Run the paper simulator

```sh
dotnet run --project src/Egm.Replay -- paper fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-paper-scenario.json --max-quote-age-ms 250
```

The scenario opens one buy order, applies two partial fills around a cancellation request, cancels the balance and sells the held units. The output is a JSON Lines ledger with a completion row on success. Fixture quantities are scripted, paper buys use the ready ask, and sells use the ready bid. The 250 ms setting is specific to this fixture.

Paper mode handles one fictional instrument, whole units, long-only positions and one working order. Each input can be at most 1 MiB, with up to 1,000 quote records and 1,000 actions. A business rejection appears in the ledger. Invalid input or a conflicting action ID produces a failure status and no completion row. See the [paper design](egm/paper-execution-simulator.md) and the [reproduction commands and checks](egm/paper_execution_evidence.md).

### Report cash movement

Save the completed paper ledger and pass it to the report command:

```sh
dotnet run --project src/Egm.Replay -- paper fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-paper-scenario.json --max-quote-age-ms 250 > paper-ledger.jsonl
dotnet run --project src/Egm.Replay -- cash-report paper-ledger.jsonl
```

The report checks the ledger before emitting gross buy cost, gross sell proceeds, net cash movement and the final position. It accepts at most 8 MiB, 1,000 action rows and one completion row. An incomplete or contradictory ledger exits with an error and no report. Prices come from the saved ledger, so the report cannot independently verify them against the source quotes. See the [cash report evidence](egm/cash_report_evidence.md).

### Verify a saved paper ledger

Use the same quotes, scenario and quote-age limit used to create the saved ledger:

```sh
dotnet run --project src/Egm.Replay -- verify-ledger fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-paper-scenario.json --ledger paper-ledger.jsonl --max-quote-age-ms 250
```

The verifier reruns the simulator and compares the complete ledger byte for byte, including its final newline. A match returns the ledger's SHA-256 and byte count. A difference reports the first byte and line on stderr and exits 1 without a receipt. The receipt confirms reproducibility from the supplied inputs and executable. See the [verification evidence](egm/verify_ledger_evidence.md).

### Replay contract

- Each line is a `schemaVersion: 1` record for one source and instrument. `sequence` is a positive number. `kind` is `snapshot` or `update`. Each record supplies a full bid, ask and `marketStatus` (`open`, `halted`, `closed` or `unknown`). See [the fixture](fixtures/synthetic-quotes.jsonl) for the full shape. Each of these two fields must name a single recognized state. Names are case-insensitive; comma lists and numbers are invalid. See the [quote-token contract](egm/quote-token-contract.md).

The [native quote precision contract](egm/native-quote-precision.md) refuses values that cannot be represented exactly before they affect quote order, freshness, duplicate detection, or paper fills.
- `eventAtUtc` is the source timestamp and `receivedAtUtc` is the recorded arrival timestamp. Both include an explicit UTC offset. Replay uses arrival order, with file order as the tie breaker. Quote age is measured at arrival. The command never advances replay time during a silent period.
- A valid snapshot starts the stream. A gap or a changed payload at the current sequence requires a newer valid snapshot. Repeated current sequence and payload are classified as duplicates. Lower sequences are skipped and audited as out of order. The version 1 input format has no historical correction operation.
- The audit has one row per decoded event and includes its input, line number, age limit and result. `entryDataReady` means the data gate passed. A malformed record, mixed stream, decreasing receive time or empty input ends the run with a nonzero exit code. Treat any audit from a failed run as partial.

## Access checklist

Public references checked November 23, 2026.

| Part | Access status and next step |
| --- | --- |
| GitHub | Verified after the design review. GitHub identifies [`lothar100/egm-intraday`](https://github.com/lothar100/egm-intraday) as private. The authenticated connector returned `permissions.push: true` on November 23, 2026. |
| Robinhood equities | Robinhood documents external agent authentication through Trading MCP. It says the connection can read across all Robinhood accounts and can place trades in the Agentic account. Confirm the acceptable account scope through the official onboarding flow. For a custom standalone bot, ask Robinhood whether the intended client and runtime require separate written consent under §29.1. [Onboarding](https://robinhood.com/us/en/support/articles/onboarding-an-external-agent/), [Customer Agreement](https://cdn.robinhood.com/assets/robinhood/legal/Robinhood-Customer-Agreement.pdf) |
| Robinhood crypto | Robinhood documents a separate Crypto Trading API with individual permissions for each key. A quote feasibility check would use a key scoped to **Read crypto quotes**. [Key setup and permissions](https://robinhood.com/us/en/support/articles/crypto-api/) |
| Jev | Optional after the rules-only baseline. The direct TypeSafe route requires a console API key and supports pinned model IDs. Choose the provider and model ID and set a call budget before enabling requests. [TypeSafe setup](https://docs.typesafe.ai/introduction/quickstart), [model IDs](https://docs.typesafe.ai/models) |
| Local replay and paper development | The synthetic fixture works with no external account, API key or hosting. A later replay with recorded data needs a local sample with permission to use it, documented timestamps and market state, and a selected instrument and session. |

See the [Robinhood data access catalog](ACCESS.md) for documented tools, permission boundaries and the order of feasibility checks.

GitHub setup passes when the returned owner and name match the destination, visibility is private, and the authenticated repository metadata shows `permissions.push: true`. Record a private repository with `permissions.push: false` as **private, no source write grant**, missing permission metadata as **permission unknown**, and an ambiguous 404 as **inaccessible, cause unverified**. Permission metadata confirms an available write grant. Branch rules and an actual publication result are separate.

## Research handoff

In `egm-intraday-trading-bundle.zip`, start with `README.md`, `concepts_brief.md`, `design-draft.md`, and `improvements/12-consolidation.md`. `improvements/01-broker-feasibility.md` and `improvements/07-broker-acceptance-matrix.md` cover broker access and evidence.

The [first milestone design](egm/offline-replay-and-access.md) covers quote replay and [its review verification](egm/review_verification.md). Astra 6.2 also led the [paper design review and verification](egm/paper-review/review_verification.md). Decision-grade testing will need an agreed market and session, quote age budget, fill and cost assumptions, and risk limits.

The separate [synthetic marked-loss stop rehearsal](egm/synthetic-paper-marked-loss.md) shows the native entry stop at a quote or fill cut, even if quotes later recover. A pending buy can still fill before cancellation is confirmed, and reducing sells still use the native quote gate.

The [synthetic owner-scoped paper reduction rehearsal](egm/synthetic-paper-owner.md) tracks holdings from accepted native fills and keeps a strategy’s sell from consuming another strategy’s or the manual fixture’s units. Pending cancellation retains the actual leaves until native evidence resolves them.

The [synthetic contribution-neutral drawdown diagnostic](egm/synthetic-paper-flow-drawdown.md) shows how native paper fills and exact current bids affect observed drawdown without treating fixture deposits or withdrawals as gains or losses. It preserves missing marks as gaps and does not change entry or exit rules.

The [synthetic bid-triggered protective limit](egm/synthetic-paper-protective-limit.md) distinguishes an observed stop from a working exit and an actual native fill. The same fixture can fill at one limit and remain exposed at another.

The separate [synthetic holding-time stop](egm/synthetic-paper-holding-time.md) starts at the first native fill and demonstrates an observed deadline, pending cancellation and a later reducing order without relying on a wall clock.

The separate [synthetic session close versus hold](egm/synthetic-paper-session-boundary.md) compares two policies behind one native entry cutoff without hiding cancel-pending or unfilled exposure.

The [ordered synthetic advisory comparison](egm/synthetic-paper-ordered-entry.md) shows when authored evidence and a fixed payoff screen withhold a candidate before the actual native paper cap. The [paired read-only view](egm/omarchy-ordered-advisory.md) shows these stages and the actual 0%/100% native verdicts when evaluated. It is separate from the observer-only Joint UI demo.

The optional [sealed Paper order telemetry](egm/omarchy-paper-order-telemetry.md) distinguishes recorded working buy/sell leaves and cancel state at a matching local cursor from unavailable or stale details. The separate [sequenced control transcript](egm/sequenced-paper-control-observations.md) verifies actual same-cursor Pause and Drain evidence without making the recorded Paper view current.

### Rehearse a paper exposure limit

The synthetic policy caps holdings plus the outstanding buy quantity at four units. Run the frozen example with the .NET 10 SDK:

```sh
dotnet run --project src/Egm.Replay -- risk-rehearsal fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-risk-scenario.json --policy fixtures/synthetic-risk-policy.json \
  --max-quote-age-ms 250
```

Each JSON Lines row shows holdings and reserved buy units after the action. The final row summarizes the completed replay. The policy identifies the exact quote and scenario bytes by SHA-256. See the [rehearsal evidence](egm/risk_rehearsal_evidence.md).

### Audit exposure across a paper replay

Run the same pinned fixture and policy with `risk-exposure-audit` in place of `risk-rehearsal` to see the first peak, action ranges at the cap, rejected buys that exceeded the cap, and the ending exposure. The report is historical and paper-only. See [how to read the audit](egm/risk-rehearsal.md#inspect-the-completed-exposure-audit).

### Recover the missing tail of a paper risk report

Keep the exact complete action rows you already have in `retained.jsonl` (empty is allowed). With the same frozen inputs and age, save a replay checkpoint and recover the suffix to a **different** file. For example, in Bash:

```sh
(
set -C  # Refuse to overwrite existing output files.
dotnet build src/Egm.Replay -c Release || exit 1
dll=src/Egm.Replay/bin/Release/net10.0/Egm.Replay.dll
inputs=(fixtures/synthetic-quotes.jsonl --scenario fixtures/synthetic-risk-scenario.json --policy fixtures/synthetic-risk-policy.json)
dotnet "$dll" risk-checkpoint "${inputs[@]}" --prefix retained.jsonl --max-quote-age-ms 250 > checkpoint.json &&
dotnet "$dll" risk-resume "${inputs[@]}" --prefix retained.jsonl --checkpoint checkpoint.json --max-quote-age-ms 250 > suffix.jsonl &&
cat retained.jsonl suffix.jsonl > recovered.jsonl
)
```

Check the SHA-256 of `recovered.jsonl` against `reportSha256` in the checkpoint. Do not redirect to your retained prefix. Both commands replay the entire original scenario offline; this is not a running service or recovery of real orders. See the [restart contract](egm/risk-restart.md).

### Rehearse a graceful drain without forcing an exit

```sh
dotnet run --project src/Egm.Replay -- drain-rehearsal fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-risk-scenario.json --policy fixtures/synthetic-risk-policy.json \
  --after-actions 3 --max-quote-age-ms 250
```

At this cut the synthetic position holds two units with two more still reserved on its buy. Drain requests cancellation; it does not confirm it. One more fill arrives before the scripted cancellation acknowledgment. The fixture ends with three units held, no working order, and `unresolvedExposure`. The simulator does not invent an exit. See the [drain contract and test evidence](egm/drain-rehearsal.md).

### What the offline checkpoint establishes

The frozen fixtures exercise quote validation, order and cancellation races, unit exposure, cash movement, report reconstruction and one-way drain. They do **not** establish strategy performance, liquidity, service uptime, live restart, or broker connectivity. Before an economic comparison, freeze an instrument/session, decision and maximum hold horizon, data rights and as-of timestamps, fill/cost assumptions, and an evaluation protocol with no-trade and rules-only baselines. No broker or model credential is needed to make those choices.

### Compare three rules on frozen synthetic sessions

```sh
dotnet run --project src/Egm.Replay -- strategy-study fixtures/synthetic-strategy-study-v1.json
```

The study compares no trade, fixed entry and a trailing bid signal on the same fixtures. It reports simulated bid/ask execution after fees and slippage, observed drawdown, and exposure left unresolved when no eligible exit exists. See the [frozen protocol](egm/strategy-comparison.md) and [verification with results](egm/strategy-comparison-evidence.md). This does not test profitability.
The [synthetic execution-cost sensitivity report](egm/strategy-cost-sensitivity.md) reruns those arms on the same pinned quotes with different modeled fees and slippage, separating changed exit quotes and unresolved sessions from cost-only differences.

The [synthetic entry-latency sensitivity report](egm/strategy-entry-latency.md) tests how authored delays affect the first usable quote without moving the original deadline or claiming measured latency.

Run `strategy-exit-audit` with the same manifest to see which observed rows allowed a simulated sale, only a mark, or neither. The [synthetic exit stress evidence](egm/strategy-exit-audit.md) includes paired 100 ns boundary cases and reconciles marks with actually booked simulated cash. The original comparison is unchanged.

Run `strategy-matched-report` to compare the same session across arms, see their first different recorded event, and withhold a complete comparison when any paired window remains open. The [matched evidence](egm/strategy-matched-report.md) separates booked cash, unresolved exposure and hypothetical marks. It does not rank strategies or import scripted paper archives.

The [synthetic whole-block omission audit](egm/synthetic-block-omission.md) reconciles declared omitted and retained groups against the native matched evidence without turning unresolved scopes or same-day fixture windows into a performance or uncertainty claim.

Run `strategy-selector-report` on either synthetic strategy manifest to see which receipts the selector used, the arm it chose, and how that outcome compares to all three constant choices. The [causal selector guide](egm/strategy-selector.md) explains the cutoff, input hashes and why an open position has no resolved net.

To freeze a bounded cohort of code-backed strategies before scoring and retain rejected or skipped proposals, use the [synthetic strategy batch register](egm/strategy-batch.md). It binds every evaluation to its exact version, paper costs, fixture and Release. The separate [active paper roster](egm/paper-active-roster.md) uses actual local paper children and retains a slot if their verified terminal still has exposure.

To generate a small frozen set rather than hand-write every proposal, use the [synthetic strategy candidate family](egm/strategy-candidate-family.md). It keeps rejected attempts and compares the routes with the same native paper baseline sessions; it does not choose or promote a strategy.

For a fixed recipe scored on separate chronological synthetic dates, use the [chronological paper evaluation](egm/strategy-chronological-folds.md). It keeps complete, held/unresolved, and explicitly empty dates separate.

The [local synthetic paper stop](egm/local-paper-stop.md) lets an operator see a running fixture and explicitly choose Pause or Drain at the same native cut. It cannot control another process or satisfy a real shutdown gate.

The [paper strategy browser](egm/paper-strategy-browser.md) opens a verified historical cohort in a headless plan or separate local GTK Paper Strategies and Detail windows. It shows lineage, rejections, skips, and matched results without presenting a candidate as active or promoting it.

The separate [Strategies TEST rehearsal](egm/strategy-timeline-proof.md) has a list-first native roster, optional app-menu entry and local notifications, with explicit row-selected Detail, exact native fill ownership, and observed quote fault/recovery. The optional, separately pinned P&L menu adds per-strategy realized and marked synthetic quote units. It is a short synthetic scene, not a live strategy.

The [native Hour owner companion](egm/paper-hour-owner-proof.md) binds both fictional strategy owners, shared native rule receipts and FIFO economics to the same 721-cut Hour tape. This is separate headless evidence, not a new graphical profile.

The [bounded paper evaluation queue](egm/paper-evaluation-queue.md) plans a local run across multiple sealed cohorts, limits simultaneous cohort processes separately from reserved versions, and verifies the historical results without starting active strategies.

The [sealed synthetic holdout workflow](egm/sealed-strategy-holdout.md) separates development input from one native aggregate-only evaluation in a local private journal. It does not certify a real blind holdout or promote a strategy.

The [local strategy lifecycle journal](egm/strategy-lifecycle.md) preserves a sealed cohort and its verified historical fixture evidence across process interruption without rescoring or promoting a strategy.

Use the [synthetic account reservation rehearsal](egm/account-reservation.md) to check how simultaneous strategy signals and existing pending orders affect two distinct account caps, without submitting any orders.

The [synthetic account equity rehearsal](egm/account-equity.md) checks projected equity against fixture claims while keeping deposits, withdrawals, realized trading P&L and unrealized marks separate.

The [native synthetic FIFO review](egm/synthetic-paper-cost-basis.md) verifies a complete ledger against the actual paper replay before separating realized net, fees, retained acquisition basis, unresolved exposure and booked cash. It does not value open units.

The [synthetic paper campaign reconciliation](egm/synthetic-paper-campaign.md) checks booked cash across distinct verified flat sessions while separating contributions from trading net. Open inventory or even one working order withholds the combined totals, without hiding later standalone sessions.

The [synthetic execution amendments rehearsal](egm/synthetic-execution-amendments.md) folds exact corrections, busts and retries over verified original fills without reopening orders or inferring account state.

The [synthetic protective-exit inspector](egm/synthetic-protective-exit.md) separates an observed stop crossing from working, fill and cancellation receipts. It reports residual and uncovered units without assuming a flat account.

The [synthetic account continuity rehearsal](egm/synthetic-account-continuity.md) keeps stale exposure visible through a gap and only restores current fixture state after a matching snapshot and complete stream suffix.

The [sealed synthetic account entry gate](egm/synthetic-account-entry-gate.md) freezes new paper entries on separately observed mismatch or unknown state while still replaying prebound fills, confirmations and reducing management.

The [synthetic reservation preflight](egm/synthetic-reservation-preflight.md) evaluates the existing allocator only after the final continuity result and exact order and attribution evidence agree.

The [synthetic submission history classifier](egm/synthetic-submission-history.md) keeps a timed-out attempt unresolved until bounded matching evidence is observed, without making a new request.

The separate [lost paper submit acknowledgment](egm/synthetic-lost-paper-submit.md) keeps the native fixture authority alive while its client loses the result, then verifies a fresh read-only lookup without retrying the submit.

Use the [synthetic probability receipt rehearsal](egm/probability-receipt.md) to check the as-of, deadline, identity and numeric validation of captured example responses. It never calls a provider or authorizes a trade.

The [frozen probability fixture lookup](egm/frozen-probability-fixture-lookup.md) tests full immutable request identity and historical visibility through the same validator, without calling an inference service.

The [synthetic event-window review](egm/synthetic-event-window-review.md) distinguishes required vetoes from optional unavailable context, using only the particular calendar revisions and realized-event evidence observed by the fixture cutoff.

The [synthetic trading-status review](egm/synthetic-trading-status-review.md) distinguishes display-only quotes from an observed trade resumption, and requires new in-scope QuoteGate evidence after the status boundary. It only reports a context veto or its absence, not permission to trade.

The [synthetic command-evidence review](egm/synthetic-command-evidence-review.md) rehearses fictional Pause/Drain request boundaries, exact receipt replay, and denial without result disclosure. It adds no operator authentication or control bridge.

The [synthetic split audit](egm/synthetic-split-audit.md) checks whole-session chronological folds, purges label evidence crossing the cutoff, and separately requires the label to have been observed before it. It does not train or score strategies.

The [synthetic context-to-paper rehearsal](egm/synthetic-context-paper-rehearsal.md) exercises a required context veto against the existing paper processor and separately checks that eligible reducing actions and recorded cancellation evidence still work.

The [synthetic shared dispatch budget](egm/synthetic-shared-budget.md) exercises ordinary and reconciliation requests at one bottleneck. It shows when an explicit reserve keeps a local reconciliation slot open without bypassing the shared cap or throttling inbound evidence.

The [synthetic advisory-budget rehearsal](egm/synthetic-advisory-budget.md) enforces an explicit fixture-only quota before actually entering its sealed in-process callback. An exhausted quota cannot charge a retry, call a model, or stop the separate authored paper management path.

The [synthetic research-look audit](egm/synthetic-research-look-audit.md) preserves attempts and aborts separately from observed decision occurrences, copies, and unknown observation coverage across two authored batches.

The [synthetic one-slot aggregate release](egm/synthetic-aggregate-release.md) verifies durable preregistration and consumption before disclosing a fixture-only aggregate, with exact retry after lost acknowledgment. It is not real holdout access control.

The [synthetic matched-quantity audit](egm/synthetic-matched-quantity.md) holds intent and quote evidence fixed across native paper fill/cancel branches, and keeps pending or unavailable final quantities unknown.

The [synthetic partial-fill-loss test](egm/synthetic-partial-fill-loss.md) kills an isolated actual engine child at a test-only frame boundary, preserving the old durable checkpoint and independently observed fill without treating either as current authority.

The [synthetic adaptive-envelope rehearsal](egm/synthetic-adaptive-envelope.md) compares predeclared lowering, pause and bounded restoration against an unchanged actual native paper cap, without changing existing exposure or granting live authority.

The [recorded synthetic forecast view](egm/omarchy-recorded-forecast.md) shows the exact accepted report for one historical case as three outcome bars, or an abstention explanation with no bars. It is separate from illustrative Jev playback and trading-rule verdicts.

The [same-run synthetic paper evidence panel](egm/synthetic-same-run-paper.md) shows authored outcome bars beside the actual 0% / 100% / not-evaluated unit-cap result for the same fixed candidate and native snapshot. It is historical and read-only; the forecast does not influence paper execution. An opt-in three-step playback updates both sets of bars together without connecting to a model or engine.

The [current-stream advisory Detail](egm/current-stream-advisory.md) shows synthetic forecast and hard-rule bars only while a matching native paper snapshot is confirmed on the local read-only stream. Unlike timer playback, it clears them on stale input, completion, or a new unbound epoch.

The [synthetic executable-side barrier labeler](egm/synthetic-barrier-labels.md) reports target, stop or exact-horizon outcomes from clean fixture quotes without using forecasts or simulated fills.

The [matched synthetic Brier assay](egm/synthetic-brier.md) checks exact forecast-score arithmetic against the fixed barrier evidence and makes all abstention and unresolved coverage explicit.

The [chronological synthetic forecast-quality dossier](egm/synthetic-forecast-quality.md) binds authored responses to native quote prefixes and compares later matched outcomes to an earlier-only reference with exact Brier, log loss and reliability diagnostics. It does not evaluate a real model or strategy.

### Check a local quote capture for replay readiness

```sh
dotnet run --project src/Egm.Replay -- capture-readiness fixtures/synthetic-capture-v1.json --max-quote-age-ms 250
dotnet run --project src/Egm.Replay -- capture-readiness fixtures/synthetic-capture-missing-receipt-v1.json --max-quote-age-ms 250
```

The first fixture revisits the 23 original quotes; the second has no receipt timestamps and cannot replay. A provider's capture clock is a separate diagnostic, not the bot's receipt clock. The [capture format and evidence](egm/capture-readiness.md) describe clock, permissions and sequence declarations; the report does not authenticate those declarations.

### Rehearse a quote reconnect offline

```sh
dotnet run --project src/Egm.Replay -- reconnect-rehearsal \
  fixtures/synthetic-reconnect-before-v1.json fixtures/synthetic-reconnect-after-v1.json \
  --boundary-at-utc 2026-01-05T14:30:01Z --max-quote-age-ms 250
```

Only a valid new-epoch snapshot can restore readiness. Packet timing here is an observed synthetic receipt gap, not downtime or live latency. See the [reconnect evidence](egm/reconnect-rehearsal.md).

### Run the complete offline acceptance suite

Use the installed .NET 10 SDK and Python 3.11+: `bash tests/run_offline.sh`. Optionally pass a new evidence directory outside the checkout. The runner [checks the selected physical .NET runtime](egm/omarchy-paper-launcher.md) before creating evidence or building. A successful run includes a PASS marker and deterministic report hashes. The [runbook](egm/acceptance-runbook.md) separates this synthetic acceptance from licensed recorded-data replay and separately approved live timing tests.

To share just one original synthetic evaluation and its three paired reports, use the [frozen evaluation packet](egm/evaluation-packet.md). Verification needs the separately saved packet digest and does not need .NET.

For a quick, no-rebuild check of three fixed native reports after a passed run, see [focused offline reproduction](egm/focused-offline-reproduction.md). It does not replace the full suite.

### Dot cloud paper engine and Omarchy client

[The roadmap](egm/dot-cloud-omarchy-roadmap.md) records Dot as the chosen engine target and Omarchy/Hyprland as a separate native client. Try the first **read-only, portless** snapshot rehearsal:

```sh
dotnet run --project src/Egm.Replay -- snapshot-rehearsal fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-risk-scenario.json --policy fixtures/synthetic-risk-policy.json \
  --max-quote-age-ms 250
```

Four conceptual readers consume one frozen paper run's projections. A disconnected reader shows stale last-known state and must reconnect before accepting a new authority epoch. No service or real desktop was started.

### Rehearse incremental engine progress without a client

```sh
dotnet run --project src/Egm.Replay -- engine-rehearsal fixtures/synthetic-quotes.jsonl \
  --scenario fixtures/synthetic-risk-scenario.json --policy fixtures/synthetic-risk-policy.json \
  --max-quote-age-ms 250
```

This portless test advances the actual paper engine while a simulated observer is detached. Late errors leave the last good revision stale, not completed. See the [contract and evidence](egm/incremental-engine-rehearsal.md). It does not run an always-on Dot service.

The [synthetic retained handoff](egm/synthetic-retained-handoff.md) tests the actual native snapshot-to-update race, exact cursor continuity and explicit resnapshot without changing the latest-only readers or adding a service.

The [source-free retained artifact proof](egm/synthetic-retained-artifact.md) checks exact historical r5/r6 chains across an actual local publisher loss without re-running the paper engine on the observer side.

### Rebuild a saved engine checkpoint in a new process

See the [engine restart contract](egm/incremental-engine-restart.md) for `engine-checkpoint`, `engine-inspect-checkpoint`, and `engine-resume`. A receipt pins the exact processed prefix of the frozen paper run. Inspect it to view historical simulated exposure without advancing; restart instead advances under a new snapshot epoch after rebuilding the prefix. Neither trusts saved holdings or establishes operational recovery. The [Dot host rehearsal](egm/dot-host-rehearsal.md#inspect-without-resuming) shows how to inspect a retained handoff using its independently saved pin.

The [synthetic paper allowance rehearsal](egm/synthetic-paper-match.md) drives actual native partial fills with fixed synthetic allowances, limits and deadlines. A deadline alone never releases the working order. It does not estimate market liquidity.

The [native synthetic Pause and Drain rehearsal](egm/synthetic-paper-controls.md) shows how the actual paper simulator blocks entries, keeps reservations until cancellation is confirmed, and still permits reducing sells. It exposes no real controls.

The [synthetic Flatten rehearsal](egm/synthetic-flatten-evidence.md) proves that a preview alone does not submit an exit and that exact fresh confirmation gates a separate native paper fixture. It is a separate offline executable, not a UI or brokerage control.

The [synthetic paper fence](egm/synthetic-fenced-paper.md) checks the exact committed generation and native predecessor before one real paper resume step, leaving an indeterminate record on interruption rather than automatically retrying. It is a cooperative local fixture, not distributed or live recovery.

### Open a saved paper session

The [archived paper session](egm/archived-paper-session.md) verifies a saved ledger against the original replay and shows simulated fills, booked cash, quote-gate reasons and residual exposure in the read-only headless client or optional static Wayland windows. A one-command synthetic recorder can prepare the ledger, verification receipt, recap and handoff pin in a new local archive. The headless client and optional static GTK Order Lifecycle window can also open the whole pinned archive to show ordered actions, including cancellation requests, confirmations and duplicates. An ended result never appears as current market or account state. The [archive comparison](egm/archived-paper-session.md#compare-two-saved-archives-on-the-same-tape) verifies two separate pins before showing the first differing action and their separate ending exposure and booked cash.

### Inspect what the Omarchy client would show

The standalone [headless preview](egm/omarchy-headless-preview.md) takes real versioned snapshot bytes from the synthetic engine rehearsal and builds the Explorer, Paper, Detail and unavailable Live view models. Run the offline acceptance script to generate the local input/output artifacts. No native window, connection or service is started.

### Send the synthetic snapshot stream through a real local pipe

The finite [snapshot pipe](egm/snapshot-pipe.md) sends actual paper snapshots from the engine process to the standalone preview over stdin/stdout. Use `snapshot-resume-pipe` to verify a saved checkpoint and stream the restored state and real suffix to a fresh reader. The [one-command host view](egm/dot-host-rehearsal.md#resume-into-one-verified-headless-view) takes the saved handoff and Release pins and reports both process outcomes. A separate [opt-in observer rehearsal](egm/snapshot-pipe.md#opt-in-to-a-nonblocking-observer) lets the finite synthetic engine complete when a reader stops draining; existing lossless commands are unchanged. No port or service is started.

### Prepare a local Omarchy visual check

The [optional read-only GTK launcher](egm/omarchy-native-projection.md) uses the same validated synthetic view data. The offline runner generates the native plan and checks library symbols without opening a display. Actual four-window behavior is still pending on a local Wayland session.

The [one-command offline Omarchy demo](egm/omarchy-offline-demo.md) assembles the paper windows, illustrative Jev playback, recorded rule verdicts and an independent recorded forecast from verified synthetic artifacts. It defaults to a headless plan. Add `--paced-stream` to step through the verified same-run native paper stream with advisory percentages and binary rules in Detail, without wiring descriptors yourself.

The separate [cut-bounded Explorer demo](egm/omarchy-explorer-history.md) plots verified synthetic bid and ask through each completed native action cut. It does not alter the advisory demo or its original paced-only capsule.

The separate [recorded Watchlist](egm/omarchy-recorded-watchlist.md) compares two synthetic native symbol recordings at one explicit cut and hides prices for missing, blocked or stale data.

The [portable Omarchy suite](egm/portable-omarchy-suite.md) carries both the advisory bars and Explorer chart in one opt-in capsule. Choose a mode with the trusted standalone helper and an installed .NET runtime, without a checkout or SDK.

The [finite paper operational envelope](egm/paper-operational-envelope.md) measures actual owned native child processes, enforces explicit per-stage limits, and verifies a complete or incomplete receipt without claiming a day-long run.

The [portable synthetic paper checkpoint](egm/portable-paper-checkpoint.md) verifies a self-contained data bundle plus a separately pinned Release, then resumes the original cut without its source checkout.

The [fictional command receipt process-loss proof](egm/synthetic-command-loss.md) tests whether a local Pause or Drain request and its exact receipt commit together across a lost response. This is an isolated Linux test, not actual control, authentication, or a running service.

The [opt-in reproducible paper Release profile](egm/reproducible-paper-release.md) verifies exact local Git and toolchain bytes so a fresh checkout can rebuild the four files needed by the portable checkpoint under its original pin. The default offline build is unchanged.

The separate [historical synthetic account precheck](egm/omarchy-recorded-preflight.md) distinguishes known-at-cut and stale fixture exposure from independent recorded allocator outcomes. It does not enable account or trading controls.

The [historical protective-exit evidence window](egm/omarchy-recorded-protection.md) shows a recorded stop-crossing summary, the independently observed exit receipts, and any remaining coverage gap or unknown. It does not verify account flatness.

The [synthetic replacement history](egm/synthetic-replacement-history.md) shows why staging, potential overlapping exposure, request acknowledgments and terminal order evidence change different parts of the recorded risk picture without sending orders. The separate [native overlap rehearsal](egm/native-replacement-overlap.md) compares two actual paper slots under one combined cap while the original is cancel-pending.

The [synthetic linked exit history](egm/synthetic-linked-exit-history.md) distinguishes two independently acknowledged exits, shows how both can execute before either cancellation is confirmed, and separates arithmetic excess from actual account position.

The native preview can also show [updates from the finite synthetic pipe](egm/omarchy-native-pipe.md). The offline suite checks its models and close behavior without opening GTK; real Wayland visuals remain a separate local test.

For Dot-specific operational evidence, see the [cross-invocation finite restart runbook](egm/dot-host-rehearsal.md). This verifies a retained synthetic checkpoint and a fresh process, not an always-on service.

For an authorized **local historical file** handoff, the [MBP-1 sample protocol](egm/historical-sample-handoff.md) documents a narrow exact-integer CSV inspector. It separates provider capture time from local receipt, reports original-precision issues, and never runs the strategy or emits ready quotes.

For a separate vendor-neutral workflow, [prepare a pinned local quote recording](egm/local-quote-recording-preparation.md). It keeps all supplied rows, exact units and separate clocks in a private evidence packet, without turning them into native replay input.
After preparation, [inspect the observed window and clock gaps](egm/recorded-quote-observations.md) without converting the packet to replay input or claiming capture completeness.

The [joint synthetic Omarchy demo](egm/omarchy-joint-paper.md) puts native bid/ask history in Explorer and separate authored forecasts and actual binary paper rules in Detail, all at the same verified paper cursor.

Add `--review --gtk` to step through the [exact recorded Joint cuts](egm/omarchy-joint-paper.md#step-through-the-recording-at-your-own-pace) at your own pace. All four windows follow one read-only selection.

The [portable Joint Omarchy capsule](egm/portable-omarchy-joint.md) opens that same combined demo with a trusted helper and installed runtime, without a checkout, Git, or SDK. It does not change the earlier capsules.

The separate [synthetic bar-availability check](egm/synthetic-bar-availability.md) demonstrates historical receipt cuts through partial, corrected and retracted bars. Its adjacent close change never uses a missing slot, an incomplete bar or an intrabar fill assumption.

The [rolling close-variation feature](egm/synthetic-rolling-bar-variation.md) measures the traveled price path, not just its endpoints. It only uses completed scheduled closes visible at that cut and preserves a missing window as unknown, not zero.

The [synthetic quote-and-bar entry assay](egm/synthetic-quote-bar-entry.md) tests whether native quote spread and the strictly prior completed-bar path permit one fixture buy to reach the unchanged native cap. It does not treat a same-tick correction as already visible.

The [strict-prior synthetic benchmark check](egm/synthetic-benchmark-context.md) compares two exact native bid endpoints per tape, withholding benchmark rows received at or after each target cut and separating stale or reused observations from a true zero move. This is descriptive and does not gate entries.

Robinhood is the current preferred provider for a future quote-only feasibility check. The [Robinhood Crypto API fixture contract and single-attempt rehearsal](egm/robinhood-crypto-quote-fixture.md) test both documented best-price shapes and the fake request, timeout and redirect boundaries. There is no network, signing with live credentials, credential handling, account access or order path. The narrower Crypto API quote scope is distinct from Trading MCP.

The [protected quote relay fixture](egm/protected-quote-relay-fixture.md) separately tests a single-use trigger shared by competing callers and sanitized results from a fixed signed mock quote. Its local SQLite rehearsal also verifies that a committed one-use claim survives a process interruption before signing. These tests use only a public test vector and do not establish a real signer host, cloud-wide claim or provider connection.

#### Optional recorded quote clock

Generate `recorded-quote-clock <quotes.jsonl> --max-quote-age-ms <limit>` with
the replay executable using the same local tape and age limit as
`recorded-quote-receipt`. Save the outputs separately and pin the SHA-256 of
each from the trusted run. Pass `--clock <clock.json> --clock-sha256 <digest>`
after the existing receipt digest on either recorded-quotes preview command.
Without this optional sidecar only the original recorded quote chart is available.
The scrollable evidence shows the signed difference between recorded receipt
and source event time in 100 ns ticks. It does not measure provider latency
or supply a provider timestamp that was never recorded.

#### Observe synthetic advisory timing without executing anything

Run `synthetic-advisory-observation fixtures/synthetic-advisory-observation-v1.json earlier --cut 80`
with the replay executable. Compare the `earlier`, `later` and `tie` samples:
their frozen input is identical, but moving the authored receipt changes the
first independently Ready native quote. A tied Ready quote yields unknown
ordering. Halted and stale native quotes are skipped. The fixed exclusive
response deadline precedes the validator's maximum source age, so this fixture
does not independently exercise stale-response classification. Reads before
the fixed response validation deadline do not show
future receipts or their validation. This is an authored timing experiment,
not a Jev call, action, fill, live latency measurement, or strategy result.

#### Inspect synthetic marked opening exposure

The [multi-instrument opening exposure preflight](egm/portfolio-exposure-preflight.md) joins independently pinned synthetic holdings, working orders, version detail and marks. It reports held plus gross working-leaves notional without offsetting opposite leaves or turning unknown inventory into zero.

The [synthetic portfolio scenario cap review](egm/portfolio-scenario-cap-review.md) compares one whole hypothetical batch using separately pinned native quote tapes and one common revaluation price per proposed symbol. It grants no order permission.

The separate [synthetic portfolio cohorts](egm/portfolio-cohort-reservation.md) carry accepted quantities and price bases between whole-group decisions at one verified cut, without routing or generating orders.

Run `synthetic-marked-opening fixtures/synthetic-preflight-continuity-v1.json matched fixtures/synthetic-preflight-sidecar-v1.json fixtures/synthetic-opening-mark-v1.json exact`
with the replay executable. This prices only the verified, pre-allocation
opening exposure of one fictitious long-only instrument using a separate
sealed same-cut mark. Filled exposure, gross working leaves and signed working
leaves are separate; the old and replacement orders' executable leaves count.
Unavailable, mismatched or conflicting evidence produces unknown, not zero.
This is not account-wide valuation, a cash balance, a new risk cap or an order.

#### Measure local checkpoint verification stages

With a valid receipt previously produced by `engine-checkpoint` for the
frozen synthetic risk fixture (250 ms authored quote age), replace
`engine-resume` with `synthetic-checkpoint-timing` and keep the same arguments.
Three local trials separate bounded receipt file reading, native prefix
rebuild/receipt validation, epoch rebind and frame verification, and receipt
JSON encoding/writing to memory. When a next native action exists, its
Advance and frame decode are measured separately for resumed and
uninterrupted paths; the frames must match after normalizing just the epoch.
A terminal cut has no first-action samples. A failed verification produces
no timing report. Stopwatch ticks are not fixture event time, a forecast,
a latency target, or evidence of filesystem durability.

The [sealed paper entry sizing exercise](egm/synthetic-entry-sizing.md) sizes a single fictional buy before the original unit cap, distinguishing unavailable evidence, whole-lot rounding, native rejection and reservation.

The [short clocked paper observer](egm/paper-clocked-pilot.md) runs three verified synthetic slots on one actual Linux clock grid, with no claim of full-day uptime.

The separate [sparse cross-invocation paper witness](egm/paper-witnessed-pilot.md) binds one physical local intent and independently registered native claim, then witnesses two cuts. It is not a 24-hour run, persistent service, or continuous observation.

On Omarchy, optionally add the same preview to your application menu with the [per-user EGM Paper Review launcher](egm/omarchy-paper-launcher.md).

In manual review, start with the [plain recorded paper decision and system-themed chart](egm/omarchy-joint-paper.md#read-the-decision-before-looking-at-the-percentages).

When present, the preview also [matches the staged Omarchy chart and bar palette](egm/omarchy-joint-paper.md#match-the-active-omarchy-colors-when-they-are-available), without changing your theme.

[Watch an hour of synthetic paper playback](egm/omarchy-paper-hour.md) with Pause, Resume and Restart on Omarchy.
