using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal static partial class StrategyStudy
{
    private sealed record Selection(SelectorObservation[] Observations, string ObservationSha256, string SelectedArm);
    private sealed record Control(string ConstantArm, ArmResult Outcome, decimal? SelectedMinusControl);
    private sealed record SelectorSession(string Id, string Split, Selection Decision, ArmResult Outcome, Control[] Controls);

    private static string Digest(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));

    // QuoteReplayReader validates non-decreasing receipt order and observes each quote exactly once.
    // Never give Choose the full array, a session key, or even an iterator that could read ahead.
    private static Selection SelectBeforeIntent(DateTimeOffset start, QuoteAudit[] audits)
    {
        var observations = audits.TakeWhile(a => (a.Quote.ReceivedAtUtc - start).Ticks < StrategySelector.CutoffExclusiveTicks)
            .Select(a => new SelectorObservation((a.Quote.ReceivedAtUtc - start).Ticks, a.EntryDataReady,
                a.EntryDataReady ? checked((int)(a.Quote.Bid * 100m)) : null)).ToArray();
        var choice = StrategySelector.Choose(observations);
        return new(observations, Digest(JsonSerializer.SerializeToUtf8Bytes(observations, QuoteReplayReader.Json)), choice);
    }

    // Same session object (not an index into another manifest), after all full-stream frozen arms complete.
    private static SelectorSession ScoreSession(SessionResult session, Selection decision)
    {
        var selected = session.Arms.Single(a => a.Arm == decision.SelectedArm);
        var controls = Arms.Select(name =>
        {
            var baseline = session.Arms.Single(a => a.Arm == name);
            return new Control(name, baseline, selected.ResolvedNet - baseline.ResolvedNet);
        }).ToArray();
        return new(session.Id, session.Split, decision, selected, controls);
    }

    private static object SelectorReport(string inputSha256, List<SelectorSession> sessions)
    {
        var summaries = from split in new[] { "dev", "eval" }
                        let cohort = sessions.Where(s => s.Split == split).ToArray()
                        select new
                        {
                            split, sessionCount = cohort.Length,
                            abstentions = cohort.Count(s => s.Decision.SelectedArm == "noTrade"),
                            selected = Summarize(split, StrategySelector.Policy, cohort.Select(s => s.Outcome).ToArray()),
                            fills = cohort.Sum(s => s.Outcome.FillCount), feesPaid = cohort.Sum(s => s.Outcome.FeesPaid),
                            slippagePaid = cohort.Sum(s => s.Outcome.SlippagePaid),
                            sessionsWithOpenExposure = cohort.Count(s => s.Outcome.RemainingUnits > 0),
                            comparisons = Arms.Select(name =>
                            {
                                var pairs = cohort.Select(s => (s.Id, s.Controls.Single(c => c.ConstantArm == name))).ToArray();
                                var withheld = pairs.Where(p => p.Item2.SelectedMinusControl is null).Select(p => p.Id).ToArray();
                                var subtotal = pairs.Sum(p => p.Item2.SelectedMinusControl ?? 0);
                                return new
                                {
                                    constantArm = name, sessionCount = pairs.Length, bothResolvedSessions = pairs.Length - withheld.Length,
                                    unresolvedSessionIds = withheld, bothResolvedOnlySubtotal = subtotal,
                                    completeNetDifference = withheld.Length == 0 ? (decimal?)subtotal : null
                                };
                            }).ToArray()
                        };
        return new
        {
            schemaVersion = 1, kind = "syntheticStrategySelectorReport", syntheticOnly = true, rankingsComputed = false,
            inputSha256, protocol = Protocol, protocolSha256 = ProtocolSha256, policy = StrategySelector.Policy,
            policyContract = StrategySelector.Contract, policySha256 = Digest(Encoding.UTF8.GetBytes(StrategySelector.Contract)),
            cutoffExclusiveTicks = StrategySelector.CutoffExclusiveTicks, quoteAgeMs = QuoteAgeMs,
            feePerFill = Fee, slippagePerFill = Slippage, sessions, splits = summaries.ToArray()
        };
    }
}
