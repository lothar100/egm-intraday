using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

internal static class RecordedQuoteEvidence
{
    internal static void Write(string quotePath, int age, Stream destination)
    {
        // Pin precisely the bytes used by the existing reader. No output while the input is still validating.
        byte[] data = PaperScenario.ReadBounded(quotePath, "recordedQuoteChartInputByteLimit");
        using var lines = new StreamReader(new MemoryStream(data), new UTF8Encoding(false, true));
        var rows = new List<RecordedQuoteRow>();
        string source = "", instrument = "";
        foreach (var audit in new QuoteReplayReader(age).Read(ReadLines(lines)))
        {
            if (rows.Count == RecordedQuoteReceiptCodec.RowLimit)
                throw new InvalidDataException("recordedQuoteChartRowLimit exceeded.");
            var eventData = audit.Quote;
            (source, instrument) = (eventData.Source, eventData.Instrument);
            rows.Add(new(checked((int)audit.Line), eventData.Sequence, eventData.ReceivedAtUtc,
                JsonNamingPolicy.CamelCase.ConvertName(audit.Result.ToString()),
                audit.EntryDataReady ? eventData.Bid : null, audit.EntryDataReady ? eventData.Ask : null));
        }
        var receipt = new RecordedQuoteReceipt(1, RecordedQuoteReceiptCodec.Kind,
            SnapshotCodec.Hash(data), age, source, instrument, rows.ToArray());
        destination.Write(RecordedQuoteReceiptCodec.Encode(receipt));
    }

    private static IEnumerable<string> ReadLines(StreamReader source)
    {
        while (source.ReadLine() is { } line) yield return line;
    }
}
