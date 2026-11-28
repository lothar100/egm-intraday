using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Historical fixture evidence only: never creates an order or verifies an account.
internal static class ProtectiveExitHistory
{
    private const int StopBidCents = 10_000;
    private const int MaxQuoteAgeMs = 250;
    private const long SampleSpan = TimeSpan.TicksPerSecond;
    private const long Window = 8 * SampleSpan;
    private const int MaxRows = 128;

    private sealed record Input(int SchemaVersion, string Instrument, Case[] Cases);
    private sealed record Case(string Id, int ReferenceHeldUnits, bool QuoteCaptureComplete, bool ReceiptCaptureComplete,
        QuoteRow[] Quotes, Receipt[] Receipts);
    private sealed record QuoteRow(long Sequence, long SourceTick, long ReceiptTick, string Kind, string MarketStatus, int BidCents, int AskCents);
    private sealed record Receipt(string Id, string CaseId, int Sequence, long ReceiptTick, string Kind, string? OrderId, string? Side,
        int? Units, int? CumulativeFilled, int? WorkingLeaves, bool? Confirmed);
    private sealed record Crossing(long ReceiptTick, long[] Sequences, int[] BidCents);
    private sealed record QuoteEvidence(bool CaptureWindowCovered, Crossing? FirstProvenCrossing, Crossing? FirstObservedCandidate,
        string Status);
    private sealed record History(int ObservedFillUnits, int DerivedResidualUnits, string Phase, bool WorkingAckObserved,
        bool ReceiptCoverageLost, int? ObservedWorkingLeaves, int? LastKnownWorkingLeaves, int? UncoveredUnits, string CoverageStatus);
    private sealed record ReceiptEffect(int PhysicalRow, Receipt Receipt, string Result, int FirstPhysicalRow, History Derived);
    private sealed record CaseResult(string Id, int ReferenceHeldUnits, QuoteEvidence Quotes, bool SubmissionProvablyAfterTrigger,
        bool FlatVerified, bool ServiceShutdownSafe, ReceiptEffect[] Receipts, History Terminal);

