# One quote, one state

A quote carries one kind and one market status. In the inherited .NET enum converter, comma-separated names could be combined into one enum value even though neither field is a flags enum. A malformed status could therefore appear open. The fix is in quote decoding, before the shared quote gate or order processor. An explicit `unknown` is valid input and never establishes readiness; an unrecognized or combined status is malformed input and aborts the replay.

## Design and review

Accept exactly one decoded schema-v1 name: `snapshot` or `update` for kind; `unknown`, `open`, `halted` or `closed` for status. Compare ordinally without regard to case and trim only JSON whitespace (space, tab, CR, LF) from the ends of the decoded name. No commas, numbers, empty or mixed names. The audit always writes the canonical spelling. Keep the existing converter for ledger outcomes and quote results: cash reporting consumes an existing ledger, not a quote stream. No change to fields, sequence handling, price gates, fees, policy, or supported trading operations.

A fresh-context Astra 6.2 reviewer checked the proposed contract against the frozen design and all CLI consumers. It called out raw input hashes (valid aliases will normally have different pins) and the different streaming boundaries. The tests regenerate pins from exact quote/scenario bytes. Quote-only and paper streams may emit completed prefixes; saved-ledger verification and risk rehearsal must not emit any output if an input fails. A prefix matching the saved ledger still does not verify. No market or broker connection is involved.

## Verified results

The fresh-context implementation reviewer requested paired Unicode checks. The verifier now checks both an escaped ASCII letter that decodes to a recognized name and an unpaired escaped surrogate that does not. Both malformed-first and malformed-after-one-good-event cases were exercised through each quote-consuming command. Only the documented streamed prefixes were emitted. The case/padding variants had canonical audit output but different paper completion fingerprints, and the correct regenerated ledger verified.

With SDK 10.0.403, an offline Release build with warnings as errors completed with zero warnings and errors. From the project root, `python3 tests/verify_quote_tokens.py /absolute/path/to/Egm.Replay.dll` runs the focused verifier. The original quote-only evidence, paper execution, cash, saved-ledger and risk verifiers also passed. For the published fixtures the quote audit, paper ledger, cash report, ledger verification receipt and risk report retained the digests listed in [exposure verification](risk_rehearsal_evidence.md) and [saved-ledger verification](verify_ledger_evidence.md). No live feed, account or order was involved.
