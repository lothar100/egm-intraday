# Carry both offline Omarchy demos in one capsule

The suite carries the read-only [Jev and hard-rule bars](omarchy-offline-demo.md#watch-the-same-run-native-advisory-stream) and [Explorer bid/ask chart](omarchy-explorer-history.md) from one tested build. There are two explicit modes, not two simultaneously running demos. Neither mode uses live prices, a model or broker, a service connection, or trading controls.

The recipient needs the separately trusted one-file Python helper, the capsule and the two independently retained hashes. On Linux it uses installed Python 3.11 or later, procfs and the .NET 10 **runtime**. No checkout, SDK, Git, original evidence directory, or build is needed to open it. The optional windows also require a local Wayland display and GTK 3. No installation, transfer, or launch on another device happens automatically.

## Package a previously tested build

Use a trusted clean checkout with the six tracked synthetic inputs and the trusted helpers. Choose a new local destination outside that checkout. Supply the independently expected Git commit, tree, and saved SHA-256 of the matching `demo-build.sha256` from a successful trusted offline run:

```sh
python3 ops/package_omarchy_suite.py "$tested_evidence" "$new_suite" \
  "$expected_commit" "$expected_tree" "$saved_tested_build_sha"
```

Identical inputs produce identical package bytes. The reported source commit and tree describe the clean checkout observed during export. The completion marker and build manifest are necessary checks, not signatures or proof that those binaries were compiled from that tree or passed the tests. The exporter does not run or build the demos. Use only independently retained identities from trusted evidence; verify the intended mode headless before treating a package as usable.

The distinct suite format has 14 fixed, ordered members: eight managed Release slots, including the two non-interchangeable Snapshot assemblies, and six synthetic fixtures, including just one copy of the shared quote tape. It contains no Python or native loader, installer, runtime, SDK, launch commands, provider data, credentials or private data. It uses the existing 3 MiB decoded and 5 MiB encoded bounds. The exporter prints the suite SHA-256 and exact build-manifest SHA-256 only in a successful receipt. Save both independently of the capsule. Create-only publication never overwrites; on an uncertain publication or receipt failure, the requested filename may already exist. Do not repin it from the file or overwrite it to retry.

## Open the received suite

Choose `omarchy_paced_stream.py` from a separately trusted version of the project. Do not run a helper obtained from an untrusted recipient or infer it from package fields.

```sh
python3 -I trusted-omarchy_paced_stream.py open-suite paced \
  "$received_suite" "$saved_suite_sha" "$saved_tested_build_sha"
python3 -I trusted-omarchy_paced_stream.py open-suite explorer \
  "$received_suite" "$saved_suite_sha" "$saved_tested_build_sha"
```

Use the desired explicit mode. Neither absence nor a typo selects a default. Both verify the entire suite, including the other demo's inputs, before any native process. Managed environment overlays are not loaded; the recipient's runtime, Python and native display environment still need to be trusted. The older [paced-only capsule](portable-omarchy-demo.md) still uses `open` and its original format. The two commands do not cross-open package kinds.

Headless is the default. `paced` emits nine verified native observation records; `explorer` emits 17. The Explorer chart uses only the current action's cut of the native quote tape and clears at completion or disconnect. Append `--gtk` only when you choose to view the four local read-only windows. Close all windows before switching modes. The frames are paced for presentation, not a latency measurement. A blocked or interrupted output consumer may receive part of an already validated transcript with a nonzero exit; use only a transcript from a successful exit.

Guarded tests relocate the suite and the standalone helper, remove the test origin, and launch both native demos with an SDK-free runtime layout and no Git command available. They compare independently fixed semantic transcripts and exercise the actual GTK/Cairo callback paths using ABI doubles. This does not establish rendering, fit, keyboard behavior or other acceptance on a real Omarchy device.
