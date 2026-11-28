# Recorded synthetic forecast evidence

The optional **Recorded Forecast (synthetic)** window shows how the existing probability receipt validator treated one authored request at its recorded as-of tick. It is a static, standalone view. It does not advance a clock, call a model, select a decision, join a hard-rule verdict, display a real-market estimate, or offer any controls. The regular paper windows, illustrative Jev decision playback, and paper rule panels are unchanged.

From this directory with the existing .NET 10 SDK, generate the **whole** canonical report (including its terminating newline):

```sh
dotnet run --project src/Egm.Replay -- probability-receipt-rehearsal \
  fixtures/synthetic-probability-receipts-v1.json > recorded-forecast.json
dotnet run --project src/Egm.Omarchy.Preview -- \
  --native-recorded-forecast-plan recorded-forecast.json equal-tops
```

Use a local Linux Wayland session with GTK 3 for the optional window:

```sh
dotnet run --project src/Egm.Omarchy.Preview -- \
  --gtk-recorded-forecast recorded-forecast.json equal-tops
```

The case ID is required, exact, and case sensitive. Try `equal-tops` to see 50%, 50%, and a genuine 0%. Try `late-at` to see a validated distribution withheld because it arrived at the deadline; try `future-hidden` to see no observed receipt or percentages at the selected cutoff. A displayed 0% belongs to an eligible recorded outcome; abstention shows an explanation and no bars. The labels describe competing hypothetical outcomes, not current odds or decisions. The horizon is 20 **fixture ticks** from receipt. Source age and request-to-receipt latency are separate historical fields.

The viewer accepts this one 6,636-byte artifact with SHA-256 `1960947e816e2ad8fe3db731d7da72405de44a74eb0c43f4e576c75b27df52fc`. That compiled-in report identity is different from the upstream fixture's snapshot hash. A caller-supplied pin, another rehearsal, a selected-case excerpt and reformatting are not supported. The viewer captures bounded bytes once, validates the pin before selection or display, and includes no raw response, payload digest, or future receipt metadata. A bad report or case fails without a plan or GTK initialization. A valid artifact cannot initialize GTK without an eligible local display environment.

The offline runner checks headless output for all 16 cases and exact arithmetic/selection/privacy. On Linux with a local `cc`, a separate test actually launches the opt-in GTK branch with a deliberately fake ABI. It checks Wayland backend ordering, values and absence of widgets on abstention, an activation that presents the already open role, a synthetic destroy callback, reproducibility in a new process, and absence of any timer. Runners without a compatible local compiler report the fake gate as skipped. It is not actual GTK, compositor, input, or visual acceptance. A later user-run Wayland check should verify the explanation and labels are legible and that the Views menu presents the same open window without duplicating it.
