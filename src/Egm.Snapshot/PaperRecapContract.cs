using System.Globalization;
using System.Numerics;
using System.Text.Json;

namespace Egm.Snapshot;

public sealed record RecapCount(string Reason, int Count);
public sealed record RecapFill(int ActionIndex, long QuoteLine, string Id, string OrderId, string Side, int Units, string Price);
public sealed record RecapRejection(int ActionIndex, long QuoteLine, string ActionType, string Reason, string QuoteResult);
public sealed record RecapWorkingOrder(string OrderId, string Side, int OutstandingUnits, bool CancelPending);
public sealed record RecapCash(string GrossBuyCost, string GrossSellProceeds, string NetCashMovement);
public sealed record PaperRecap(int SchemaVersion, string Kind, string QuoteSha256, string ReproductionScenarioSha256,
    string LedgerSha256, int LedgerByteCount, int MaxQuoteAgeMs, int QuoteCount, int ActionCount, int PositionUnits,
    RecapWorkingOrder? WorkingOrder, RecapCash BookedCash, RecapCount[] QuoteGateCounts, RecapFill[] Fills,
    RecapRejection[] Rejections);

public static class PaperMoney
{
    private static readonly BigInteger Scale = BigInteger.Pow(10, 28);

    public static BigInteger Scaled(decimal price)
    {
        var bits = decimal.GetBits(price);
        var coefficient = ((BigInteger)(uint)bits[2] << 64) | ((BigInteger)(uint)bits[1] << 32) | (uint)bits[0];
        return (bits[3] < 0 ? -coefficient : coefficient) * BigInteger.Pow(10, 28 - ((bits[3] >> 16) & 255));
    }

    public static string Format(BigInteger scaled)
    {
        var units = BigInteger.DivRem(BigInteger.Abs(scaled), Scale, out var fraction);
        var whole = (scaled.Sign < 0 ? "-" : "") + units.ToString(CultureInfo.InvariantCulture);
        return fraction.IsZero ? whole : whole + "." + fraction.ToString("D28", CultureInfo.InvariantCulture).TrimEnd('0');
    }
}

public static class PaperRecapCodec
{
    public const int ByteLimit = 512 * 1024;
    public const string Kind = "verifiedOfflinePaperRecap";

    public static RecapCash Cash(IEnumerable<RecapFill> fills)
    {
        BigInteger buy = 0, sell = 0;
        foreach (var fill in fills)
        {
            if (fill.Price is not { Length: >= 1 and <= 59 } ||
                !decimal.TryParse(fill.Price, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out decimal price) ||
                price <= 0 || fill.Price != PaperMoney.Format(PaperMoney.Scaled(price)))
                throw new InvalidDataException("Invalid recap fill price.");
            var amount = PaperMoney.Scaled(price) * fill.Units;
            if (fill.Side == "buy") buy += amount; else sell += amount;
        }
        return new(PaperMoney.Format(buy), PaperMoney.Format(sell), PaperMoney.Format(sell - buy));
    }

    public static byte[] Encode(PaperRecap recap)
    {
        Validate(recap);
        var body = JsonSerializer.SerializeToUtf8Bytes(recap, SnapshotCodec.Json);
        if (body.Length >= ByteLimit) throw new InvalidDataException("paperRecapByteLimit exceeded.");
        return [..body, (byte)'\n'];
    }

    public static PaperRecap Decode(byte[] body, string expectedSha256)
    {
        if (body.Length is < 2 or > ByteLimit) throw new InvalidDataException("Invalid paper recap byte count.");
        if (!SnapshotCodec.IsDigest(expectedSha256) || SnapshotCodec.Hash(body) != expectedSha256)
            throw new InvalidDataException("Paper recap does not match the expected SHA-256.");
        PaperRecap recap;
        try
        {
            recap = JsonSerializer.Deserialize<PaperRecap>(body, SnapshotCodec.Json) ??
                throw new InvalidDataException("Missing paper recap.");
        }
        catch (JsonException error)
        {
            throw new InvalidDataException($"Invalid paper recap JSON structure. {error.Message}", error);
        }
        if (!body.AsSpan().SequenceEqual(Encode(recap)))
            throw new InvalidDataException("Expected the canonical, complete paper recap.");
        return recap;
    }