    internal static void Write(string path, Stream output)
    {
        var bytes = PaperScenario.ReadBounded(path, "protectiveHistoryByteLimit", 128 << 10);
        var input = JsonSerializer.Deserialize<Input>(bytes, QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Instrument: "DEMO", Cases.Length: >= 1 and <= 32 })
            throw new InvalidDataException("Expected bounded synthetic protective fixture.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var results = new List<CaseResult>();
        foreach (var item in input.Cases)
        {
            if (item is null || !Tag(item.Id) || !ids.Add(item.Id) || item.ReferenceHeldUnits is < 1 or > 1000
                || item.Quotes.Length > MaxRows || item.Receipts.Length > MaxRows)
                throw new InvalidDataException("Invalid protective fixture case.");
            results.Add(Fold(item, InspectQuotes(item)));
        }
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticProtectiveExitHistory", syntheticOnly = true, instrument = "DEMO",
            fixtureSha256 = Convert.ToHexStringLower(SHA256.HashData(bytes)), stopBidCents = StopBidCents,
            observationWindowTicks = Window, maximumReceiptSpacingTicks = SampleSpan, maxQuoteAgeMs = MaxQuoteAgeMs,
            ordersGenerated = false, accountStateVerified = false, tradingAuthority = false, cases = results
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static QuoteEvidence InspectQuotes(Case item)
    {
        var gate = new QuoteGate(TimeSpan.FromMilliseconds(MaxQuoteAgeMs));
        var audits = new List<(QuoteRow Row, bool Ready, bool Continuous)>(item.Quotes.Length);
        long lastTick = 0, lastSequence = 0;
        foreach (var q in item.Quotes)
        {
            if (q is null || q.Sequence < 1 || q.SourceTick is < 0 or > Window ||
                q.ReceiptTick < lastTick || q.ReceiptTick > Window ||
                q.Kind is not ("snapshot" or "update") ||
                q.MarketStatus is not ("open" or "closed" or "halted" or "unknown") ||
                q.BidCents is < -1_000_000 or > 1_000_000 || q.AskCents is < -1_000_000 or > 1_000_000)
                throw new InvalidDataException($"Invalid ordered quote observation in {item.Id}.");
            var quote = new QuoteEvent(1, "synthetic-protection", "DEMO", q.Sequence,
                q.Kind == "snapshot" ? QuoteKind.Snapshot : QuoteKind.Update,
                DateTimeOffset.UnixEpoch.AddTicks(q.SourceTick), DateTimeOffset.UnixEpoch.AddTicks(q.ReceiptTick),
                q.BidCents / 100m, q.AskCents / 100m, q.MarketStatus switch
                {
                    "open" => MarketStatus.Open,
                    "closed" => MarketStatus.Closed,
                    "halted" => MarketStatus.Halted,
                    _ => MarketStatus.Unknown
                });
            bool continuous = q.ReceiptTick - lastTick <= SampleSpan &&
                (lastSequence == 0 ? q.Kind == "snapshot" : q.Sequence - lastSequence == 1);
            audits.Add((q, gate.Observe(quote) == QuoteResult.Ready, continuous));
            (lastTick, lastSequence) = (q.ReceiptTick, q.Sequence);
        }
        bool prefix = item.QuoteCaptureComplete;
        Crossing? candidate = null, proved = null;
        foreach (var group in audits.GroupBy(a => a.Row.ReceiptTick))
        {
            var crossings = group.Where(q => q.Ready && q.Row.BidCents <= StopBidCents).ToArray();
            bool mixed = crossings.Length != 0 && group.Any(q => q.Ready && q.Row.BidCents > StopBidCents);
            prefix &= !mixed && group.All(q => q.Ready && q.Continuous);
            if (crossings.Length == 0) continue;
            var here = new Crossing(group.Key, crossings.Select(q => q.Row.Sequence).ToArray(),
                crossings.Select(q => q.Row.BidCents).Distinct().Order().ToArray());
            candidate ??= here;
            if (prefix) proved ??= here;
        }
        bool covered = prefix && item.Quotes.Length > 0 && Window - lastTick <= SampleSpan;
        string status = proved is not null ? "firstCrossingProvedInFixture" : candidate is not null ? "observedCrossingUnprovenFirst"
            : covered ? "noCrossingInCoveredWindow" : "noCrossingEvidenceWithGap";
        return new(covered, proved, candidate, status);
    }

    private static CaseResult Fold(Case item, QuoteEvidence quotes)
    {
        string phase = "noObservedSubmission";
        string? order = null;
        long lastReceipt = 0, submitTick = 0;
        int submitted = 0, filled = 0;
        int? lastKnown = null;
        bool ack = false, loss = !item.ReceiptCaptureComplete;
        var seen = new Dictionary<string, (Receipt Raw, int Row)>(StringComparer.Ordinal);
        var log = new List<ReceiptEffect>(item.Receipts.Length);
        bool Terminal() => phase is "filled" or "canceled" or "rejected";
        History State()
        {
            int residual = item.ReferenceHeldUnits - filled;
            int? working = loss ? null : order is null || phase is "canceled" or "rejected" ? 0
                : ack ? submitted-filled : null;
            int? uncovered = residual - working;
            return new(filled, residual, phase, ack, loss, working, lastKnown, uncovered,
                loss || working is null ? "workingCoverageUnknown" : uncovered > 0 ? "protectionGap"
                : residual == 0 ? "zeroDerivedResidual" : "acknowledgedLeavesMatchResidual");
        }

        foreach (var (e,index) in item.Receipts.Select((e,n) => (e,n+1)))
        {
            Shape(e, item.Id);
            if (seen.TryGetValue(e.Id, out var first))
            {
                if (first.Raw != e) throw new InvalidDataException($"Conflicting protective receipt ID in {item.Id}.");
                log.Add(new(index,e,"identicalRetry",first.Row,State()));
                continue;
            }
            if (e.Sequence != seen.Count + 1 || e.ReceiptTick < lastReceipt)
                throw new InvalidDataException($"Receipt sequence or observation time regressed in {item.Id}.");
            if (e.Kind == "visibilityLost")
                loss = true;
            else if (e.Kind == "submit")
            {
                if (order is not null || e.Units > item.ReferenceHeldUnits)
                    throw new InvalidDataException($"Invalid initial exit submission receipt in {item.Id}.");
                (order, submitted, submitTick, phase) = (e.OrderId, e.Units!.Value, e.ReceiptTick, "submittedWithoutAck");
            }
            else
            {
                if (order is null || order != e.OrderId || Terminal())
                    throw new InvalidDataException($"Receipt has no matching active submitted exit in {item.Id}.");
                switch (e.Kind)
                {
                    case "ack":
                        if (ack || e.CumulativeFilled != filled || e.WorkingLeaves != submitted-filled)
                            throw new InvalidDataException($"Inconsistent working acknowledgment in {item.Id}.");
                        ack = true;
                        phase = filled == 0 ? "workingAckObserved" : "partiallyFilled";
                        if (!loss) lastKnown = submitted-filled;
                        break;
                    case "fill":
                        long next = (long)filled + e.Units!.Value;
                        if (next > submitted || next > item.ReferenceHeldUnits || e.CumulativeFilled != next)
                            throw new InvalidDataException($"Inconsistent confirmed execution in {item.Id}.");
                        filled = (int)next;
                        phase = filled == submitted ? "filled" : ack ? "partiallyFilled" : "partialWithoutAck";
                        if (!loss && ack) lastKnown = submitted-filled;
                        break;
                    case "cancel":
                        if (e.CumulativeFilled != filled || e.WorkingLeaves != 0)
                            throw new InvalidDataException($"Inconsistent confirmed cancellation in {item.Id}.");
                        phase = "canceled";
                        if (!loss) lastKnown = 0;
                        break;
                    case "reject":
                        if (ack || filled != 0)
                            throw new InvalidDataException($"Rejection contradicts prior working or execution evidence in {item.Id}.");
                        phase = "rejected";
                        if (!loss) lastKnown = 0;
                        break;
                }
            }
            seen.Add(e.Id,(e,index));
            lastReceipt = e.ReceiptTick;
            log.Add(new(index,e,"observed",index,State()));
        }
        return new(item.Id,item.ReferenceHeldUnits,quotes,
            order is not null && quotes.FirstProvenCrossing is { } trigger && submitTick > trigger.ReceiptTick,
            false,false,log.ToArray(),State());
    }

    private static void Shape(Receipt? e, string caseId)
    {
        if (e is null || !Tag(e.Id) || e.CaseId != caseId || e.ReceiptTick is < 0 or > Window || e.Sequence < 1)
            throw new InvalidDataException("Invalid protective receipt identity.");
        bool order = e.OrderId is { } id && Tag(id) && e.Side == "sell";
        bool typed = e.Kind switch
        {
            "submit" => order && e.Units is > 0 && e.CumulativeFilled is null && e.WorkingLeaves is null && e.Confirmed is null,
            "ack" => order && e.Units is null && e.CumulativeFilled is >= 0 && e.WorkingLeaves is >= 0 && e.Confirmed == true,
            "fill" => order && e.Units is > 0 && e.CumulativeFilled is > 0 && e.WorkingLeaves is null && e.Confirmed == true,
            "cancel" => order && e.Units is null && e.CumulativeFilled is >= 0 && e.WorkingLeaves == 0 && e.Confirmed == true,
            "reject" => order && e.Units is null && e.CumulativeFilled is null && e.WorkingLeaves is null && e.Confirmed == true,
            "visibilityLost" => e.OrderId is null && e.Side is null && e.Units is null && e.CumulativeFilled is null
                && e.WorkingLeaves is null && e.Confirmed is null,
            _ => false
        };
        if (!typed) throw new InvalidDataException("Invalid typed protective receipt.");
    }

    private static bool Tag(string id) => id.Length is >= 1 and <= 32 && char.IsAsciiLetter(id[0]) &&
        id.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
}
