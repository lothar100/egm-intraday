using System.Globalization;
using System.Text.Json;

namespace Egm.Replay;

internal sealed class LatencyStudyRefusal(string message) : IOException(message);

internal static partial class StrategyStudy
{
    private const string LatencyProtocol = "synthetic-entry-latency-sensitivity-v1";
    private const int LatencyPlanByteLimit = 16 << 10;
    private const int LatencyStudyByteLimit = 1 << 20;
    private const int LatencyReportByteLimit = 4 << 20;
    private const long MaximumAuthoredPhaseTicks = 3 * TimeSpan.TicksPerSecond;

    private readonly record struct EntryDelay(long RuleReadyHoldoffTicks, long RequestHandoffHoldoffTicks,
        long LocalAvailabilityTransitTicks);
    private sealed record LatencyCase(string Id, EntryDelay Delay);
    private sealed record LatencyPlan(string RawSha256, string ReferenceCaseId, LatencyCase[] Cases);
    private enum ScheduleState { RequestWithheldAfterCutoff, RequestedButAvailabilityAfterCutoff, AvailableByCutoff }
    private enum EntryDecision
    {
        QuoteGateBlocked, NoModeledRequestByCutoff, NotAvailableByCutoff, ReceiptAfterOriginalCutoff,
        SourceNotAfterModeledAvailability, Filled
    }

    private sealed record EntrySchedule(DateTimeOffset OpportunityReceivedAtUtc, DateTimeOffset OriginalReceiptCutoffAtUtc,
        DateTimeOffset PlannedRuleReadyAtUtc, DateTimeOffset PlannedRequestAtUtc, DateTimeOffset PlannedLocalAvailabilityAtUtc,
        DateTimeOffset? RuleReadyInModelAtUtc, DateTimeOffset? RequestedInModelAtUtc, DateTimeOffset? OrderAvailableInModelAtUtc,
        ScheduleState State);
    private sealed record EntryStep(long Line, QuoteResult GateVerdict, bool? SourceAfterModeledAvailability,
        bool ReceiptByOriginalCutoff, EntryDecision Decision);
    private sealed class EntryTrace
    {
        internal EntrySchedule? Schedule { get; set; }
        internal List<EntryStep> Steps { get; } = [];
    }

    private sealed record EntryObservation(RecordedQuoteAnchor Quote, QuoteResult GateVerdict,
        bool? SourceAfterModeledAvailability, bool ReceiptByOriginalCutoff, EntryDecision Decision);
    private sealed record EntryCount(EntryDecision Decision, int Rows);
    private sealed record EntryGateBlock(QuoteResult GateVerdict, int Rows);
    private sealed record LatencyArm(string Arm, ExitState TerminalState, RecordedQuoteAnchor? Opportunity,
        EntrySchedule? Schedule, RecordedQuoteAnchor? Entry, DateTimeOffset? ExitTargetAtUtc,
        DateTimeOffset? ExitReceiptCutoffAtUtc, RecordedQuoteAnchor? Exit, int FillCount, int RemainingUnits,
        decimal CashMovement, decimal FeesPaid, decimal SlippagePaid, decimal RealizedNet, decimal? ResolvedNet,
        CostMark? LastHypotheticalMark, bool OpportunityAnchorChanged, bool EntryAnchorChanged, bool ExitAnchorChanged,
        EntryCount[] PostOpportunityRowsByDecision, EntryGateBlock[] PostOpportunityQuoteGateBlocks,
        EntryObservation? ReferenceEntryInThisCase,
        EntryObservation? FirstInFlightEarlierSource, EntryObservation? FirstReadySourceAtAvailability,
        decimal? ResolvedNetDeltaFromReference);
    private sealed record LatencyCaseResult(string Id, LatencyArm[] Arms);
    private sealed record LatencySession(string Id, string Split, string QuoteTapeSha256, LatencyCaseResult[] Cases);

