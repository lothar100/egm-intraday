# First development milestone — offline replay and access discovery

The owner approved the overview and goals on 2026-11-23. The owner subsequently approved the Technical Plan, Alternatives Considered and Detailed Implementation Plan, and authorized design finalization and fresh-context Goldfish review.

## The Problem

A seconds-to-minutes strategy can see a plausible quote after it has become unusable. Before building paper positions on top of those quotes, the team needs a reproducible example of when the data gate opens, closes and recovers. The team also needs to know which Robinhood data a future client can lawfully obtain and what authority a connection would confer.

## Overview

Use one invented instrument and an explicitly identified synthetic quote fixture. Have two independent offline runs produce comparable evidence from the same inputs. Alongside replay, document the private GitHub destination and Robinhood data surfaces. Broker access and remote desktop connectivity each have their own evidence and status. A blocked external dependency can coexist with a passing offline run.

## Goals

| Result | Evidence the owner can inspect |
| --- | --- |
| Reproducible replay | Record source revision or source-tree fingerprint, SDK, fixture digest, exact command, fixture-only age setting, process exit status and audit digest. The audit files from two successful runs match byte for byte. |
| Correct quote eligibility | Show the expected and observed decisions for initial snapshot, valid update, stale or crossed quote, duplicate, sequence gap and recovery snapshot. Count discrepancies. An invalid or truncated run is visibly incomplete. Document the current event-driven clock’s blindness to silent periods. |
| Private source access | Record the exact owner and repository, authenticated identity, observed visibility and effective access separately. Unknown or unavailable access receives its own status. Keep broker material and account data outside repository artifacts. |
| Robinhood coverage inventory | Within the dated official sources listed in ACCESS.md, account for every named tool, endpoint and export. Record the number covered and unresolved for each source. Record source/date, item fields where documented, asset/account scope, entitlements, timestamps, retention/export rights, and documented or unknown limits. Include unavailable or unverified items and document where discovery ended. Keep evidence for public documentation, authenticated availability and measured behavior distinct. |
| Connection decision | List effective read and transaction capabilities, revocation route and the next user action for each candidate connection. A quote-only goal can still require accepting broader account permissions on some routes. Record the actual grant before claiming access. |
| Runtime evidence | Identify the environment that actually ran replay and its observed runtime. A short replay warrants a short-run result. Any later remote bridge or full-day trial gets its own access, duration and recovery criteria. |

## Non-Goals

Paper fills and accounting, strategy evaluation, Jev (the proposed probability estimator), the four-window Omarchy bridge (the desktop client that would display simulated service state), a one-day run, deployment and brokerage transactions belong to later milestones. A fixture’s age limit represents a test input. Market selection, real freshness budgets, fill assumptions, user capital and risk ceilings remain open until their dependent milestone.

## Technical Plan

The existing [.NET CLI](../src/Egm.Replay/Program.cs) processes the [synthetic fixture](../fixtures/synthetic-quotes.jsonl) one line at a time. Use its current interface for this checkpoint. The fixture, code and environment identify what was tested. The audit and process result establish what happened.

```text
Synthetic JSONL → CLI input validation → quote gate → JSONL audit on stdout
                         │                                 │
                         └─ failures → stderr + exit code ─┴→ run evidence

GitHub identity + repository metadata → private repository access record
Official Robinhood documentation      → dated data and permission catalog
```

**Replay contract.** [QuoteEvent.cs](../src/Egm.Replay/QuoteEvent.cs) defines the input and audit records. One input file represents one source and one instrument. File order breaks ties in recorded arrival time. [QuoteGate.cs](../src/Egm.Replay/QuoteGate.cs) evaluates the initial snapshot, sequence continuity, market status, prices and quote age. A sequence gap in an update or a conflicting payload at the current sequence requires a newer valid snapshot. A ready result applies only at that recorded instant. Silent intervals generate zero decisions. The milestone needs no live clock, external adapter or change to the CLI interface.

