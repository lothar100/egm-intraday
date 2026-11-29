# Seal development and disclose one synthetic holdout aggregate

This offline Linux exercise implements a narrow **workflow**: development
runs on its own file, a fixed candidate is sealed, and one cooperative local
journal admits the later synthetic evaluation. The hidden-side file in this
proof is public authored teaching data. This is not a blind holdout, proof
that anyone could not read the data, a sandbox or real user authentication,
research qualification, rankings, calibration, profitability or promotion.

Use a trusted Release and absolute vetted local `dotnet` host following the
[local Release pin contract](reproducible-paper-release.md#2-build-verified-git-inputs-independently).
Keep the following fixture pins separately from the sources. They are role
specific:

- Nonprice calendar: `0986c38b22a8b78a6b5bcebc74f6b40a5b5275aa2ce7f7b946b551f4cf18d025`
- Development: `2262a745cf66caca731f877eb3188489c4aadf84501ca82f08c87d6fa1568290`
- Held-out fixture: `8b3df7e68d097092ac4d92066dcc3d59b2ec0e07791fabdf97a905f3d95b35d1`

Create and retain the SHA-256 of this strict profile before invoking the
closed workflow. Replace the placeholders with previously verified exact
values, not values calculated from files you do not trust:

```json
{
  "schemaVersion": 1,
  "protocol": "synthetic-sealed-strategy-phases-v1",
  "scope": "publicSyntheticFixtureOnly",
  "candidateRecipe": "trailingBid",
  "rulesBaseline": "fixedEntry",
  "noTradeBaseline": "noTrade",
  "metric": "matched-net-difference-after-existing-costs",
  "nativeProtocolSha256": "e260a8dbbc9d8cd593b1fa7eca54214dd72e7baa1684a300a36f853a1976f634",
  "calendarSha256": "<saved calendar sha>",
  "developmentSha256": "<saved development sha>",
  "holdoutSha256": "<saved holdout sha>",
  "releaseSha256": "<saved Release manifest sha>",
  "runtimeHostSha256": "<saved executable sha>"
}
```

```bash
f=fixtures/synthetic-sealed-phase
python3 -B ops/sealed_strategy_holdout.py seal "$new_journal" \
  "$profile" "$saved_profile_sha" "$f-calendar.json" "$saved_calendar_sha" \
  "$f-development.json" "$saved_dev_sha" "$release" "$saved_release_sha" "$dotnet"

python3 -B ops/sealed_strategy_holdout.py candidate-status "$journal" "$saved_seal_sha"
python3 -B ops/sealed_strategy_holdout.py evaluate "$journal" "$saved_seal_sha" \
  evaluation-one "$f-holdout.json" "$saved_holdout_sha" "$release" "$dotnet"
```

Use a newly created private journal outside the checkout. The first command
returns the exact seal digest. It has **no outcome source argument or inherited
input descriptor**. It stages only a captured private copy of the development
study, nonprice calendar and four checked Release members. The calendar
contains only identifiers, UTC start times and the declared cutoff. In the
closed native format the whole 15-second development window must end at or
before the cutoff, and each heldout window must start at or after it. Windows
are ordered and disjoint, and cross-role IDs cannot alias. Each side accepts
only its own exact ordered membership and split designation. An old combined
development + evaluation report remains an unrelated command and is not used
to produce this workflow's aggregate.

## What one use means here

- The evaluator's stable lock is the same private inode for both roles.
  With that lock held, the immutable claim is linked without replacement
  and its file, journal and parent are synced **before any inspection of
  the heldout source path, content capture, staging or evaluator launch**.
  A wrong prospective pin, improper sealed head, or competing new ID
  cannot probe the source. Once that claim exists, a read error, wrong
  actual bytes, native parse failure, timeout, nonzero exit or interruption
  cannot permit a fresh attempt. An unfinished or unavailable result is not
  a zero.
- The holdout-only native mode uses the existing gate, simulator and cost
  constants. It never serializes per-session or per-quote evidence. The
  two comparisons use matched resolved windows only; a matched subtotal
  remains separate from a missing complete-window result. This fixture has
  three paired of four for each baseline: a subtotal of +0.08 against the
  fixed rules and −0.02 against no-trade, with both complete differences
  null. These are descriptive authored fixture values, not financial advice
  or a policy choice. An entirely unmatched contrast has null subtotal,
  not a known zero.
- If the aggregate commits, an exact retry of the same request, seal and
  heldout binding returns its original checked bytes without probing the
  now-optional source, Release, or runtime paths and without another
  native child. This includes lost stdout after commit. Candidate status
  does not open the result slot or reveal the result, request ID or any
  heldout row. It reports only its bound seal and whether the slot is
  sealed or spent.

Bounded local regular-file reads, fixed command routes, a trusted local
host filesystem and no-overwrite records constrain the exercise. They do
not defend against deliberate deletion, rollback or a same-UID adversary;
one-use applies only to that enrolled store. A bad or ambiguous committed
record cannot be repaired from a pending name. No account, provider, real
data, client device, strategy tuning, live orders, or alerting is involved.