    internal static void WriteEntryLatency(string studyPath, string expectedStudy, string planPath,
        string expectedPlan, Stream output)
    {
        if (!PinnedSyntheticInput.IsPin(expectedStudy) || !PinnedSyntheticInput.IsPin(expectedPlan))
            throw new LatencyStudyRefusal("expected two independently retained lowercase SHA-256 pins");
        var plan = ReadLatencyPlan(PinnedSyntheticInput.Read(planPath, LatencyPlanByteLimit, expectedPlan, "plan"),
            expectedStudy, expectedPlan);
        var bytes = PinnedSyntheticInput.Read(studyPath, LatencyStudyByteLimit, expectedStudy, "study");
        WriteCore(bytes, output, StrategyProjection.EntryLatency, latencyPlan: plan);
    }

    private static LatencyPlan ReadLatencyPlan(byte[] bytes, string expectedStudy, string planSha)
    {
        using var doc = JsonDocument.Parse(bytes, new JsonDocumentOptions { AllowDuplicateProperties = false, MaxDepth = 8 });
        var plan = doc.RootElement;
        if (!HasExactFields(plan, "schemaVersion", "protocol", "studySha256", "referenceCaseId", "cases") ||
            !ExactTickInteger(plan.GetProperty("schemaVersion"), 1, out var schemaVersion) || schemaVersion != 1 ||
            !HasString(plan, "protocol", LatencyProtocol) ||
            plan.GetProperty("referenceCaseId").ValueKind != JsonValueKind.String ||
            plan.GetProperty("cases") is not { ValueKind: JsonValueKind.Array } all || all.GetArrayLength() is < 2 or > 8)
            throw new LatencyStudyRefusal("unexpected bounded entry-latency plan");
        if (!HasString(plan, "studySha256", expectedStudy))
            throw new LatencyStudyRefusal("entry-latency plan does not bind the independently pinned study");

        var reference = plan.GetProperty("referenceCaseId").GetString()!;
        var seenIds = new HashSet<string>(StringComparer.Ordinal);
        var seenDelays = new HashSet<EntryDelay>();
        var cases = new List<LatencyCase>();
        foreach (var item in all.EnumerateArray())
        {
            if (!HasExactFields(item, "id", "ruleReadyHoldoffTicks", "requestHandoffHoldoffTicks", "localAvailabilityTransitTicks") ||
                item.GetProperty("id").ValueKind != JsonValueKind.String ||
                !ExactTickInteger(item.GetProperty("ruleReadyHoldoffTicks"), MaximumAuthoredPhaseTicks, out var rule) ||
                !ExactTickInteger(item.GetProperty("requestHandoffHoldoffTicks"), MaximumAuthoredPhaseTicks, out var handoff) ||
                !ExactTickInteger(item.GetProperty("localAvailabilityTransitTicks"), MaximumAuthoredPhaseTicks, out var transit))
                throw new LatencyStudyRefusal("expected bounded canonical integer ticks in each entry-latency case");
            var id = item.GetProperty("id").GetString()!;
            var delay = new EntryDelay(rule, handoff, transit);
            if (id.Length is < 1 or > 32 || id[0] is < 'a' or > 'z' ||
                id.Any(c => c is not (>= 'a' and <= 'z' or >= '0' and <= '9' or '-')) ||
                !seenIds.Add(id) || !seenDelays.Add(delay))
                throw new LatencyStudyRefusal("case IDs and authored phase tuples must be unique and canonical");
            cases.Add(new(id, delay));
        }
        if (!cases.Any(c => c.Id == reference && c.Delay == default))
            throw new LatencyStudyRefusal("reference case must have zero authored delay in every phase");
        return new(planSha, reference, cases.OrderBy(c => c.Id, StringComparer.Ordinal).ToArray());
    }

    private static bool ExactTickInteger(JsonElement value, long max, out long ticks)
    {
        ticks = 0;
        return value.ValueKind == JsonValueKind.Number && value.TryGetInt64(out ticks) &&
            ticks >= 0 && ticks <= max && value.GetRawText() == ticks.ToString(CultureInfo.InvariantCulture);
    }

