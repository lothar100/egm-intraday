# Rehearse an anchored retained update handoff

The existing latest-only paper views may accept a validated newer **full** snapshot. This separate finite fixture demonstrates the stricter contract needed for a future retained update stream: the receiver either sees the exact chain immediately after a selected snapshot, or keeps only its explicit stale historical state and asks for a new full snapshot. It does not change any existing reader, create a listener or service, persist a journal, authenticate a peer, control an engine, use a device, or trade.

```sh
dotnet "$dll" synthetic-retained-handoff \
  fixtures/synthetic-quotes.jsonl fixtures/synthetic-risk-scenario.json fixtures/synthetic-risk-policy.json
```

The one sealed paper scenario runs through the unchanged incremental risk authority. The fixture manager copies exact canonical native snapshot bytes with its run, epoch, revision and digest under the same lock used for native advancement and retained updates. It keeps at most three typed updates, each with the exact preceding and following native stamps. The capacity is a small fixture bound, not a retention recommendation. A receive receipt freezes the exact requested anchor, finite watermark and ordered native target stamps under that lock. The payload can only alter the existing native projection fields; run, epoch, source identity and cap remain anchored to the full snapshot. The producer independently reconstructs each typed update and compares its bytes with the actual native output.

## The actual attach gap

1. A receiver explicitly takes and attaches native revision 4 (two held, two contingent buy units, cancel request only). A separate local worker advances the actual engine to revision 5 before Subscribe starts. F2 is the actual next authored action in the paper replay, leaving three held and one contingent buy.
2. Subscribe strictly after the pinned r4 returns the retained r5 even though no reader was attached during its production. The source then advances to r6 **before** the receiver consumes the first batch. The first receipt still ends at r5. A separate subsequent subscription after verified r5 gets actual r6, which observes the authored cancel confirmation.
3. An exact replay of the most recent applied batch applies zero updates and changes nothing. A valid request exactly at the known watermark returns no updates and does not invent a newer revision. The exact oldest retained predecessor can retrieve the whole bounded suffix; a cursor before it cannot.

## Fail closed before visible state

The receiver validates the entire batch in scratch against its captured anchor and the actual ordered target stamps, reconstructing canonical bytes and checking the watermark. It commits the new visible cursor only when every item passes. An unresolved request, pruned/future/foreign cursor, wrong anchor digest, gap, conflicting order, damaged or rehashed late item, or mismatched watermark supplies no application. A real valid r5 prefix does not become visible when the later r6 is bad; the receiver keeps historical r4 and exposes no current frame. Sending a clean update batch again does not clear reset-required.

Only an explicit validated newer full snapshot can resync this same-epoch fixture. A corrupt full or a stale replay of the original anchor cannot. The separately selected fixture epoch also requires a full snapshot: an old-epoch cursor produces no records even if its revision matches. Epoch selection is not authentication, permission or a proof of service recovery. The restored epoch's next native update and final complete suffix are also checked. The native terminal risk digest is unchanged.

The offline suite compares every accepted stamp and reconstructed transition with a separate ordinary native engine run, and checks both kinds of rejection and snapshot resumption. Revision is an engine ordinal, not elapsed time, and none of these results establish real transport, live account state or durable history.
