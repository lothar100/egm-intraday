# Offline paper execution simulator

Milestone 2 · Owner approved the scope, Technical Plan and Alternatives Considered. The owner approved the Detailed Implementation Plan and authorized finalization and fresh-context review. · Astra 6.2

## The problem

The [verified quote replay](review_verification.md) shows when a synthetic quote is usable. It ends before an order exists. An accepted buy for five units and a fill for two units have different consequences: the position increases by two, and three units can still fill. A cancel request can arrive while those three units are outstanding. The next milestone should make those facts visible and checkable at every step.

## Overview

Replay a small, hand-authored scenario for one fictional instrument and one initially flat simulated account. The fixture supplies explicit buy, sell and cancel commands, identifies the quote event on which an action occurs, and scripts how many units are available for a fill at that event. The current quote contract carries prices and market status but no liquidity or queue information. Scripted quantities let us verify execution bookkeeping without estimating either. A synthetic buy uses the eligible ask and a synthetic sell uses the eligible bid. The scenario supplies a total order for events, including events that share a timestamp.

Begin with one working order at a time, whole units and a long-only position. A sell can reduce only units already held. Each replay produces an ordered record of command outcomes, order transitions, individual fills and the position after each fill. Replaying that record should reconstruct the same final state from zero. The existing quote-only replay remains a supported entry point. [Quote event and audit contract](../src/Egm.Replay/QuoteEvent.cs) · [Quote eligibility rules](../src/Egm.Replay/QuoteGate.cs)

## Goals

| Scenario | Observable result |
| --- | --- |
| Partial buy and cancel race | Submit a five-unit buy at an eligible event. Fill two units, request cancellation, and fill one more on a later eligible event before cancellation is confirmed. The order ends with three filled and two canceled. The position stays at three after confirmation. |
| Close the position | Submit a three-unit sell against that position and fill it at an eligible bid. The final position is zero. A later attempt to sell one more unit is rejected with a reason and leaves the ledger unchanged except for its rejection record. |
| Data quality and recovery | A stale, crossed, halted or gap-blocked quote cannot admit a new order or price a simulated fill. An outstanding order remains visible. Cancellation remains available. A later fill requires a quote that passes the existing gate at that event. A fill attempt after a terminal cancellation produces no execution. |
| Repeated and conflicting events | Replaying the same command or execution ID with the same content leaves quantities unchanged. Reusing an ID with different content produces a visible conflict and prevents a successful scenario result. A fill exceeding the remaining order quantity is rejected without changing the position. |
| Deterministic evidence | Two fresh processes replay the same frozen inputs and produce byte-identical ledgers. Independent expectations verify each command outcome, fill ID, quantity, price and resulting position. At every step, cumulative fills stay within submitted quantity and net position equals total buys less total sells. The evidence reports mismatches and whether the run completed. |

The five-unit example is a test vector. Its numbers carry no account, liquidity or risk-policy meaning.

## Non-goals

Broker connections, credentials and actual orders remain outside this milestone. Later milestones can address cash and buying power, portfolio risk ceilings, concurrent orders, price-time matching, queue position, fees, slippage, corrections to past fills, crash recovery and asynchronous broker reconciliation. Strategy selection, Jev inference, profitability tests, hosting and desktop controls are also deferred.

## Technical Plan

The owner approved the offline, single-instrument, long-only scope. The proposed interface adds a paper mode to the existing executable. The current quote-only invocation, exit codes and audit bytes remain compatibility requirements. The paper mode accepts the unchanged version 1 quote file, its explicit maximum age and a versioned local scenario file. The scenario declares the expected SHA-256 of the quote file. A scenario anchored to different input bytes fails validation before commands execute.

```text
Frozen quotes → shared validated quote reader → QuoteGate → current QuoteAudit
                                                                │
Ordered scenario actions for this input line ───────────────────┤
                                                                ↓
                                                  paper order processor
                                                                ↓
                                         ledger → independent fold → summary
```

