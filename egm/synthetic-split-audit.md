# Audit chronological splits without reading outcomes for selection

This offline membership audit exercises the original strategy-evaluation plan §02 point 4
and the §12 overlap-purging acceptance. It uses authored synthetic sessions, intervals and
observation ticks. It does not train a model, read a real holdout, score or promote a strategy,
estimate uncertainty, use market/account data, or choose an embargo duration or decision
threshold.

Build as in the [offline quickstart](../README.md):

```sh
dotnet "$dll" synthetic-split-audit fixtures/synthetic-split-calendar-v1.json base \
  fixtures/synthetic-split-rows-base-v1.json
dotnet "$dll" synthetic-split-audit fixtures/synthetic-split-calendar-v1.json extended \
  fixtures/synthetic-split-rows-extended-v1.json
```

## Evidence contract

- The Release executable pins the exact bytes of a synthetic calendar. The pin is not
  supplied by the row tape or by a caller flag, and it does not establish a real trading
  calendar. Use an exact calendar ID. Each fold explicitly declares the ordered training,
  gap and evaluation blocks as unique whole sessions covering the calendar prefix; only
  the remaining suffix is future. The cutoff is the first evaluation session's first
  tick. Each session summary is retained even if its row count is zero.
- An input row identifies one authored decision inside the named session. Its source-use
  interval `[labelFromTick,labelUntilExclusiveTick)` records the evidence actually consumed
  or expected for that label, **not** nominal holding horizon. It starts no earlier than
  the decision and is nonempty. If `labelObservedAtTick` is known it cannot precede the
  final included tick. A clock value of null means no label-observation evidence, not
  zero. Integer ticks are an authored coordinate, not a duration or real clock claim.
- A gap, evaluation or later session is excluded before deriving any label eligibility
  flags for its rows. Its projection contains only row ID, session, block and reason.
  Gap means a declared gap in row membership, not an inferred embargo over all evidence.
  The separate fixture outcome code is deliberately unused for every block; it is never
  part of a decision, report, or input digest. Structural input validation still applies
  to the full tape, including excluded rows. This is not a claim that data is hidden by
  a process boundary or holdout access control.

## Checks for training rows

Training membership requires both no evidence at or beyond the cutoff, and a known
label observation strictly before that cutoff. An interval ending exactly at the cutoff
contains no tick at the cutoff, while one ending a tick later does. Separately,
`evidenceOverlapsEvaluationSession` tests exact half-open intersection with each evaluation
session, not an inferred interval spanning the gaps between them. Label evidence wholly
after evaluation or in a gap between its sessions can still be beyond the training cutoff.
A label first observed at the cutoff is unavailable for training even if its evidence
interval ended at or before that cutoff.

Flags retain all applicable timing facts independently. The primary reason is fixed:
evidence beyond cutoff; then missing observation; then observed at or after cutoff;
otherwise kept. The outside-training block reason always wins before timing review.
Every row appears exactly once per fold, and per-session totals partition into kept,
purged and outside training. Rows are ordered by session, decision tick and ordinal
row ID. Later folds may admit a prior evaluation session if the predeclared calendar
and its evidence allow it; these are visible synthetic evaluation blocks, not a final
untouched holdout.

The extended fixture appends a later calendar session and rows and changes every
existing outcome code. It preserves the exact training projection bytes for both
earlier folds. A change only in fixture outcome codes leaves the entire report
unchanged. Malformed input, such as an incoherent observation even in the future suffix,
has no report and is not a different training result.
