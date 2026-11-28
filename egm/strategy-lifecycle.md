# Keep a recoverable local synthetic strategy history

The register keeps one sealed cohort and, at most, one verified attachment of its historical fixture evidence. It is useful if the CLI was interrupted or its original source packet was moved: reopen the local history and verify the exact versions, recorded results, skips and rejections without rescoring or installing .NET. It never runs strategies, makes promotion or retirement decisions, exposes a listener, or authorizes trading. The cohort is synthetic, not a qualified strategy or a provider history.

## Commands

Start with the [synthetic batch workflow](strategy-batch.md). Before evaluating, keep the seal SHA-256 separately; after evaluating, keep the ledger SHA-256 separately. For the journal, use a new empty private directory outside the checkout, and unique short request IDs:

```sh
python3 ops/strategy_lifecycle.py init "$journal" init-one "$seal_dir" "$saved_seal_sha"
python3 ops/strategy_lifecycle.py attach "$journal" attach-one "$saved_seal_sha" \
  "$saved_genesis_head" "$evaluation_dir" "$saved_ledger_sha"
python3 ops/strategy_lifecycle.py inspect "$journal" "$saved_seal_sha" "$known_head"
```

Save the genesis `headSha256` from `init`; use it for the original attach. Save the attachment `headSha256` after acceptance. Use the most recent independently kept head when reopening. If an attach acknowledgment was never seen, inspect from the known genesis or try the same original attach request. An exact successful retry returns its original head; it does not require the original seal or ledger directory to exist, nor does it rescore. This is a private local Linux/Python workflow. An independent pin is not a signature or proof of what happened on another machine.

## What is authoritative here

- Genesis is revision 0, carrying the exact seal bytes. Attach is revision 1, carrying the original ledger and original scorer bytes (or null if no scoring pass was scheduled). An attachment binds the same seal, the prior genesis digest, and the exact caller-pinned ledger. Verification reconstructs ledger contents from those exact embedded bytes and the pinned scorer; it is not a check against existence or a copied status field.
- An accepted, unscored version stays `sealedNotEvaluated` until evidence arrives. In a verified historical fixture it can become `historicalFixtureRecorded`, even with unresolved windows; that is not a quality or approval judgment. Rejected and deliberately skipped proposals remain visible in both revisions. All-skipped evidence can attach without inventing a report, a score or a historical evaluation claim.
- Request identity binds operation, journal seal, request ID, **original** expected head (empty for init), and ledger digest. Filesystem path is not part of the command. Matching committed IDs are checked before the current-head guard or reading the external source. Changing payload under a reused ID is a conflict; a new ID must match the actual current head and cannot add a second attachment.
- Inspect validates the full committed chain, provenance and exact contents each time. The caller's known head must be an actual ancestor or current head. A saved attachment head detects a deleted or rolled-back attachment; a saved genesis head cannot prove an as-yet-unseen attachment ever existed. The result is not proof of authenticity, live freshness or system-wide latest state.

## Interruption and bounds

The stable journal lock serializes writers (and shared readers wait for a writer to release it). Slot names are fixed immutable revisions, with no mutable pointer. A new payload is staged in a private unique file in the same directory, file-synced, atomically linked into an unused slot, and then the directory is synced before acknowledgment. A reader never promotes a pending file. A crash before the slot commit leaves the earlier state. A crash after commit but before acknowledgment is resolved by idempotent retry; directory durability is re-established before responding. Corrupt committed content fails closed rather than reverting to a seemingly valid older state. Genesis/attachment sizes are capped (256/512 KiB) and the directory has at most 32 member slots; there is no automatic removal or promotion of orphan pending files. If the cap is exhausted, recover/export a verified copy as appropriate; the tool will not append or delete on its own.

The actual offline test kills an isolated process before and after publishing an attachment, races two writers, swaps source after capture, verifies replay after the sources are moved, and checks an all-skipped cohort. This is local process-loss evidence only, not a guarantee for storage failure, power loss, hostile local file modification, a distributed journal or a service scheduler.

To browse an exact pinned head and select individual attempts without modifying the journal, see the [paper strategy browser](paper-strategy-browser.md).