**Replay evidence.** Start two fresh processes on the same frozen fixture and source. Capture audit output apart from build output and diagnostics. Compare the two audits byte for byte, then check the decision and readiness flag on each row against expectations derived from the input contract. Matching runs alone could reproduce the same mistake. Record the expected and actual row counts, exits, mismatches, digests, elapsed runtime, SDK and command in a local evidence record. For an intentionally malformed input, record the nonzero exit and label any earlier rows partial. A file ending on a valid row can itself be a valid shorter replay. Detect truncation of the intended fixture by its frozen digest and expected count.

The reported Linux x64 baseline used SDK 10.0.401 and emitted two byte-identical audits of 23 rows each, with zero expected-result discrepancies. The fixture covered 1.8 seconds of synthetic receive time. Nine invalid cases were rejected. See the [replay evidence](replay_evidence.md) for commands and digests.

**Private source setup.** Use GitHub repository metadata to identify the owner, destination, visibility and effective repository permission for the current identity. A recorded authenticated identity establishes who made the request. A verified private repository and a usable write path each require their own evidence. Mark an ambiguous lookup or unavailable creation path unresolved. The connector identifies the user as `lothar100`. Its lookup of `lothar100/egm-intraday` returned HTTP 404. Visibility, existence and write access remain unresolved for this identity. The access record contains project identifiers and results only.

**Robinhood discovery.** Extend [ACCESS.md](../ACCESS.md) as the project inventory. Each named tool, API endpoint or export in the dated source list should map to its product, read or transaction capability, public reference and date, data scope and applicable gaps. Include user exports and explicitly identified product gaps. For each connection route record the smallest documented grant, account-wide reach, possible write actions and revocation method or outstanding question. Mark each entitlement, timestamp guarantee, limit and right to retain data as documented, observed or unknown. Public discovery can finish with unresolved provider questions. An authenticated probe would require a separate decision on the actual grant. Keep real account data outside the inventory.

The technical plan proposes evidence and inventory work around the existing scaffold. Additional product code, storage formats and API changes would require a concrete discrepancy or a later milestone.

## Alternatives Considered

The supplied research design weighs three approaches that affect this checkpoint. The owner approved the offline CLI and a public permissions inventory. The approved dispositions below apply to this milestone only.

| Alternative | What it would establish | Approved disposition and reason |
| --- | --- | --- |
| Use Robinhood quotes as the first replay input | A permitted capture could reveal the timestamps and fields delivered to this particular account. | Defer capture. It introduces account permissions and data retention questions before the quote rules can be tested. The frozen synthetic fixture already exercises known failure cases. A later capture needs an accepted grant, confirmed replay rights and a measurement plan for feed continuity. |
| Give an agent brokerage tools to discover available data | Authenticated discovery could expose account-specific tool schemas and entitlement differences missing from public documentation. | Defer sign-in and inventory the documented routes first. The Trading MCP onboarding describes account-wide reads and potential trading authority. The direct Crypto API offers separate permissions but covers a narrower product family. The owner can weigh a specific grant once the catalog identifies a question that requires it. |
| Start with separate services for input, validation and audit | Process boundaries would allow each component to restart and deploy independently. | Retain the single CLI for the fixture. Separate services introduce inter-process ordering and recovery questions without adding evidence about quote eligibility. Revisit this choice when an independent consumer, sustained ingestion or recovery requirement appears. |

The first option tests data quality and the second tests permissions. The [replay evidence](replay_evidence.md) covers the synthetic input only, and the [access inventory](../ACCESS.md) records the outstanding provider questions.

## Detailed Implementation Plan

