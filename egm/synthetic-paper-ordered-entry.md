# Rehearse advisory, payoff and native paper risk in order

This opt-in offline exercise compares two isolated synthetic DEMO paper
processors. One requires a captured authored advisory response. The other
uses the same immutable candidate, native opening book, quote, timestamps
and hard policy, without the advisory or payoff stages. Neither calls a
model or a provider, provides a recommendation, fills the tested new buy,
or trades. The existing Joint chart/Detail demo remains an observer: its
forecast does not affect the scripted paper actions.

Use the local offline build (.NET 10 SDK and Python 3.11 on x86-64 Linux
with procfs) and independently retained input hashes:

```bash
evidence="$HOME/egm-ordered-entry-evidence"
bash tests/run_offline.sh "$evidence"
entry="$evidence/build/bin/Egm.PaperAdvisoryEntryEvidence/release/Egm.PaperAdvisoryEntryEvidence.dll"
f=fixtures/synthetic-paper-ordered-entry
dotnet "$entry" compare \
  "$f-plan-v1.json" 6371e93ab3f768f4855f144ac55618cde467d51f399d343305b8f6f243dd0712 \
  "$f-quotes-v1.jsonl" 699b624740afd81daf3aff81f67de45ac46d3cb457c1c2769b4898ea04552cfb \
  "$f-cases-v1.json" c36cfe5734651e3d3216e38ff3b55b32bdde00ca2bb3e7b8d47e3622a73eac00 \
  "$f-receipts-v1.json" c05aeccb88dd835d12dced08778556fb619620a29286ec1c937a70c3193711b0
```

The four bounded captures are checked through the final physical record,
with strict schema, role identities, quote/source/clock scope and exact
timing before either native case can run. Pins are integrity against
independently retained bytes, not signatures or real source provenance.
An invalid semantic response can still be a legitimate fixture input:
it produces an abstention, without exposing its raw payload.

## Which stage can veto a new buy

1. **Request witness.** Require the native Ready anchor and an exact
   source-event-to-request age no greater than the declared limit. Bind
   the full typed native book (including mode, revision, full working
   order and cancel pending), physical quote and predecessor with raw
   line hashes, both quote clocks, sealed action, frozen numerical
   policy, task and application clocks. The request SHA does not use
   the contents of any response or future quote.
2. **Authored receipt.** Use the native exact three-way integer-ppm
   validator and its synthetic compatibility fixture. An exclusive
   deadline, wrong identity/profile, bad vector or payload, or absent
   packet abstains. A packet after the declared application cut has
   exactly the same visible case as no packet. The artifact pins can
   differ because the supplied files differ.
3. **Still usable at application?** The chosen quote must still
   precede the next physical receipt strictly; equal-time successor
   ambiguity is refused during input validation. Require the same
   full native book and revision and the exact source-event-to-application
   age. A valid receipt can accompany a stale quote, a changed cancellation
   state, or an expired compatibility fixture; none gets a native buy.
   Compatibility at receipt is separate from compatibility at application
   and is not real calibration.
4. **Fixed payoff scenario, only after the evidence gates.** Compute
   `sum(outcome ppm × authored gross) − 1,000,000 × costIfFilled`,
   multiply by the independent fill weight in ppm and divide by
   `1,000,000²`. The no-fill branch contributes known zero. This is a
   hypothetical per-unit fixture comparison, not actual net return,
   calibrated fill likelihood or a fourth advisory outcome. Compare
   the exact rational value with the fixed hurdle; equality passes.
   The reply cannot choose quantities, costs, thresholds or risk limits.
5. **Actual native hard rule last.** Only then send the prebound
   synthetic buy to the native processor, at most once in that arm.
   Its own single-working-order and unit limit still apply.
   `nativeCapPercent` is 0 for an evaluated native Block, 100 for an
   evaluated native Pass, and null if that rule was not evaluated,
   including a native rejection that occurred before the cap.
   An accepted order is working/reserved, never filled by this assay.
   Independent native reducing submit and fill do not need an advisory.

The rules-only arm still enforces the same native quote freshness and
unmodified application book. It does not use an alternate source of
price clearance or treat missing forecast as zero.

## Worked boundaries

- A response timed exactly at the deadline leaves no native rule bar or
  buy in the advisory arm. The isolated rules-only arm genuinely reserves
  four units on the same otherwise eligible setup.
- With gross scenarios +12, −8 and −2, filled cost 2, fill weight 50%
  and hurdle 1, the low case scores 0.75. The exact boundary scores 1,
  but moving one ppm from target-first to timeout scores 0.999993.
- A score of 1.6 still cannot make five units fit a native cap of four.
  An existing working order rejects the native application before the
  cap is evaluated. An otherwise identical four-unit cap pass reserves
  four, with zero filled.
- The native quote is Ready on arrival in both age cases. At application,
  exactly 250 ms still qualifies; 250 ms plus one tick does not qualify
  in either arm, even with a valid captured receipt. A cancel-pending
  change or an intervening native revision invalidates old request state.
- The missing-reply case still executes its separate two-unit reducing
  sell at the actual native bid of 106 in both arms. This is a native
  synthetic fill, not evidence of protective orders or verified real
  flatness.

The guarded suite exercises the actual new launcher and native stage seam,
recomputes the score independently, verifies that bad late outer input
invokes neither validator nor Apply, and preserves the old Joint golden.
The report is offline engineering evidence only; no real-market policy,
provider, service, UI/device or deployment is changed.
