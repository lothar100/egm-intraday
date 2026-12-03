# TEST Hour decision timeline

The combined Hour Detail view now shows the five recorded stages at the
current cut: **Quote → Admission → Unit cap → Order action → Fill**. An
idle cut never carries the previous owner or action. Only an actual
native cap evaluation displays a binary 0% or 100%; **Not evaluated**
is distinct. Cancellation requested and cancellation confirmed are
separate, and a fill is shown only when the native paper run accepted
that precise fill. Prices are synthetic quote units, not live quotes.

This is the same synthetic recording displayed by the combined Explorer
and TEST scoreboard. Chart selection does not affect the decision
timeline. The probabilities shown separately are still authored, and
neither they nor the timeline influence any orders.

With ordinary Release builds and the exact same three LF-terminated
native receipts, append `--decision-timeline` after the existing exact
catalog key to the headless Explorer strategy-results command. This
audits the actual Detail summary and technical body. Without the flag,
the output is unchanged. The existing argument-free GTK command and
its Linux Wayland requirements are unchanged.

```
python -I -B tests/paper_hour_decision_timeline/verify.py NATIVE_DLL BASELINE_PREVIEW_DLL CANDIDATE_PREVIEW_DLL NEW_OUTPUT_DIR
```

The baseline must be the published combined Explorer/scoreboard build
without this timeline. This runner compares every cut for all five
symbols against the pinned raw native evidence and compares the old
unsuffixed output byte for byte. The separate combined Explorer witness
also checks pause, restart, no lookahead, and whole-window parity
apart from this intentional Detail suffix. It uses the pre-combined,
paired-scoreboard baseline as before. These are Windows headless and
managed check results, not visual GTK acceptance or an elapsed hour.

