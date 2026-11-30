# Native same-run strategy evidence for the synthetic Hour

This headless prerequisite verifies owner activity and paper economics
on the exact fictional **TEST** Hour used by the current Hour chart.
It does not open Omarchy windows, change the playback clock, or report
one elapsed hour of viewing. The separately sealed 75-second
Strategies rehearsal remains its own run and is not spliced into
this evidence. No provider, live strategy, model, brokerage account,
or real orders are involved.

The paired native entry walks 721 physical quotes once at five-second
fixture intervals, with 34 actual native order attempts and 11 typed
accepted native fills. Its first complete JSONL record is the original
byte-identical native Hour. The second is the bounded owner companion
from **the same native processor and reader invocation**. It binds
that exact Hour digest, original quote tape, a versioned ownership
plan, each physical quote digest, the original terminal receipt and
same-cut owner balances. The original Hour, stock/crypto Explorer,
short Strategies, Bell and P&L pins remain separate.

The fictional plan declares **Momentum Watch** or **Range Guard**
for each action before native application, including rejected
submissions. Accepted submissions establish order ownership. Every
fill and cancellation must match the bound owner and working order;
a reducing request cannot spend the other owner's holdings. The
real native shared book has one working order slot and one aggregate
six-unit buy cap. For example, at cut 38 Range is refused because
Momentum already has four working leaves; the cap was not evaluated.
At cut 229, Momentum's own holding is zero, but Range holds five.
The actual account-wide cap rejects Momentum's additional two units
before creating an order. Refused stale or halted inputs remain real
attributed attempts but have no cap, accepted order or fill stage.
A fill during a pending cancellation is distinct from release of
remaining leaves. Forecast percentages in the original Hour are
authored and do not participate in any native decision.

Only accepted typed fills enter the same exact-cent FIFO accounting
used by the short rehearsal. Each filled synthetic unit incurs 0.01
quote units on each applicable side; no hypothetical exit fee is
included. Only current native Ready bids mark open holdings. At cut
450 Momentum holds six units through a stale quote, so its realized
amount is known while unrealized and total are unavailable. Range is
flat with a known total. At the next Ready cut the current bid becomes
available again. These are fictional quote units, not USD or account
balances. Terminal realized net is +3.11 and −1.69 quote units,
+1.42 total after +0.32 modeled paid fees.

For verification by offline maintainers, retain the digest of
`paper-hour-owners-build.sha256` from a complete exact trust build,
outside that evidence directory, then validate the headless path:

```sh
python3 -B ops/omarchy_paper_hour.py "$evidence" "$saved_owner_proof_digest" --hour-owners-proof
```

This profile explicitly refuses `--gtk` and does not add or replace
a launcher. The manifest includes the native/presenter assets, exact
paired receipts, and the complete offline transcript with this
profile's own success marker. It runs the actual producer through EOF,
checks the two separate digest/size envelopes, then performs the
headless readback. The owner readback independently matches each
paired receipt to the original action and quote at that cut, reconstructs
per-owner working/held and FIFO, and checks the accounting invariants.
There is no output on a missing, extra, changed or swapped proof.
This is project evidence for future shared-cursor rendering, not a
complete demo, an available visual profile, or continuous uptime.
