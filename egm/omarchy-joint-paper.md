# Watch Explorer and Detail follow one verified paper cursor

The joint demo uses four independent native window roles and **one** finite
synthetic paper run. Explorer’s bid/ask chart and Detail’s authored forecast
bars and binary paper rule show the exact same native action, not two
examples aligned by symbol or time. Paper shows the native held and reserved
state; Live remains unavailable. This page describes the checkout route.
The [portable Joint capsule](portable-omarchy-joint.md) shows the same demo
with no checkout, build directory or .NET SDK needed to open it. The
existing paced-only capsule and two-demo suite do not change.

Use a trusted checkout, an installed .NET 10 runtime and Python 3.11+, and
a matching completed local offline build. Keep the tested
`demo-build.sha256` pin separately when the offline runner succeeds; a
manifest pin is not a signature or attestation.

```sh
python3 -B ops/omarchy_joint_paper.py "$evidence" "$saved_build_manifest_sha"
# Only when ready to open local GTK3/Wayland windows:
python3 -B ops/omarchy_joint_paper.py "$evidence" "$saved_build_manifest_sha" --gtk
```

Headless is the safe default and does not contact a display. It confirms
nine native observation rows, beginning unbound, following five exact
snapshot frames, then showing the end and empty replacement. Use a
complete transcript from a successful process. The helper captures and
verifies the four complete native outputs before opening a presenter,
keeps only its owned pipes and child processes, and releases them before
successful headless delivery. Interrupted stdout delivery can leave a
partial, already verified prefix and a nonzero exit.

| Native snapshot | Explorer | Detail |
| --- | --- | --- |
| Revision 1 | Line 2, one eligible quote, centered | Authored 50%, 50%, and a visible 0%; actual paper unit cap **0% Block** |
| Revision 2 | Line 3, two eligible observations | No forecast bars: the authored receipt reached its exclusive deadline. Actual paper unit cap **100% Pass**; the accepted buy is reserved, not filled. |
| Revision 3 | Line 7, the new eligible snapshot starts its own segment | Authored 33.3333%, 33.3334%, 33.3333%; an earlier working order prevents cap evaluation, so no rule bar. |
| Completion, disconnect or unbound cursor | No chart/current quote | No advisory or hard-rule percentages |

The old duplicate, conflict and snapshot-required rows break Explorer’s
surface between lines 3 and 7. Each plot’s points, clock rows and extents
come from its own physical prefix; later values do not affect earlier
geometry. The x-axis uses recorded receipt time, not provider time or
measured latency. Detail separately names the quote line and source/receipt
clocks and its authored forecast deadline.

The fixed native simulator generated the exact complete snapshot wire and
paper result. The preview checks the independent quote and clock receipts,
compiled raw-line SHA pins, exact quoted prices/ages, and the advisory
rows’ before/after frame identity against that same wire. A later quote
cannot retroactively refresh an earlier forecast; the authored subcuts
must fit before the next physical receipt. A genuine zero bar is distinct
from an unavailable percentage. The authored forecast never affects paper
execution. It is not actual Jev inference or market odds.

GTK paints both roles from the same captured current update, including
when a chart draw or menu reopen runs before the next timer tick. Closing
a view does not place an order or stop anything outside this local
presentation, and reopening never restores stale chart or bar state.
Frames are delivered about 1.5 seconds apart in GTK mode; this is pacing
after verification, not an active service or measured engine latency.
A slow or suspended display could skip a paint. Close all windows to exit.

The guarded tests run real native producers, inherited read pipes, and
GTK/Cairo callbacks through a test ABI double. They do not establish how
the actual windows fit on Omarchy, actual Wayland performance, a running
Dot engine, provider data, credentials, trading controls, or deployments.