**Replay clock and identity.** Each quote is decoded once in file order, using the existing [validation and UTC parsing](../src/Egm.Replay/Program.cs) and one [QuoteGate](../src/Egm.Replay/QuoteGate.cs) for the run. Paper actions refer to the one-based input line within the pinned file. Source sequence numbers can repeat or arrive out of order, so they are audit data rather than action addresses. A scenario action's input line must exist. Action lines must be nondecreasing. When several actions reference a line, scenario file order breaks ties. First observe the quote, then apply its actions. Each submit and fill checks that exact line’s `entryDataReady` value. A duplicate quote record, gap, invalid price or stale input cannot inherit a previous usable price. Actions only occur at recorded arrivals. The simulator does not infer elapsed-time fills during silence.

**Fixture authority.** A synthetic operator can submit or request cancellation. Only the fixture’s simulated execution events can specify an execution ID and whole-unit capacity or confirm a pending cancellation. Event type selects the role and allowed fields. This is a closed offline input format, with no network or account identity. The processor derives order status, fill price, quantities and position. The fixture cannot set those outputs or override quote readiness. Capacity is specific to one fill action and does not carry forward.

**State and decisions.** Each run begins with zero position and no working order. Submissions carry a command ID, new order ID, side and positive whole quantity. A ready quote, unused order ID and free working-order slot are required. A sell also requires sufficient held units. Acceptance reserves the working slot and changes no position. Every order retains its ID and original quantity after it becomes terminal.

| Action | Conditions and deterministic effect |
| --- | --- |
| Attempt fill | Require the referenced open order, a ready current quote, positive units within the unfilled amount and, for a sell, sufficient position. Price a buy at the current ask and a sell at the current bid using decimal arithmetic. Record the execution once, update cumulative filled quantity and position, and release the working slot when the order fills. A partially filled order retains its pending-cancel flag if set. |
| Request cancel | For an open order, mark cancellation pending. Quotes of any quality allow this action. The slot remains occupied and further eligible fills may arrive. |
| Confirm cancel | Require an open order with cancellation pending. Cancel only its unfilled balance, clear the pending flag and release the slot. If a fill finishes the order first, a later confirmation is rejected against the terminal order. |
| Reject | A well-formed action that fails a business condition records its reason and leaves order, execution and position state unchanged. An overfill is rejected in full. Unknown or terminal order references cannot generate fills. |

**Worked example against the existing quote fixture.** Submit buy B for five units on line 2. Fill two on line 3 at ask 100.03. Request cancellation on line 4, a duplicate quote. Fill one more on the recovered snapshot at line 7 at ask 100.05. Confirm cancellation of two on line 8 despite its sequence gap. Submit sell S for three on line 13. Fill it on line 18 at bid 100.09. The fill ledger should reconstruct positions of two, three and zero, in that order. These anchors and prices are fixture assertions. [Synthetic quote input](../fixtures/synthetic-quotes.jsonl)

**Retries and conflicts.** Give every action a stable ID in its role-specific namespace. A fill uses its execution ID. Compare a normalized business payload including action type, order ID and all action-specific fields. Track the first outcome and original anchor with the ID. A later identical delivery may refer to a later arrival line: record a duplicate referencing the original, with no new fill or repricing. A changed business payload with the same ID records a conflict, stops the run and makes the ledger incomplete. Check retries before eligibility to prevent a duplicate rejected earlier from turning into a new execution. Each genuinely new action must pass its own current-quote checks. Reuse of an order ID on a distinct new submission produces a rejection.

**Ledger and verification.** Emit ordered JSON Lines containing a version, monotonically increasing ledger index, quote input line, action ID and type, target order, outcome and reason, and the applicable quote result. Record fill ID, side, units and derived price for executions. Keep original quantity, filled quantity, canceled quantity, outstanding quantity and cancel-pending status distinguishable. Every processed action includes its resulting order and position state where applicable. Emit a final completion summary only after exhausting both inputs and checking the closing state. Malformed input, invalid anchors and identity conflicts cause a nonzero exit. A consumer requires both successful process exit and a completed summary before accepting a run. A valid scenario may end with open exposure, which must be reported explicitly.

