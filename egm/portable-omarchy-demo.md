# Carry the offline Omarchy demo without rebuilding it

This handoff carries the exact managed Replay and Preview files and four fixed synthetic inputs for the [paced same-run demo](omarchy-offline-demo.md#watch-the-same-run-native-advisory-stream). The receiver needs only the separately trusted one-file Python helper and the capsule, with their expected identity established before use. It needs a trusted local Linux installation with procfs, Python 3.11 or newer and the .NET 10 **runtime**, not the SDK or Git. The optional GUI also needs local Wayland and GTK 3. No computer, runtime, display, or account is set up by this tool.

## Prepare a capsule from already tested bytes

In a trusted, clean source checkout, choose a new file outside the checkout. Supply the independently expected local source commit and tree, plus the exact SHA-256 of the tested runner's `demo-build.sha256` that you retained after a successful trusted offline run. The marker and manifest are necessary format checks; the manifest is written before the suite finishes and is not by itself test evidence. Do not derive a replacement pin from files whose identity is in doubt.

```sh
python3 ops/package_omarchy_demo.py "$tested_evidence" "$new_capsule" \
  "$expected_commit" "$expected_tree" "$saved_tested_build_sha"
```

The tool checks the clean origin checkout identity, allowed Release inventories, independently pinned eight build files and four fixed fixture inputs. The origin commit and tree record what was observed at export; they do not attest that those binaries were compiled from that tree. It doesn't invoke the engine, build or restore anything. Given exactly the same verified inputs and origin identity, two exports produce identical bytes. That is reproducible **packaging**, not an independent reproducible compiler or cross-platform build.

The canonical file is bounded uncompressed ASCII JSON with fixed records and strict Base64. It includes managed DLLs and their runtime/dependency manifests, not a .NET runtime, SDK, native apphost, Python source, commands, loaders, executable paths or private data. The build records distinguish the two same-named Snapshot DLLs. This is not a signed installer or a self-contained application.

A successful process prints one receipt with the capsule hash and tested build-manifest hash. Keep both values independently of the received file. Publication uses a temporary file in the destination directory and a create-new link; existing files and symlinks are never overwritten. If publication or delivery of its receipt fails, the destination might still exist. Do not infer success from its presence, overwrite it, or read a new pin from it. Where necessary, use a new path and retain the complete receipt from a successful export.

## Open the handoff without the checkout

Choose the helper `ops/omarchy_paced_stream.py` from a separately trusted version of the project and retain that origin independently. Do not obtain the executable helper or either expected hash from the capsule. Transfer the capsule through your approved route and use the **already retained** values for the package and its build manifest. No transfer, publication, installation, or launch on another computer happens automatically.

```sh
python3 -I trusted-omarchy_paced_stream.py open "$received_capsule" \
  "$saved_capsule_sha" "$saved_tested_build_sha"
# Only when you choose to open local windows:
python3 -I trusted-omarchy_paced_stream.py open "$received_capsule" \
  "$saved_capsule_sha" "$saved_tested_build_sha" --gtk
```

The receiver captures the regular file once, verifies the complete capsule pin, every fixed member, the separate build-manifest pin, and the fixed fixture pins before starting any child. Managed startup hooks and dependency overrides from the caller’s environment are not used. The selected host runtime and Wayland/native-library environment still need to be trusted. It runs only the existing exact synthetic report and snapshot producers and the native read-only preview. The headless default emits the same nine native observation records as the checkout-based launcher. Temporary files and owned children are cleaned up before output; delivery to a stopped or interrupted consumer can still leave a partial transcript and a nonzero exit. Use only a complete transcript from a successful exit.

The guarded tests run the real .NET assemblies from a relocated runtime-only layout after removing the origin test checkout and its copied Release. They use native GTK callbacks via an ABI double, not actual Nightbase display, compositor, keyboard, or live-trading acceptance. The demo is local, paper-only, and synthetic; it doesn't call Jev, a provider, a broker or an account.