1. **Freeze the reproduction inputs.** Use [global.json](../global.json) for SDK selection, [Egm.Replay.csproj](../src/Egm.Replay/Egm.Replay.csproj) for build settings, [Program.cs](../src/Egm.Replay/Program.cs) for parsing and exit codes, [QuoteEvent.cs](../src/Egm.Replay/QuoteEvent.cs) for the wire records and [QuoteGate.cs](../src/Egm.Replay/QuoteGate.cs) for decision semantics. Treat these five files and [synthetic-quotes.jsonl](../fixtures/synthetic-quotes.jsonl) as read-only inputs. Verify the exact source-manifest and fixture SHA-256 values against [replay_evidence.md](replay_evidence.md). A mismatch identifies a different baseline. Stop comparison and record the changed input before interpreting any output.
2. **Reproduce and independently score the replay.** Follow the Release build and two run commands in [replay_evidence.md](replay_evidence.md) using a fresh temporary directory, SDK 10.0.401 and the fixture’s 250 ms limit. Require a successful warning-free build, two zero exit codes, matching bytes, the recorded audit digest, and 23 consecutive audit line numbers. Run the documented Python check in the [replay evidence](replay_evidence.md), which holds the single authoritative expected sequence and its rationale. Check the input line, decision, readiness and every echoed quote field against the corresponding decoded fixture record. Equivalent UTC timestamp representations compare at the same instant. On any discrepancy, require a nonzero exit and identify the failing row. Preserve any unexpected result when updating an expected digest.
3. **Verify failure evidence.** Run the canonical regressions in the same evidence document. It defines eight mutations of otherwise valid records and one empty file, including the changed field or missing data, failing line when applicable, expected exit, exact allowed audit prefix and case-specific diagnostic. Each case starts from pristine input. A separate invalid-age check expects exit 2. Dropping the last valid row is a separate completeness check: expect process success, a 22-row prefix and a changed fixture digest. Record stderr separately from the audit. Identify the specified cases as new regression evidence when historical mutation inputs are unavailable.
4. **Complete the public Robinhood inventory.** Update [ACCESS.md](../ACCESS.md). Cross-reference every named tool in the official tool list, named endpoint in each listed public API reference, and documented export with a dated official source or an explicit coverage gap. Record external, built-in-only or uncertain availability, account/asset scope, read/write capability, permission and revocation information. Preserve the version-specific Crypto quote timestamp descriptions and documented request limits. For undocumented timestamps, retention rights, entitlements or continuous updates, record the outstanding question. Report the dated totals and explicit gaps by source. Close public discovery when every entry in the listed sources maps to an entry or recorded gap. A family may share a description while retaining each item name and any exceptions. Authenticated entitlements and service behavior remain unmeasured.
5. **Record GitHub evidence independently.** Update the GitHub row in [README.md](../README.md) with authenticated identity, exact destination, observed visibility and effective access, date and supporting result. The observed 404 is inconclusive. Verify the owner, repository and private visibility from repository metadata. Require affirmative write-capable permission for the same authenticated identity, such as a true push permission or a write-capable viewer role. Classify a private/read-only result separately from private/permission unknown. An inaccessible lookup leaves existence, visibility and write permission unresolved. Source publication is a separate operation. This plan contains no push, repo creation, broker sign-in or account probes.
6. **Report the checkpoint.** In [README.md](../README.md), link the replay evidence, access catalog and current review status. The initial [consolidated findings](consolidated_review_report.md) remain historical. The follow-up status and any outstanding findings belong in `egm/review_verification.md`; report “approved corrections awaiting re-review” until that report records an outcome. Report replay pass/fail, public inventory completeness, private repository verification and broker authentication as separate fields. Preserve the [original scoped review](goldfish_review.md) as history. A full code or infrastructure change to fix a failure needs its own scoped proposal. The three implementation deliverables are replay_evidence.md, ACCESS.md and README.md. The EGM coordinator owns the design and review records separately. Build output, audits and negative fixtures belong in the temporary evidence directory. No product files are added or deleted.

The owner approved the plan for design finalization and review. Operational access statuses remain separate from this design decision.

## Reconciliation and review history

The original brief grouped portable paper fills, a task-VM rehearsal and a simulated desktop bridge in its first checkpoint. The owner approved the smaller offline replay and access-discovery milestone as a preceding step. The workstation baseline provides evidence only about that environment. Paper fills, the task-VM trial and bridge remain later work. The selected destination is lothar100/egm-intraday. Its existence, visibility and write permission remain unverified. The fixture format and CLI describe the existing scaffold. No additional provider, execution interface, hosting dependency or change in trading authority emerged from reconciliation.

A fresh reviewer previously examined the research bundle’s plan. See [the original review record](goldfish_review.md). The first finalized revision was reviewed at SHA-256 `75fa03960960c0bed40e8ad7b364a6fa2c8bffa02ce6e2e216c3c70b9b3d3233`. The owner accepted all six groups of proposed corrections and authorized a fresh verification of this revision.
