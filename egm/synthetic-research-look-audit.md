# Count evidenced synthetic research looks separately from attempts

Build as in the [offline quickstart](../README.md), then run:

```sh
dotnet "$dll" synthetic-research-look-audit \
  fixtures/synthetic-look-batches-v1.json fixtures/synthetic-look-receipts-v1.json
```

This self-contained accounting rehearsal covers the original research-look acceptance
in strategy-evaluation §02 and §12. It counts recorded synthetic decision/exposure
occurrences across two batches, not suggested variants, machine jobs, distinct files,
or statistically independent observations. It never opens an evaluation result,
establishes who saw anything, sets a search policy, trains, scores, or uses or certifies
an actual holdout.

## Preserve the evidence identities

- The Release pins two authored batch bindings. Their reference digests identify known
  public synthetic input fixtures, not builds, evaluations or view receipts. The batch
  identity itself is authored, independent of the input receipt tape.
- Each attempt stays visible from its first observed preparation. Terminal evidence
  preserves completion, an abort explicitly before any observed exposure, an abort
  after an observed preview, or an abort with exposure uncertain. A proposed or
  completed attempt alone is not a counted occurrence. A demonstrated preview is
  not removed when the attempt subsequently aborts; an uncertain disposition does
  not assert that no additional look happened.
- A counted row is one authored occurrence of a candidate preview, interim dashboard
  view, or witnessed choice to change the metric and/or costs. One recorded choice with
  both method changes counts once. A genuinely new occurrence counts even if the same
  attempt and packet are involved. Packet digests are illustrative identifiers; no
  packet is opened and no score or changed cost value is present.
- A transfer or re-export of a previously observed occurrence binds the exact
  occurrence and packet and is tracked separately, not counted again. A newly observed
  choice with a fresh occurrence ID is a different kind of evidence. An exact retry or
  duplicate logical alias of an attempt, closure, occurrence or copy preserves its
  first observed tick and physical ordinal. Changed reuse, orphan copies, new occurrences
  assigned to a closed attempt, and contradictory terminal evidence reject the tape.
- Reported dependence labels and counts are authored groupings, not independence,
  a multiplicity adjustment, or an effective sample size.

## Be explicit about what is unknown

Observer tick controls historical visibility; tied receipts retain explicit physical
order. A valid later receipt, later closure or exact replay cannot rewrite an earlier
cut. Malformed future evidence still fails strict full-tape validation.

The known distinct occurrence count says only what was evidenced. A separate nullable
exact **authored-capture** count is present only when an explicit complete marker covers
the queried tick, names the full preceding physical prefix, and is the final physical
receipt at that cut, with no explicit uncertain exposure. A same-tick receipt after
the marker or replay of an old marker cannot extend coverage. A later complete marker
cannot erase a retained attempt-exposure uncertainty or retrospectively qualify older
cuts. Without adequate evidence, zero known is not exact zero. No published field claims
completeness of actual research or who viewed a result.

The two-batch example intentionally repeats the same artifact across separate decisions,
has three non-counting transfers, includes a two-part observed method choice, carries
before/after/uncertain aborts, and compares exact zero, certified prefix counts and
unknown totals. The test also appends future exposures and compares earlier output bytes
without an input digest that would reveal later receipt inventory.
