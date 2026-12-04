# Authored TEST outcome bars

The opt-in authored advisory displays **Target first**, **Stop first**
and **Timeout** on the same recorded TEST clock as the existing
Explorer, Paper and decision timeline. The fixture is fictional. It
does not call Jev or another model, estimate market odds, report
confidence, or change which native actions or orders occur.

The hard cap remains a separate native rule: 0% Block, 100% Pass,
or Not evaluated. In the fictional receipt, a genuine outcome 0%
is still a bar. A missing, unobserved, late, malformed, or mismatched
response has no outcome bars, even if the old authored forecast had
a vector on that same cut. No observed data or metadata is inferred
from a body received after the display cut.

The new modes accept **raw binary stdin only**, through physical EOF.
Supply the exact two native Hour/owner LF records, the exact native
Explorer LF record, then the checked-in
`fixtures/test-hour-authored-advisory-r1.jsonl` record, in that order.
The whole first three records and original exact fourth record are
pinned separately. There is no general provider input or receipt path.

`--native-paper-hour-authored-advisory KEY` accepts exactly
`paper:test`, `stock:aapl`, `stock:msft`, `crypto:btc-usd`, or
`crypto:eth-usd`. It audits the real forecast, binary rule and
combined Detail plan. `--gtk-paper-hour-authored-advisory` takes no
extra arguments and uses the existing Linux Wayland playback. The
legacy combined, timeline, and older roles remain unchanged.

In this same profile, the TEST chart alone shows diamonds for
verified recorded simulated fills in the visible 60-cut window.
A buy marks the exact Ask, a sell marks the Bid. The legend names
the last visible fill and its owner. A missing current quote does
not create a new marker or clear a still-visible earlier fill.
Fictional companion charts keep their prior output and never show
TEST trades. This is the existing renderer, not a separate mode.

Run the focused tests against isolated ordinary Release builds:

```
python -I -B tests/paper_hour_authored_advisory/verify.py NATIVE_DLL PRE_ADVISORY_DLL CANDIDATE_PREVIEW_DLL NEW_OUTPUT_DIR PRIOR_AUTHORED_DLL
```

The first baseline is the published combined Hour with decision
timeline before the authored advisory addition. The second is the
published authored advisory view without recorded fill markers. Tests cover 3,605 actual views
against the native cuts and an independent fixture interpretation,
the legacy no-fallback comparison, negative and EOF gates, and managed
pause/restart and future-data tests. The Windows GTK refusal is not
GTK rendering, Omarchy acceptance, an installation, or an elapsed hour.

