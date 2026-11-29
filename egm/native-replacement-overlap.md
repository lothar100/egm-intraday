# Rehearse a replacement while the original buy still has leaves

The ordinary paper processor has a single working-order slot. This
separate, finite fixture uses two copies of that unchanged processor on
one shared native quote tape. It represents only two prebound long-buy
versions for one invented instrument and owner. The replacement can
reach the second slot only while the original is actually cancel-pending
with live leaves, its own quote is Ready, and the combined fixture cap
fits. No existing paper mode acquires a second slot.

The combined cap counts held units plus **both** versions' outstanding
buy leaves. Requesting cancellation releases nothing. An accepted native
fill moves its precise quantity from that version's leaves to holdings;
it does not change potential units. A native terminal cancel confirms
only the canceled version's remaining leaves. A callback for a version
that never opened is not passed to the other slot. A genuine callback to
an already closed version can still produce a native terminal refusal.
Exact retries point back to the first recorded attempt without a second
native call. A changed retry or a fresh ID trying to reuse a version is
invalid, not another chance at admission.

## Run the sealed comparison

Use the installed local .NET 10 SDK and x86-64 Linux with procfs in a
trusted checkout. The whole offline runner also exercises this fixture.

```sh
dotnet build src/Egm.PaperOwnerEvidence -c Release
app=src/Egm.PaperOwnerEvidence/bin/Release/net10.0/Egm.PaperOwnerEvidence.dll
f=fixtures/synthetic-replacement-overlap-v1
dotnet "$app" rehearse-replacement \
  "$f-plan.json" 4d6cf28dc7bc20ba3806fa3e341324611491576f94a74a9c3d4ede9501a06a63 \
  "$f-quotes.jsonl" a1068e0f0c9de14872ba45c32e0c82e79dcbf6047b826f3424d0732aa483da84 \
  "$f-scenario.json" eb8be5bcdc0bd1d647b08b9adfb2ef3d206882a62ca9f1c32399c2e1068688f4 \
  "$f-roster.json" 5611262095fddda184596f392a0643424b9a6dec49761496432e6c462edd2d98
```

The same sealed sequence runs from flat with two different fixture caps:

- When the new buy requests 3, held is 2 and the original pending buy
  can still fill 3. Cap **8** admits the replacement exactly, making
  potential 8. Cap **7** withholds it before native Apply. The lower-cap
  arm never enters the new slot, even when the same request is delivered
  again after capacity has opened.
- On the higher-cap path, a stale later observation is newer than the
  replacement submission and reaches the native processor, which
  rejects it without a fill. A same-row or source-at-submission callback
  isn't causal and is withheld before the processor, not reported as a
  native rejection.
- Two separate authored callbacks on the next Ready quote book one
  native old unit and two native new units, in their sealed action
  order. Held becomes 5 and gross leaves 3: still 8. The earlier pending
  request didn't cancel the old units that filled.
- Actual old cancellation then removes only its remaining 2; held is
  still 5 and the new order still has 1 working. The last new callback
  fills that one unit. The higher cap ends with **6 held and no working
  leaves**, the lower cap with **3 held and no working leaves**. A
  separate no-confirmation test ends with 2 old leaves still outstanding.

An independently pinned plan, quote tape, scenario and ownership/version
roster bind both arms. All physical quotes and order/action bindings are
checked through EOF before either arm enters native processing. The
report attaches both native ledgers' digests, exact before/after
positions and leaves, actual fills, cap decisions, and explicit
pre-native refusals. Its combined cap is a local synthetic unit limit,
not buying power, a broker's replace protocol, real concurrency or an
atomic venue operation. End-of-input does not resolve real exposure or
authorize any real action. There is no retry policy, third order, sale,
external provider, model or live account.
