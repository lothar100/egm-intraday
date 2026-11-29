# Rehearse the advisory request budget before callback entry

This finite, offline command runs a real in-process request controller and the
existing local paper processor on one authored DEMO / VENUE-DEMO timeline.
It cannot call a model or provider, return a probability, create a
recommendation, submit a candidate buy or set account limits. The callback
only returns a scripted acknowledgment or an abstention reason.

From a trusted x86-64 Linux checkout with procfs and the local .NET 10 SDK,
run the checked-in fixture with separately retained hashes:

```sh
dotnet run --project src/Egm.Replay -- synthetic-advisory-budget \
  fixtures/synthetic-advisory-budget-one-v1.json \
  4b25b274c26738abd9da30805c542867bd73420fb9bfe0df3e949a064e0a3bb0 \
  fixtures/synthetic-advisory-budget-v1.json \
  19900369867e9a44e574b37648ae18f7625fb054782cb30daa99bad056d0113e
```

For two slots, use `fixtures/synthetic-advisory-budget-two-v1.json` with
`e445a78ddb86a03ff046e38debf27ff2542123b51c23f086c567e7d70b278126`, keeping the **same** fixture and pin. These are
counterfactual runs, not two parts of a shared quota. The bounds and caps in
the plans are fixture parameters, not recommendations or limits for a real
account, provider, service, clock, or billing system.

## What the controller requires

- A separate plan pin and fixture pin are required. The plan binds the run ID
  and exact fixture bytes, plus an integer dispatch cap from 0 through 16.
  It accepts bounded single-link regular files with no symlink components:
  at most 4 KiB for the plan and 128 KiB for the fixture. The fixture has at
  most 64 action/request rows. Pins establish integrity against previously
  trusted bytes, not integrity of providers or real-world data.
- The timeline uses authored 100 ns ticks. The request dispatch is at the
  exact native quote anchor, not after a modeled delay. Every first request or
  native management action has an advancing physical quote ordinal and binds
  the exact receipt ID, native line, sequence, source tick and receipt tick.
  The native `QuoteGate` must say Ready for a request. The independent typed
  status and calendar reviews use the same instrument, venue and authored
  observer coordinate. A required status or calendar receipt tied with the
  quote has unknown cross-source ordering. Missing/unknown required calendar
  evidence vetoes callback entry; optional unknown stays visibly unknown,
  without supplying clearance. There is no bar, benchmark, or cross-run join.
- Every first request has an immutable canonical digest of the scoped
  request, exact native quote, typed context gate proofs and declared clock
  limits. It excludes budget capacity, scripted outcome and whole-file or
  future-suffix identities. The same request under another cap keeps this
  digest. Exact transport retries retain only the original identity/gate
  evidence; they do not re-age it, return an old callback outcome, or try
  again. Changed reuse of the same request ID invalidates the input.
- All stream structure, declarations, exact anchors and authored native
  management semantics are prevalidated, including the final row, **before**
  callback entry. The controller reserves one slot before entering the callback
  after the gates pass; that slot remains consumed on malformed, missing, late, foreign or error
  outcome. The authored deadline is exclusive; arrivals after the assessment
  cut are indistinguishable from no observed reply. No opaque reply text
  is returned, including late or malformed bytes. A fixture acknowledgment
  represents only that acknowledgment, not a forecast or entry eligibility.

## What the example proves

A Ready quote at the first request ties a required calendar receipt: no
callback and no debit. With one slot only A enters; its later retry is inert,
and B and C are withheld. With two slots A and B enter; B's malformed scripted
reply still consumes its slot, and C is withheld. The report separates actual
dispatch ordinal from outcome, stale/unknown reasons and exhaustion.

The paper processor actually accepts the separate authored seed and partial
fill, cancel request with one buy unit still reserved, terminal cancellation
releasing that reservation, and a later independent sell submission and fill
leaving two units held. Cancellation is tested through a fixture halt, and the
reducing fill uses its own fresh post-resumption native quote and matching
working sell. This native management evidence is byte-identical across both
budget arms. No advisory request reaches `PaperOrderProcessor.Apply`. This
is not validation of a production budget, trade authority, provider calls,
process-wide quota, real position protection, or durable/continuous operation.
