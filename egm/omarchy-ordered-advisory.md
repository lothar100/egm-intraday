# Compare why an offline synthetic paper buy did or did not reach the cap

This separate view shows one chosen case from the verified
[ordered-advisory comparison](synthetic-paper-ordered-entry.md).
It opens two independently movable, read-only windows: **Advisory required**
and **Rules only**. They are paired counterfactuals at the same recorded
cut, not consecutive market events. Nothing is connected to a model,
service, feed or trading control. The existing Joint demo is unchanged.

Use an existing completed offline test build. Headless output is the
default way to inspect the exact native plan; it does not initialize GTK:

```sh
evidence="$HOME/egm-ordered-entry-evidence"
bash tests/run_offline.sh "$evidence"
preview="$evidence/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
report="$evidence/reports/synthetic-paper-ordered-advisory.json"
dotnet "$preview" --native-ordered-advisory-plan "$report" equality
# Only if you choose to open local GTK 3/Wayland windows:
dotnet "$preview" --gtk-ordered-advisory "$report" equality
```

Choose an exact case ID each time. There is no implicit case, playback,
or automatic update. The presenter captures the known fixed fixture
report once and verifies its compiled size and SHA-256 before opening a
window. It will not accept a newly supplied checksum, a different report,
or a changed file, even outside the selected case. Reopening a paired
window from the Views menu uses the same captured evidence, not a
re-read of the pathname. Use a trusted local checkout/build directory.

| Case ID | Advisory required | Rules only |
| --- | --- | --- |
| `late-exact` | Receipt reached its deadline. No probabilities, no buy, no cap bar. | Native cap **100% Pass**. 4 reserved, not filled. |
| `low` | Authored 50% / 25% / 25%. Fixed score 0.75 below hurdle 1. No cap bar. | Native cap **100% Pass**. |
| `below-ppm` | 44.9999% / 5% / 50.0001%. Exact score 0.999993, not 1. No cap bar. | Native cap **100% Pass**. |
| `equality` | 45% / 5% / 50%. Exact score 1 reaches hurdle 1. Native cap **100% Pass**. | Native cap **100% Pass**. Both arms have 4 reserved and 0 held after the buy. |
| `too-large` | 60% / 20% / 20% and score 1.6. Actual native cap **0% Block** for 5 requested against cap 4. | Actual native cap **0% Block** as well. |
| `working` | Native rejects the new buy because order B is still working, before evaluating the cap. The pre-existing reservation of 2 is not a new buy. | Native rejects for the same working order. Neither arm displays a cap bar. |
| `age-over` | Receipt had validated, but the quote is stale at application. No authored percentage is shown. | Same stale quote veto, no cap bar. |
| `application-profile-expired` | Receipt had validated, but its fixture profile is no longer usable at application. No percentages are shown. | No advisory step, native cap **100% Pass**. |

A **0% Block** is a binary verdict from the actual native unit cap, not
an odds estimate. **Not evaluated** has an explanation and no bar. The
Rules-only window deliberately bypasses advisory; it does not show
missing forecast bars as zero. The Buy and After decision fields separate
reserve from fill. In `exit-no-forecast`, the later two-unit sell fill in
both arms is separate management, not a filled candidate buy. Other fixed
cases include `age-edge`, `drift-cancel`, `drift-rejected`,
`bad-reply`, `foreign-identity`, `incompatible-profile` and `halted`.

The offline suite verifies both native projections, actual GTK ABI
bar calls, absence of widgets when data are unusable or a rule was
not evaluated, and close/reopen from immutable same-case evidence.
The fixture does not establish real Omarchy layout or model behavior.
