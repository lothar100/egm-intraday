# Rehearse keeping a shared dispatch slot for reconciliation

The advisory simulator gives advisory calls a separate quota. This fixture
tests a different failure: ordinary and protected requests contend for the
**same** finite capacity. Its local in-process starts and native paper
effects are observable, but it starts no service, contacts no provider,
sends no order and verifies no production throttle, real protection,
account state or trading authority.

## Run the exact example

Use a trusted local Linux x86-64/procfs build from the
[offline quickstart](../README.md). These are separately saved fixture pins;
do not derive the expected pins from files you are trying to verify.

```bash
f=fixtures/synthetic-shared-budget
dotnet "$dll" synthetic-shared-budget \
  "$f-quotes.jsonl" 940dc82d589c19f44b7c76f3764c84647ec5c17a5c215278f38baf7bc1ece035 \
  "$f-opening.json" 7ac08bbb9c8255d2dc63744cc5faf2fbbfcfdd743946c23386885c61aae3a8c8 \
  "$f-tape.json" 893ab847376a5562d542eb46693b3ce874e3d13947384d8b54511b3bbcc0d9de \
  "$f-plan.json" ac2b9ade530e99c509a48e52fa103ad3c66c8a5f21bc279f7db1ce6b2b4dab11
```

Four bounded regular local roles are captured once. Their pins and internal
cross-bindings are verified. The native opening is reproduced from its
separate, exact paper ledger: three units held and one working sell with
two leaves. A balance supplied as an argument or printed by a script cannot
replace that proof. The whole typed tape, including its last row and the
opening's native quote suffix, is checked before either arm starts a callback.

## The shared rule

Let **T** be the maximum total starts in a fixed half-open window and **R**
the reserve unavailable to ordinary requests. Every start needs total
starts **< T**; an ordinary start also needs **ordinary starts < T−R**.
Protected starts can use all the available total, not just R. For example,
one protected start first and two ordinary starts later can use all three
slots with T=3, R=1. Counts reset at the exact next boundary, not on a reply;
there is no rollover borrowing or queued retry. Physical tape order applies
to ties. All limits and 100 ns clocks are fixture parameters.

The two arms use the same quotes, native opening and requests. Without a
reserve, the third ordinary callback starts and consumes the last slot.
With one slot reserved, that ordinary request is denied and protected lookup
P1 actually starts. The next otherwise eligible protected lookup is denied
in both arms because the shared total is exhausted. In the reserve arm only,
P1's distinct later bound Ready observation results in one native sell fill:
held units become two, with one sell unit still working. The other arm
retains three held and two working. Neither outcome is flat.

## Evidence does not get a free effect

- A protected request must target the exact working native sell. A reply
  must bind that started request and its original immutable digest to a
  later observation by the lookup's own inclusive deadline, an exact
  quote record, and a strictly later native source time. Replies do not
  change the dispatch budget on either side of a reset boundary. The
  native quote must be Ready, the order/position
  must still match the state checked at lookup, and units must fit known
  leaves. The paper processor uses the native bid and applies the fill.
  This result models the exercise's authored evidence, not the truth of a
  provider or account.
- There are no refunds when a started lookup gets an error, a late or
  unbound reply, or no usable result. Unanswered IDs have no authored
  reply; unresolved IDs also include starts with inconclusive replies,
  including `noExecutionObserved`. None of these reasons invents a
  terminal cancellation or releases exposure.
- Exact operation retries retain the original identity across buckets,
  even after a refusal; they do not start or re-age the original. One
  execution ID cannot change holdings twice across two separate lookups.
  A duplicate is recognized only after validating the receipt's own
  request clocks and Ready quote; earlier proof cannot resolve a lookup
  whose source is too old.
  Raw execution and derived native action IDs cannot alias any historical
  action or order ID, including a case-only alias. The derived
  `fixture-exec-` prefix is reserved from raw execution IDs.
  Separately authored inbound native evidence has its own strict scope,
  quote and quantity checks and does **not** spend (or wait for) an
  outbound slot. It shares execution deduplication with lookup evidence.

The offline suite uses a separate observer at the actual local function
start. It checks protected-first and all-protected windows, one matched
native fill, no fill from wrong/late/missing/overfilled/non-Ready evidence,
duplicate identity, and no starts at all on a coherently re-pinned malformed
last input or native-ID collision. No network, production control,
persistence or external effects are part of this rehearsal.
