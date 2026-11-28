# One-command Omarchy synthetic demo

The demo is a local, read-only presentation of independent synthetic examples. It does not use Jev, a broker, a market feed, a Dot connection, a model endpoint, or any trading controls. It does not start a listening or persistent engine. Use the default headless command first.

From a trusted checkout, prepare the existing offline build and evidence once with the local .NET 10 SDK and Python 3.11 or later:

```sh
evidence="$HOME/egm-offline-demo-evidence"   # New path.
bash tests/run_offline.sh "$evidence"
python3 ops/omarchy_demo.py "$evidence"   # Deterministic plan on stdout; no display.
```

For an explicit local Omarchy/Wayland trial, only when you want windows:

```sh
python3 ops/omarchy_demo.py --gtk "$evidence"
python3 ops/omarchy_demo.py --gtk --withheld "$evidence"   # Optional late-receipt variant.
```

Close the first demo before launching the variant. `--withheld` also works with the default headless plan. It selects a fixed authored example, not a new observation, timestamp, report or strategy. The default forecast shows 50%, 50%, and a real 0% on the third outcome. The withheld view explains why a receipt at the deadline shows no bars. It still shows its own historical observed clock, not a current reading.

The windows keep their meanings separate:

- **Explorer, Paper and Detail** display selected historical fixture revision 4, not the latest observation, current state or an open connection. The entire finite snapshot stream must have completed at revision 12 before the selected observation can be shown.
- **Live** is explicitly unavailable.
- **Jev (synthetic)** plays an authored option-weight and demo-rule sequence. In a separate section, two completed paper-simulator receipts supply binary 0% Block and 100% Pass outcomes. An earlier gate can leave a rule not evaluated, with no visible percentage. Those recorded rows do not advance with the local Jev playback.
- **Recorded Forecast (synthetic)** shows the separately validated forecast receipt example. Its fixture ticks, case and bars are independent of Jev's illustrative timeline and paper's run.

The launcher never builds or restores. It validates the eight build files against the identity manifest from that trusted offline runner directory, copies the same captured bytes into a private temporary directory, and runs four finite producers from frozen repo fixtures. All four exact outputs must verify before the presenter process starts. The presenter validates the captured inputs and constructs one GTK window plan before display initialization; this is not an OS-level atomic rendering guarantee. The manifest detects substitution relative to the saved evidence, not executable authenticity. Do not use evidence or a checkout from an untrusted source.

The offline tests exercise both headless examples, unsuccessful preparation, and refusal to initialize GTK without an eligible Wayland environment. On Linux with a local C compiler, fake-ABI process tests verify native entry, the existing role's menu action, close/reopen and last-close behavior, exactly one local Jev timer, static receipt bars, and interruption that leaves unrelated processes untouched. The fakes do not establish real Omarchy graphics, device usage, tiling, or interaction. See the [Wayland runbook](omarchy-native-projection.md) for what to check in an actual local trial.
