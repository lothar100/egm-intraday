using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

internal sealed record StudyInput(int SchemaVersion, StudySession?[] Sessions);
internal sealed record StudySession(string Id, string Split, DateTimeOffset StartAtUtc, JsonElement[] Quotes);

internal enum StrategyProjection { Study, ExitAudit, Matched, Selector, BarrierLabels, BlockOmission, CostSensitivity, EntryLatency }

internal static partial class StrategyStudy
{
    private const string Protocol = "synthetic-strategy-v1";
    private const string ProtocolSha256 = "e260a8dbbc9d8cd593b1fa7eca54214dd72e7baa1684a300a36f853a1976f634";
    private const int QuoteAgeMs = 250;
    private const decimal Fee = 0.01m;
    private const decimal Slippage = 0.01m;
    private static readonly ExecutionCosts LegacyCosts = new(Fee, Slippage);
    private const decimal TrailingThreshold = 0.04m;
    private const int EntryReceiptWindowSeconds = 2;
    private const int ExitTargetDelaySeconds = 4;
    private const int ExitReceiptWindowSeconds = 3;
    private static readonly string[] Arms = ["noTrade", "fixedEntry", "trailingBid"];

    internal static void Write(string path, Stream output, StrategyProjection projection,
        string? planPath = null, string? blockCase = null) =>
        WriteCore(PaperScenario.ReadBounded(path, "studyByteLimit"), output, projection, planPath, blockCase);

