# Synthetic replay technical evidence

```sh
dotnet "$dll" synthetic-replay-technical-evidence fixtures/synthetic-quotes.jsonl
dotnet "$dll" synthetic-replay-technical-evidence fixtures/synthetic-replay-timing-boundary-v1.jsonl --measure-local
```

This finite offline diagnostic uses the **existing** quote decoder and gate on one of two exact pinned synthetic tapes. It adds timing and physical-arrival evidence, not another gate, a host requirement or a financial evaluation. The original 23-row input and Linux quote-audit bytes are unchanged. The second tape tests the signed 100 ns age boundary. A changed file, partial prefix, or different artifact is refused with no report.

## Captured fixture clocks

`semantic` is deterministic. It preserves signed **recorded source-to-receipt** age in 100 ns ticks per physical row, the nonnegative and ready-only subsets, future timestamp positions, exact age-limit positions, and adjacent physical receipt spacing including ties. Quantiles are nearest rank (one-based `ceil(n × p / 100)`) over each displayed denominator independently. The first row has no previous-receipt interval. Duplicates, conflicts and blocked rows remain in physical-column denominators; ready-only is a separate explicit subset. No elapsed interval is invented before the first or after the last row.

The original tape has 23 physical rows (7 ready), one negative source-to-receipt age at line 21, and five tied intervals among 22 adjacent receipts. Physical sequence jumps use prior observed high-water independently of the gate, so a Ready snapshot can coexist with a jump. A later lower sequence or Ready snapshot does not erase the **recorded arrival history**. A jump is not proof that packets were permanently lost or that the source was observed continuously. No case establishes capture completeness.

The edge tape reports −1 and zero ticks plus exactly 250 ms minus one tick, 250 ms, and 250 ms plus one tick. It demonstrates the original gate accepting the two inside/equal cases and rejecting the latter as stale. A jumping Ready snapshot and a tied late lower sequence remain separate facts. Only the existing fixture age limit is exercised, not a recommended limit for market data.

## Optional local processing timing

`--measure-local` adds a separate `localProcessing` section. A local .NET monotonic Stopwatch brackets each successful existing reader step over already captured in-memory text: it measures line retrieval, decoding and gate evaluation. It includes ordinary local scheduling and possible first-use initialization. It excludes file capture, hashing, output serialization, the unsuccessful EOF read, external transport and any network or order path. Raw stopwatch ticks and their frequency are distinct from the authored 100 ns fixture clock. This is one finite local pass, not an end-to-end benchmark, a performance SLA, uptime, or a claim of live readiness. Zero-duration clock-resolution samples are allowed, and the checks impose no minimum or maximum performance target.

By default that section is null. The offline runner compares the two deterministic reports and recomputes the measured section's ranks from its raw samples without using measured values as canonical hashes. Example measured outputs are retained separately in `local-replay-measurements/` under the runner evidence directory. This covers a narrow timing and arrival-evidence part of the original technical track; it does not complete that track, add strategy evidence, or justify a longer run, external hosting, data collection or trading.
