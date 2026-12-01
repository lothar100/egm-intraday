# Conserve authored synthetic liquidity across successive quotes

The existing per-record allowance rehearsal treats each quote's allowance
as separate. This optional synthetic program instead gives one known
price level a finite modeled pool, uses the existing native single-order
paper processor for actual simulated fills, and prevents repeated display
from replenishing spent units. It is not real quote depth, exchange order
priority, a fill probability, strategy performance, or trading authority.

Use an independently verified x86-64 Linux checkout, a trusted offline
.NET 10 SDK and empty local NuGet sources. Build only with the exact
`EgmConservedDepth=true` property and a fresh private absolute
`--artifacts-path` outside the source tree. This is a distinct optional
headless project; its native friend exists only in the opted-in Replay
build. Do not put those true binaries in an ordinary release. Explicit
false and default Replay do not include the friend or a new command.
No provider, runtime download, broker account or desktop is involved.

```sh
project=src/Egm.PaperFiniteDepthEvidence
dotnet restore "$project" --configfile /path/to/empty-NuGet.Config \
  --artifacts-path /private/conserved-depth-optin -p:EgmConservedDepth=true
dotnet build "$project" -c Release --no-restore \
  --artifacts-path /private/conserved-depth-optin -p:EgmConservedDepth=true
dll=/private/conserved-depth-optin/bin/Egm.PaperFiniteDepthEvidence/release/Egm.PaperFiniteDepthEvidence.dll
dotnet "$dll" rehearse /path/to/quotes.jsonl QUOTE_PIN /path/to/depth.json DEPTH_PIN /path/to/plan.json PLAN_PIN
```

Use independently retained exact pins before outcomes. The two authored
profiles and the separately malformed final row are in
`fixtures/synthetic-conserved-depth-v1/`; their retained byte roles are
listed in `tests/conserved_depth_literal/manifest.tsv`. The assay consumes
only bounded matching file bytes. Plan controls are not fills. A fill must
use a genuine new effective Ready native quote at the exact actionable
Ask, with strict post-submit source/receipt, original order price limit,
inclusive receipt deadline and known positive pool. The control at a cut
runs after its matching opportunity. A pending native cancellation may
still receive a valid later fill; only native confirmation releases
remaining leaves. Expiry and EOF do not cancel or settle the book.

- Arm A: fills two at the first repeated price, then one while
  cancel-pending at the original deadline. Confirmation cancels the
  final leaf of that order. New native recovery does not create new
  depth. A delayed generation fills one at the next order's deadline;
  the separately valid pool one 100 ns tick later does not fill.
- Arm B: the first order completes and the same price pool retains
  three units. A different order in the same book consumes two more
  without replenishment. Replacing that generation discards one;
  changing price later discards two from a different generation.
  Duplicate/out-of-order rows do not advance the effective clock,
  activate a pending observation or reach native Apply.
- The complete report includes exact observed native JSONL, including its
  native terminal marker, plus per-generation accounting
  `issued = actual accepted + discarded + remaining`. Known zero is
  distinct from unavailable. The complete marker is not flatness.

Focused guards in `tests/conserved_depth_focus.py` compare both reports
with independently sealed physical rows and full native Apply ledgers,
and witness zero native Apply for malformed input even when the invalid
role is the last row and all outer pins appropriately match. This is
additional local proof, not a replacement for the ordinary offline
suite, deployment, or venue calibration.
