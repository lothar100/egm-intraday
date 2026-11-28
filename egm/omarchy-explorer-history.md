# Watch verified synthetic bid and ask in Explorer

This optional local demo puts a price history in the existing **Explorer** window, alongside the other three read-only windows. It uses the existing varied synthetic risk scenario and the prices accepted by the native quote gate. It is not the same-run forecast demonstration, which deliberately holds three decisions to the same quote. No prices are invented, and the existing demo, historical charts and portable capsule are unchanged.

Use a trusted checkout, installed .NET 10 runtime and Python 3.11+, and a matching completed trusted offline build. Retain the SHA-256 of its exact `demo-build.sha256` independently after the offline runner succeeds; the manifest itself is not a signature or a test attestation. The helper checks the captured executable bytes against this retained pin. Don't compute a replacement pin from build files whose identity is in question.

```sh
python3 ops/omarchy_explorer_history.py "$evidence" "$saved_build_manifest_sha"       # Native headless observation, no display.
python3 ops/omarchy_explorer_history.py "$evidence" "$saved_build_manifest_sha" --gtk # Only when you choose local GTK 3/Wayland windows.
```

Watch the Explorer label and chart. The blue solid series is the eligible bid; the orange dashed series is the eligible ask. The horizontal axis is **recorded receipt time within the physical prefix**, not market event time, engine speed or provider latency. A single eligible quote is centered. Equal receipt times share the same X coordinate. The window also identifies the source event and receipt times for the action-cut row. Broken segments are not connected. When the cut is a duplicate or sequence gap, the chart shows only earlier eligible history and explicitly says there is no current price at that cut.

The visible proof stops at exactly the last physical quote row used for the confirmed native paper action. This is action-scoped history, not a continuously updating market feed. Each prefix has its own scale and counts; neither later prices nor their effect on scale enter the current view. Two actions using the same cut do not move the chart. Completion, disconnect, or a snapshot without an exact matching proof clears the chart and price readout while retaining the baseline snapshot status.

The helper captures the three fixed local inputs and verifies three exact native outputs before opening the viewer: the finite snapshot pipe, the recorded quote receipt at the fixed 250 ms gate limit, and its recorded clock receipt. The viewer independently checks all proof files and binds the current display to the exact full native snapshot, including its action identity and digest. The headless command yields 17 genuine observation records only after the complete successful transcript verifies: the initial observation, 13 updates and three terminal/empty-attachment observations. The optional GTK presentation paces already-verified frames about 1.5 seconds apart. It is not an engine- or market-latency measurement; a slow display can miss an intermediate paint.

The guarded suite exercises the public command and real native pipe and GTK/Cairo callbacks with an ABI double. It does not establish what fits on an actual Omarchy display. There is no account, live trading, Jev inference, provider connection, deployment or device setup in this demo.
