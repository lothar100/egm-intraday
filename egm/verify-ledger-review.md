# Saved-ledger verification design review

Astra 6.2 dispatched two independent native reviewers with conversation inheritance disabled. They read the scratch [design, now finalized](verify-ledger.md), the actual paper producer and upstream EGM personas and standards for zoom-out/design and codebase/readiness. This was a focused review under the owner's standing approval for local development.

The feature reviewer reproduced a malformed escaped-surrogate input that can throw a decoding exception in the original paper command. The verifier must convert that failure to exit 1 without success output. The implementation reviewer requested a buildable checkpoint before CLI wiring, a repinned malformed quote case with a matching prefix, distinct exact/over-ceiling evidence and a changed-age check on the completion record. The revised design incorporates all findings. No new external interface or credential is required beyond the approved local CLI.
