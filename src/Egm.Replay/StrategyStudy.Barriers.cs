using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

internal static partial class StrategyStudy
{
    private const long LabelWindow = 15 * TimeSpan.TicksPerSecond;
    private const long ReferenceLag = TimeSpan.TicksPerSecond;
    private const long LabelHorizon = 7 * TimeSpan.TicksPerSecond;
    private const long MaxCaptureGap = 4 * TimeSpan.TicksPerSecond;
    private const int TargetDistanceCents = 4;
    private const int StopDistanceCents = 4;
    private const string BarrierProtocol = "synthetic-executable-barriers-v1";

    private sealed record BarrierPlanInput(int SchemaVersion, string Protocol, string InputSha256, LabelingCase[] Cases);
    private sealed record LabelingCase(string Id, long ObserverResponseOffsetTicks, long? CaptureCompleteThroughOffsetTicks);
    private sealed record BarrierPlan(string PlanSha256, Dictionary<string, LabelingCase> Cases);
    private sealed record Reference(long QuoteLine, long Sequence, long SourceOffsetTicks, long ReceiptOffsetTicks, int AskCents);
    private sealed record Evidence(long ReceiptOffsetTicks, long[] QuoteLines, int[] BidCents);
    private sealed record LabelResult(string Id, string Split, long ObserverResponseOffsetTicks,
        long? CaptureCompleteThroughOffsetTicks, Reference? Anchor, long? HorizonOffsetTicks, int? TargetBidCents,
        int? StopBidCents, string? Label, string Reason, Evidence? Terminal, long? FaultQuoteLine);

    private static BarrierPlan ReadBarrierPlan(string path, byte[] studyBytes, int caseCount)
    {
        var raw = PaperScenario.ReadBounded(path, "barrierPlanByteLimit", 64 << 10);
        var plan = JsonSerializer.Deserialize<BarrierPlanInput>(raw, QuoteReplayReader.Json);
        if (plan is not { SchemaVersion: 1 } || plan.Protocol != BarrierProtocol || plan.InputSha256 != Digest(studyBytes)
            || plan.Cases.Length != caseCount)
            throw new InvalidDataException("Expected a barrier plan pinned to the exact study manifest and case count.");
        var byId = new Dictionary<string, LabelingCase>(StringComparer.Ordinal);
        foreach (var item in plan.Cases)
            if (item is null || item.ObserverResponseOffsetTicks is < 0 or >= LabelWindow
                || item.CaptureCompleteThroughOffsetTicks is < 0 or >= LabelWindow || !byId.TryAdd(item.Id, item))
                throw new InvalidDataException("Invalid or duplicate barrier plan case.");
        return new(Digest(raw), byId);
    }

    private static object Barriers(string studySha256, BarrierPlan plan, List<LabelResult> rows) => new
    {
        schemaVersion = 1, kind = "syntheticExecutableBarrierLabels", syntheticOnly = true, scorerOnly = true,
        usesForecasts = false, simulatesOrders = false, protocol = BarrierProtocol, studySha256, plan.PlanSha256,
        referenceLagTicks = ReferenceLag, horizonTicksFromAnchorReceipt = LabelHorizon,
        maximumCaptureSpacingTicks = MaxCaptureGap, quoteAgeMs = QuoteAgeMs, targetDistanceCents = TargetDistanceCents,
        stopDistanceCents = StopDistanceCents, labels = rows
    };

