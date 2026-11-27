using System.Text.Json;

namespace Egm.Snapshot;

public sealed record RecordedQuoteRow(int Line, long Sequence, DateTimeOffset ReceivedAtUtc, string Result,
    decimal? Bid, decimal? Ask);
public sealed record RecordedQuoteReceipt(int SchemaVersion, string Kind, string QuoteSha256, int MaxQuoteAgeMs,
    string Source, string Instrument, RecordedQuoteRow[] Rows);

public static class RecordedQuoteReceiptCodec
{
    public const string Kind = "recordedQuoteChartReceipt";
    public const int RowLimit = 1000;
    public const int ByteLimit = 256 * 1024;

    public static byte[] Encode(RecordedQuoteReceipt receipt)
    {
        Validate(receipt);
        byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(receipt, SnapshotCodec.Json);
        if (bytes.Length >= ByteLimit) throw new InvalidDataException("Recorded quote chart receipt byte limit.");
        return [.. bytes, (byte)'\n'];
    }

    public static RecordedQuoteReceipt Decode(byte[] bytes, string expectedSha256)
    {
        if (bytes.Length is < 1 or > ByteLimit) throw new InvalidDataException("Recorded quote chart receipt byte limit.");
        if (!SnapshotCodec.IsDigest(expectedSha256) || SnapshotCodec.Hash(bytes) != expectedSha256)
            throw new InvalidDataException("Recorded quote chart receipt SHA-256 mismatch.");
        var receipt = JsonSerializer.Deserialize<RecordedQuoteReceipt>(bytes, SnapshotCodec.Json) ??
            throw new InvalidDataException("Missing recorded quote chart receipt.");
        if (!bytes.AsSpan().SequenceEqual(Encode(receipt)))
            throw new InvalidDataException("Expected canonical recorded quote chart receipt bytes.");
        return receipt;
    }

    private static void Validate(RecordedQuoteReceipt receipt)
    {
        if (receipt.SchemaVersion != 1 || receipt.Kind != Kind || !SnapshotCodec.IsDigest(receipt.QuoteSha256) ||
            receipt.MaxQuoteAgeMs <= 0 || !SnapshotCodec.IsId(receipt.Source) || !SnapshotCodec.IsId(receipt.Instrument) ||
            receipt.Rows.Length is < 1 or > RowLimit)
            throw new InvalidDataException("Invalid recorded quote chart provenance.");
        var priorReceived = DateTimeOffset.MinValue;
        long priorReady = 0;
        for (int i = 0; i < receipt.Rows.Length; ++i)
        {
            var row = receipt.Rows[i];
            if (row is null || row.Line != i + 1 || row.Sequence < 1 || row.ReceivedAtUtc.Offset != TimeSpan.Zero ||
                row.ReceivedAtUtc < priorReceived || (row.Result == "ready"
                    ? row.Bid is not > 0 || row.Ask is null || row.Ask < row.Bid || row.Sequence <= priorReady
                    : row.Bid is not null || row.Ask is not null || !IsGap(row.Result)))
                throw new InvalidDataException("Invalid recorded quote chart row.");
            priorReceived = row.ReceivedAtUtc;
            if (row.Result == "ready") priorReady = row.Sequence;
        }
    }

    private static bool IsGap(string result) => result is
        "snapshotRequired" or "sequenceGap" or "sequenceConflict" or "duplicate" or "outOfOrder" or "invalidPrices" or
        "futureQuote" or "staleQuote" or "sourceTimeRegression" or "marketStatusUnknown" or "marketHalted" or "marketClosed";
}
