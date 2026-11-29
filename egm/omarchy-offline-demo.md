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

The static launcher uses bounded local producer captures and leaves the
presenter's output and diagnostics on the original streams. Ctrl-C or
SIGTERM stops and reaps the direct child it launched before discarding
the staged files. The first signal determines exit status (130 or 143).
It does not signal other processes or an entire process group. There is
no time limit on keeping the GTK windows open. If output is stalled,
interruption does not wait for the reader; a refusal diagnostic may not
be delivered to a closed or blocked stderr.

The offline tests exercise both headless examples, unsuccessful preparation, and refusal to initialize GTK without an eligible Wayland environment. On Linux with a local C compiler, fake-ABI process tests verify native entry, the existing role's menu action, close/reopen and last-close behavior, exactly one local Jev timer, static receipt bars, and interruption that leaves unrelated processes untouched. The fakes do not establish real Omarchy graphics, device usage, tiling, or interaction. See the [Wayland runbook](omarchy-native-projection.md) for what to check in an actual local trial.

## Watch the same-run native advisory stream

Use the same trusted offline build directory. This is a separate opt-in demo, not the default mixed historical view. It needs a Linux host for its anonymous pipes.

```sh
python3 ops/omarchy_demo.py --paced-stream "$evidence"       # Headless: actual observed native updates, one JSON record per line.
python3 ops/omarchy_demo.py --paced-stream --gtk "$evidence" # Only when you want to open local Wayland/GTK 3 windows.
```

Watch **Detail**. The status and bars sit above the scrollable, read-only evidence so the long explanation does not push them down. The fixture shows **50%, 50%, and 0%** with a **0% Block**; then a late forecast receipt with no forecast bars and **100% Pass**; then **33.3333%, 33.3334%, and 33.3333%** with the rule **Not evaluated** and no rule bar. Completion or disconnect clears the bars. Live stays unavailable. These are authored forecast examples and fixed paper outcomes, not live Jev inference or market odds. `--withheld` does not apply; this stream already includes the late-receipt example.

The launcher captures and checks the four fixed local fixtures, then runs the real report and snapshot producers. It verifies both complete outputs, their framing and their shared published cursor identities **before** starting the native viewer. The captured native frames then travel through an owned anonymous pipe; you don't have to set up descriptors. In headless mode the actual native observer acknowledges each frame before the next one is sent. Output begins only after the complete observation verifies and the launcher has cleaned up its temporary files and children: the initial record, five updates, and the native end/empty-attachment records. Delivery to a stopped or interrupted reader can still leave a partial transcript and a nonzero exit; use only a complete transcript from a successful launcher exit. Headless mode does not contact a display.

GTK receives frames about 1.5 seconds apart. This is pacing of presentation after verification, not measured market, engine, or model latency; a slow or suspended display can still miss an intermediate paint. The windows can stay open after the sealed input ends, showing the stale read-only view. Close all four windows to exit, or rerun to play the example again. No replacement stream is provided by this command.

Use only your trusted checkout, local runtime and matching offline build directory. No build, restore, network, account, provider or real trading is needed or started. The guarded tests invoke the real launcher, managed processes and inherited pipes; their GTK ABI double exercises callbacks, not real Omarchy graphics or compositor behavior.

See [portable Omarchy handoff](portable-omarchy-demo.md) to open this same demo on a Linux computer with the runtime but without the checkout, SDK, or original offline evidence directory.

For the separate checkout-only demo with the chart and bars following **one** native paper run, see [joint Explorer and Detail](omarchy-joint-paper.md).
