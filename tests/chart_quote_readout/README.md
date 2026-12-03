# Recorded Chart quote readout

The offline Hour Chart window now explains the selected chart's recorded spread
(ask minus bid) and signed bid change from the immediately preceding five-second
cut. A missing/stale current quote shows both as unavailable; a first or
post-gap quote shows its spread but no change. An unchanged adjacent bid shows
`0.00`. Neither number is a return, profit, forecast, or live/executable quote.

To compare a candidate with its untouched baseline, build ordinary Release
`Egm.Omarchy.Preview` for each in separate artifact roots. Build
`Egm.PaperOrderTelemetryEvidence` in one root (the native evidence producer is
unchanged). Then run the focused test with the three DLLs and an unused directory
outside the checkout:

```
python tests/chart_quote_readout/verify.py NATIVE_DLL BASELINE_PREVIEW_DLL CANDIDATE_PREVIEW_DLL NEW_EVIDENCE_DIR
```

Requires Python 3.11+ and the checkout's .NET 10 SDK. The witness build uses
empty NuGet/audit feeds. The test generates and checks both native receipt pins,
calls the real Hour `View` and the real symbol-selection and clock transitions,
compares the other windows, plot geometry and fill recency against the baseline,
then checks readings against a separate decimal calculation from the raw quotes.

Linux x64 uses the normal `Capture` entry points. On other test hosts the witness
requires those production entry points to refuse and hydrates the pinned
receipts only in the isolated test process. This projection test does not
qualify a GTK/Wayland launch, a one-hour wall-clock run, or a release package.
