# Rebuild the optional paper checkpoint Release in a fresh checkout

The ordinary offline runner and its prior Release pins are unchanged. This opt-in profile rebuilds the four Replay files that the existing [portable paper checkpoint](portable-paper-checkpoint.md) requires. It aims for the **same bytes on this pinned local profile**, not version-string compatibility. A data-only checkpoint from one installation can be resumed with an independent rebuild only if that rebuild matches the original independently retained Release SHA-256. An ordinary Release, a different compile profile, or a recomputed pin from a changed file is not a substitute.

This is synthetic paper replay, not deployment, actual host transfer, P&L, live state, software attestation, a malicious-filesystem defense or a cross-platform / cross-SDK promise. No model, broker, package download, credentials or endpoint is required.

## 1. Inventory an already trusted local toolchain

The opt-in profile uses Linux x86-64/glibc, Python 3.11+, local Git at `/usr/bin/git`, and a separately installed .NET SDK **10.0.403** with runtime **10.0.14**. Select that installation directory explicitly, not a downloader, project helper, or a directory you do not already trust. It must have one SDK and one relevant runtime/hostfxr version for this profile.

```sh
python3 ops/reproducible_paper_release.py inventory "$trusted_dotnet_root" > "$new_inventory_file"
```

Retain the inventory's `toolchainSha256` through a channel independent of later Release files and the checkpoint. It is SHA-256 over the canonical, path-relative inventory including platform/libc and sorted member digests, lengths and executable bits. The inventory covers actual host/runtime, compiler, SDK tasks, workload metadata, and framework and host packs, not just a version label. It does not execute the SDK or attest who supplied it. A different installation has to match the same previously trusted pin. Never turn an untrusted toolchain's newly computed digest into an expected pin.

## 2. Build verified Git inputs independently

Supply the already verified full commit and tree IDs. Use an ordinary clean local checkout of that commit, with no ignored artifacts or worktree edits. Run the command in each independent source/build root. The destination parent must exist outside that checkout and SDK; choose a **new** directory. Compiler-path roots may contain spaces, but not the property delimiters used below.

```sh
python3 ops/reproducible_paper_release.py build "$checkout" "$expected_commit" "$expected_tree" \
  "$trusted_dotnet_root" "$saved_toolchain_sha" "$new_release_dir"
(cd "$new_release_dir" && sha256sum -c release.sha256)
```

The builder verifies real local Git HEAD/tree and captures exact regular committed Replay and Snapshot source/project blobs plus `global.json`. It rejects sparse or hidden index flags and accepts only the profile’s fixed package-free SDK and two project-file recipes; a recipe change needs a new reviewed profile. It builds from those captured bytes under a private staging root with separate empty caches and NuGet feed. Source, generated object and binary paths map to distinct canonical compiler roots. The build uses exact compiler/task/pack and runtime identities, explicit source revision, no ambient parent build properties or Git discovery, and no shared compilation. Both restore and build disable auto-response files, including ancestor `Directory.Build.rsp`; they also suppress ambient `Directory.Build.props`, `Directory.Build.targets`, and `Directory.Packages.props` imports. Roslyn's automatic ancestor `.editorconfig` and `.globalconfig` discovery is disabled, while SDK-generated analysis config is still used. It verifies the absolute selected local SDK and runtime and checks the toolchain pin again after the build.

The four files and `release.sha256` are a local artifact; trusted provenance is not inferred from the directory name or the manifest. A successful command emits a complete local manifest as one LF-terminated JSON object. An incomplete private destination after an I/O failure is not a successful release; do not overwrite it or invent a pin. The `releaseSha256` value is the existing checkpoint protocol's SHA-256 of the four standard checksum lines in fixed basename order, not the digest of the JSON manifest.

## 3. Cross the evidence boundary with data only

On the origin, use the existing pack command with the verified Release. Retain the original Release and bundle pins independently. On the receiver, rebuild from the same trusted exact commit and toolchain in a fresh checkout; use the same original pins, not a value you derive to make the receiver pass.

```sh
python3 ops/portable_paper_checkpoint.py pack "$new_bundle" "$origin_release" "$saved_origin_release_sha" "$expected_commit"
python3 portable_paper_checkpoint.py resume "$received_data_bundle" "$saved_bundle_sha" \
  "$independent_receiver_release" "$saved_origin_release_sha"
```

The checkpoint contains no runtime or executable. The receiver needs the separate known helper and the matching rebuilt Release, not the original source, fixture paths or exporter. This optional proof independently checks two real clean local clones of the same fixture Git input, discards the origin before building the receiver, and removes the receiver's checkout before executing the existing resume command. It transports only the data bundle; the original pins are retained separately. In the actual test, the exact pinned cut restores two held and two reserved synthetic units, the next native action is fill F2, and the final paper risk report has its established digest at revision 12. An unrelated ancestor response file cannot change B's optimization or the independent Release pin. The test also verifies a malformed response is suppressed during both restore and build and that ambient analyzer rules cannot break or change the rebuild. Changes to the fixed compiler, source identity, artifact bytes or profile fail rather than publishing recovered state.

To rerun only that proof:

```sh
python3 tests/support/reproducible_paper_release_proof.py "$trusted_dotnet_root"
```

It can also reject a separately built ordinary Release when given `--ordinary-release "$ordinary_release"`. This proof exercises each regenerated build through the existing portable checkpoint commands. It **does not** claim that the entire ordinary offline suite ran on regenerated bytes. The normal suite applies to the normal build as before.