The acceptance check independently folds accepted commands, cancellation confirmations and unique fills from zero, without using the processor's final position as its input. It compares the reconstructed state after each action to the ledger and checks a hand-calculated fixture oracle, including fill prices. A second process must produce identical ledger bytes. Use stable ordering, exact decimal quantities/prices and input-derived timestamps or indices. Exercise failure cases and the [existing quote replay baseline](replay_evidence.md) separately.

**Proposed file boundaries.** Adapt the driver in Program.cs to select the mode and share quote decoding and validation. Keep the current quote and gate contracts compatible. Add a paper scenario reader and in-process order processor in the existing project, synthetic scenario fixtures beside the existing quote fixture, and a verification procedure alongside the replay evidence. The Detailed Implementation Plan will specify paths and commands after review of alternatives.

## Alternatives Considered

The approved plan uses one executable with a shared quote reader, a separate scenario file pinned to the quote input, and fixture-specified partial fills. The following choices explain what that buys for this milestone and when a different approach could earn its cost.

| Alternative | Trade-off for this milestone | When to revisit |
| --- | --- | --- |
| Separate paper executable sharing a quote library | A separate executable could have its own release cycle and dependencies. Today both modes need the same small reader, validation rules and gate. A new library and second entry point would add packaging and compatibility work for a single offline consumer. The approved CLI mode can reuse one traversal and preserve the existing invocation. | A second independent consumer or different deployment lifecycle would give the shared library a concrete purpose. |
| Consume a saved quote audit in a second pass | A saved audit can feed many scenarios without reevaluating quotes. The current CLI can leave valid-looking output after a later input error. A downstream consumer would need independent evidence of run completion, source identity and age settings before trusting that output. The approved mode observes each quote and consumes its eligibility in the same run. | Repeated runs become expensive and a versioned, integrity-checked audit format records completion and input provenance. |
| Put quotes and commands into one mixed event stream | One stream makes interleaving explicit and could express commands during quiet intervals. It would introduce a second representation of the existing quote fixture and require rules for elapsed time between observations. The approved scenario can reuse the original quote bytes. Editing those bytes intentionally invalidates its digest and requires checking the anchors again. | Inputs need an independent clock, actions between quotes, or multiple event sources with a defined ordering contract. |
| Join actions by quote sequence or timestamp | These fields are convenient to inspect, but neither uniquely identifies an observation in the current fixture. Lines 3–5 share sequence 3 and have different gate outcomes. Lines 16–20 share a receive timestamp. An action can address a different observation depending on how the reader breaks the tie. Pinning the file and naming the input line identifies the exact gate evaluation. | An input source supplies a documented unique event identity with stream, session and replay or correction semantics. |
| Fill the entire order on acceptance, or infer available size from the quote | Immediate completion is easy to hand-check but removes the pending order needed for a partial-fill and cancellation race. Inferring liquidity would introduce an untestable quantity because the input records publish bid and ask prices only. Explicit per-action quantities make the expected transitions reproducible. They provide no estimate of fill probability. | A later execution-quality study has quote sizes or trade data, a declared matching model and independent observations for assessing its assumptions. |
| Persist orders and fills in a database | Durable transactions would support recovery and querying across runs. This fixture starts flat, runs in one process and produces a ledger that can be independently folded from zero. A database would add recovery and migration requirements before either is part of the acceptance test. | The checkpoint expands to resuming from an interrupted run or reconciling persisted exposure across sessions. |

The current [fixture](../fixtures/synthetic-quotes.jsonl), [quote contract](../src/Egm.Replay/QuoteEvent.cs) and [replay evidence](replay_evidence.md) supply the evidence for these trade-offs.

