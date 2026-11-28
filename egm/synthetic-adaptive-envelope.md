# Rehearse a changing paper sub-budget without changing the native cap

This is an isolated synthetic check of the original account risk plan §09 point 5
and acceptance #8, with §12 priority #5. There is one fixed version of the native
four-unit cap. The example doesn't identify an investor policy, authorize
allocation, install a runtime, use a market, or simulate migration to an altered
hard ceiling.

Build as in the [offline quickstart](../README.md):

```sh
dotnet "$dll" synthetic-adaptive-envelope fixtures/synthetic-adaptive-policy-v1.json \
  fixtures/synthetic-adaptive-paper-v1.json fixtures/synthetic-adaptive-requests-v1.json
```

## What is and is not trusted

- The Release separately pins the policy/capture fixture and the actual paper
  quote/history fixture. The former fixes scope, epoch, hard version and cap,
  the narrowly predeclared sub-budget transitions (`4 → 2 → 0 → 3`), and a test
  observer's bound originals, transport retries, and untrusted observations.
  The request file is separate; its sender claim cannot authorize anything.
- An original typed transition must match the independently captured material
  digest, scoped original receipt, previously known budget/revision and a
  currently valid exact permit. The permit also binds the one designated
  original capture slot. Neither replay under the same ID nor copying an
  approval under a new ID can activate it after replacing or losing its
  original material. Old/repeated or changed requests cannot re-age evidence.
  Scope, epoch, immutable version, sender and hard-cap change attempts are
  tested separately. A missing or mismatched independently attested original
  **lower/pause** receipt is an unresolved restriction: the historical
  budget stays visible but no permissive current budget is carried forward.
  Later permits cannot repair that gap in this fixture. An untrusted
  observation or retry alias cannot manufacture such a restriction.
  An explicit null slot denotes missing material; omission/reordering
  of the capture slots is malformed. Each cut only exposes receipt
  outcomes from its own prefix, with no digest of later request content.
  Times and permissions are authored, not real authorization or performance
  criteria.
- The paper action's exact quote receipt anchors its policy cutoff. An equal
  observer tick without shared ordering is unknown and vetoes new entries.
  When the previous effective budget proof expires, keep its historical value
  visible, but the current budget is unknown. There is no fallback to the base
  cap for the guarded scenario. A new hard-ceiling decision would be separate;
  this rehearsal has no way to perform it.

## Native comparison and management proof

Each candidate starts two identical copies of the **existing paper processor**
with the same hard cap4, seed history and actual typed quote. One copy is an
explicitly independent native-cap-only comparator. In the guarded copy the
wrapper compares held + remaining reserved buy units + proposed units against
the observed sub-budget before calling `Apply`. An unknown, paused or exceeded
sub-budget has no native action, rejection or state change. The comparator
really applies the same fixed proposal, not a prediction of its behavior.

With a verified prior held2 and no working buy, +1 passes under the native
cap but cannot enter while lowered to2 or paused. On exact predeclared
restoration to3, +1 passes and +2 stays vetoed from equal starting states
even though both fit the native cap4. A +3 independently breaks native cap4.
With a pre-existing 2-unit reservation, the proof counts it in addition to
held2 and does not cancel or liquidate it when the sub-budget drops.

Another independently authored native history is compared step-for-step with
and without exposing the policy observation. An explicit cancel request
leaves the reservation; a late accepted fill and separate cancel confirmation
change only their observed quantities. An independently given reducing sell
and fill remain available through the paused sub-budget. Nothing in the
budget lane supplies a cancellation, fill, account fact, protective authority,
real policy or permission to change the immutable cap.
