# Synthetic entry-latency sensitivity

This command asks a replay question: **what changes if a fixed rules-only opportunity takes longer to become eligible for a local modeled fill?** The opportunity stays on the original recorded quote, selected using the same causal rules. Each case reruns the actual simulator on the same quotes, with the same 250 ms gate and fixed fees and slippage. It does not invent a signal, refresh the opportunity with future quotes, or make a new strategy decision at the later stage.

This is an authored timeline on the fixture clock, not measured system latency, real dispatch, Jev performance, a broker model, or evidence of tradability. In particular, the delayed opportunity is held fixed for comparison; it is not evidence that its original inputs would still be fresh for a new decision.

## Run the pinned example

Use a local x86-64 Linux .NET 10 build with procfs. The same bounded regular-file capture as the [cost-sensitivity command](strategy-cost-sensitivity.md) rejects links, FIFOs and oversized files. Use independently retained SHA-256 pins for known invented study and plan bytes. A matching hash and the synthetic label establish neither data origin nor authorized use of any other data.

```sh
dotnet run --project src/Egm.Replay -- strategy-entry-latency \
  fixtures/synthetic-entry-latency-study.json \
  a3b425274c1acf7595c66ab441c7e0999847dfd94aca714f9207211dad78c6e9 \
  fixtures/synthetic-entry-latency-plan.json \
  0879b78eb0c3b84c6bdf65d84564d84376648de7c502ad6dc9d25ce5cd5022c0
```

The [plan](../fixtures/synthetic-entry-latency-plan.json) binds the exact [study](../fixtures/synthetic-entry-latency-study.json). It lists 2–8 unique IDs and unique triples of nonnegative whole 100 ns ticks (`ruleReadyHoldoffTicks`, `requestHandoffHoldoffTicks`, `localAvailabilityTransitTicks`). Each phase is at most 3 seconds, a software bound, not a recommended budget. The reference is zero in all phases. The validated study format is unchanged, with 2–32 chronological 15-second windows across dev and eval and at most 128 recorded quotes each. The study is limited to 1 MiB and the plan to 16 KiB; the single JSON report is capped at 4 MiB and is written only after validation of the entire study.

## Read the stage clocks and fills

- Start from the original opportunity receipt. Apply the three authored increments in order to plan when the rule is ready, when the modeled request can happen and when the model can first use a later quote. Keep the original entry receipt cutoff **two seconds after the opportunity**. No stage restarts that deadline.
- An authored stage at or before the cutoff can occur in the model; later planned clocks remain visible but are not occurred model events. For example, a request exactly at the cutoff exists in the model, but transit beyond it supplies no available modeled order. These are scheduled events within an invented window, independent of whether there are any later quotes. They do not verify market-data coverage, an acknowledgment, or any real event.
- Inspect subsequent quotes in recorded physical order, including when receipts tie. A fill needs an existing native Ready quote with a source event **strictly after** modeled availability and receipt **at or before** the original cutoff. If availability equals the cutoff, it is on time but no fresh Ready quote can satisfy both conditions. A later receipt can be in flight from a source before availability; receipt alone never makes it usable. The report groups post-opportunity rows checked before entry and anchors the original entry row when it is reached but changed. It separately shows the first Ready in-flight earlier source and exact availability source when present.
- Only an actual simulated entry moves the original exit target four seconds after the entry's receipt. The unchanged exit can fill only on a strictly later source event and by its inclusive three-second receipt window. No delay is injected into exit handling. A mark after an exit deadline still cannot close the position. The report separates modeled cash, nullable resolved net and any last hypothetical liquidation mark.
- Compare the same arm in the same pinned session only; flat with no intent or an unfilled intent is known zero, not an open position. If either side stays open the paired result remains null, including reference against itself. The split subtotal counts its matched windows and stays null if none match; full-cohort delta stays null if any window is unmatched. Neither split is blinded, and there are no rankings or thresholds.

In **moved-entry**, both rule arms find the same opportunity at quote 3. The zero-delay case fills at quote 4 and exits at quote 9. Two different phase splits reaching local availability at +2.30 seconds skip a Ready quote received at +2.34 with its earlier +2.26 source, skip an exact +2.30 source, fill at quote 7 (before another eligible quote with the same receipt), and exit at quote 10. In **only-cutoff**, an order eligible 100 ns before the original cutoff can take the exact-cutoff receipt; one first eligible exactly at the cutoff cannot, and the next receipt is already late. These invented examples establish neither external delay limits nor that any order would fill in a live market.

The deterministic example report SHA-256 is `862826e762f5ccc7d82b06807455e4b854c399e21f265987c02ff85fb6ff544a`.
