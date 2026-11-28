# Seal a synthetic candidate batch before evaluating it

A batch records what was proposed, which **immutable code-backed versions** are admitted, which were rejected, and which are intentionally left unevaluated. The verifier reconstructs every row from the separately pinned seal and the original .NET selector report. This is a finite local experiment register, not an AI candidate generator, service scheduler, strategy promotion mechanism, or live trading system.

From a reviewed local release, use **new directories outside the checkout**. The release directory is the one containing `Egm.Replay.dll`. Begin with:

```sh
python3 ops/strategy_batch.py seal fixtures/synthetic-strategy-batch-v1.json frozen "$release_dir" "$new_seal_dir"
```

Keep the returned `sealSha256` separately before evaluating. Review `batch-seal.json` in that directory: a proposal is frozen, not successful, merely because it is admitted. Sealing does not run .NET. Then:

```sh
python3 ops/strategy_batch.py evaluate "$new_seal_dir" "$saved_seal_sha" "$release_dir" "$new_ledger_dir"
python3 ops/strategy_batch.py verify "$new_ledger_dir" "$saved_ledger_sha" "$saved_seal_sha"
```

The second command uses the separately kept `ledgerSha256` returned by the first and the **original, independently kept seal hash**. Verification needs only Python and the completed ledger directory. Its retained `batch-seal.json`, `evaluation-ledger.json`, and (only if there was a scoring pass) `selector-report.json` can be relocated together. Do not take the two expected digests from the directory being verified.

## What gets frozen

- One allowlisted case, `frozen` or `stress`, with exact fixture and selector-report pins. Four staged Release members are fingerprinted: replay assembly, snapshot assembly, dependencies and runtime config. The execution protocol, router policy, observation schema, result mapper, fixed no-trade benchmark and net-after-cost metric are explicit. No model or provider is involved.
- The case has one predeclared descriptive look at both existing splits under those settings. The CLI does not let results alter enrollment. This does not impose a global one-run limit; retrying a copy of the same seal is possible. These already-known synthetic fixtures, including the `eval` split, are **not blind holdouts**; no training, multiple-testing correction, ranking or promotion is attempted.
- An ordered submission envelope is bounded independently of the research caps (32 KiB, 1–32 total records). Malformed wire data, duplicate JSON keys, or unknown fields fail the entire seal; semantically unsupported recipes, a missing/forward/rejected parent, or an excess submission remain explicit **rejection rows**. `parentAlias: null` is a root; a named parent must resolve to an earlier admitted immutable version.
- Each proposal chooses only an existing code-backed recipe: the frozen two-bid router, `fixedEntry`, `trailingBid`, or `noTrade`. No arbitrary expression or code is executed. Every submission counts against the fixture's `maxAttempts`, including duplicates, invalid recipes and skipped submissions. `maxAdmissions` bounds admitted strategy versions, including deliberately skipped ones. It is **not** a wall-clock rate limit, a simulation-call cap, an investment limit, or a production concurrency guarantee.
- The same priority applies every time: over attempt budget; previously submitted alias; unsupported recipe; parent not admitted; duplicate admitted recipe; admission cap; otherwise admit. Duplicate detection uses the executable recipe, not the alias, hypothesis prose or another parent. Duplicate submissions keep the admitted version they duplicate; other rejections never receive a version or evaluation ID.
- SHA-256 identities are domain-separated: recipe = executable catalog key; version = material evaluation context, recipe, immutable parent and hypothesis; batch = context and ordered proposals; attempt = batch and physical ordinal; evaluation = exact seal, attempt, version and report. Canonical records use sorted keys, compact ASCII-escaped UTF-8 JSON and one final LF. A changed case or Release therefore creates different version/run identities even when observed outcomes coincide. Hashes authenticate neither the supplied build nor whoever provided the pins. Use only a reviewed, trusted local Release.

## How to read a ledger

In the supplied nine-proposal example three versions are admitted: the router, its fixed-entry child and a no-trade child explicitly marked `skip`. Two receive results; the third remains `skippedAsSealed`. The other six attempts document a duplicate, an unimplemented recipe, a rejected parent, excess cohort membership, a reused alias and an over-budget proposal. They are not six trading losses.

Before scoring, the evaluator checks the captured seal, fixture and four Release fingerprints. It stages those exact inputs and obtains **one pinned selector report** from the existing executable, not a separately invented broker for each proposed variant. The scorer runs once for any nonempty evaluation cohort and zero times if every admission is skipped or there are no admissions. The router maps to each session's selected outcome; every constant recipe maps to its matching full-stream control. Common benchmark, fees, slippage and units are identical. Per-session evidence preserves attempts, fills, booked cash, fees/slippage, unresolved units and nullable resolved net. Split summaries report matched denominator, unresolved session IDs, resolved-only subtotal and nullable complete delta. A late outstanding unit with a positive liquidation mark remains open; its complete net is not zero and the mark is not a fill.

A build mismatch, missing evaluator, corrupt output or interrupted run does **not** become a voluntary skip, a loss, or a completed ledger. The original seal remains inspectable; absence of a verified completion cannot prove the evaluator never started. Publishing uses a new private directory, writes the final marker last and does not overwrite completed or partial destinations. On failure choose a new destination and retain the seal. The checker rejects omitted/reordered/relabelled attempts, extra members, wrong-case reports and even a self-rehashed false ledger under the original seal. This is not a malicious-host defense, durable cross-machine registry or proof of economic performance.

For an explicitly bounded local run across several sealed cohorts, see the [paper evaluation queue](paper-evaluation-queue.md). The original single-cohort commands and ledger format are unchanged.
