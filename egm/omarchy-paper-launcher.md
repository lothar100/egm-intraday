# Optionally add EGM Paper Review to your Omarchy launcher

You can keep using the [manual Joint command](omarchy-joint-paper.md). This optional installer adds **EGM Paper Review** to your user's desktop application menu. It runs the same read-only `--review --gtk` preview with the four separate windows. It does not build, install dependencies, change desktop settings, connect a service or account, run a live model, use the network or start at login.

Choose a trusted checkout, a completed matching offline evidence directory, a separately retained build-manifest digest file and the installed .NET 10 runtime's directory. Supply **absolute, canonical** paths; spaces are supported. The runtime path must not contain a colon, and its executable must be an ordinary executable named `dotnet`. The plain text pin file must contain one lowercase 64-digit SHA-256 and a final newline, with no filename or other text. Save that pin once from your **trusted successful offline run**, outside the evidence directory. Do not create a new expected hash just to make an unknown or modified artifact open.

After a successful guarded run you can retain the manifest digest in an unused trusted location, for example:

```sh
(umask 077; set -o noclobber; sha256sum "$evidence/demo-build.sha256" | cut -d' ' -f1 > "$saved_pin")
```

The offline build uses the [pinned .NET 10 SDK family](../global.json). If another SDK (including .NET 11) is first on PATH, explicitly select your .NET 10 SDK for the offline build, or consult its SDK inventory from a temporary working directory **outside** this checkout so `global.json` cannot influence SDK selection. The desktop launcher does not use the SDK, change PATH system-wide, alter SDK resolution or work around native startup policy. It runs the chosen runtime directly through a private PATH and hands the existing presenter the absolute evidence path and independently recorded pin.

The offline runner checks the selected host's physical .NET 10 inventory
before it creates any evidence directory, runs the SDK, or starts a
build. A PATH symlink that resolves to the real `dotnet` executable
is fine. Its `host/fxr` and `shared/Microsoft.NETCore.App` directories
must each contain exactly one physical 10.x version with ordinary,
non-symlinked payload files. This requirement is on the selected
runtime root, not all the SDKs installed on your system.

If the runner reports **Offline .NET preflight refused**, pick a
known physical .NET 10 SDK installation, such as a user-owned
materialized copy. Select it just for this run, not system-wide:

```sh
PATH="$dotnet_root:$PATH" bash tests/run_offline.sh
```

Here `dotnet_root` is the absolute directory containing that SDK's
real `dotnet` executable. A correct version string alone does not
make a shim or symlinked runtime payload eligible. The later native
checks still reread and verify the actual inventory. This change
does not require changing a working setup or published launcher.

## Install without sudo

```sh
python3 -I -B "$checkout/ops/omarchy_paper_launcher.py" install \
  --checkout "$checkout" \
  --evidence "$evidence" \
  --saved-pin "$saved_pin" \
  --dotnet "$dotnet_root"
```

The installer creates a private `egm-paper-review/launch.json` in `XDG_CONFIG_HOME` (default `~/.config`) and `applications/egm-paper-review.desktop` in `XDG_DATA_HOME` (default `~/.local/share`). Repeating the exact installation is harmless. It won't overwrite a different config or entry. XDG directory paths and ancestors may not be symlinks, and the installer refuses a changed destination rather than following it. To change paths, move your existing entry and config aside yourself, then repeat the command. To remove the setup, remove only those two files. An interrupted installation can leave one matching file; rerun with the same inputs to finish. Keep the checkout at the path you selected because the desktop entry refers to its launcher.

Open **EGM Paper Review** from the normal Omarchy application menu, within the native Wayland session. Launching checks the current user-owned runtime directory and display socket, retains that session's Wayland display, basic HOME and locale, and an explicitly configured, validated user-owned `XDG_CONFIG_HOME`. Normal GTK system theme discovery remains available; ambient loader, GTK theme/module, Python and .NET overrides are not forwarded. It never falls back to X11 or bypasses sandbox or compositor errors. The launcher checks the exact completed offline suite transcript and saved pin again before spawning the existing presenter, which still verifies its captured build and all native fixture proofs before GTK initialization. For manual review, the current complete suite or an exactly recognized prior published manual suite is accepted. The separate [test-hour launcher](omarchy-paper-hour.md) requires the current complete suite and its own build pin. For unrelated or incomplete evidence, run the trusted guard again and retain its new manifest pin.

If nothing opens, look in `${XDG_STATE_HOME:-$HOME/.local/state}/egm-paper-review/` for the latest `launch-*.log`. Each attempt has its own user-only mode-0600 log with the native diagnostic and exit status. A launch refused before the native presenter runs reports exit 2 and describes the missing or invalid Wayland session or input, when the log directory is available. Nothing is sent off the machine. An `Operation not permitted` error is preserved, not retried with weaker restrictions. Close all four windows to exit. The launcher doesn't validate your compositor's tiling, navigation, reopen behavior or real data permissions. The cloud guard checks the actual desktop-entry parser when installed and the existing verified native proof path; it does not open windows on your machine.