    private static EntrySchedule ScheduleEntry(DateTimeOffset trigger, EntryDelay delay)
    {
        var cutoff = trigger.AddSeconds(EntryReceiptWindowSeconds);
        var ready = trigger.AddTicks(delay.RuleReadyHoldoffTicks);
        var request = ready.AddTicks(delay.RequestHandoffHoldoffTicks);
        var available = request.AddTicks(delay.LocalAvailabilityTransitTicks);
        // A clock planned past the cutoff is not an event in the retained model.
        // Equality is in budget even though a fresh fill remains impossible when
        // order availability and the last permissible receipt coincide.
        return new(trigger, cutoff, ready, request, available,
            ready <= cutoff ? ready : null, request <= cutoff ? request : null, available <= cutoff ? available : null,
            request > cutoff ? ScheduleState.RequestWithheldAfterCutoff :
            available > cutoff ? ScheduleState.RequestedButAvailabilityAfterCutoff : ScheduleState.AvailableByCutoff);
    }

    private static EntryDecision EvaluateEntry(QuoteAudit quote, EntrySchedule clocks, EntryTrace? history)
    {
        bool? sourceAfter = clocks.OrderAvailableInModelAtUtc is { } available ?
            quote.Quote.EventAtUtc > available : null;
        bool receiptInWindow = quote.Quote.ReceivedAtUtc <= clocks.OriginalReceiptCutoffAtUtc;
        var decision = !quote.EntryDataReady ? EntryDecision.QuoteGateBlocked :
            clocks.RequestedInModelAtUtc is null ? EntryDecision.NoModeledRequestByCutoff :
            clocks.OrderAvailableInModelAtUtc is null ? EntryDecision.NotAvailableByCutoff :
            !receiptInWindow ? EntryDecision.ReceiptAfterOriginalCutoff :
            sourceAfter is not true ? EntryDecision.SourceNotAfterModeledAvailability : EntryDecision.Filled;
        history?.Steps.Add(new(quote.Line, quote.Result, sourceAfter, receiptInWindow, decision));
        return decision;
    }

    private static LatencySession CompareEntryLatencies(StudySession session, JsonElement rawQuotes, QuoteAudit[] quotes,
        LatencyPlan plan)
    {
        var anchors = BindQuoteAnchors(session, quotes);
        RecordedQuoteAnchor? At(long? line) => line is { } i ? anchors[checked((int)i - 1)] : null;

        var baseRuns = RunCase(default);
        var cases = new List<LatencyCaseResult>(plan.Cases.Length);
        foreach (var item in plan.Cases)
        {
            var runs = item.Id == plan.ReferenceCaseId ? baseRuns : RunCase(item.Delay);
            var results = new LatencyArm[Arms.Length];
            for (int i = 0; i < results.Length; i++)
            {
                var (arm, trace) = runs[i];
                var (reference, _) = baseRuns[i];
                var entry = At(arm.Entry?.Line);
                bool entryChanged = entry != At(reference.Entry?.Line);
                EntryObservation? Observation(EntryStep? row) => row is null ? null :
                    new(At(row.Line)!, row.GateVerdict, row.SourceAfterModeledAvailability, row.ReceiptByOriginalCutoff, row.Decision);

                var referenceRow = entryChanged && reference.Entry is { } baseEntry ?
                    trace.Steps.Find(row => row.Line == baseEntry.Line) : null;
                var available = trace.Schedule?.OrderAvailableInModelAtUtc;
                var earlierSource = available is { } t ? trace.Steps.Find(row =>
                    row.Decision == EntryDecision.SourceNotAfterModeledAvailability &&
                    At(row.Line)!.EventAtUtc < t && At(row.Line)!.ReceivedAtUtc > t) : null;
                var exactSource = available is { } u ? trace.Steps.Find(row =>
                    row.Decision == EntryDecision.SourceNotAfterModeledAvailability &&
                    At(row.Line)!.EventAtUtc == u) : null;
                var lastHypothetical = arm.Marks.LastOrDefault(mark => mark.Line != arm.Exit?.Line);
                CostMark? mark = lastHypothetical is null ? null :
                    new(At(lastHypothetical.Line)!, lastHypothetical.NetLiquidationPnl);

                results[i] = new(Arms[i], TerminalState(arm), At(arm.Intent?.Line), trace.Schedule, entry,
                    arm.ExitTargetAtUtc, arm.ExitTargetAtUtc?.AddSeconds(ExitReceiptWindowSeconds), At(arm.Exit?.Line),
                    arm.FillCount, arm.RemainingUnits, arm.CashMovement, arm.FeesPaid, arm.SlippagePaid, arm.RealizedNet,
                    arm.ResolvedNet, mark, At(arm.Intent?.Line) != At(reference.Intent?.Line), entryChanged,
                    At(arm.Exit?.Line) != At(reference.Exit?.Line),
                    trace.Steps.GroupBy(row => row.Decision).OrderBy(group => group.Key)
                        .Select(group => new EntryCount(group.Key, group.Count())).ToArray(),
                    trace.Steps.Where(row => row.Decision == EntryDecision.QuoteGateBlocked)
                        .GroupBy(row => row.GateVerdict).OrderBy(group => group.Key)
                        .Select(group => new EntryGateBlock(group.Key, group.Count())).ToArray(),
                    Observation(referenceRow), Observation(earlierSource), Observation(exactSource),
                    arm.ResolvedNet is decimal got && reference.ResolvedNet is decimal original ? got - original : null);
            }
            cases.Add(new(item.Id, results));
        }
        return new(session.Id, session.Split, RawJsonSha256(rawQuotes), cases.ToArray());

        (ArmResult, EntryTrace)[] RunCase(EntryDelay delay) => Arms.Select(arm =>
        {
            var trace = new EntryTrace();
            return (Simulate(arm, session.StartAtUtc, quotes, LegacyCosts, null, delay, trace), trace);
        }).ToArray();
    }