## Detailed Implementation Plan

1. **Add the paper entry point and share the quote traversal.** Modify [Program.cs](../src/Egm.Replay/Program.cs) and add `src/Egm.Replay/QuoteReplayReader.cs`. Extract the existing single-stream validation, JSON settings, UTC conversion and single call to `QuoteGate.Observe` per input row; yield the same QuoteAudit and preserve input-line diagnostics, empty-input behavior and partial stdout on quote-only failures. Keep the original invocation and its help text. Add the exact invocation `Egm.Replay paper <quotes.jsonl> --scenario <scenario.json> --max-quote-age-ms <positive integer>`. Usage errors exit 2. Malformed inputs, digest errors and identity conflicts exit 1. Completed scenarios, including audited business rejections, exit 0. Paper mode reads one immutable snapshot of the local quote bytes, hashes those bytes and decodes those same bytes. Keep file traversal, scenario state and output local to the process.

2. **Define the scenario.** Add `src/Egm.Replay/PaperScenario.cs` and `fixtures/synthetic-paper-scenario.json`. The root JSON object contains exactly three required properties: integer `schemaVersion` equal to 1, lowercase 64-hex `quoteSha256`, and `actions`, an ordered array of objects. An empty array is a valid zero-action rehearsal. Actions contain exactly `line` (positive JSON integer within signed 64-bit range), `type`, `id` and `orderId`, plus the fields listed below. IDs are case-sensitive nonempty ASCII letters, digits, period, underscore or hyphen, up to 64 characters. Reject nulls, unknown or repeated properties, unknown types, strings or fractions in integer fields and out-of-range integers. Check scenario shape, ascending or equal anchors and quote digest before emitting paper output. An anchor past EOF fails even if prior rows were emitted. Full quote input remains subject to validation through EOF after the last action.

   | Type | Role and additional required fields |
   | --- | --- |
   | `submit` | Operator. `side` is exactly `buy` or `sell`. `units` is an integer from 1 through 2,147,483,647. |
   | `requestCancel` | Operator. No additional fields. |
   | `fill` | Simulated execution. `units` uses the same range. `id` is the execution ID. |
   | `confirmCancel` | Simulated execution. No additional fields. |

3. **Implement transitions and deduplication.** Add `src/Egm.Replay/PaperOrderProcessor.cs`. Use two role-specific ID maps, one persistent order map per run and one working-order slot. Within each role, compare typed values of `(type, orderId, side if present, units if present)`. Anchor and JSON field order do not participate. A matching retry emits `duplicate` and references the original ledger index, including for a previously rejected action. A changed payload emits `conflict`, leaves state unchanged and terminates. For a new action, apply the first applicable rule below. Reserve an order ID only after accepting its submission; reserve action IDs for accepted and rejected attempts alike.

   | Action | Failure reasons in precedence order, then success |
   | --- | --- |
   | Submit | `orderIdUsed`, `workingOrderExists`, `quoteNotReady`, `insufficientPosition` for an oversell, `positionCapacity` if the current position plus requested buy would exceed the representable maximum. Otherwise open the order. |
   | Fill | `unknownOrder`, `terminalOrder`, `quoteNotReady`, `overfill`, `insufficientPosition` for an uncovered sell. Otherwise fill exactly the scripted units at that row’s ask or bid. Pending cancellation permits a fill. Full fill clears pending status and releases the slot. |
   | Request cancel | `unknownOrder`, `terminalOrder`, `alreadyPending`. Otherwise set the pending flag and keep the unfilled units working, including on blocked quotes. |
   | Confirm cancel | `unknownOrder`, `terminalOrder`, `cancelNotPending`. Otherwise cancel the remaining units, clear the flag and release the slot. |

   Position and per-order units range from zero to 2,147,483,647. Use checked 64-bit intermediate arithmetic for quantity comparisons and sums. Compare requested buy units with the remaining representable capacity before addition. This bound is a representation constraint. Each order conserves submitted units as filled plus canceled plus outstanding. Only a unique accepted fill changes position. Stage and validate the prospective order state, position and ledger values before committing a transition. Unexpected internal overflow or invariant failure exits 1 with no completion summary. No persistent database transaction is involved.