    private static void WriteCore(byte[] bytes, Stream output, StrategyProjection projection,
        string? planPath = null, string? blockCase = null, CostPlan? costPlan = null, LatencyPlan? latencyPlan = null)
    {
        bool matchPairs = projection is StrategyProjection.Matched or StrategyProjection.BlockOmission;
        bool explainExits = projection == StrategyProjection.ExitAudit || matchPairs;
        using var document = JsonDocument.Parse(bytes, new JsonDocumentOptions { AllowDuplicateProperties = false });
        var input = document.RootElement.Deserialize<StudyInput>(QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Sessions.Length: >= 2 and <= 32 })
            throw new InvalidDataException("Expected study schemaVersion 1 and 2 to 32 sessions.");
        var barrierPlan = projection == StrategyProjection.BarrierLabels
            ? ReadBarrierPlan(planPath!, bytes, input.Sessions.Length) : null;
        var barrierSessions = barrierPlan is null ? null : new List<LabelResult>(input.Sessions.Length);
        var sessions = new List<SessionResult>(input.Sessions.Length);
        var costSessions = costPlan is null ? null : new List<CostSession>(input.Sessions.Length);
        var latencySessions = latencyPlan is null ? null : new List<LatencySession>(input.Sessions.Length);
        var exitSessions = projection == StrategyProjection.ExitAudit ? new List<ExitSession>(input.Sessions.Length) : null;
        var matchedSessions = matchPairs ? new List<MatchedSession>(input.Sessions.Length) : null;
        var selectorSessions = projection == StrategyProjection.Selector ? new List<SelectorSession>(input.Sessions.Length) : null;
        var ids = new HashSet<string>(StringComparer.Ordinal);
        DateTimeOffset? previousEnd = null;
        bool sawDev = false, sawEval = false;
        var rawSessions = document.RootElement.GetProperty("sessions");
        var blockPlan = projection == StrategyProjection.BlockOmission
            ? ReadBlockPlan(planPath!, blockCase!, bytes, input, rawSessions) : null;
        for (int i = 0; i < input.Sessions.Length; ++i)
        {
            var session = input.Sessions[i];
            if (session is null || session.Id.Length is < 1 or > 32 ||
                session.Id.Any(c => !char.IsAsciiLetterOrDigit(c) && c is not ('-' or '_')) || !ids.Add(session.Id))
                throw new InvalidDataException("Expected unique short ASCII study session IDs.");
            if (session.Split == "dev" && !sawEval) sawDev = true;
            else if (session.Split == "eval") sawEval = true;
            else throw new InvalidDataException("Expected dev sessions followed by eval sessions.");
            if (!ExactInput.UtcHasExactTick(rawSessions[i].GetProperty("startAtUtc")))
                throw new InvalidDataException($"Session {session.Id}: timestamp precision exceeds a 100 ns tick.");
            if (session.StartAtUtc < previousEnd || session.StartAtUtc > DateTimeOffset.MaxValue.AddSeconds(-15))
                throw new InvalidDataException($"Session {session.Id}: invalid or overlapping window.");
            if (session.Quotes.Length is < 1 or > 128)
                throw new InvalidDataException($"Session {session.Id}: require 1 to 128 quotes.");
            var end = session.StartAtUtc.AddSeconds(15);
            previousEnd = end;
            var audits = ReadSession(session, end);
            if (costPlan is not null)
            {
                costSessions!.Add(CompareCosts(session, rawSessions[i].GetProperty("quotes"), audits, costPlan));
                continue;
            }
            if (latencyPlan is not null)
            {
                latencySessions!.Add(CompareEntryLatencies(session, rawSessions[i].GetProperty("quotes"), audits, latencyPlan));
                continue;
            }
            if (barrierPlan is not null)
            {
                if (!barrierPlan.Cases.TryGetValue(session.Id, out var labelingCase))
                    throw new InvalidDataException($"Missing barrier plan case: {session.Id}.");
                barrierSessions!.Add(LabelSession(session, labelingCase, audits));
                continue;
            }
            var decision = selectorSessions is null ? null : SelectBeforeIntent(session.StartAtUtc, audits);
            var exitArms = explainExits ? new List<ExitArm>(Arms.Length) : null;
            var arms = new ArmResult[Arms.Length];
            for (int j = 0; j < Arms.Length; ++j)
            {
                var rows = explainExits ? new List<ExitRow>() : null;
                arms[j] = Simulate(Arms[j], session.StartAtUtc, audits, LegacyCosts, rows);
                if (exitArms is not null)
                    exitArms.Add(Explain(arms[j], rows!));
            }
            var sessionResult = new SessionResult(session.Id, session.Split, session.StartAtUtc, end, audits.Length,
                audits.Count(q => q.EntryDataReady), arms);
            sessions.Add(sessionResult);
            if (decision is not null) selectorSessions!.Add(ScoreSession(sessionResult, decision));
            if (exitSessions is not null)
                exitSessions.Add(new(session.Id, session.Split, session.StartAtUtc, end, exitArms!.ToArray()));
            if (matchedSessions is not null)
                matchedSessions.Add(MatchSession(sessionResult, exitArms!));
        }
        if (!sawDev || !sawEval)
            throw new InvalidDataException("Both dev and eval must be nonempty.");

