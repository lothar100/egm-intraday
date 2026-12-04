# Recorded Hour app-local Dark

The existing offline GTK command accepts exactly this optional suffix:
`--gtk-paper-hour-authored-advisory --appearance dark`. It still
requires the same four pinned LF-ended receipts through physical stdin EOF.
Omit the suffix to follow the current desktop appearance, as before. Headless
and other GUI commands do not accept it.

On supported Linux x64 GTK 3/Wayland, the process requests GTK's dark preference
and verifies the typed readback before it samples colors or opens any window.
GTK (and the configured theme) decides whether a dark variant is available.
The initial GTK window style diagnostic can say dark, light, or unknown and is
not a visual acceptance. Light/unknown style never uses the staged palette in
the explicit Dark path; a dark initial GTK style may use a matching staged dark
palette. No desktop-wide theme settings are changed and the choice is not saved.

On Windows, run:
```
python tests/paper_hour_app_dark_appearance/verify.py NATIVE_DLL BASELINE_PREVIEW_DLL CANDIDATE_PREVIEW_DLL FOURTH_LINE NEW_OUTPUT_DIR
```

The witness uses the actual Windows CLI for all five keys and exact prior
outputs, passes unsafe-input and fragmented EOF controls, uses managed callbacks
on the candidate assembly for startup and palette gating, and exercises the
exact linked GValue lifecycle against a managed fake. It intentionally does not
load native GTK, open a window, judge actual theme or compositor behavior,
exercise live data or trading, or change any OS setting.