4. **Write the ledger.** Add `src/Egm.Replay/PaperLedger.cs`. Use UTF-8 JSON Lines, fixed field order, invariant decimals, LF terminators and stable case-sensitive ordinal sorting for summary orders. Emit one action row for each processed action, including rejection, duplicate and fatal conflict. Use `schemaVersion:1`, `kind:"action"`, one-based `index`, `line`, `quoteResult`, `type`, `id`, `orderId`, requested `side` and `units` (null when absent), `outcome` (accepted/rejected/duplicate/conflict), `reason` (null on success, matching failure reason, duplicateId or conflictingId), `originalIndex` (null for a new action), `fill`, `order` and `position`. Only a newly accepted fill carries a fill object with keys `id`, `orderId`, `side`, `units` and `price` (decimal JSON number). An order snapshot is null for an unknown order, otherwise its keys are `orderId`, `side`, `original`, `filled`, `canceled`, `outstanding`, `lifecycle` (open/partial/filled/canceled) and boolean `cancelPending`. Position is always the post-action whole-unit balance. Rejections, duplicates and conflicts report the actual unchanged state.

   On success append exactly one row with `schemaVersion:1`, `kind:"complete"`, next `index`, `quoteSha256`, `maxQuoteAgeMs`, `quoteCount`, `actionCount`, `fillCount`, `position`, `workingOrderId` (nullable) and `orders` containing the final snapshots sorted by order ID. No machine time or random IDs appear in either row type. Record error location and reason on stderr. A conflict row may terminate an otherwise valid prefix; malformed input may also leave a prefix. Both require exit 1 without a complete row. Report a valid open order or nonzero position at EOF as it stands.

5. **Freeze the base scenario and test oracle.** Keep the current [synthetic quotes](../fixtures/synthetic-quotes.jsonl). Pin their recorded digest in the scenario. Use the following array order, one row per action. All seven actions are accepted; admission changes no position.

   | Quote line | Action and ID | Expected order after action | Position |
   | --- | --- | --- | ---: |
   | 2 | submit C1, B, buy 5 | B open, 5 outstanding | 0 |
   | 3 | fill F1, B, 2 at 100.03 | B partial, 2 filled, 3 outstanding | 2 |
   | 4 | requestCancel C2, B | B partial, cancel pending, 3 outstanding | 2 |
   | 7 | fill F2, B, 1 at 100.05 | B partial, 3 filled, cancel pending, 2 outstanding | 3 |
   | 8 | confirmCancel A1, B | B canceled, 3 filled, 2 canceled, 0 outstanding | 3 |
   | 13 | submit C3, S, sell 3 | S open, 3 outstanding | 3 |
   | 18 | fill F3, S, 3 at 100.09 | S filled, 0 outstanding | 0 |

   Require summary index 8, 23 quotes, 7 actions, 3 fills, zero position and no working order. Check quoted prices only on fill objects. In a new `tests/verify_paper.py`, use Python 3.11+ standard library and decimal-aware JSON decoding. Independently fold commands, accepted cancellation confirmations and unique fill facts from zero. Recompute every order, working slot and position after each row, compare against the row snapshot, and compare final folded state with the summary. Preserve a hand-calculated expected result for each base action. Detect omitted, duplicate or reordered action rows and altered fills using action/quote anchors, expected prices and quantities. Mutate a correct ledger in memory to demonstrate the checker fails on an altered price or quantity.