    private static LabelResult LabelSession(StudySession session, LabelingCase plan, QuoteAudit[] quotes)
    {
        // The response tick comes from the fixture. No probability, model, fill, outcome or score enters this contract.
        long response = plan.ObserverResponseOffsetTicks;
        long? complete = plan.CaptureCompleteThroughOffsetTicks;
        long Receipt(QuoteAudit a) => (a.Quote.ReceivedAtUtc - session.StartAtUtc).Ticks;
        long Source(QuoteAudit a) => (a.Quote.EventAtUtc - session.StartAtUtc).Ticks;

        Reference? anchor = null;
        long? expiry = null;
        int? target = null, stop = null;
        LabelResult Finish(string reason, string? label = null, Evidence? evidence = null, long? faultLine = null) =>
            new(session.Id, session.Split, response, complete, anchor, expiry, target, stop, label, reason, evidence, faultLine);

        long? lastReceipt = null;
        long? passageSourceFloor = null;
        long? lastSequence = null;
        foreach (var q in quotes)
        {
            if (Receipt(q) > response) break;
            lastSequence = q.Quote.Sequence;
            lastReceipt = Receipt(q);
        }
        if (complete is null || complete < response) return Finish("captureUnverified");

        foreach (var bucket in quotes.Where(q => Receipt(q) > response).GroupBy(Receipt))
        {
            long receipt = bucket.Key;
            if (receipt > (expiry ?? response + ReferenceLag) || receipt > complete) break;
            var values = new List<QuoteAudit>();
            foreach (var q in bucket)
            {
                // Even a new Ready snapshot cannot prove which crossed prices were lost in a sequence jump.
                if (lastSequence.HasValue && q.Quote.Sequence - lastSequence.Value != 1)
                    return Finish("sequenceDiscontinuity", faultLine: q.Line);
                lastSequence = q.Quote.Sequence;
                if (!q.EntryDataReady)
                    return Finish("blockedQuote", faultLine: q.Line);
                // Clean in-flight arrivals affect evidence coverage but cannot supply an action or passage.
                if (Source(q) <= (anchor?.ReceiptOffsetTicks ?? response)) continue;
                if (passageSourceFloor.HasValue && Source(q) <= passageSourceFloor.Value)
                    return Finish("nonAdvancingSourceAtPassage", faultLine: q.Line);
                values.Add(q);
            }
            if (lastReceipt.HasValue && receipt - lastReceipt.Value > MaxCaptureGap)
                return Finish("captureSpacingGap", faultLine: bucket.First().Line);
            lastReceipt = receipt;
            if (anchor is null)
            {
                if (values.Count == 0) continue;
                int ask = Cents(values[0].Quote.Ask);
                if (values.Any(q => Cents(q.Quote.Ask) != ask))
                    return Finish("ambiguousAnchor", faultLine: values[0].Line);
                var first = values[0];
                anchor = new(first.Line, first.Quote.Sequence, Source(first), receipt, ask);
                passageSourceFloor = values.Max(Source);
                expiry = receipt + LabelHorizon;
                target = ask + TargetDistanceCents;
                stop = ask - StopDistanceCents;
                if (stop <= 0) return Finish("nonpositiveStopBarrier", faultLine: first.Line);
                continue; // No quote in the reference receipt bucket can be an after-reference passage.
            }

            if (values.Count == 0) continue;
            passageSourceFloor = values.Max(Source);
            var bidCents = values.Select(a => Cents(a.Quote.Bid)).Distinct().Order().ToArray();
            var evidence = new Evidence(receipt, values.Select(a => a.Line).ToArray(), bidCents);
            if (receipt == expiry)
                return bidCents.Length == 1 ? Finish("exactHorizonBid", "TIMEOUT", evidence)
                    : Finish("ambiguousHorizonBid", evidence: evidence);
            bool above = bidCents.Any(b => b >= target);
            bool below = bidCents.Any(b => b <= stop);
            if (above && below) return Finish("ambiguousOppositeTouches", evidence: evidence);
            if (above) return Finish("firstObservedTarget", "TARGET_FIRST", evidence);
            if (below) return Finish("firstObservedStop", "STOP_FIRST", evidence);
        }

        if (anchor is null)
            return Finish(complete < response + ReferenceLag ? "captureUnverified" : "noAfterResponseReference");
        return Finish(complete < expiry ? "captureUnverified" : "noExactHorizonBid");
    }

    private static int Cents(decimal price) => checked((int)(price * 100m));
}
