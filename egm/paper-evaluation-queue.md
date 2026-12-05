# Plan and run a bounded local paper evaluation

The queue runs one finite, explicitly ordered set of existing [sealed synthetic cohorts](strategy-batch.md). It does not generate candidates, manage active paper strategies, make orders, or schedule future work. It runs the same historical fixture evaluator as the single-cohort command, not a new scorer. Outputs are not proof of profitability, prospective results, phase completion, or a production traffic limit. The [active synthetic paper roster](paper-active-roster.md) instead limits admission of actual finite native paper runs.

## Create and pin a plan

Under one trusted local input root, place the manifest and the sealed cohort files. References are relative files (e.g. `slow/batch-seal.json`); no symlinks, parent traversal or special files. Keep the exact seal digests returned by the original seal command and the SHA-256 of the exact trusted manifest separately. Example manifest (replace both SHA placeholders):

```json
{
  "schemaVersion": 1,
  "maxParallelCohorts": 2,
  "maxReservedVersions": 3,
  "maxWaitingCohorts": 2,
  "cohorts": [
    {"id": "baseline", "sealFile": "baseline/batch-seal.json", "sealSha256": "<saved baseline digest>"},
    {"id": "alternative", "sealFile": "alternative/batch-seal.json", "sealSha256": "<saved alternative digest>"}
  ]
}
```

```sh
python3 ops/paper_evaluation_queue.py plan "$inputs" manifest.json "$saved_input_sha"
python3 ops/paper_evaluation_queue.py run "$inputs" manifest.json "$saved_input_sha" \
  "$trusted_release_dir" "$trusted_absolute_dotnet_executable" "$new_output"
python3 ops/paper_evaluation_queue.py verify "$new_output" "$saved_input_sha" "$saved_receipt_sha"
```

`plan` needs Python 3.11+ on Linux; it opens no Release or evaluator and returns the frozen admission decisions. `run` also needs the trusted absolute path of a regular local .NET host and the exact Release directory previously bound into the admitted seals. If the installed `dotnet` command is a symlink, provide its known actual executable path. The host itself is a trusted user selection, not authenticated by this tool. The only children are local runs of the fixed selector CLI with the previously captured Release and fixtures. No process inherits arbitrary environment settings from the caller.

## What admission counts

- Every physical row is validated before any evaluator starts, including duplicates, rejected or skipped cohorts, and deferred cohorts. The input supports at most 24 rows and 24 KiB. Explicit caps are parallel cohort processes (1–4), reserved evaluate-intended versions (1–16), and waiting cohorts (0–16). These are per invocation, not a machine-wide work or candidate-generation rate limit.
- A repeated exact physical seal is marked duplicate, even if its first occurrence was not runnable. After that check the precedence is: no evaluate-intended admissions, individually over the version cap, frozen version ID overlap with any earlier admitted cohort, then capacity. Overlap rejects the whole later cohort rather than silently rewriting it. Rejected and deferred cohorts reserve no version IDs. Admitted-but-skipped proposals do not count toward a runnable cohort's reservation.
- Each runnable cohort occupies one process slot and reserves *all* its evaluate-intended version IDs in that wave. When the next runnable cohort cannot fit either remaining budget, it closes the wave. No younger cohort fills that hole. Waiting capacity counts all admitted cohorts after the first wave; excess rows are deferred for this invocation and are **not** automatically retried or admitted when a process finishes. With process 2, versions 3, waiting 2 and weights `2,2,1,2,1`, wave 1 is `[1]`, wave 2 is `[2,3]`, and `[4,5]` remain deferred.
- A wave is released only after all its children exit or are killed and reaped, and its successful ledgers have been verified and written. No completion order changes selection or receipt order. A child failure produces a bounded failure reason and no invented results; it releases capacity for the next planned wave. Any failure makes a finalized run `completedWithFailures`.

## Read and verify the output

Choose a new output directory outside the checkout. The queue preserves its exact input and captured seals, produces only canonical verified single-cohort artifacts in numbered result directories, and creates the final receipt last. Keep the reported receipt SHA-256 separately. The final receipt records every input row's ordered admission and outcome without timing, process IDs, child diagnostics or private source paths. The verifier reconstructs the entire plan, checks the receipt and inventories, and recomputes each successful evaluation ledger from its exact original sealed inputs and pinned selector report. A failure status records what this run reported; the verifier does not independently rerun failures.

For historical viewing, a successful numbered result directory can be attached to its original [single-cohort journal](strategy-lifecycle.md) using that row's ledger pin. Failure, deferral and missing results are not zero scores. An interrupted invocation without a final verifiable receipt is not a completed run. This tool never resumes or overwrites output, does not promise crash/power-loss recovery or global exclusivity, and does not prove native desktop or live-provider behavior.

## Prepare a new plan for deferred cohorts

Use a trusted local directory containing the archived packet. Give the preparer
the original manifest and receipt digests you retained separately. The last
argument is a new filename in the archive's parent directory.

```sh
python3 ops/paper_evaluation_queue.py prepare-deferred "$root/deferred" \
  "$saved_input_sha" "$saved_receipt_sha" next.json
python3 ops/paper_evaluation_queue.py plan "$root" next.json "$prepared_manifest_sha"
```

On `preparedForPlanning`, take `prepared_manifest_sha` from the returned
`manifestSha256`. The private, create-only file contains just the cohorts
deferred by backpressure, in original order, with the same three limits.
The acknowledgment maps original physical ordinals to new manifest ordinals.
For example, original cohort 2 references `deferred/captured-seals/02.json`
even when it becomes cohort 1 in the new manifest. Keep the packet at that
relative path. The ordinary planner checks each referenced seal again and
computes fresh admission and waves. Preparation starts no evaluator.

The entire source packet must verify, including results for excluded cohorts.
A recorded evaluation failure does not qualify. With zero deferred cohorts
the command returns `noDeferredCohorts` and creates no manifest. An occupied
destination is refused. If publication is interrupted, the complete filename
may already exist even though the acknowledgment was never delivered.
