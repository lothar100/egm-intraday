# Sequential reducing-order handoff in the offline fixture

The sealed local rehearsal uses exactly one existing paper order processor
in each of seven independent synthetic alternatives. A Stop observation at
the fixed authored cut calls native Drain, which leaves the original
working sell alone. A separate cancel request does not make the old
order terminal or its slot available. An independently sealed callback
can really fill while that old request is pending.

The independently witnessed, accepted original terminal and current empty
slot must both be present. A strictly later source **and** receipt within
the frozen window and a Ready quote + exact nonzero held quantity are
required before the sole presealed backup sell may enter native Apply.
Its one admission is consumed before the call; nothing rearms it. This
is not atomic OCO or venue protection. A synthetic coverage gap while
held stays visible. A quote, filled/cancel request, artificial trigger,
or new submit is never a fill receipt. Sealed callbacks execute at
the actual Bid only when it meets their role's explicit floor; original
target 100.00 and backup 90.00. The positive arm ends held 2 and backup
sell leaves 2 after its genuine partial, not a finished/flat account.
The exact replay checks cover a repeated receipt while still partial;
they do not claim a full-backup replay.

Use the existing standalone project with `-p:EgmSequentialProtectiveExit=true`
and a fresh absolute `--artifacts-path /private/scope/sequential-exit-optin`
on both restore and Release build, with the usual empty feed.
The ordinary default and explicit false builds preserve the old
protective-limit command and do not need the new source.
Then run the opt-in command with the four independently sealed inputs:

```
dotnet /private/scope/sequential-exit-optin/bin/Egm.PaperProtectiveLimitEvidence/release/Egm.PaperProtectiveLimitEvidence.dll \
  rehearse-sequential fixtures/synthetic-sequential-protective-exit-v1/plan.json f8605a97d6f090d879d8d87360a9f5aea1b9496b0976bd31cfc8f9ad64a9d3a1 \
  fixtures/synthetic-sequential-protective-exit-v1/quotes.jsonl 29e8e67be9ae37d5b4c9f6660e2f9d0db41b2a650206d066729d7b68f037000b \
  fixtures/synthetic-sequential-protective-exit-v1/common.json 70811b516fe1e9f529a359ca6adf53cbff7a1de4195e4e07d33f17c13daf26f1 \
  fixtures/synthetic-sequential-protective-exit-v1/sealed-alternatives.json dd06824cf045041e300da40220d7009c158867e8c500115f765108fc142a9ed2
```

The command admits only these exact synthetic inputs. Tests count
canonical native Apply receipts, distinct Drain, genuine fills and
working leaves independently. One reported predicate check isolates a
source/terminal tie from the later-physical receipt and inclusive window,
and exercises a controlled one-shot failure. It is not a native Ready
quote, venue/order failure, or a native sequence-gap test. No provider,
broker, UI, controls, permission to trade, evidence of actual protection,
or full test/release is implied.
