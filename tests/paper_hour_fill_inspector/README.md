# Inspect a recorded TEST fill

In the combined authored-advisory GUI, **Inspect latest recorded fill**
appears on the TEST chart while an accepted simulated fill is visible.
It opens the existing Detail window and shows that historical fill, its
owner, and the order's verified history through the displayed cut. This
does not pause or advance playback. The selected order may differ from
the displayed book's current working order.

The same button clears the inspection without presenting Detail.
Switching to a companion chart, restarting, or letting the specific
selected fill leave the visible window also clears it. Nothing retargets
the selection to a more recent fill on its own. The chart and Paper
position, current decision stages, and authored probability bars are
unchanged. There is no provider or order control.

No new command, input fixture, or headless output field is added. To
check the exact unactivated/headless route, same-cut read-only actions,
and test-only managed rejection controls with ordinary Release builds:

```
python -I -B tests/paper_hour_fill_inspector/verify.py NATIVE_DLL BASE_FILL_PREVIEW_DLL CANDIDATE_PREVIEW_DLL NEW_OUTPUT_DIR
```

The baseline is the published fill-marker profile before the inspector.
The Windows verifier exercises the same managed selection operations
called by the GTK button and checks the GTK callback and reopen order
statically. It does not qualify visual rendering, actual focus or
keyboard behavior, an Omarchy install, or a live service.

