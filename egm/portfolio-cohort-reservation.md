# Rehearse atomic multi-symbol paper reservations

This is a finite, local paper fixture. It holds the same reconciled
opening and native quote evidence fixed while processing ordered groups of
hypothetical whole-unit buys. A passing group commits its reservations to
an in-memory ledger for the rest of that invocation. There are no order
messages, fills, exits, releases, settlements, persisted permissions, or
claims about cash, margin, broker buying power, or maximum loss. This is
not a concurrency claim about different processes or a mechanism for
running strategies on a real account.

After a trusted offline build on x86-64 Linux with procfs, independently
retain the expected pins for the six example documents:

```sh
evidence="$HOME/egm-portfolio-cohort-evidence"
bash tests/run_offline.sh "$evidence"
run="$evidence/build/bin/Egm.PortfolioCohortEvidence/release/Egm.PortfolioCohortEvidence.dll"
f=fixtures/synthetic-portfolio
dotnet "$run" rehearse \
  "$f-roster-v1.json" 4d1c32386945fe2c6f92bc7463a7ea1d9b8647e124e95862b68987eed8951019 \
  "$f-truth-v1.json" 2f61e12350e3117a3ec80441cfb453757ef57f30c217d755a33eb400bd094f43 \
  "$f-detail-v1.json" 1a137583d07b9bdb15b988e8b33f327ed23e109e7c76d893286bd30c739def1f \
  "$f-marks-v1.json" c01ba26fd6c3c17d70ce89cb33a689b4bc257d493719664a6d46ba9a9363417a \
  "$f-cohorts/plan-v1.json" 91f3643bf30d7a9f03729d95dce5298ee6c0ad0522d38f1d49c154a4d29defd5 \
  "$f-cohorts/native-tapes-v1.json" dac35c9a60bd08976bdc94df1721d82279f26601cc59cad8b809b79c9d97f679
```

## One pinned cut and a bounded proposal sequence

The original [opening preflight](portfolio-exposure-preflight.md) validates
two through eight expected instruments, working and terminal versions,
manual or strategy-held attribution, prices, scales and both clocks. The
[scenario review](portfolio-scenario-cap-review.md) already compares one
whole batch against the fixture cap but always starts afresh. This
rehearsal uses the same typed native proofs from the captured inputs, not
either JSON report. The new plan binds all four opening digests and the
native tape inventory at the same scope, epoch, cursor, clock and cut. Each
document is a separately pinned bounded regular file without links.
Tapes have the same size, finality, scope, source, exact cent and freshness
requirements as the scenario review. These synthetic pins document fixture
integrity only. They do not establish any provider's authority,
independence, latency or completeness.

The plan has 1–32 rows with contiguous cohort ordinals starting at 1.
An ordinal is a counterfactual serialization label, **not an event time**.
A group's rows may be supplied in any order and are evaluated together.
Unique proposal IDs cannot reuse any opening working or terminal order
ID. A strategy identifier is only a fixture tag. Long proposals specify a
positive whole quantity and canonical positive integer cents limit.
Bearish bias is not a sale: a bearish-only symbol blocks the group as
unsupported, and an opposed long and bearish bias on the same symbol
blocks the entire group as a conflict. It never nets one leg against
another. The plan and every tape undergo structural preflight even if
the opening later proves unknown or an early group is blocked.

## Whole-group test and commit

For each symbol, carry forward its **accepted** reserved quantity and
highest basis. If a group proposes another buy, its quote and independent
mark must be known, and every limit at or above the observed native ask.
Revalue **all** held, gross executable buy and sell leaves, old
reservations and new proposed buys for that symbol at the maximum of
its accepted basis, mark, ask and every new limit, multiplied by the
symbol's multiplier. Other symbols retain their previous valuations.
An old or successor order with possible leaves still counts; a pending
cancel or existing sell does not free room.

The exact wide-integer portfolio sum is compared with the fixture cap.
Equality passes. An accepted group adds all IDs, per-symbol units and
new bases in one in-memory step. A blocked group keeps the complete
previous ledger unchanged. No member is admitted on its own, and a
denied high price does not reprice the next group. An unknown opening
blocks every group with no aggregate values; a stale or unavailable
target blocks its entire group and exposes no partial monetary candidate.
A later independent group can still use the same proven opening and
its own valid evidence. These observations do not make an approval to
route or a further claim of current exposure.

The example starts at 2,400 fictional cents. One A buy at a 30-cent
limit takes the portfolio to 2,510 and is reserved. The subsequent B
buy would take it to 2,842, above the 2,800-cent cap, and does not change
the 2,510 retained state. B alone from the untouched opening would have
been 2,732. At a 2,842 cap the two proposed together fit; one cent less
admits neither. The tests also hold a previously accepted 40-cent
basis through a subsequent 30-cent proposal, distinguish a true zero
unpriced non-target from unknown exposure, and verify that a malformed
final tape prevents the first commit and all output. Old comparison,
opening and portable UI contracts are unchanged.