    private static object EntryLatencyReport(string studySha, LatencyPlan plan, List<LatencySession> sessions)
    {
        var paired = new List<object>();
        for (int i = 0; i < plan.Cases.Length; i++)
        {
            foreach (var split in new[] { "dev", "eval" })
            {
                var windows = sessions.Where(s => s.Split == split).ToArray();
                for (int j = 0; j < Arms.Length; j++)
                {
                    var deltas = windows.Select(s => (s.Id, s.Cases[i].Arms[j].ResolvedNetDeltaFromReference)).ToArray();
                    var matched = deltas.Where(row => row.ResolvedNetDeltaFromReference.HasValue).ToArray();
                    decimal? subtotal = matched.Length == 0 ? null :
                        matched.Sum(row => row.ResolvedNetDeltaFromReference!.Value);
                    paired.Add(new
                    {
                        caseId = plan.Cases[i].Id, split, arm = Arms[j], sessionCount = windows.Length,
                        matchedResolvedSessions = matched.Length,
                        unmatchedSessionIds = deltas.Where(row => !row.ResolvedNetDeltaFromReference.HasValue)
                            .Select(row => row.Id).ToArray(),
                        matchedResolvedDeltaSubtotal = subtotal,
                        completePairedDelta = matched.Length == windows.Length ? subtotal : null
                    });
                }
            }
        }
        return new
        {
            schemaVersion = 1, kind = "syntheticEntryLatencySensitivity", protocol = LatencyProtocol,
            baseStrategyProtocol = Protocol, baseStrategyProtocolSha256 = ProtocolSha256,
            studySha256 = studySha, planSha256 = plan.RawSha256, source = "synthetic-strategy", instrument = "DEMO",
            units = "fictionalQuoteUnits", timing = "authoredTicksOnRecordedFixtureClockNotMeasured",
            quoteAgeMs = QuoteAgeMs, nanosecondsPerTick = 100, entryWindowTicks = EntryReceiptWindowSeconds * TimeSpan.TicksPerSecond,
            exitTargetDelayTicks = ExitTargetDelaySeconds * TimeSpan.TicksPerSecond,
            exitReceiptWindowTicks = ExitReceiptWindowSeconds * TimeSpan.TicksPerSecond,
            feePerFill = Fee, slippagePerFill = Slippage, syntheticOnly = true, descriptiveOnly = true,
            sendsOrders = false, invokesModels = false, blindedHoldout = false, rankingsComputed = false,
            referenceCaseId = plan.ReferenceCaseId, cases = plan.Cases, sessions, paired
        };
    }
}
