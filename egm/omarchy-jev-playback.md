# Synthetic Jev decisions and hard-rule bars

The existing four-window, read-only paper preview is unchanged by default. To add the independent **Jev (synthetic)** window to a verified local trace on an eligible Linux Wayland session, use:

```sh
dotnet "$preview_dll" --gtk "$local_trace" --synthetic-jev
```

Use `--native-jev-playback-plan "$local_trace"` for deterministic headless evidence and `--gtk-jev-probe` for a symbol-only check. Without an eligible display, the GTK command stops before initialization. Use the existing [native Wayland acceptance runbook](omarchy-native-projection.md) for a future actual device test.

The fifth role shows a closed embedded sequence of illustrative decisions. A monotonic local playback step changes at most one event every 800 ms and does not catch up after a delayed callback. There are no weights or rule verdict before the first event. Each event records an example UTC timestamp and sequence. Both the timed updates and the hard rules are simulated locally; there is no Jev or OpenRouter request. A final event stays for at least one whole tick, then the window explicitly labels all values last recorded, historical, with no current rule verdict. Closing and reopening Jev in the Views menu selects the latest playback step, not a reset of that sequence or any paper data.

**Synthetic option weights** are percentages allocated across Wait, Propose exit and Observe. They are not probabilities of success, confidence, profit, market odds or permission to trade. The uniquely highest-weight option is the proposal even when blocked; a tie selects nothing and never falls back to a lower-weight option.

**Demo hard rules** are a separate binary section. The two independent example checks are an inclusive receipt deadline and an example size cap. A rule shows 100% Pass or 0% Block with its own reason; a tied or missing proposal is Not evaluated with no number or visible fill. Both checks are recorded for a unique proposal even when the other blocks. Overall is Blocked if any rule blocks, Passed demo checks if both pass, and Not evaluated otherwise. The rule rows are fixture examples, not a copy of paper-engine risk rules, and their percentages do not mix with the option weights. Nothing is executed. No connection or trading controls are exposed.

The offline suite checks the exact managed windows and bar render inputs used by GTK, including mixed blocked/pass, all pass, the inclusive boundary, tie/no data, delayed and backwards timestamps, and historical EOF. It verifies the ordinary four-window hash and all new native symbols without opening a display. Native rendering, actual window movement and Omarchy interaction are not claimed.

To show an actual completed paper-simulator cap verdict alongside these illustrative demo checks, use the separate [recorded paper unit-cap receipts](omarchy-recorded-paper-rule.md). Those rows are historical and do not advance with the synthetic Jev timeline.