        var totals = from split in new[] { "dev", "eval" }
                     from arm in Arms
                     let results = sessions.Where(s => s.Split == split).Select(s => s.Arms.Single(r => r.Arm == arm)).ToArray()
                     select Summarize(split, arm, results);
        var inputSha256 = Convert.ToHexStringLower(SHA256.HashData(bytes));
        object report = projection switch
        {
            StrategyProjection.EntryLatency => EntryLatencyReport(inputSha256, latencyPlan!, latencySessions!),
            StrategyProjection.CostSensitivity => CostReport(inputSha256, costPlan!, costSessions!),
            StrategyProjection.BarrierLabels => Barriers(inputSha256, barrierPlan!, barrierSessions!),
            StrategyProjection.ExitAudit => new
            {
                schemaVersion = 1, kind = "syntheticStrategyExitAudit", protocol = Protocol, protocolSha256 = ProtocolSha256,
                inputSha256, syntheticOnly = true, quoteAgeMs = QuoteAgeMs, feePerFill = Fee, slippagePerFill = Slippage,
                sessions = exitSessions
            },
            StrategyProjection.Selector => SelectorReport(inputSha256, selectorSessions!),
            StrategyProjection.Matched => Matched(inputSha256, matchedSessions!),
            StrategyProjection.BlockOmission => BlockOmissions(inputSha256, blockPlan!, matchedSessions!),
            _ => new
            {
                schemaVersion = 1, kind = "syntheticStrategyStudy", protocol = Protocol, protocolSha256 = ProtocolSha256,
                inputSha256,
                syntheticOnly = true, quoteAgeMs = QuoteAgeMs, feePerFill = Fee, slippagePerFill = Slippage,
                sessions, totals = totals.ToArray()
            }
        };
        var serialized = JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json);
        if (projection == StrategyProjection.CostSensitivity && serialized.Length >= CostReportByteLimit)
            throw new CostStudyRefusal("cost sensitivity report exceeded its byte budget");
        if (projection == StrategyProjection.EntryLatency && serialized.Length >= LatencyReportByteLimit)
            throw new LatencyStudyRefusal("entry-latency report exceeded its byte budget");
        output.Write(serialized);
        output.WriteByte((byte)'\n');
    }

    private static QuoteAudit[] ReadSession(StudySession session, DateTimeOffset end)
    {
        var reader = new QuoteReplayReader(QuoteAgeMs);
        try
        {
            return reader.Read(session.Quotes.Select(q => q.GetRawText())).Select(audit =>
            {
                var q = audit.Quote;
                if (q.Source != "synthetic-strategy" || q.Instrument != "DEMO")
                    throw new InvalidDataException("Only synthetic-strategy / DEMO is supported.");
                if (audit.Line == 1 && q.Kind != QuoteKind.Snapshot)
                    throw new InvalidDataException("Session must begin with a snapshot.");
                if (q.ReceivedAtUtc < session.StartAtUtc || q.ReceivedAtUtc >= end ||
                    q.EventAtUtc < session.StartAtUtc || q.EventAtUtc >= end)
                    throw new InvalidDataException("Quote outside its half-open session window.");
                var raw = session.Quotes[checked((int)audit.Line - 1)];
                if (!ExactInput.UtcHasExactTick(raw.GetProperty("eventAtUtc")) || !ExactInput.UtcHasExactTick(raw.GetProperty("receivedAtUtc")))
                    throw new InvalidDataException("Timestamp precision exceeds a 100 ns tick.");
                if (!StudyPrice(q.Bid, raw.GetProperty("bid")) || !StudyPrice(q.Ask, raw.GetProperty("ask")))
                    throw new InvalidDataException("Unsupported study price; positive values must be penny ticks at most 10000.");
                return audit;
            }).ToArray();
        }
        catch (Exception e) when (e is JsonException or InvalidOperationException or InvalidDataException)
        {
            throw new InvalidDataException($"Session {session.Id}, quote line {reader.LineNumber}: {e.Message}", e);
        }
    }

    private static bool StudyPrice(decimal price, JsonElement token) =>
        token.GetRawText()[0] == '-' || (price <= 10000 && ExactInput.HasDecimalScale(token, 2));

    private readonly record struct ExecutionCosts(decimal Fee, decimal Slippage);

    private static ArmResult Simulate(string arm, DateTimeOffset start, QuoteAudit[] audits,
        ExecutionCosts costs, List<ExitRow>? exitRows, EntryDelay delay = default, EntryTrace? entryTrace = null)
    {
        Signal? intent = null;
        EntrySchedule? entrySchedule = null;
        Fill? entry = null, exit = null;
        DateTimeOffset? exitTarget = null;
        var history = new Queue<decimal>(3);
        var marks = new List<Mark>();
        decimal peak = 0, drawdown = 0;
        foreach (var a in audits)
        {
            if (arm == "noTrade" || exit is not null) break;
            var q = a.Quote;
            if (entry is not null)
            {
                var target = exitTarget!.Value;
                bool salePricePositive = q.Bid > costs.Slippage;
                bool sourceAfterTarget = q.EventAtUtc > target;
                bool arrivedByDeadline = q.ReceivedAtUtc <= target.AddSeconds(ExitReceiptWindowSeconds);
                bool marked = a.EntryDataReady && salePricePositive;
                var decision = !a.EntryDataReady ? ExitDecision.QuoteGateBlocked
                    : !salePricePositive ? ExitDecision.NonpositiveSlippedBid
                    : !arrivedByDeadline ? ExitDecision.ReceivedAfterDeadline
                    : !sourceAfterTarget ? ExitDecision.SourceNotAfterExitIntent : ExitDecision.Filled;
                if (decision == ExitDecision.Filled)
                    exit = FillAt(a, q.Bid, costs, buy: false);
                exitRows?.Add(new(a.Line, q.Sequence, q.EventAtUtc, q.ReceivedAtUtc, a.Result,
                    salePricePositive, sourceAfterTarget, arrivedByDeadline, decision, marked));
                if (!marked) continue;
            }
            else if (intent is not null)
            {
                if (!a.EntryDataReady) history.Clear();
                var decision = EvaluateEntry(a, entrySchedule!, entryTrace);
                if (decision != EntryDecision.Filled) continue;
                entry = FillAt(a, q.Ask, costs, buy: true);
                exitTarget = q.ReceivedAtUtc.AddSeconds(ExitTargetDelaySeconds);
                if (q.Bid <= costs.Slippage) continue;
            }
            else if (!a.EntryDataReady)
            {
                history.Clear();
                continue;
            }
            else
            {
                if (history.Count == 3) history.Dequeue();
                history.Enqueue(q.Bid);
                if (q.ReceivedAtUtc >= start.AddSeconds(2) && q.ReceivedAtUtc <= start.AddSeconds(5) &&
                    (arm == "fixedEntry" || (history.Count == 3 && q.Bid - history.Peek() >= TrailingThreshold)))
                {
                    intent = new(a.Line, q.EventAtUtc, q.ReceivedAtUtc, q.Bid);
                    entrySchedule = ScheduleEntry(q.ReceivedAtUtc, delay);
                    if (entryTrace is not null) entryTrace.Schedule = entrySchedule;
                }
                continue; // An intent never consumes the quote that produced it.
            }

            decimal liquidationNet = (exit?.Price ?? (q.Bid - costs.Slippage)) - costs.Fee - entry.Price - entry.Fee;
            peak = Math.Max(peak, liquidationNet);
            drawdown = Math.Max(drawdown, peak - liquidationNet);
            marks.Add(new(a.Line, q.ReceivedAtUtc, liquidationNet));
        }

        decimal cash = (exit is null ? 0 : exit.Price - exit.Fee) - (entry is null ? 0 : entry.Price + entry.Fee);
        int fills = (entry is null ? 0 : 1) + (exit is null ? 0 : 1);
        bool open = entry is not null && exit is null;
        return new(arm, intent, entry, exitTarget, exit, fills, entry is null ? 0 : 1, open ? 1 : 0,
            cash, costs.Fee * fills, costs.Slippage * fills, exit is null ? 0 : cash, open ? null : cash,
            drawdown, marks.ToArray(), marks.LastOrDefault());
    }

    private static Fill FillAt(QuoteAudit a, decimal quotedSide, ExecutionCosts costs, bool buy) =>
        new(a.Line, a.Quote.EventAtUtc, a.Quote.ReceivedAtUtc, quotedSide, quotedSide + (buy ? costs.Slippage : -costs.Slippage), costs.Fee);

    private static ExitState TerminalState(ArmResult arm) => arm.Exit is not null ? ExitState.PositionClosed
        : arm.Entry is not null ? ExitState.UnresolvedAtSessionEnd
        : arm.Intent is not null ? ExitState.IntentUnfilled : ExitState.NoIntent;

    private static ExitArm Explain(ArmResult arm, List<ExitRow> rows) =>
        new(arm.Arm, TerminalState(arm), arm.Intent, arm.Entry, arm.ExitTargetAtUtc,
            arm.ExitTargetAtUtc?.AddSeconds(ExitReceiptWindowSeconds),
            arm.Exit, arm.RemainingUnits, arm.CashMovement, arm.FeesPaid, arm.SlippagePaid, arm.RealizedNet,
            arm.ResolvedNet, arm.LastObservedMark, rows.ToArray());

    private static object Summarize(string split, string arm, ArmResult[] results)
    {
        int resolved = results.Count(r => r.ResolvedNet.HasValue);
        decimal subtotal = results.Sum(r => r.ResolvedNet ?? 0);
        return new
        {
            split, arm, sessionCount = results.Length, attempts = results.Count(r => r.Intent is not null),
            entries = results.Count(r => r.Entry is not null), exits = results.Count(r => r.Exit is not null),
            resolvedSessions = resolved, unresolvedSessions = results.Length - resolved, resolvedOnlySubtotal = subtotal,
            completeNet = resolved == results.Length ? (decimal?)subtotal : null,
            worstObservedDrawdown = results.Max(r => r.ObservedDrawdown), maxExposureUnits = results.Max(r => r.PeakExposureUnits)
        };
    }

    private sealed record SessionResult(string Id, string Split, DateTimeOffset StartAtUtc, DateTimeOffset EndAtUtc,
        int QuoteCount, int ReadyQuoteCount, ArmResult[] Arms);
    private sealed record Signal(long Line, DateTimeOffset EventAtUtc, DateTimeOffset ReceivedAtUtc, decimal Bid);
    private sealed record Fill(long Line, DateTimeOffset EventAtUtc, DateTimeOffset ReceivedAtUtc, decimal QuotedPrice,
        decimal Price, decimal Fee);
    private sealed record Mark(long Line, DateTimeOffset ReceivedAtUtc, decimal NetLiquidationPnl);
    private sealed record ArmResult(string Arm, Signal? Intent, Fill? Entry, DateTimeOffset? ExitTargetAtUtc, Fill? Exit,
        int FillCount, int PeakExposureUnits, int RemainingUnits, decimal CashMovement, decimal FeesPaid, decimal SlippagePaid,
        decimal RealizedNet, decimal? ResolvedNet, decimal ObservedDrawdown, Mark[] Marks, Mark? LastObservedMark);
    private enum ExitDecision { QuoteGateBlocked, NonpositiveSlippedBid, ReceivedAfterDeadline, SourceNotAfterExitIntent, Filled }
    private enum ExitState { NoIntent, IntentUnfilled, PositionClosed, UnresolvedAtSessionEnd }
    private sealed record ExitSession(string Id, string Split, DateTimeOffset StartAtUtc, DateTimeOffset EndAtUtc, ExitArm[] Arms);
    private sealed record ExitArm(string Arm, ExitState State, Signal? Intent, Fill? Entry, DateTimeOffset? ExitTargetAtUtc,
        DateTimeOffset? ExitDeadlineAtUtc, Fill? Exit, int RemainingUnits, decimal CashMovement, decimal FeesPaid,
        decimal SlippagePaid, decimal RealizedNet, decimal? ResolvedNet, Mark? LastObservedMark, ExitRow[] PostEntryRows);
    private sealed record ExitRow(long Line, long Sequence, DateTimeOffset EventAtUtc, DateTimeOffset ReceivedAtUtc,
        QuoteResult GateVerdict, bool SlippedBidPositive, bool SourceAfterExitIntent, bool ArrivedByExitDeadline,
        ExitDecision Decision, bool Marked);
}