6. **Exercise focused variants in the same verifier.** Create temporary scenario copies and fixtures; write no artifacts into the source tree. Cover at least the following with expected outcome, exit and summary presence.

   - Submit or fill on blocked duplicate, gapped, stale, crossed and halted quote rows. Use a fresh order where needed so higher-priority rules do not hide `quoteNotReady`. A later ready row can fill a previously accepted order. Cancellation request and confirmation remain available on unusable quotes.
   - Overfill and oversell, overlapping submissions, duplicate order ID, unknown order, confirm before cancel, another cancel while pending, and fill after terminal cancellation. Each expected rejection retains state and allows a complete summary. A full fill while pending followed by confirmation yields `terminalOrder`. Report open exposure in a valid scenario ending immediately after a partial fill.
   - Repeated commands and executions on the same and later anchors, including replay after terminal cancellation, yield one original state change. An exact retry of a rejected action remains a duplicate even on a ready quote. Same ID with changed quantity, order or action type in the same role yields a conflict row, exit 1 and no completion. Reusing an ID in the other role is independent.
   - Empty actions, tied anchors, reversed anchors, anchor past EOF, unsupported version, unknown fields, repeated keys, wrong digest, invalid quantities, overflow on JSON number parsing and malformed quote after the final action. For a deliberately malformed quote fixture, repin the input digest to exercise quote validation. Assert either preflight failure with empty stdout or runtime failure with only complete prefix rows as specified in steps 2–4.
   - Verify integer boundaries without imposing an investment policy: a valid maximum-size order and partial fill, rejection of an out-of-range action quantity, and a direct boundary check that a requested buy cannot overflow maximum position. To reach the boundary, submit and fill 2,147,483,647 units, then attempt to buy one more unit on a ready quote. Require positionCapacity with the original position intact.

7. **Build, run and retain reproducible evidence.** Add `egm/paper_execution_evidence.md` and update [README.md](../README.md) with the paper invocation, scope and evidence link. From the project root, execute the two documented shell blocks in [replay_evidence.md](replay_evidence.md) in the same shell. The first builds Release with SDK 10.0.401, warnings as errors and an empty local package source, producing the variable `dll`. The second exercises the original quote contract. Require its 23-row decisions, diagnostics and allowed prefixes to pass. The quote fixture digest must remain `4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e` and the quote-only audit digest `3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755`. The historical five-file source hash and built assembly hash identify the old revision. Modifying Program.cs changes the source fingerprint. Preserve the original evidence untouched and record the new complete source manifest, SDK, scenario digest and observed ledger digest in the new evidence.

   In the same shell, run `TZ=UTC LANG=C dotnet "$dll" paper fixtures/synthetic-quotes.jsonl --scenario fixtures/synthetic-paper-scenario.json --max-quote-age-ms 250 > "$evidence_dir/paper.utc.jsonl"`. Repeat with `TZ=America/New_York` to `"$evidence_dir/paper.ny.jsonl"`. Require both exits 0 and `cmp "$evidence_dir/paper.utc.jsonl" "$evidence_dir/paper.ny.jsonl"` to succeed. Run `python3 tests/verify_paper.py "$dll" "$evidence_dir/paper.utc.jsonl"` for the independent fold and variants. Record individual checks and exits, including any failure. Keep global.json, Egm.Replay.csproj, QuoteEvent.cs, QuoteGate.cs and the existing quote evidence and fixture as read-only dependencies. No external packages, broker calls, authentication or publication are part of these checks.

The owner approved finalization and fresh-context review. Product implementation and repository publication remain separate actions.


## Predecessor reconciliation

The first milestone verified the quote-only gate and deferred paper execution. This design adds the previously deferred order-to-position slice. The research called for separating cancellation requests, terminal order state and actual executions, and for preserving outstanding exposure during cancellation. The approved fixture explicitly exercises that race. Historical execution corrections, durable recovery, account-wide risk controls, live access and evaluation of strategy performance remain later work. The owner chose a local fixture with one instrument and one working order, which narrows the test without changing the longer-term requirements.
