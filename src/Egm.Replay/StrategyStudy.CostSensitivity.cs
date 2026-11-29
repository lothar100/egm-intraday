using System.Globalization;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal static partial class StrategyStudy
{
    private const string CostProtocol = "synthetic-execution-cost-sensitivity-v1";
    private const int CostPlanByteLimit = 16 << 10;
    private const int CostStudyByteLimit = 1 << 20;
    private const int CostCentsLimit = 10_000;
    private const int CostReportByteLimit = 2 << 20;

    private sealed record CostPlan(string RawSha256, string ReferenceCaseId, CostCase[] Cases);
    private sealed record CostCase(string Id, int FeeCents, int SlippageCents)
    {
        internal ExecutionCosts Costs => new(FeeCents / 100m, SlippageCents / 100m);
    }

    private sealed record CostSession(string Id, string Split, string QuoteTapeSha256, CostCaseResult[] Cases);
    private sealed record CostCaseResult(string Id, CostArmResult[] Arms);
    private sealed record RecordedQuoteAnchor(long Line, long Sequence, DateTimeOffset EventAtUtc,
        DateTimeOffset ReceivedAtUtc, string RawQuoteSha256);
    private sealed record CostFill(RecordedQuoteAnchor Quote, decimal QuotedPrice, decimal ModeledPrice, decimal Fee);
    private sealed record CostMark(RecordedQuoteAnchor Quote, decimal HypotheticalNetLiquidation);
    private sealed record ReferenceExitObservation(RecordedQuoteAnchor Quote, QuoteResult GateVerdict,
        bool SlippedBidPositive, bool SourceAfterExitIntent, bool ArrivedByExitDeadline, ExitDecision Decision, bool Marked);
    private sealed record CostArmResult(string Arm, ExitState TerminalState, RecordedQuoteAnchor? Intent, CostFill? Entry,
        CostFill? Exit, DateTimeOffset? ExitTargetAtUtc, int FillCount, int RemainingUnits, decimal CashMovement,
        decimal FeesPaid, decimal SlippagePaid, decimal RealizedNet, decimal? ResolvedNet,
        CostMark? LastHypotheticalMark, bool IntentAnchorChanged, bool EntryAnchorChanged, bool ExitAnchorChanged,
        ReferenceExitObservation? ReferenceExitInThisCase, decimal? ResolvedNetDeltaFromReference);

    internal static void WriteCostSensitivity(string studyPath, string expectedStudy, string planPath,
        string expectedPlan, Stream output)
    {
        if (!PinnedSyntheticInput.IsPin(expectedStudy) || !PinnedSyntheticInput.IsPin(expectedPlan))
            throw new CostStudyRefusal("expected two independently retained lowercase SHA-256 pins");
        var planBytes = PinnedSyntheticInput.Read(planPath, CostPlanByteLimit, expectedPlan, "plan");
        var plan = ReadCostPlan(planBytes, expectedStudy, expectedPlan);
        var bytes = PinnedSyntheticInput.Read(studyPath, CostStudyByteLimit, expectedStudy, "study");
        WriteCore(bytes, output, StrategyProjection.CostSensitivity, costPlan: plan);
    }

    private static CostPlan ReadCostPlan(byte[] bytes, string studySha256, string planSha256)
    {
        using var doc = JsonDocument.Parse(bytes, new JsonDocumentOptions { AllowDuplicateProperties = false, MaxDepth = 8 });
        var input = doc.RootElement;
        if (!HasExactFields(input, "schemaVersion", "protocol", "studySha256", "referenceCaseId", "cases") ||
            !ExactCentInteger(input.GetProperty("schemaVersion"), 1, out var version) || version != 1 ||
            !HasString(input, "protocol", CostProtocol) || !input.TryGetProperty("cases", out var entries) ||
            entries.ValueKind != JsonValueKind.Array || entries.GetArrayLength() is < 2 or > 8 ||
            input.GetProperty("referenceCaseId").ValueKind != JsonValueKind.String)
            throw new CostStudyRefusal("unexpected bounded execution cost plan");
        if (!HasString(input, "studySha256", studySha256))
            throw new CostStudyRefusal("cost plan does not bind the independently pinned study");

        var reference = input.GetProperty("referenceCaseId").GetString()!;
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var pairs = new HashSet<(int, int)>();
        var cases = new List<CostCase>(entries.GetArrayLength());
        foreach (var entry in entries.EnumerateArray())
        {
            if (!HasExactFields(entry, "id", "feePerFillCents", "slippagePerFillCents") ||
                entry.GetProperty("id").ValueKind != JsonValueKind.String ||
                !ExactCentInteger(entry.GetProperty("feePerFillCents"), CostCentsLimit, out var fee) ||
                !ExactCentInteger(entry.GetProperty("slippagePerFillCents"), CostCentsLimit, out var slip))
                throw new CostStudyRefusal("expected canonical integer cents and a case ID in each cost case");

            var id = entry.GetProperty("id").GetString()!;
            if (id.Length is < 1 or > 32 || id[0] is < 'a' or > 'z' ||
                id.Any(c => c is not (>= 'a' and <= 'z' or >= '0' and <= '9' or '-')) ||
                !ids.Add(id) || !pairs.Add((fee, slip)))
                throw new CostStudyRefusal("case IDs and cost pairs must be unique and canonical");
            cases.Add(new(id, fee, slip));
        }
        if (!cases.Any(c => c.Id == reference && c.Costs == LegacyCosts))
            throw new CostStudyRefusal("reference case must use the exact legacy fee and slippage");

        return new(planSha256, reference, cases.OrderBy(c => c.Id, StringComparer.Ordinal).ToArray());
    }

    private static bool HasExactFields(JsonElement item, params string[] names) =>
        item.ValueKind == JsonValueKind.Object && item.EnumerateObject().Count() == names.Length &&
        names.All(n => item.TryGetProperty(n, out _));

    private static bool HasString(JsonElement item, string field, string value) =>
        item.GetProperty(field).ValueKind == JsonValueKind.String && item.GetProperty(field).GetString() == value;

    private static bool ExactCentInteger(JsonElement field, int limit, out int number)
    {
        number = 0;
        return field.ValueKind == JsonValueKind.Number && field.TryGetInt32(out number) && number >= 0 &&
            number <= limit && field.GetRawText() == number.ToString(CultureInfo.InvariantCulture);
    }

    private static CostSession CompareCosts(StudySession session, JsonElement rawQuotes, QuoteAudit[] audits, CostPlan plan)
    {
        var anchors = BindQuoteAnchors(session, audits);
        RecordedQuoteAnchor ByLine(long line) => anchors[checked((int)line - 1)];
        RecordedQuoteAnchor? Optional(long? line) => line is long n ? ByLine(n) : null;
        CostFill? FillResult(Fill? fill) => fill is null
            ? null : new(ByLine(fill.Line), fill.QuotedPrice, fill.Price, fill.Fee);

        // Run reference once. All arms and cases get fresh model state over the
        // same verified quote audits, not an independent window or new tape.
        var reference = Arms.Select(a => Simulate(a, session.StartAtUtc, audits, LegacyCosts, null)).ToArray();
        var cases = new List<CostCaseResult>(plan.Cases.Length);
        foreach (var cost in plan.Cases)
        {
            bool isReference = cost.Id == plan.ReferenceCaseId;
            var arms = new CostArmResult[Arms.Length];
            for (int j = 0; j < Arms.Length; ++j)
            {
                var earlier = reference[j];
                List<ExitRow>? steps = isReference ? null : [];
                var result = isReference ? earlier : Simulate(Arms[j], session.StartAtUtc, audits, cost.Costs, steps);
                var intent = Optional(result.Intent?.Line);
                var entry = FillResult(result.Entry);
                var exit = FillResult(result.Exit);
                var referenceExit = Optional(earlier.Exit?.Line);
                bool exitChanged = exit?.Quote != referenceExit;
                // This is the case's actual decision at the old exit anchor, only
                // if the case changed that exit and did in fact reach the old row.
                var decision = exitChanged && referenceExit is not null ?
                    steps?.Find(row => row.Line == referenceExit.Line) : null;
                ReferenceExitObservation? witness = decision is null ? null : new(ByLine(decision.Line),
                    decision.GateVerdict, decision.SlippedBidPositive, decision.SourceAfterExitIntent,
                    decision.ArrivedByExitDeadline, decision.Decision, decision.Marked);
                var unlikeRealized = result.Marks.LastOrDefault(mark => mark.Line != result.Exit?.Line);
                CostMark? mark = unlikeRealized is null ? null :
                    new(ByLine(unlikeRealized.Line), unlikeRealized.NetLiquidationPnl);

                arms[j] = new(Arms[j], TerminalState(result), intent, entry, exit, result.ExitTargetAtUtc,
                    result.FillCount, result.RemainingUnits, result.CashMovement, result.FeesPaid, result.SlippagePaid,
                    result.RealizedNet, result.ResolvedNet, mark, intent != Optional(earlier.Intent?.Line),
                    entry?.Quote != Optional(earlier.Entry?.Line), exitChanged, witness,
                    result.ResolvedNet is decimal actual && earlier.ResolvedNet is decimal baseline ? actual - baseline : null);
            }
            cases.Add(new(cost.Id, arms));
        }
        return new(session.Id, session.Split, RawJsonSha256(rawQuotes), cases.ToArray());
    }

    private static string RawJsonSha256(JsonElement data) =>
        PinnedSyntheticInput.Hash(Encoding.UTF8.GetBytes(data.GetRawText()));

    private static RecordedQuoteAnchor[] BindQuoteAnchors(StudySession session, QuoteAudit[] audits) =>
        audits.Select((q, i) => new RecordedQuoteAnchor(q.Line, q.Quote.Sequence,
            q.Quote.EventAtUtc, q.Quote.ReceivedAtUtc, RawJsonSha256(session.Quotes[i]))).ToArray();

    private static object CostReport(string studySha256, CostPlan plan, List<CostSession> sessions)
    {
        var paired = new List<object>();
        for (int i = 0; i < plan.Cases.Length; ++i)
        {
            int index = i;
            foreach (var split in new[] { "dev", "eval" })
            {
                var group = sessions.Where(s => s.Split == split).ToArray();
                for (int j = 0; j < Arms.Length; ++j)
                {
                    int armIndex = j;
                    var records = group.Select(s => new { s.Id, Result = s.Cases[index].Arms[armIndex] }).ToArray();
                    var matched = records.Where(r => r.Result.ResolvedNetDeltaFromReference.HasValue).ToArray();
                    var unmatched = records.Where(r => !r.Result.ResolvedNetDeltaFromReference.HasValue).ToArray();
                    decimal? subtotal = matched.Length == 0 ? null :
                        matched.Sum(r => r.Result.ResolvedNetDeltaFromReference!.Value);
                    paired.Add(new
                    {
                        caseId = plan.Cases[index].Id, split, arm = Arms[armIndex],
                        sessionCount = records.Length, matchedResolvedSessions = matched.Length,
                        unmatchedSessionIds = unmatched.Select(r => r.Id).ToArray(),
                        matchedResolvedDeltaSubtotal = subtotal,
                        completePairedDelta = matched.Length == records.Length ? subtotal : null
                    });
                }
            }
        }

        return new
        {
            schemaVersion = 1, kind = "syntheticExecutionCostSensitivity", protocol = CostProtocol,
            baseStrategyProtocol = Protocol, baseStrategyProtocolSha256 = ProtocolSha256,
            studySha256, planSha256 = plan.RawSha256, quoteAgeMs = QuoteAgeMs,
            source = "synthetic-strategy", instrument = "DEMO", units = "fictionalQuoteUnits",
            syntheticOnly = true, descriptiveOnly = true, blindedHoldout = false, rankingsComputed = false,
            referenceCaseId = plan.ReferenceCaseId,
            cases = plan.Cases.Select(c => new { c.Id, feePerFillCents = c.FeeCents, slippagePerFillCents = c.SlippageCents }),
            sessions, paired
        };
    }
}
