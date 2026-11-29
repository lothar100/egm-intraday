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

## Step through the recording at your own pace

Add `--review --gtk` to the same checkout command. All four windows now
share one **recorded, read-only** selection, not the current feed. Use
**Recorded review → Previous recorded cut / Next recorded cut** from any
window. The view starts at recorded revision 0, with no chart or bars.
It stays at each revision until you move it. On revision 4, completion
clears the chart and bars but leaves the recorded Paper holdings/reservation
visible; Previous revisits the exact earlier chart and evidence. There is no
wrap at either end. Reopening Detail or Explorer shows the current historical
selection, not the beginning or some later cursor.

Omit `--gtk` to get one JSON document with the five historical revisions and
their navigation boundaries. This is not the usual nine-observation
transport trace. Both paths still verify the whole finite native proof
before presentation; a late rejected proof cannot open a partial view.
Navigation only switches among in-memory cuts. It does not run the engine
again, send controls, refresh data, or use a playback timer. The same mode
is also available from a matching [portable Joint build](portable-omarchy-joint.md).

For an optional per-user application menu entry, see the [EGM Paper Review launcher](omarchy-paper-launcher.md).

## Read the decision before looking at the percentages

In the four-window recorded review, **What happened?** and **Why?** appear
at the top of Detail, above the separate authored forecast percentages.
On the first decision the simulator blocks the buy because it would
exceed the unit cap. On the next cut it reserves four units, but nothing
fills and holdings stay at zero. The authored forecast was late; it did
not cause either native decision. On the third decision an earlier
working order occupies the slot, so the cap was **not evaluated** and
has no percentage. The final snapshot is history, not a new order, fill
or cancellation.

Window chrome, labels, menus and percentage bars use the effective GTK
theme. Explorer now also reads the effective GTK foreground and named
background/accent colors for its own chart, including when it clears an
empty or undersized surface. It falls back to contrast-checked accessible
strokes if colors are missing, transparent, malformed or too close to the
background. The bid is still solid/filled, the ask still dashed/hollow,
and the archive marker is still a diamond. No desktop or GTK preference
is changed. Relaunch the preview after a theme change; no live theme
notification is needed or verified. This follows the GTK theme that your
Omarchy session provides, not every color in a custom Omarchy palette.

The review remains synthetic, local and read-only. The old headless
transcript, replay code and evidence contracts are unchanged. Automated
tests draw through the native GTK/Cairo call sites using controlled light,
dark and contrast-edge cases. Those checks are not a local compositor,
visual, accessibility or actual Omarchy re-test.

### Match the active Omarchy colors when they are available

On Omarchy v4.5, the visible preview additionally samples the staged
`~/.local/state/omarchy/current/theme/colors.toml` once at launch. It uses
that palette for the chart and for its own percentage bar trough and
fill. GTK still draws and themes the menus, labels, native text and window
chrome. This works with either the normal checkout launcher or a matching
portable capsule opened on the receiving system. The capsule contains no
theme file, and a headless run does not read the theme path.

EGM accepts a small, single-link regular file at that fixed path, without
following any linked components. It reads ordinary top-level declarations
only, including a declared light/dark mode and literal six-digit
`background`, `foreground` and `accent` colors, with optional literal
`orange` and `magenta`. Other ordinary single values and comments are
inert. Links, missing or partial required colors, duplicate palette keys,
parse errors or a reliable GTK mode disagreement leave the normal GTK
appearance unchanged. A palette also falls back when the foreground and
accent do not contrast sufficiently with the background. Strokes that
cannot be distinguished use contrast-checked alternatives. Labels and
line/marker shapes retain their meaning without color.

No CSS from the file is executed. EGM generates only fixed GTK styles with
the validated colors and attaches them to its own progress widgets, not
to your screen or system. It never writes the staged theme, changes a GTK
preference, runs theme scripts or forces dark mode. Relaunch after a theme
switch. Upstream references: [Omarchy v4.5 staging](https://github.com/omacom/omarchy/blob/v4.5.0/bin/omarchy-theme-set)
and tagged [Tokyo Night](https://github.com/omacom/omarchy/blob/v4.5.0/themes/tokyo-night/colors.toml),
[Catppuccin](https://github.com/omacom/omarchy/blob/v4.5.0/themes/catppuccin/colors.toml)
and [Flexoki Light](https://github.com/omacom/omarchy/blob/v4.5.0/themes/flexoki-light/colors.toml).
The cloud checks cover the actual native chart paint calls, GTK CSS parser
when present, widget-local attachment and unchanged percentages. They do
not verify displayed native bar pixels or your compositor.
