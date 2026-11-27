# Match a saved paper archive to its recorded Bid/Ask chart

This optional read-only view puts accepted simulated fills on the existing historical Bid/Ask chart. It needs a **whole** pinned paper archive (manifest, ledger, verification receipt and recap) and a separately pinned [completed quote receipt](omarchy-recorded-quotes.md). A recap alone is not enough. Both files describe ended local synthetic replays, not current state, open brokerage orders, real price data or a Jev decision.

```sh
dotnet "$preview_dll" --native-archived-quote-chart-plan "$archive_dir" \
  --manifest-sha256 "$trusted_archive_manifest_digest" \
  "$recorded_quote_receipt" --receipt-sha256 "$trusted_quote_receipt_digest"
```

Use an independently kept expected digest for each input; use the archive acknowledgment from the [whole-paper archive workflow](archived-paper-session.md) and the quote receipt pin from its own verified evidence. To try native GTK later on an eligible local Wayland session, replace `--native-archived-quote-chart-plan` with `--gtk-archived-quote-chart`. The four existing archive views remain available, including the full scrollable action timeline. The fifth **Recorded quotes** window draws an overlay from the same managed plan. The chart-only and archive-only commands are unchanged.

The join checks exact quote byte digest, configured age, physical row count, full quote-gate counts and the verdict at every physical row referenced by an archived action. It also compares every accepted simulated fill’s exact archived price with the Ready quote’s Ask for a buy or Bid for a sell. Repeated or rejected actions and other non-fills stay separate timeline entries, never price markers. A mismatch stops before any plan or GTK initialization. The checks reconcile independently pinned saved bytes; they do not rerun the engine or authenticate the producer.

A violet diamond marks a simulated fill at an exact plotted price. Multiple fills at the same line and price share an unshifted diamond with a center dot; the ordered timeline identifies every action separately. Quote gaps remain blank and are not interpolated. The horizontal axis is the physical quote record, not time or sequence.

| Frozen case | Archived evidence |
|---|---|
| Open | Buy F1 at physical line 3, Ask 100.03. At line 4 (a duplicate quote), C2 requests cancellation and F-rejected is blocked as `quoteNotReady`. Both remain separate diagnostics with no line-4 price marker. |
| Flat | Buy F1 at line 3, Ask 100.03; buy F2 at line 7, Ask 100.05; sell F3 at line 18, Bid 100.09. |

Offline acceptance exercises both real synthetic archives, exact collision counts, distinct diagnostics on gap rows, wrong pins, an internally consistent re-pinned price differing below ordinary display precision, and a re-pinned receipt with identical gate counts but swapped verdicts on different physical rows. It checks the shared managed plan and no-display path without a device or visual/Wayland test. There is no connection, trading control, freshness or authority outcome claim.
