# Sealed synthetic account entry gate

This offline .NET 10 rehearsal combines the existing account-continuity reader
with the native single-working-order paper processor. It demonstrates one narrow
effect: if a separately authored current fixture observation conflicts with
native held units or the exact working-order set, or if current evidence is
unknown, freeze new entries for the remainder of the fixture. A later matching
observation does not reopen entries. Neither input is a brokerage account or a
production source. This is not an account reconciliation, trading permission,
recovery command, or automatically routed exit.

Run on x86-64 Linux with procfs and a local .NET 10 SDK:

```sh
dotnet run --project src/Egm.PaperOrderTelemetryEvidence -- rehearse-account-reconciliation \
  fixtures/synthetic-quotes.jsonl \
  fixtures/synthetic-account-entry-gate-scenario-v1.json \
  fixtures/synthetic-account-entry-gate-policy-v1.json \
  fixtures/synthetic-account-entry-gate-observations-v1.json
```

The four regular input files are captured once through bounded open descriptors
and checked against the literal role-specific pins in the executable. These
are pins for known authored fixtures, not signatures or proof that anyone
measured a real account. The observation file separately declares its authored
source and shared UTC origin. It uses 0.1 ms ticks relative to
`2026-01-05T14:30:00Z`; distinct continuity cursors are never treated as engine
orders, actions, or quote ordinals. The native quote tape uses its existing 250
ms test-only limit. Reconciliation is limited to the explicit account,
instrument, epoch, recorded cursor and source/receipt cuts. An unknown current
view is never filled in by a historical observation.

| Cut | What the fixture demonstrates |
| --- | --- |
| Tick 3010, after physical quote 3 and its native fill but before physical quote 4 | Native held 2 and working buy B leaves 2. Test separately matching evidence, changed ID with the same aggregate, changed side, changed leaves, changed held quantity, or a gapped observation. Only mismatch or unknown starts one actual native **Pause**. Neither held units nor working leaves or cancellation status change at this cut. |
| Physical quotes 4–8 | The same already-scripted request, in-flight fill, and real confirmation for B run in every arm. Only the native confirmation releases its remaining buy leaf. |
| Tick 11000, physical quote 13 before its action | The separate new observation matches local held 3 and no working order in every arm. The previously paused arms still make zero native calls for candidate C4. The uninterrupted matching arm invokes the native submit and cap; one unit of Z is reserved, not filled. Its own scripted request/confirmation then closes Z, not an account observation. |
| Physical quotes 18 and 23 | All arms execute the same prebound native reducing sell and, on a separate later Ready quote, its actual synthetic fill (3 at 100.09). Ending zero describes this fixture only. |

The report separates sealed action ordinals from native action ordinals. A
withheld candidate has a null native ordinal, cap evaluation and fill, rather
than a native rejection or a fill. Conditional Z management is not dispatched
if Z was never admitted. The fixed bootstrap buy B belongs to common fixture
history; no arbitrary account file can approve a new action. The report is
buffered pending validation of all four complete inputs and all fixture arms.
No incoming fill or cancellation is invented from account observations. No
providers, accounts, credentials, durable recovery, prices outside this
synthetic tape, or live orders are involved.

The guarded offline suite compares application outcomes against separately
run ordinary native risk, paper fill, and account-continuity modes, and traces
actual processor call sites to check that refusal and malformed late inputs
do not dispatch actions.

For a read-only explanation of a captured arm, including a Ready quote
with an undispatched C4, see the [paper exceptions workbench](paper-exception-review.md).
