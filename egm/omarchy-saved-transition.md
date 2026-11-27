# Open a saved paper restart in Omarchy

Open the committed record from an existing [persisted epoch-transition rehearsal](persisted-epoch-transition.md). The opener does not restart the engine, wait for a publisher, read pending files, or connect to anything. It shows the four independent, read-only Explorer, Paper, Detail, and Live unavailable windows. A valid saved record also produces the exact managed window plan without a Wayland session.

On Linux, use the private directory created by the persisted rehearsal, a trusted Preview release DLL, and the exact run, old and requested successor epochs, and independently verified predecessor snapshot digest already used for the rehearsal:

```sh
python3 ops/open_saved_transition.py plan "$private_dir" "$preview_dll" \
  "$run_id" "$old_epoch" "$successor_epoch" "$prior_snapshot_sha256"
```

For a future manual test on an eligible Linux Wayland session, replace `plan` with `gtk`. See the [Wayland runbook](omarchy-native-projection.md) for the separate visual/window-manager checks. There is no separate live mode, chart, or Jev projection in this opener. The existing preview modes and persisted CLI inspector remain unchanged.

The Linux launcher opens one owner-private, mode-0700 directory and its fixed `latest` entry, requiring a bounded owner-private regular file through a no-follow descriptor-relative open. It transfers those exact captured bytes once to the Preview build. It never trusts the flattened `inspect` JSON. The managed viewer verifies the whole canonical record before building any windows: the whole pinned predecessor at the incomplete revision-4 cut; exact old/restored state equality after changing only epoch; and a valid same-run successor projection meeting the restored revision and provenance watermark. Bad, missing, unsafe or unpinned input produces no plan and initializes no display.

The view always says **Historical only**. Prior-only means the requested successor epoch was not observed. **Open** means the saved revision does not mark the replay input complete; it need not represent an active process or an open paper position. **Complete** is the recorded replay-input flag, not an observed authority exit, a live connection, authentication, or a claim about the most recent revision anywhere. Nothing can place trades.

The synthetic test opens genuine saved revision 11 after a separately verified authority fault and revision 12 after a separately verified successful replay. Both have zero held and reserved units, no working order and the same last fill; only revision 12 shows **Complete**. It also opens the committed predecessor after a publisher was killed before replacement and proves that replacing the file name after capture cannot redirect this invocation. Offline acceptance verifies strict parity with the original reader, safe path handling, and the no-display guard. It does not test actual Omarchy rendering or window-manager interaction.
