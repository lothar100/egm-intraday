using System.Text.Json;

namespace Egm.Snapshot;

public sealed record RecordedQuoteClockRow(int Line, long Sequence, DateTimeOffset EventAtUtc,
    DateTimeOffset ReceivedAtUtc, long SignedAgeTicks);
public sealed record RecordedQuoteClock(int SchemaVersion, string Kind, string ReceiptSha256, RecordedQuoteClockRow[] Rows);

public static class RecordedQuoteClockCodec
{
    public const string Kind = "recordedQuoteClock";
    public const int ByteLimit = 256 * 1024;

    public static byte[] Encode(RecordedQuoteClock clock)
    {
        var bytes = JsonSerializer.SerializeToUtf8Bytes(clock, SnapshotCodec.Json);
        if (bytes.Length >= ByteLimit) throw new InvalidDataException("Recorded quote clock byte limit.");
        return [.. bytes, (byte)'\n'];
    }

    public static RecordedQuoteClock Decode(byte[] bytes, string expectedSha, RecordedQuoteReceipt receipt,
        string receiptSha)
    {
        if (bytes.Length is < 1 or > ByteLimit || !SnapshotCodec.IsDigest(expectedSha) ||
            SnapshotCodec.Hash(bytes) != expectedSha)
            throw new InvalidDataException("Invalid recorded quote clock size or SHA-256.");
        var clock = JsonSerializer.Deserialize<RecordedQuoteClock>(bytes, SnapshotCodec.Json)
            ?? throw new InvalidDataException("Missing recorded quote clock.");
        if (clock.SchemaVersion != 1 || clock.Kind != Kind || clock.ReceiptSha256 != receiptSha ||
            clock.Rows.Length != receipt.Rows.Length || !bytes.AsSpan().SequenceEqual(Encode(clock)))
            throw new InvalidDataException("Recorded quote clock does not bind to this receipt.");
        RecordedQuoteClockRow? lastAdvancing = null;
        DateTimeOffset? priorReadyEvent = null;
        long limit = receipt.MaxQuoteAgeMs * TimeSpan.TicksPerMillisecond;
        for (int i = 0; i < clock.Rows.Length; i++)
        {
            var pair = receipt.Rows[i];
            var row = clock.Rows[i];
            if (row is null || row.Line != pair.Line || row.Sequence != pair.Sequence ||
                row.EventAtUtc.Offset != TimeSpan.Zero || row.ReceivedAtUtc.Offset != TimeSpan.Zero ||
                row.ReceivedAtUtc != pair.ReceivedAtUtc ||
                row.SignedAgeTicks != (row.ReceivedAtUtc - row.EventAtUtc).Ticks)
                throw new InvalidDataException("Invalid recorded quote clock row.");
            bool ageAdmissible = row.SignedAgeTicks >= 0 && row.SignedAgeTicks <= limit;
            bool regressed = priorReadyEvent is { } prior && row.EventAtUtc < prior;
            if (pair.Result == "ready" && (!ageAdmissible || regressed) ||
                pair.Result == "sourceTimeRegression" && (!ageAdmissible || !regressed) ||
                pair.Result == "duplicate" && (lastAdvancing is not { } original ||
                    row.Sequence != original.Sequence || row.EventAtUtc != original.EventAtUtc) ||
                pair.Result == "futureQuote" && row.SignedAgeTicks >= 0 ||
                pair.Result == "staleQuote" && row.SignedAgeTicks <= limit)
                throw new InvalidDataException("Recorded quote clock conflicts with the gate verdict.");
            // As in QuoteGate, even a failed snapshot never clears the last accepted source time.
            // A duplicate is compared to the last sequence advancement, even if that quote was blocked.
            // Out-of-order, duplicate and conflicting observations cannot replace it.
            if (lastAdvancing is null || row.Sequence > lastAdvancing.Sequence) lastAdvancing = row;
            if (pair.Result == "ready") priorReadyEvent = row.EventAtUtc;
        }
        return clock;
    }
}