    private static void Validate(PaperRecap r)
    {
        void Require(bool ok, string message)
        {
            if (!ok) throw new InvalidDataException(message);
        }
        Require(r.SchemaVersion == 1 && r.Kind == Kind &&
            SnapshotCodec.IsDigest(r.QuoteSha256) && SnapshotCodec.IsDigest(r.ReproductionScenarioSha256) &&
            SnapshotCodec.IsDigest(r.LedgerSha256) && r.LedgerByteCount is >= 1 and <= 8 * 1024 * 1024 &&
            r.MaxQuoteAgeMs > 0 && r.QuoteCount is >= 1 and <= 1000 && r.ActionCount is >= 0 and <= 1000 &&
            r.PositionUnits >= 0 && r.QuoteGateCounts.Length is >= 1 and <= 13 &&
            (long)r.Fills.Length + r.Rejections.Length <= r.ActionCount, "Invalid recap identity or bounds.");
        var gates = new Dictionary<string, int>(StringComparer.Ordinal);
        int counted = 0;
        string? previousReason = null;
        foreach (var gate in r.QuoteGateCounts)
        {
            Require(gate is not null && IsGate(gate.Reason) && gate.Count is >= 1 and <= 1000 &&
                gates.TryAdd(gate.Reason, gate.Count) &&
                (previousReason is null || StringComparer.Ordinal.Compare(previousReason, gate.Reason) < 0),
                "Invalid recap quote gate count.");
            counted += gate!.Count;
            previousReason = gate.Reason;
        }
        Require(counted == r.QuoteCount, "Recap quote gate counts do not reconcile.");
        var usedIndices = new HashSet<int>();
        var fillIds = new HashSet<string>(StringComparer.Ordinal);
        var anchors = new Dictionary<long, string>();
        int previousIndex = 0;
        long previousLine = 0, units = 0;
        foreach (var f in r.Fills)
        {
            Require(f is not null && f.ActionIndex > previousIndex && f.ActionIndex <= r.ActionCount &&
                usedIndices.Add(f.ActionIndex) && f.QuoteLine >= Math.Max(1, previousLine) && f.QuoteLine <= r.QuoteCount &&
                SnapshotCodec.IsId(f.Id) && fillIds.Add(f.Id) && SnapshotCodec.IsId(f.OrderId) &&
                f.Side is "buy" or "sell" && f.Units > 0, "Invalid or duplicate recap fill.");
            units += f!.Side == "buy" ? f.Units : -(long)f.Units;
            Require(units is >= 0 and <= int.MaxValue, "Recap fill position is invalid.");
            anchors[f.QuoteLine] = "ready";
            (previousIndex, previousLine) = (f.ActionIndex, f.QuoteLine);
        }
        Require(units == r.PositionUnits && r.BookedCash == Cash(r.Fills), "Recap booked cash or position does not reconcile.");
        (previousIndex, previousLine) = (0, 0);
        foreach (var x in r.Rejections)
        {
            Require(x is not null && x.ActionIndex > previousIndex && x.ActionIndex <= r.ActionCount &&
                usedIndices.Add(x.ActionIndex) && x.QuoteLine >= Math.Max(1, previousLine) && x.QuoteLine <= r.QuoteCount &&
                x.ActionType is "submit" or "fill" or "requestCancel" or "confirmCancel" &&
                IsRejection(x.Reason) && gates.ContainsKey(x.QuoteResult) &&
                (x.Reason != "quoteNotReady" || x.QuoteResult != "ready" && x.ActionType is "submit" or "fill"),
                "Invalid recap rejection.");
            Require(anchors.TryAdd(x!.QuoteLine, x.QuoteResult) || anchors[x.QuoteLine] == x.QuoteResult,
                "Conflicting recap action gates on the same quote.");
            (previousIndex, previousLine) = (x.ActionIndex, x.QuoteLine);
        }
        Require(anchors.Values.GroupBy(g => g).All(g => g.Count() <= gates.GetValueOrDefault(g.Key)),
            "Recap action gates exceed observed quote counts.");
        Require(r.WorkingOrder is not { } w || (r.ActionCount > 0 && SnapshotCodec.IsId(w.OrderId) &&
            w.OutstandingUnits > 0 && (w.Side == "buy" && (long)r.PositionUnits + w.OutstandingUnits <= int.MaxValue ||
            w.Side == "sell" && w.OutstandingUnits <= r.PositionUnits)),
            "Invalid recap working order.");
    }

    private static bool IsGate(string reason) => reason is
        "ready" or "snapshotRequired" or "sequenceGap" or "sequenceConflict" or "duplicate" or "outOfOrder" or
        "invalidPrices" or "futureQuote" or "staleQuote" or "sourceTimeRegression" or
        "marketStatusUnknown" or "marketHalted" or "marketClosed";

    private static bool IsRejection(string reason) => reason is "orderIdUsed" or "workingOrderExists" or
        "quoteNotReady" or "insufficientPosition" or "positionCapacity" or "unknownOrder" or "terminalOrder" or
        "overfill" or "alreadyPending" or "cancelNotPending";
}
