using System.Text.Json.Serialization;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record RecordedQuotePoint(int Line, long Sequence, decimal Bid, decimal Ask,
    decimal X, decimal BidY, decimal AskY);
internal sealed record RecordedQuoteSegment(RecordedQuotePoint[] Points);
internal sealed record RecordedQuotePlot(string Status, string InputQuoteSha256, string ReceiptSha256,
    string Source, string Instrument, int MaxQuoteAgeMs, string HorizontalAxis, string VerticalAxis,
    string BidStyle, string AskStyle, int FirstLine, int LastLine, decimal? MinPrice, decimal? MaxPrice,
    int ReadyCount, RecordedQuoteRow[] Rows, RecordedQuoteSegment[] Segments,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] ArchivedQuoteMarker[]? ArchiveMarkers = null);

internal static class RecordedQuotePresentation
{
    internal const string Role = "recordedQuotes";

    internal static NativeWindowPlan Load(NativeWindowPlan baseline, string path, string expectedSha)
    {
        var receipt = ReadReceipt(path, expectedSha);
        return baseline with
        {
            Kind = "omarchyRecordedQuotesWindowPlan",
            InitialWindows = [.. baseline.InitialWindows, Present(receipt, expectedSha)]
        };
    }

    internal static RecordedQuoteReceipt ReadReceipt(string path, string expectedSha)
    {
        if (!SnapshotCodec.IsDigest(expectedSha))
            throw new InvalidDataException("A lowercase recorded quote chart receipt SHA-256 is required.");
        using var file = File.OpenRead(path);
        if (!file.CanSeek) throw new InvalidDataException("Expected a seekable local recorded quote chart receipt.");
        var bytes = new byte[RecordedQuoteReceiptCodec.ByteLimit + 1];
        int count = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        return RecordedQuoteReceiptCodec.Decode(bytes[..count], expectedSha);
    }

    internal static NativeWindow Present(RecordedQuoteReceipt receipt, string expectedSha)
    {
        var rows = receipt.Rows;
        var ready = rows.Where(row => row.Result == "ready").ToArray();
        decimal? min = ready.Length == 0 ? null : ready.Min(row => row.Bid!.Value);
        decimal? max = ready.Length == 0 ? null : ready.Max(row => row.Ask!.Value);
        decimal PriceToY(decimal price) => max == min
            ? 0.5m : (max!.Value - price) / (max.Value - min!.Value);
        var segments = new List<RecordedQuoteSegment>();
        var points = new List<RecordedQuotePoint>();
        void FinishSegment()
        {
            if (points.Count == 0) return;
            segments.Add(new(points.ToArray()));
            points.Clear();
        }
        RecordedQuoteRow? previous = null;
        foreach (var row in rows)
        {
            if (row is not { Result: "ready", Bid: decimal bid, Ask: decimal ask })
            {
                FinishSegment();
                previous = null;
                continue;
            }
            // A fresh snapshot may pass even after a sequence jump across adjacent physical rows.
            if (previous is not null && row.Sequence - previous.Sequence != 1) FinishSegment();
            decimal x = rows.Length == 1 ? 0.5m : (row.Line - 1m) / (rows.Length - 1);
            points.Add(new(row.Line, row.Sequence, bid, ask, x, PriceToY(bid), PriceToY(ask)));
            previous = row;
        }
        FinishSegment();
        const string horizontalAxis = "Physical quote record (not elapsed time)";
        const string verticalAxis = "Recorded price";
        const string bidStyle = "Bid: blue solid line and filled circle";
        const string askStyle = "Ask: orange dashed line and hollow circle";
        string status = ready.Length == 0 ? "noReadyQuotes" : "historical";
        var plot = new RecordedQuotePlot(status, receipt.QuoteSha256, expectedSha, receipt.Source,
            receipt.Instrument, receipt.MaxQuoteAgeMs, horizontalAxis, verticalAxis, bidStyle, askStyle,
            1, rows.Length, min, max, ready.Length, rows, segments.ToArray());
        string priceRange = min is null ? "No ready quotes. No prices to draw." : FormattableString.Invariant(
            $"Recorded price range: {min} to {max}.");
        string body = FormattableString.Invariant(
            $"HISTORICAL ONLY · {receipt.Source}/{receipt.Instrument} · age limit {receipt.MaxQuoteAgeMs} ms\n{ready.Length} of {rows.Length} physical quote records ready. {priceRange}\n") +
            $"X: {horizontalAxis}.  Y: {verticalAxis}.\n" +
            $"{bidStyle}. {askStyle}. Gaps are not interpolated.\n" +
            $"Local recorded quotes only; no connection, Jev association or trade controls.\n" +
            $"Quote SHA-256: {receipt.QuoteSha256}\nReceipt SHA-256: {expectedSha}";
        return new(Role, "EGM | Recorded quotes | HISTORICAL", 800, 470, body,
            MenuLabel: "Recorded quotes", RecordedQuotes: plot);
    }
}
