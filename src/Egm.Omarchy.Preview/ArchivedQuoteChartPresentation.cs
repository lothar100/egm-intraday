using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record ArchivedQuoteMarker(int Line, long Sequence, decimal Price, decimal X, decimal Y,
    int[] ActionIndices, int BuyFills, int SellFills)
{
    public int FillCount => ActionIndices.Length;
}
internal sealed record ArchivedQuoteAction(int Line, long Sequence, string QuoteGate, string Disposition,
    ArchivedOrderAction Action);
internal sealed record ArchivedQuoteChartWindowPlan(int SchemaVersion, string Kind, string Status,
    string ArchiveManifestSha256, string LedgerSha256, string QuoteReceiptSha256, string QuoteSha256,
    int MaxQuoteAgeMs, string FixtureCase, bool ReadOnly, bool ControlsAvailable, bool LiveAvailable,
    ArchivedQuoteAction[] Actions, NativeWindow[] InitialWindows);

internal static class ArchivedQuoteChartPresentation
{
    internal static ArchivedQuoteChartWindowPlan Build(VerifiedPaperArchive archive, RecordedQuoteReceipt receipt, string receiptSha)
    {
        var recap = archive.Recap;
        if (recap.QuoteSha256 != receipt.QuoteSha256 || recap.MaxQuoteAgeMs != receipt.MaxQuoteAgeMs ||
            recap.QuoteCount != receipt.Rows.Length)
            throw new InvalidDataException("Archive and recorded quotes do not match exact quote bytes, age or record count.");
        var counts = receipt.Rows.GroupBy(row => row.Result).ToDictionary(group => group.Key, group => group.Count(),
            StringComparer.Ordinal);
        if (counts.Count != recap.QuoteGateCounts.Length ||
            recap.QuoteGateCounts.Any(gate => !counts.TryGetValue(gate.Reason, out int count) || count != gate.Count))
            throw new InvalidDataException("Archive and recorded quotes disagree on the full quote-gate histogram.");

        var chart = RecordedQuotePresentation.Present(receipt, receiptSha);
        var plot = chart.RecordedQuotes!;
        var prices = plot.Segments.SelectMany(segment => segment.Points).ToDictionary(p => p.Line);
        var fills = new List<(RecordedQuotePoint Point, decimal Price, decimal Y, int Index, bool Buy)>();
        var actions = new List<ArchivedQuoteAction>(archive.Timeline.Length);
        foreach (var action in archive.Timeline)
        {
            if (action.QuoteLine < 1 || action.QuoteLine > receipt.Rows.Length)
                throw new InvalidDataException("Archived action has no physical quote row.");
            var row = receipt.Rows[checked((int)action.QuoteLine) - 1];
            if (action.QuoteGate != row.Result)
                throw new InvalidDataException("An archived action's physical quote-gate verdict did not match the recorded quotes.");
            if (action.SimulatedFill is { } fill)
            {
                if (action is not { Outcome: "accepted", ActionType: "fill" } || row.Result != "ready" ||
                    !prices.TryGetValue(row.Line, out var point) || fill.Side is not ("buy" or "sell"))
                    throw new InvalidDataException("Only a recorded accepted simulated fill on a ready quote may have a price marker.");
                bool buy = fill.Side == "buy";
                decimal expected = buy ? point.Ask : point.Bid;
                if (fill.Price != PaperMoney.Format(PaperMoney.Scaled(expected)))
                    throw new InvalidDataException("Archived simulated fill price differs from the exact ready bid or ask.");
                fills.Add((point, expected, buy ? point.AskY : point.BidY, action.ActionIndex, buy));
            }
            actions.Add(new(row.Line, row.Sequence, row.Result,
                action.SimulatedFill is null ? "diagnosticOnly" : "pricedSimulatedFill", action));
        }
        // Group at exact coordinates. The separate timeline preserves every action and its actual recorded order.
        var markers = fills.GroupBy(fill => (fill.Point.Line, fill.Price))
            .Select(group =>
            {
                var first = group.First();
                return new ArchivedQuoteMarker(first.Point.Line, first.Point.Sequence, first.Price, first.Point.X, first.Y,
                    group.Select(fill => fill.Index).ToArray(), group.Count(fill => fill.Buy), group.Count(fill => !fill.Buy));
            }).ToArray();
        var archiveWindows = ArchivedPaperWindows.Build(archive).InitialWindows;
        string legend = FormattableString.Invariant(
            $"Archive overlay · {fills.Count} simulated fills at {markers.Length} exact chart locations. Violet diamond: simulated fill; center dot: multiple fills.");
        string overlay = chart.Body + $"\n\n{legend}\nRead Detail for every action, including groups and unpriced diagnostics." +
            $"\nArchive manifest SHA-256: {archive.ManifestSha256}\nMatched saved artifacts only; not a replay or authentication.";
        chart = chart with
        {
            Title = "EGM | Archived quotes and simulated fills | HISTORICAL",
            Height = 630,
            Body = overlay,
            RecordedQuotes = plot with { ArchiveMarkers = markers }
        };
        return new(1, "omarchyArchivedQuoteChartWindowPlan", "endedNotCurrent", archive.ManifestSha256,
            recap.LedgerSha256, receiptSha, receipt.QuoteSha256, receipt.MaxQuoteAgeMs, archive.FixtureCase,
            true, false, false, actions.ToArray(), [.. archiveWindows, chart]);
    }
}
