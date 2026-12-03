# Recorded Hour charts alongside the TEST paper scoreboard

Use this opt-in fixture to browse five fictional stock/crypto charts while
the separate Paper window continues to show Momentum Watch and Range
Guard results for the same TEST cut. The chart choice never changes the
paper book, actions, forecast, or simulated fills. Favorites last only
for the current window session. No feeds or account are read.

The new Preview inputs are binary stdin only. Supply the original two LF
records emitted by `capture-synthetic-paper-hour-owners` and then the one
LF record emitted by `capture-synthetic-symbol-explorer`, in that order.
They have a shared fixture origin and cut grid, but the four companion
tracks are chart-only. The mode verifies exact fixture bytes through EOF
before opening or emitting anything. It does not authenticate a process.

For maintainers, the headless mode
`--native-paper-hour-explorer-strategy-results KEY` accepts exactly
`paper:test`, `stock:aapl`, `stock:msft`, `crypto:btc-usd`, or
`crypto:eth-usd`. It emits 721 JSONL rows. The argument-free
`--gtk-paper-hour-explorer-strategy-results` mode starts at TEST and uses
the existing Linux Wayland playback and Explorer controls. The legacy
pair, Explorer and file modes remain unchanged. No launcher is added.

With isolated ordinary Release builds, run the focused acceptance:

```
python -I -B tests/paper_hour_explorer_strategy_results/verify.py NATIVE_DLL BASELINE_PREVIEW_DLL CANDIDATE_PREVIEW_DLL NEW_OUTPUT_DIR
```

Use a new output directory outside the checkout. The check compares the
real preview across all five charts, exact native plot points and the
independent TEST FIFO oracle, verifies both native producers twice, and
tests the bounded EOF gates. The witness checks search, session favorites,
recent fill gating and clock transitions in the managed models. On Windows
it also verifies that the new graphical invocation refuses before GTK
initialization; the legacy Explorer baseline is admitted only in the
test witness using pinned receipt hydration. This is not a visual check,
an installation, an elapsed hour or a live quote.

