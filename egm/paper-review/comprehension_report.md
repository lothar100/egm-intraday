## What this proposes

A local paper mode would replay scripted actions for one fictional instrument against a pinned quote file. Each action names the exact quote line it follows. In the base scenario, a five-unit buy fills twice while cancellation is pending or in progress, leaving three units held after confirmation. A sale returns the account to zero. An independent checker would reconstruct each state change, compare it with hand-calculated expectations, and verify identical ledger bytes across two processes.

## How the existing system works, per this document

The current executable reads and validates quotes in arrival order, evaluates each with a readiness gate, and writes a quote audit. Its input provides prices and market status, but no available quantity. A later input error can leave a valid-looking audit prefix, so the proposed paper mode requires a successful exit and a completion row.

## Findings

- **Major — Detailed Implementation Plan, step 4, `quoteResult`.** The action schema names this field without specifying its JSON type or which part of the current quote audit it carries. A producer could emit the readiness boolean, a reason string, or the entire audit. Specify the source field and serialized shape so an independent consumer can interpret blocked actions.
- **Nit — Non-goals, “Jev inference.”** This project-specific term has no definition or link in the reviewed text. Its meaning does not affect the simulator workflow.

Reviewed feature lines 1–82 and detailed lines 83–142. No linked files opened or edits made.
