using System.Text.Json;

namespace Egm.Snapshot;

// An offline receipt of one completed paper replay, not a command, source signature, or current risk verdict.
public readonly record struct PaperUnitCapEvaluation(int HeldBefore, int ReservedBuyBefore, int Cap, bool Passed);
public sealed record PaperUnitCapRow(int Index, long QuoteLine, long QuoteSequence, string ActionId, string OrderId,
    int RequestedUnits, string Outcome, string? Reason, PaperUnitCapEvaluation? Evaluation,
    int HeldAfter, int ReservedBuyAfter, bool Filled);
public sealed record PaperUnitCapReceipt(int SchemaVersion, string Kind, string QuoteSha256, string ScenarioSha256,
    string PolicySha256, int MaxQuoteAgeMs, int MaxPotentialUnits, string RiskReportSha256,
    int ActionCount, PaperUnitCapRow[] BuySubmits);

public static class PaperUnitCapReceiptCodec
{
    public const int ByteLimit = 512 * 1024;
    public const string Kind = "paperUnitCapReceipt";

    public static byte[] Encode(PaperUnitCapReceipt receipt)
    {
        Validate(receipt);
        byte[] json = JsonSerializer.SerializeToUtf8Bytes(receipt, SnapshotCodec.Json);
        if (json.Length >= ByteLimit) throw new InvalidDataException("Paper unit-cap receipt byte limit.");
        return [.. json, (byte)'\n'];
    }

    public static PaperUnitCapReceipt Decode(byte[] bytes, string expectedSha256)
    {
        if (bytes.Length is < 1 or > ByteLimit)
            throw new InvalidDataException("Paper unit-cap receipt byte limit.");
        if (!SnapshotCodec.IsDigest(expectedSha256) || SnapshotCodec.Hash(bytes) != expectedSha256)
            throw new InvalidDataException("Paper unit-cap receipt SHA-256 mismatch.");

        var receipt = JsonSerializer.Deserialize<PaperUnitCapReceipt>(bytes, SnapshotCodec.Json) ??
            throw new InvalidDataException("Missing paper unit-cap receipt.");
        if (!bytes.AsSpan().SequenceEqual(Encode(receipt)))
            throw new InvalidDataException("Expected canonical paper unit-cap receipt bytes.");
        return receipt;
    }

    private static void Validate(PaperUnitCapReceipt receipt)
    {
        if (receipt.SchemaVersion != 1 || receipt.Kind != Kind ||
            !SnapshotCodec.IsDigest(receipt.QuoteSha256) || !SnapshotCodec.IsDigest(receipt.ScenarioSha256) ||
            !SnapshotCodec.IsDigest(receipt.PolicySha256) || !SnapshotCodec.IsDigest(receipt.RiskReportSha256) ||
            receipt.MaxQuoteAgeMs <= 0 || receipt.MaxPotentialUnits <= 0 ||
            receipt.ActionCount is < 0 or > 1000 || receipt.BuySubmits.Length > receipt.ActionCount)
            throw new InvalidDataException("Invalid paper unit-cap receipt provenance.");

        int priorIndex = 0;
        long priorLine = 0, priorSequence = 0;
        foreach (var row in receipt.BuySubmits)
        {
            if (row is null || row.Index <= priorIndex || row.Index > receipt.ActionCount ||
                row.QuoteLine is < 1 or > 1000 || row.QuoteLine < priorLine || row.QuoteSequence < 1 ||
                (row.QuoteLine == priorLine && row.QuoteSequence != priorSequence) ||
                !SnapshotCodec.IsId(row.ActionId) || !SnapshotCodec.IsId(row.OrderId) ||
                row.RequestedUnits < 1 || row.Filled || row.HeldAfter < 0 || row.ReservedBuyAfter < 0 ||
                (long)row.HeldAfter + row.ReservedBuyAfter > receipt.MaxPotentialUnits)
                throw new InvalidDataException("Invalid recorded paper buy action.");

            if (row.Evaluation is { } gate)
            {
                long potential = (long)gate.HeldBefore + row.RequestedUnits;
                if (gate.HeldBefore != row.HeldAfter || gate.ReservedBuyBefore != 0 ||
                    gate.Cap != receipt.MaxPotentialUnits || potential > int.MaxValue ||
                    gate.Passed != (potential <= gate.Cap) ||
                    (gate.Passed
                        ? row.Outcome != "accepted" || row.Reason is not null || row.ReservedBuyAfter != row.RequestedUnits
                        : row.Outcome != "rejected" || row.Reason != "potentialUnitCap" || row.ReservedBuyAfter != 0))
                    throw new InvalidDataException("Invalid recorded paper cap evaluation.");
            }
            else if (!(row is { Outcome: "duplicate", Reason: "duplicateId" } ||
                row is { Outcome: "rejected", Reason: "orderIdUsed" or "workingOrderExists" or "quoteNotReady" or "positionCapacity" }))
                throw new InvalidDataException("Missing or invalid earlier paper gate disposition.");

            priorIndex = row.Index;
            priorLine = row.QuoteLine;
            priorSequence = row.QuoteSequence;
        }
    }
}
