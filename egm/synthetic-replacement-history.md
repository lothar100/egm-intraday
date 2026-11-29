# Inspect a synthetic two-version replacement race

```sh
dotnet "$dll" synthetic-replacement-history fixtures/synthetic-replacement-history-v1.json
```

This independent, finite historical fold addresses the paper-design gap between a replacement request, each version's exposure and the original order's terminal event. It starts with a stated older working buy and a fixture holding reference, and covers at most one independently identified replacement buy. It is not part of the order engine. The command sends no request, runs no strategy, releases no actual reservation and verifies no account. It is not an assertion about any broker's cancel/replace behavior.

## Keep all three observations separate

1. **Local stage.** Authored local staging or a separately recorded cancel request does not establish a dispatch, a working replacement, a cancel or a change in exposure.
2. **Independent fixture evidence.** Only an expressly bound observation of possible exposure counts the unresolved replacement quantity. A definite working acknowledgment instead changes that amount from possible to known-working; it does not cause the older version to disappear. A timeout or a request rejection without separate terminal order evidence never clears that amount.
3. **Definitive evidence for one version.** A bound fill must reconcile the positive incremental quantity, execution ID, cumulative filled quantity and remaining leaves. It raises the derived holdings and reduces that one version's leaves. Confirmed terminal replacement rejection resolves only the still-unresolved replacement and explicitly reconciles its whole unfilled quantity. Pending cancellation acknowledgment or rejection belongs to the older cancel request, not the order version. Only bound terminal cancel evidence with exact remaining quantity sets the old leaves to zero without a fill. Full executed units can independently exhaust an old version even if its cancel request later rejects.

At a fully observed cut, total potential is **reference held + observed fills + reported working leaves by version + explicitly observed unresolved replacement units**, counted once per version. A known-working subtotal is not proof of all executable leaves while a version is unresolved. Loss of fixture receipt visibility retains derived fills and the last known potential as historical facts, and withholds current-cut working quantities, unresolved quantity and total. A later attached acknowledgment, duplicate, or confirmed execution is not a visibility reset. Flatness is never verified.

In the main fixture, reference held 2 + old leaves 5 = potential 7, unchanged at local staging. Explicit both-version potential adds 3 (total 10). A two-unit original fill gives held 4 + old leaves 3 + unresolved 3, still 10. Terminal replacement rejection leaves 7. Old cancel request and pending ACK leave 7; explicit terminal cancel removes only the remaining 3, leaving 4 held. A duplicate old execution after terminal is a no-op. A second case records both versions working, and one fill per version at equal fixture receipt ticks without inferring causal precedence.

The report retains physical observation order (at most 128 rows per case including retries), binds the exact input bytes, and requires contiguous logical observation numbers and nondecreasing ticks for new events. Only identical observation ID retries are inert; a changed retry or a reused execution identity under another observation fails. Foreign scope, wrong lineage, impossible quantity, a new fill after its version is terminal, invalid late input and unrecognized fields all produce no report. Up to 16 cases, 64 KiB, 1,000 units per version or reference. All figures, lanes, clocks and identities are authored fixture inputs, not live account or adapter semantics.

For a separate fixture that runs actual local paper fills in two native slots and enforces one combined cap, see [native replacement overlap](native-replacement-overlap.md). That comparison does not change this historical fold.
