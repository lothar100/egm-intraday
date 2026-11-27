# Record and verify frozen synthetic evaluation evidence

Use this packet to hand a local reviewer one exact synthetic input and its three existing reports: study, exit audit and matched comparison. The explicit choices are `frozen` (the original study) and `stress` (the original deadline/exit stress fixture). Neither accepts another input, provider, modeled strategy or protocol. This is a way to keep related evidence together, not evidence of profitability or a winner.

From a previously verified .NET 10 Release, select one case and a new private directory outside the checkout:

```sh
python3 ops/evaluation_packet.py record frozen "$release_dir" "$new_packet_dir" "$tested_source_sha"
```

The recorder stages exact fixture and Release bytes privately, runs the ordinary `strategy-study`, `strategy-exit-audit` and `strategy-matched-report` commands, and requires the existing byte lengths, digests and provenance to match for that case. It reserves the destination without overwriting anything and publishes `evaluation-manifest.json` after all four members. A failed preparation must not be treated as ready; if a partial directory exists, use a different destination. Save `evaluationManifestSha256` from the successful acknowledgment somewhere separate. Do not manufacture the expected digest from an untrusted packet.

Give the reviewer the resulting directory and the separately saved case and manifest digest. Verification uses Python only and works with a relocated directory:

```sh
python3 ops/evaluation_packet.py verify frozen "$packet_dir" "$saved_manifest_sha"
```

It checks the manifest digest before interpreting it, then verifies the known allowlist, exact lengths and contents for the chosen case. Re-pinning a modified or mixed-case set does not make it the original evidence. The verified output gives the three paired orientations for each split with both-resolved/total session counts and the unresolved IDs. It presents the existing complete differences as decimal strings only when the original report provided a value; `null` means there is no complete comparison. It stores no separate summary in the packet. Use `strategy-matched-report.json` for per-session anchors and `strategy-exit-audit.json` for the underlying quote-level explanations.

For the original frozen packet, each evaluation pair is **3/4 resolved**, with `eval-halt` unresolved and no complete evaluation difference. Its development split matched trailing bid versus fixed entry in **2/2** resolved windows with a complete difference of `0.00`. For the original stress packet each evaluation pair is **3/9 resolved**, also with no complete evaluation difference. The selected reopen-before and reopen-at stress windows resolve; reopen-after does not. These are fixture outcomes, not rankings or cross-case evidence for economic conclusions.

The declaration and recorded Release byte hashes are provenance, not source attestation. An independently kept digest detects mismatch; it does not authenticate whoever supplied it. This trusted local workflow is not an executable sandbox, a malicious-filesystem defense, or a durability guarantee across host crashes. It starts no provider, service, desktop or brokerage session. Run `bash tests/run_offline.sh` to exercise both packets and retain their verification summaries in the acceptance evidence.
