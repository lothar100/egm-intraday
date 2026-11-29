# Watch one hour of synthetic paper trading on Omarchy

This is a single, local synthetic **TEST** session, not live market data,
real Jev inference, orders, or a simulation of returns you should expect.
The recording begins at 00:00 and includes 721 distinct receipt cuts,
ending at 01:00:00 inclusive. Quotes change every five seconds across
eight deliberately varied test regimes. The actual paper engine folds
that exact tape once. The view shows genuine simulator holds, working
orders, partial fills, cancellations and cap decisions from that fold.
The separate authored forecast is an illustration only. It never
submits or changes a simulated order.

Use a trusted checkout and a successfully completed matching offline
build. Keep the SHA-256 of `paper-hour-build.sha256` from the trusted
run separately, rather than generating a new pin to make unknown
evidence pass. This separate manifest covers the native evidence app,
its dependencies and the preview. The older narrow review/demo capsules,
their wire, and their launch commands have not changed and do not carry
the hour mode.

```sh
bash "$checkout/tests/run_offline.sh" "$evidence"
(umask 077; set -o noclobber; sha256sum "$evidence/paper-hour-build.sha256" | cut -d' ' -f1 > "$hour_pin")
python3 -B "$checkout/ops/omarchy_paper_hour.py" "$evidence" "$(cat "$hour_pin")" --gtk
```

Omit `--gtk` to verify all 721 cuts and the native terminal receipt without
a display. This checks the recording and build, not the duration of an
actual application run. None of the launch commands start network or
broker processes. Use a .NET 10 SDK for the build and a local .NET 10
runtime, Python 3.11+ and GTK3/Wayland for the window launcher.

Optionally add **EGM Paper Test Hour** to your application menu, without
touching an existing manual **EGM Paper Review** entry:

```sh
python3 -I -B "$checkout/ops/omarchy_paper_launcher.py" install --hour \
  --checkout "$checkout" --evidence "$evidence" --saved-pin "$hour_pin" --dotnet "$dotnet_root"
```

The chart, Paper state and Detail advance together. No manual next
button is needed. Use the **Playback** menu in any window to pause,
resume, or restart the one recording. On resume the current cut gets
a full five seconds again. Playback never skips or catches up after a
late UI tick. There are 720 advances, each after at least five real
unpaused elapsed seconds; host load or a pause can extend the session,
not shorten it. Restart clears to the first cut, not the next quote.
The final state stays open until you close the windows. A reopened view
shows the same selected cut as the remaining windows. This is local
playback of one preverified history, not an unattended cloud engine.

Explorer draws a bounded rolling bid/ask chart and leaves missing
quotes blank rather than connecting through a gap. Detail explains
native order outcomes above the independent authored percentages. A
working order, a reserved buy, an actual simulated fill, and a skipped
rule are not interchangeable. All source quotes, accepted fills and
forecast evidence are tied to a named instrument; the current mode
contains only TEST, not a symbol picker, favorites or trade history.

The guard exercises all 721 indices and the real GTK control path
against a controlled native ABI. Accelerated model checks are not an
uninterrupted one-hour visual run; do not treat them as that result.
