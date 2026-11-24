# Preview the native client's read-only view models without a display

This page covers the headless mode of `Egm.Omarchy.Preview`. That mode starts no GTK window or network service. The optional local native mode is documented in the [GTK acceptance runbook](omarchy-native-projection.md). It references only the portable `Egm.Snapshot` library: the same strict snapshot codec, canonical content digest and stale/epoch/request cursor used by the engine tests. It has no dependency on the engine assembly, command capability, HTTP client, socket, account or display for headless runs. The earlier GTK source contributes the four independent role ideas; no transport, bearer/control token or journal was copied.

Use the standard Linux evidence runner: `bash tests/run_offline.sh`. It uses actual frame bytes from separately invoked synthetic engine rehearsal and engine resume, exercises the standalone preview, and leaves `reports/omarchy-trace.json` and `reports/omarchy-preview.json`. To replay the saved trace manually:

```sh
dotnet /path/to/Egm.Omarchy.Preview.dll /path/to/omarchy-trace.json
```

## Input and projections

The preview accepts one strict local JSON trace of at most 256 KiB: schemaVersion 1 and 1–64 events. Start with `{"kind":"attach","runId":"<selected-run-digest>"}`. A request takes a unique bounded ASCII `id`; a corresponding `deliver` takes the id plus `frameBase64`, canonical standard base64 of the actual snapshot JSON bytes. An `offline` event completes an issued request without bytes. `disconnect` marks the client disconnected. `openView` and `closeView` toggle one role's visibility only. They do not alter authority or other views.

Syntactically invalid traces, including invalid or noncanonical base64 and unknown request labels, fail with no report. Valid encoded but malformed/rehashed-invalid frame bytes are runtime read outcomes; the shared 2 KiB codec rejects a bad current frame without replacing valid last-known state. Valid late responses and failures cannot mutate the new generation. Tickets are locally issued ordering tokens for trusted callers, **not** authentication. No remote caller can submit anything to this executable.

Explorer displays run identity and input provenance. Paper displays held, reserved and potential units, cap, working order and completion. Detail displays the last validated paper action. Live is always unavailable and contains no order controls or market data. The three data views derive from one cursor, with stale last-known prominently identified; a previous run's stale values keep their own run ID and cannot be mistaken for new selection. A new epoch requires explicit reconnection, including when revision numbers go down. The status validatedSnapshot means validated from the local trace, not network freshness.

## Evidence and limits

Fresh-context Astra reviewed the minimal role model, stale prior-run isolation, shared frame extraction and malformed-path distinctions. The independent suite covers old/new callback order, equal snapshot retry, lower revision, offline, changed epoch, wrong run, invalid exposures with recomputed digest, and closed/reopened views. It checks most visible data against actual paper frames: the restored frame has two held units and two reserved during a pending cancellation. UTC and America/New_York produce identical output, SHA-256 `89ec58f9f114be8d11d908312c2849531d7ec8ffbff51052db1ffb21fa9f3be9`. All prior canonical report hashes are unchanged by extracting the shared library.

The cloud shell had neither DISPLAY nor WAYLAND_DISPLAY, and Hyprland/Xvfb executables were unavailable. No display or remote computer was opened. Real native window creation, Hyprland tiling, all-window closure and transport to a sustained Dot process remain separate acceptance trials. This did not establish always-on availability, hosting, deployment, persistence across tasks, live timing, provider access or real execution.
