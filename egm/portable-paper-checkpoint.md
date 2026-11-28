# Portable data-only synthetic paper checkpoint

This finite rehearsal exports data for one known synthetic paper cut and then resumes it in a fresh directory. Unlike the [same-workspace handoff](dot-host-rehearsal.md), the receiving process does not need the original checkout, fixture paths, or exporter process. It does need an installed .NET 10 runtime and a separately retained, matching trusted Release, provided outside the bundle. This is directory portability on the test machine, not an actual device transfer, cross-host guarantee, live service, or broker capability.

## Pack

From a trusted checkout and a verified offline Release, use the four complete build files already produced by `tests/run_offline.sh`:

```sh
release="$evidence/build/bin/Egm.Replay/release"
set -o pipefail
release_sha=$(cd "$release" && LC_ALL=C sha256sum \
  Egm.Replay.deps.json Egm.Replay.dll Egm.Replay.runtimeconfig.json Egm.Snapshot.dll | sha256sum | cut -d ' ' -f 1)
python3 ops/portable_paper_checkpoint.py pack "$bundle_path" "$release" "$release_sha" "$verified_source_sha"
```

Choose a new output file outside the checkout. Retain the command's `bundleSha256` and the already trusted `release_sha` independently of the data file. The source commit field is an operator declaration, not evidence of authorship or a build attestation. Do not create new expected pins from files whose integrity is in question.

The output contains the exact synthetic quote, scenario, risk-policy bytes and the original cut-4 receipt. It contains no executable, dynamic extraction path or model output. The canonical encoding is sorted-key ASCII JSON plus LF, fixed member order `quotes/scenario/policy/checkpoint`, canonical Base64 and independently known lengths and hashes. It is bounded to 16 KiB. The Release fingerprint hashes the ordinary SHA-256 lines (lowercase digest, two spaces, basename, LF) in the listed basename order. All four Release files are captured once, verified against the independent pin, and staged privately. The exporter fsyncs a same-directory pending file and creates the final name exclusively, never replacing an existing file. It reports a packed bundle only after directory sync. This is not a power-loss, latest-checkpoint or rollback guarantee.

### If publication reports an I/O failure

An error before the exclusive link creates no final name **from that attempt**; an independently existing file is never removed. A filesystem error during the exclusive link, or before directory sync is confirmed after the link, can leave a final name visible without a success receipt. The tool exits nonzero with no success output or bundle pin, and a structured stderr result `portableSyntheticCheckpointPublicationUncertain` names the failed stage. It does not unlink that final path or silently retry. Inspect it read-only. Never turn a digest computed from that uncertain file into an expected pin. If there is no independently verified prior identity for those exact bytes, pack again to a **new** pathname and retain that successful receipt; do not overwrite the uncertain file. Report this as possible publication, not verified durability. A killed process may leave a name without reporting its outcome at all.

A failure delivering stdout **after** synced publication is different: `portableSyntheticCheckpointCommittedReceiptDeliveryFailed` identifies the created local name and says local durability was confirmed, but delivery of a usable success receipt was not. A receiver may have seen only a prefix. Use only a complete canonical LF-terminated receipt from a successful process. Do not overwrite the existing destination or use a partial receipt as a pin. A read-only resume whose result cannot be delivered reports `portableSyntheticCheckpointResumeReceiptDeliveryFailed`; it does not create a new bundle or modify the existing one.

## Resume without the original source

Put the helper script in an unrelated directory, together with the data-only bundle and the trusted Release supplied separately. Use the retained expected pins:

```sh
python3 portable_paper_checkpoint.py resume "$transplanted_bundle" "$saved_bundle_sha" \
  "$separately_provided_release" "$saved_release_sha"
```

The helper checks both expected pins, then the fixed shape and exact contents, and uses the same captured bytes in a private temporary stage. No bundle path is supplied to filesystem extraction. It runs only the existing `engine-resume` using the original embedded receipt. It does not make a replacement checkpoint, consult original inputs, or modify the bundle or Release. The fixed new epoch is a fixture label, not an allocated service incarnation. No success output is emitted for a partial, modified, wrong-build or unexpected continuation.

The original and restored revision 4 both show two held and two reserved on working buy B after the accepted cancellation request. The first resumed action is the accepted fill F2 (three held, one reserved), not an inferred cancel. Revision 12 has the same independently known final paper risk digest. Those states are historical synthetic evidence, not actual holdings or authority to trade, revise caps or release real reservations.

The offline regression copies the exporter inputs under a temporary source root, checks injected pre-link file-sync and post-link directory-sync I/O errors and full/closed/partial stdout, races create-new, deletes that original root and its Release path, and starts a new import process in a separate directory with decoy inputs and only the copied bundle and independently provided Release. It traces exactly one real resume with the original receipt and privately staged inputs; it also proves omissions, reformatting, internally rehashed edited data and a changed Release cannot trigger a restore. No actual device, provider, host process or transfer is needed.
