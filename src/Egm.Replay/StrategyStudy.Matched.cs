namespace Egm.Replay;

internal static partial class StrategyStudy
{
    // Display order and delta orientation only. All arms still use the same frozen execution protocol.
    private static readonly ArmPair[] Pairs =
        [new("fixedEntry", "noTrade"), new("trailingBid", "noTrade"), new("trailingBid", "fixedEntry")];

    private sealed record ArmPair(string Candidate, string Reference);
    private sealed record EventDifference(string Stage, long FirstQuoteLine, long? CandidateQuoteLine, long? ReferenceQuoteLine);
    private sealed record PairedResult(ArmPair Pair, EventDifference? FirstDifferentRecordedEvent,
        string Resolution, decimal? ResolvedNetDifference);
    private sealed record MatchedSession(string Id, string Split, DateTimeOffset StartAtUtc, DateTimeOffset EndAtUtc,
        int QuoteCount, int ReadyQuoteCount, object[] Arms, PairedResult[] Pairs);

    private static MatchedSession MatchSession(SessionResult session, List<ExitArm> audit)
    {
        var arms = session.Arms.Select(arm => SummarizeMatchedArm(arm, audit.Single(a => a.Arm == arm.Arm))).ToArray();
        var pairs = Pairs.Select(p => Compare(p, session.Arms.Single(r => r.Arm == p.Candidate),
            session.Arms.Single(r => r.Arm == p.Reference))).ToArray();
        return new(session.Id, session.Split, session.StartAtUtc, session.EndAtUtc, session.QuoteCount,
            session.ReadyQuoteCount, arms, pairs);
    }

    private static object Matched(string inputSha256, List<MatchedSession> matched)
    {
        var splits = from split in new[] { "dev", "eval" }
                     from pair in Pairs
                     let cohort = matched.Where(s => s.Split == split).ToArray()
                     let rows = cohort.Select(s => s.Pairs.Single(p => p.Pair == pair)).ToArray()
                     let withheld = cohort.Zip(rows).Where(x => x.Second.ResolvedNetDifference is null)
                         .Select(x => x.First.Id).ToArray()
                     select new
                     {
                         split, pair, sessionCount = rows.Length, bothResolvedSessions = rows.Length - withheld.Length,
                         sessionsWithDifferentRecordedEvents = rows.Count(r => r.FirstDifferentRecordedEvent is not null),
                         unresolvedSessionIds = withheld,
                         completeNetDifference = withheld.Length == 0 ? rows.Sum(r => r.ResolvedNetDifference) : null
                     };
        return new
        {
            schemaVersion = 1, kind = "syntheticStrategyMatchedReport", protocol = Protocol, protocolSha256 = ProtocolSha256,
            inputSha256, syntheticOnly = true, rankingsComputed = false, quoteAgeMs = QuoteAgeMs, feePerFill = Fee,
            slippagePerFill = Slippage, differenceBasis = "candidateMinusReferenceOnlyWhenBothResolved",
            sessions = matched, splits = splits.ToArray()
        };
    }

    private static object SummarizeMatchedArm(ArmResult arm, ExitArm audit) => new
    {
        arm.Arm, audit.State, intentQuoteLine = arm.Intent?.Line, entryQuoteLine = arm.Entry?.Line,
        exitQuoteLine = arm.Exit?.Line, arm.FillCount, arm.PeakExposureUnits, arm.RemainingUnits, arm.CashMovement,
        arm.FeesPaid, arm.SlippagePaid, arm.RealizedNet, arm.ResolvedNet, arm.ObservedDrawdown, arm.LastObservedMark,
        unresolvedExitEvidence = audit.State != ExitState.UnresolvedAtSessionEnd ? null : new
        {
            audit.ExitTargetAtUtc, audit.ExitDeadlineAtUtc, postEntryQuoteCount = audit.PostEntryRows.Length,
            postEntryQuotesInsideTimeWindow = audit.PostEntryRows.Count(r => r.SourceAfterExitIntent && r.ArrivedByExitDeadline),
            blockers = audit.PostEntryRows.GroupBy(r => (r.Decision, r.GateVerdict)).Select(g => new
            {
                g.Key.Decision, g.Key.GateVerdict, count = g.Count(),
                firstQuoteLine = g.First().Line, lastQuoteLine = g.Last().Line
            }).ToArray()
        }
    };

    private static PairedResult Compare(ArmPair pair, ArmResult candidate, ArmResult reference)
    {
        var first = Different("intent", candidate.Intent, reference.Intent, e => e.Line)
            ?? Different("entry", candidate.Entry, reference.Entry, e => e.Line)
            ?? Different("exit", candidate.Exit, reference.Exit, e => e.Line);
        string resolution = (candidate.ResolvedNet.HasValue, reference.ResolvedNet.HasValue) switch
        {
            (true, true) => "bothResolved",
            (true, false) => "referenceUnresolved",
            (false, true) => "candidateUnresolved",
            _ => "bothUnresolved"
        };
        return new(pair, first, resolution, candidate.ResolvedNet - reference.ResolvedNet);
    }

    private static EventDifference? Different<T>(string stage, T? candidate, T? reference, Func<T, long> line)
        where T : class
    {
        if (EqualityComparer<T>.Default.Equals(candidate, reference)) return null;
        long? candidateLine = candidate is null ? null : line(candidate);
        long? referenceLine = reference is null ? null : line(reference);
        return new(stage, Math.Min(candidateLine ?? long.MaxValue, referenceLine ?? long.MaxValue),
            candidateLine, referenceLine);
    }
}
