# Read-only GTK projection and local Wayland acceptance

The previous GTK prototype informed the independent top-level windows and Views menu. The current native path consumes the exact validated final model from the headless trace adapter. The same snapshot digest, last-known status, selected/displayed run split and synthetic paper values are used; it never obtains authoritative state from widget data. No account controls, live feed, HTTP, native chart, engine process or endpoint are started by this executable.

The optional native launcher starts four fresh top-level windows: Explorer, Paper, Detail and Live (unavailable). It intentionally ignores the **historical trace's visibility toggles** at launch. Each role has one initial independent window, no parent or hard-coded tiling. The Views menu can reopen a destroyed role or present an existing one. The last close is intended to quit the preview event loop only. No local or cloud engine is owned by the windows.

## Available checks without any display

The offline acceptance runner includes `--native-plan`, the deterministic headings and text supplied to GTK, plus `--gtk-probe`, which loads native libraries only to inspect symbols and never calls GTK initialization. The plan and its hash are reference evidence; the machine-specific symbol result is outside the stable report manifest. A machine can pass managed checks even without GTK installed. The current cloud had GTK 3, GDK 3 and GObject and all required symbols, but did not have a usable display/Hyprland. It did **not** run a compositor or open a window.

The native plan SHA-256 is `4910b9e15af29c569e435b611364c3e32fdc3cfbf0b92538de70d5d3989b3ece` on the reviewed synthetic trace. The plan shows 2 held, 2 reserved, cap 4 and a pending cancellation, with no control. Separate model cases visibly retain stale values under the old run, distinguish a newly selected run, and never invent numbers without a validated frame. Explicit `--gtk` cases without acceptable local Wayland inputs exit 3 before loading or initializing GTK. The reviewed native path calls GDK's Wayland-only backend restriction before GTK initialization; X11 alone, path-like Wayland socket names and arbitrary inherited Wayland descriptors do not qualify.

## Future visual check on Omarchy (user-run, local synthetic only)

No installation or connection is assumed. On the intended Linux Wayland session with GTK 3 and the existing .NET 10 SDK:

```sh
evidence="$HOME/egm-gtk-evidence"  # Choose a new directory outside the checkout.
bash tests/run_offline.sh "$evidence"
dll="$evidence/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
trace="$evidence/reports/omarchy-trace.json"
dotnet "$dll" --gtk-probe
dotnet "$dll" --native-plan "$trace"
dotnet "$dll" --gtk "$trace"  # Starts windows on your local session; does not start an engine.
```

The last command requires the local Wayland socket name in WAYLAND_DISPLAY, normally a bare name such as wayland-1, and the session's absolute XDG_RUNTIME_DIR. Verify that there are four separately movable/tileable windows with distinct titles, that the Paper exposure and stale badges are readable, and that Live has no trading action. Close Paper, reopen it from another window's Views menu, and invoke its menu entry again to ensure it does not duplicate the role. Test regular Hyprland keyboard/window placement and close all windows; only the preview process should exit. Record actual outcomes as pass, fail or blocked rather than extrapolating from the symbol probe. A real Dot connection and continuously updated native windows remain a later integration, not a property established by this static file preview.

Fresh-context Astra checked the ABI signatures, role lifetimes, delegates and pointer callbacks, and identified the need to enforce Wayland inside GDK rather than through environment propagation. Managed plan, symbol and early refusal checks are not visual/window-manager verification.
