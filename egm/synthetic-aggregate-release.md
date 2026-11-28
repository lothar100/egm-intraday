# Rehearse one durable synthetic aggregate disclosure

This local Linux fixture models the **release accounting** part of the original strategy
evaluation §02 point 3 and §12. It is deliberately not the strategy lifecycle's
attachment command: the candidate/status projection never returns the aggregate,
the aggregate source is not even opened until enrolled state is established
durably, and output of the aggregate follows committing the sole consumed slot.
It never runs a strategy, evaluates performance, opens a real holdout, verifies
a real user role or ACL, or starts a service. These public authored fixtures are
not blind data. Anyone with filesystem access can read them; this is not a
confidentiality or machine-authentication boundary.

Use an empty private journal outside the source checkout, and keep the two independent
fixture pins separate from the journal. The exact fixture pins are:

- Enrollment: `3867c53d5ff47e081a2a05f7de95f252dfee32d8aefcf87db215129779438a9b`
- Aggregate: `086d475dc9b046d55a175b053832ee938c1ec074b8cf68d9085d0a0879943e41`

```sh
python3 ops/synthetic_aggregate_release.py enroll "$journal" "$enrollment_pin" \
  fixtures/synthetic-release-enrollment-v1.json
python3 ops/synthetic_aggregate_release.py candidate-status "$journal" "$enrollment_pin"
python3 ops/synthetic_aggregate_release.py release "$journal" "$enrollment_pin" release-once \
  fixtures/synthetic-release-aggregate-v1.json "$aggregate_pin"
```

The committed enrollment preserves the exact preregistered fictional cohort/order,
fold, fixed selection rule, result schema, and non-economic cost policy. The canonical
context fingerprint binds these fields and the previously authored synthetic chronology.
The aggregate is a separate fixed packet with only three synthetic coverage counts,
never per-row observations, economic scores, selection or real results. JSON is
canonical sorted compact ASCII-escaped UTF-8 plus one LF. Fingerprints are not
signatures. The enrollment pin alone does not prove timing, actual research completeness
or anyone's authority; release checks the independently supplied aggregate pin too.

## The observable boundaries

1. Release takes the same stable exclusive writer lock as enrollment; candidate status
   uses the shared lock. Under the exclusive lock, preconditions and an existing consumed
   slot are checked before examining the source path. A loser, changed request, bad
   preflight pin, or missing/corrupt enrollment opens no aggregate. A matching request
   with incorrect *actual file contents* necessarily performs one bounded regular-file
   read; it produces no successful receipt or consumed slot.
2. A release with an available slot re-syncs the verified enrollment on the same captured
   descriptor and syncs the journal and its parent **before** opening aggregate bytes.
   It verifies the single captured source, then file-syncs a private staged receipt and
   links it without clobbering the sole consumed name. The receipt and consumed state are
   in one immutable record. Only after syncing the directory route does the release
   write receipt bytes to stdout. Candidate status yields enrollment and an availability
   state, not the outcome, request ID or aggregate digest, before and after consumption.
3. A crash before the link leaves no consumed slot and no receipt; a pending file is
   never promoted. If the name was linked but durability could not be acknowledged,
   no success receipt is delivered; inspect or retry exactly rather than starting a
   second release. A post-commit lost acknowledgment or failed stdout sink is not proof
   of non-consumption. A partial delivery is not a usable receipt.
4. Retry the original command ID and same two independent pins. It reads the committed
   receipt, re-syncs its descriptors and route, and returns its **same bytes** without
   probing any aggregate source path, even after the original is removed. A new ID,
   changed binding or repeated enrollment cannot reset the slot. Corrupted committed state
   never falls back to available. Retain externally known evidence when moving a journal;
   this local single-store rehearsal does not defend against administrative rollback, data
   deletion, hostile filesystems or a whole-machine failure.

The offline test records completed open/fsync/link/output system-call order from actual
child processes, exerts the stable lock with a competing writer and a candidate reader,
kills processes on both sides of the commit, and exercises prior and subsequent sync
failures and an output failure. These are local process-loss controls, not proof of
real holdout access control or host/power-loss durability.
