using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;
using ReceiptCheck = Egm.Replay.ProbabilityReceiptRehearsal;

namespace Egm.PaperAdvisoryEntryEvidence;

internal static class OrderedEntry
{
    private const string Source = "synthetic", Instrument = "DEMO", Domain = "synthetic-ordered-paper-advisory-v1";
    private const string Clock = "fixtureUtc100nsAbsolute", Strategy = "sealed-ordered-candidate-v1";
    private const int Limit = 128, Million = 1_000_000;
    private static readonly int[] ByteLimits = [8192, 128 << 10, 128 << 10, 192 << 10];
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 13 };
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);

    private sealed record Policy(string PayoffBasis, int MaxQuoteAgeMs, int MaxPotentialUnits, int TargetGross, int StopGross,
        int TimeoutGross, int CostIfFilled, int FillWeightPpm, int MinimumUtility);
    private sealed record Plan(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc, string ClockBasis,
        string StrategyVersion, Policy Policy, string QuoteSha256, string CaseSha256, string ReceiptSha256);
    private sealed record CaseFile(int SchemaVersion, string Kind, string Domain, string QuoteSha256, Case[] Cases);
    private sealed record Case(string Id, string RequestId, int QuoteLine, int RequestOffset, int DeadlineOffset, int ApplicationOffset,
        JsonElement Candidate, JsonElement[] Opening, Intervening[] Intervening, JsonElement[] After);
    private sealed record Intervening(int Offset, JsonElement Action);
    private sealed record ReceiptFile(int SchemaVersion, string Kind, string Domain, string CaseSha256, CapturedReply[] Receipts);
    private sealed record CapturedReply(string CaseId, int? ReceivedOffset, string? RawPayload);
    private sealed record Bound(Case Definition, PaperAction Candidate, PaperAction[] Opening, Scheduled[] Intervening,
        PaperAction[] After, CapturedReply Capture, QuoteEvidence Quote, QuoteEvidence? Predecessor);
    private sealed record Scheduled(int Offset, PaperAction Action);
    private sealed record QuoteEvidence(QuoteAudit Audit, string RawSha256);
    private sealed record PhysicalQuote(long Line, long Sequence, string Source, string Instrument, QuoteKind Kind,
        MarketStatus Status, QuoteResult NativeResult, long SourceTick, long ReceiptTick, decimal Bid, decimal Ask, string RawSha256);
    private sealed record Book(int Revision, PaperEntryControl EntryControl, int Held, int ReservedBuy, PaperOrder? WorkingOrder);
    private sealed record NativeEffect(int Index, PaperAction Action, string Outcome, string? Reason,
        PaperUnitCapEvaluation? UnitCap, PaperFill? Fill, Book After);
    private sealed record Utility(string WeightedGrossPpm, string NetIfFilledPpm, string Numerator, string Denominator,
        int MinimumUtility, bool Passed);
    private sealed record OrderedContext(string Domain, string ClockBasis, string StrategyVersion, string CaseId, string RequestId,
        string Task, string Basis, string Origin, string Prompt, string Artifact, string CompatibilityProfile, int HorizonTicks,
        Policy FrozenPolicy, PhysicalQuote Quote, PhysicalQuote? PhysicalPredecessor, Book BeforeRequest,
        PaperAction Candidate, long RequestTick, long DeadlineTick, long ApplicationTick);
    private sealed record Arm(string ArmKind, OrderedContext Context, string InputSha256,
        string? RequestDataVeto, string? ApplicationDataVeto, Book BeforeCandidate,
        string Outcome, string? Reason, ReceiptCheck.Result? Receipt, bool? CompatibleAtApplication,
        Utility? Score, int? NativeCapPercent, NativeEffect? Candidate,
        NativeEffect[] Opening, NativeEffect[] Intervening, NativeEffect[] After, Book Terminal);

    internal static void Write(string[] args, Stream output)
    {
        var expected = new[] { args[2], args[4], args[6], args[8] };
        Require(expected.Distinct(StringComparer.Ordinal).Count() == 4);
        var captured = new byte[4][];
        var roles = new[] { "ordered entry plan", "ordered entry quote tape", "ordered entry cases", "authored response captures" };
        for (int i = 0; i < roles.Length; i++)
            captured[i] = PinnedSyntheticInput.Read(args[1 + i * 2], ByteLimits[i], expected[i], roles[i]);
        WriteCaptured(captured, expected, output, null);
    }

    // The CLI uses the same validated path without any observer. Tests see
    // actual entry into the receipt validator and native Apply, not report flags.
    internal static void WriteCaptured(byte[][] captured, string[] expected, Stream output, Action<string, string>? trace)
    {
        Require(captured.Length == 4 && expected.Length == 4 && expected.All(PinnedSyntheticInput.IsPin) &&
            expected.Distinct(StringComparer.Ordinal).Count() == 4);
        for (int i = 0; i < 4; i++)
            Require(captured[i].Length > 0 && captured[i].Length <= ByteLimits[i] &&
                PinnedSyntheticInput.Hash(captured[i]) == expected[i]);

        var plan = JsonSerializer.Deserialize<Plan>(captured[0], Json);
        var cases = JsonSerializer.Deserialize<CaseFile>(captured[2], Json);
        var receipts = JsonSerializer.Deserialize<ReceiptFile>(captured[3], Json);
        if (plan is not { SchemaVersion: 1, Kind: "syntheticOrderedPaperAdvisoryPlan", Source: Source, Instrument: Instrument,
                ClockBasis: Clock, StrategyVersion: Strategy,
                Policy: { PayoffBasis: "fixedConditionalFillOutcomeUnitsV1", MaxQuoteAgeMs: >= 1 and <= 60_000,
                    MaxPotentialUnits: >= 1 and <= 64, TargetGross: >= 1 and <= 1_000_000,
                    StopGross: >= -1_000_000 and <= -1, TimeoutGross: >= -1_000_000 and <= 1_000_000,
                    CostIfFilled: >= 0 and <= 1_000_000, FillWeightPpm: >= 0 and <= Million, MinimumUtility: >= 0 and <= 1_000_000 } } ||
            cases is not { SchemaVersion: 1, Kind: "syntheticOrderedPaperAdvisoryCases", Domain: Domain, Cases.Length: >= 1 and <= 16 } ||
            receipts is not { SchemaVersion: 1, Kind: "syntheticOrderedPaperAdvisoryReceipts", Domain: Domain } ||
            !DateOnly.TryParseExact(plan.FixtureDateUtc, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var day))
            throw Refuse();
        Require(plan.QuoteSha256 == expected[1] && plan.CaseSha256 == expected[2] && plan.ReceiptSha256 == expected[3] &&
            cases.QuoteSha256 == expected[1] && receipts.CaseSha256 == expected[2] && receipts.Receipts.Length == cases.Cases.Length);

        var lines = new List<string>();
        using (var reader = new StringReader(StrictUtf8.GetString(captured[1])))
            while (reader.ReadLine() is { } line)
            {
                Require(lines.Count < Limit && line.Length is >= 1 and <= 4096);
                lines.Add(line);
            }
        var quotes = new QuoteReplayReader(plan.Policy.MaxQuoteAgeMs).Read(lines).Select(a =>
        {
            var q = a.Quote;
            Require(q.Source == Source && q.Instrument == Instrument && DateOnly.FromDateTime(q.EventAtUtc.UtcDateTime) == day &&
                DateOnly.FromDateTime(q.ReceivedAtUtc.UtcDateTime) == day);
            return new QuoteEvidence(a, PinnedSyntheticInput.Hash(Encoding.UTF8.GetBytes(lines[(int)a.Line - 1])));
        }).ToArray();

        var ids = new HashSet<string>(StringComparer.Ordinal);
        var requests = new HashSet<string>(StringComparer.Ordinal);
        var inputs = new Bound[cases.Cases.Length];
        for (int i = 0; i < inputs.Length; i++)
        {
            var c = cases.Cases[i];
            var capturedReply = receipts.Receipts[i];
            if (c is not { QuoteLine: >= 1, RequestOffset: >= 1 and <= 1000, DeadlineOffset: >= 2 and <= 1000,
                    ApplicationOffset: >= 2 and <= 1000, Opening.Length: <= 16, Intervening.Length: <= 8, After.Length: <= 16 } ||
                c.QuoteLine >= quotes.Length || !Id(c.Id) || !ids.Add(c.Id) || !RequestId(c.RequestId) || !requests.Add(c.RequestId) ||
                c.RequestOffset >= c.DeadlineOffset || c.DeadlineOffset > c.ApplicationOffset ||
                capturedReply is null || capturedReply.CaseId != c.Id ||
                capturedReply.ReceivedOffset.HasValue != (capturedReply.RawPayload is not null) ||
                capturedReply.ReceivedOffset is < 0 or > 1_000_000 || capturedReply.RawPayload is { Length: > 8192 })
                throw Refuse();
            var quote = quotes[c.QuoteLine - 1];
            // Equal next physical receipt is ambiguous in this sub-clock
            // contract. It is not legal to keep using the prior quote.
            Require(quote.Audit.Quote.ReceivedAtUtc.UtcTicks + c.ApplicationOffset < quotes[c.QuoteLine].Audit.Quote.ReceivedAtUtc.UtcTicks);

            var candidate = PaperScenario.ParseAction(c.Candidate);
            Require(candidate is { Type: "submit", Side: "buy", Units: >= 1 and <= 64 } && candidate.Line == c.QuoteLine);
            var opening = c.Opening.Select(PaperScenario.ParseAction).ToArray();
            var after = c.After.Select(PaperScenario.ParseAction).ToArray();
            var inter = c.Intervening.Select(step => step is null ? throw Refuse() :
                new Scheduled(step.Offset, PaperScenario.ParseAction(step.Action))).ToArray();
            long previous = 0;
            foreach (var a in opening)
            {
                Require(a.Line >= previous && a.Line < candidate.Line && IsSeed(a));
                previous = a.Line;
            }
            previous = c.RequestOffset;
            foreach (var a in inter)
            {
                Require(a.Offset > previous && a.Offset < c.ApplicationOffset &&
                    a.Action.Line == candidate.Line && a.Action.Type is "requestCancel" or "confirmCancel");
                previous = a.Offset;
            }
            previous = candidate.Line + 1;
            foreach (var a in after)
            {
                Require(a.Line >= previous && a.Line <= quotes.Length && IsManagement(a));
                previous = a.Line;
            }

            var byId = new Dictionary<(bool, string), PaperAction>();
            foreach (var a in opening.Concat(inter.Select(s => s.Action)).Concat(after))
            {
                Require(a.OrderId != candidate.OrderId && a.Id != candidate.Id && (a.Units is null or <= 64));
                var key = (a.Operator, a.Id);
                if (!byId.TryAdd(key, a))
                    Require(a.SamePayload(byId[key]));
            }
            // Independent shape/frame/timing preflight ends before any native
            // Apply or consumer of the semantic response payload can be entered.
            inputs[i] = new(c, candidate, opening, inter, after, capturedReply, quote,
                c.QuoteLine == 1 ? null : quotes[c.QuoteLine - 2]);
        }

        var reports = inputs.Select(c =>
        {
            var advisory = Run(c, plan.Policy, quotes, true, trace);
            var baseline = Run(c, plan.Policy, quotes, false, trace);
            Require(advisory.Context == baseline.Context && advisory.InputSha256 == baseline.InputSha256 &&
                advisory.BeforeCandidate == baseline.BeforeCandidate);
            return new { c.Definition.Id, advisoryRequired = advisory, rulesOnly = baseline };
        }).ToArray();
        var report = new
        {
            schemaVersion = 1, kind = "syntheticOrderedPaperAdvisory", domain = Domain, instrument = Instrument, plan.FixtureDateUtc,
            clockBasis = Clock, strategyVersion = Strategy,
            pins = new { planSha256 = expected[0], quoteSha256 = expected[1], caseSha256 = expected[2], receiptSha256 = expected[3] },
            cases = reports, syntheticOnly = true, modelCalled = false, realCalibrationChecked = false,
            fillLikelihoodMeasured = false, actualPayoffEstimated = false, tradingAuthority = false
        };
        var bytes = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        Require(bytes.Length < 2 << 20);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static Arm Run(Bound c, Policy policy, QuoteEvidence[] quotes, bool usesAdvice, Action<string, string>? trace)
    {
        var ledger = new Ledger();
        var paper = new PaperOrderProcessor(ledger, policy.MaxPotentialUnits);
        var arm = usesAdvice ? "advisoryRequired" : "rulesOnly";
        string traceCase = c.Definition.Id + ":" + arm;
        int revision = 0;

        Book State()
        {
            var b = paper.ReadControlState();
            return new(revision, b.EntryControl, b.HeldUnits,
                b.WorkingOrder is { Side: "buy" } o ? o.Outstanding : 0, b.WorkingOrder);
        }

        NativeEffect Apply(PaperAction action, QuoteAudit audit, string phase)
        {
            trace?.Invoke(phase, traceCase + ":" + action.Id);
            var native = paper.Apply(action, ++revision, audit);
            var fill = ledger.At(revision);
            var b = State();
            Require(native.Filled == (fill is not null) && native.HeldAfter == b.Held && native.ReservedBuyAfter == b.ReservedBuy);
            return new(revision, action, native.Outcome, native.Reason, native.UnitCap, fill, b);
        }

        var opening = c.Opening.Select(a => Apply(a, quotes[(int)a.Line - 1].Audit, "openingNative")).ToArray();
        var first = State();
        var q = Witness(c.Quote);
        long request = checked(q.ReceiptTick + c.Definition.RequestOffset), deadline = checked(q.ReceiptTick + c.Definition.DeadlineOffset);
        long applying = checked(q.ReceiptTick + c.Definition.ApplicationOffset);
        var context = new OrderedContext(Domain, Clock, Strategy, c.Definition.Id, c.Definition.RequestId, ReceiptCheck.SameRunTask,
            ReceiptCheck.SameRunBasis, ReceiptCheck.SameRunOrigin, ReceiptCheck.SameRunPrompt, ReceiptCheck.SameRunArtifact,
            ReceiptCheck.SameRunProfile, ReceiptCheck.SameRunHorizon, policy, q,
            c.Predecessor is { } previous ? Witness(previous) : null, first, c.Candidate, request, deadline, applying);
        var inputSha = PinnedSyntheticInput.Hash(JsonSerializer.SerializeToUtf8Bytes(context, Json));
        var requestVeto = !c.Quote.Audit.EntryDataReady ? "nativeQuoteNotReadyAtRequest" :
            !Fresh(policy, q.SourceTick, request) ? "sourceAgeAtRequest" : null;
        var inter = c.Intervening.Select(a => Apply(a.Action, c.Quote.Audit, "interveningNative")).ToArray();
        var beforeCandidate = State();

        ReceiptCheck.Result? receipt = null;
        bool? profileAtApplication = null;
        if (requestVeto is null && usesAdvice)
        {
            trace?.Invoke("validateReceipt", traceCase);
            receipt = ReceiptCheck.CheckSameRun(c.Definition.RequestId, inputSha, q.ReceiptTick, request, deadline, applying,
                c.Capture.ReceivedOffset is { } offset ? checked(q.ReceiptTick + offset) : null, c.Capture.RawPayload);
            if (receipt.EvidencePpm is not null)
                profileAtApplication = applying < checked(q.ReceiptTick + ReceiptCheck.SameRunProfileTicks);
        }

        var applicationVeto = requestVeto is not null ? null : first != beforeCandidate ? "nativeDecisionStateChanged" :
            !Fresh(policy, q.SourceTick, applying) ? "sourceAgeAtApplication" : null;
        string? reason = requestVeto ?? applicationVeto;
        string outcome = reason is null ? "evaluateAdvisoryIfRequired" : "withheldBeforeNative";
        Utility? utility = null;
        if (reason is null && usesAdvice)
        {
            if (receipt?.EvidencePpm is not { } vector)
            {
                outcome = "abstainBeforeNative";
                reason = receipt?.AbstainReason ?? throw Refuse();
            }
            else if (profileAtApplication is not true)
            {
                outcome = "abstainBeforeNative";
                reason = "compatibilityExpiredAtApplication";
            }
            else
            {
                trace?.Invoke("evaluatePayoff", traceCase);
                utility = Score(vector, policy);
                if (!utility.Passed)
                {
                    outcome = "payoffWithheldBeforeNative";
                    reason = "belowFixedUtilityHurdle";
                }
            }
        }
        NativeEffect? candidate = null;
        int? hardCap = null;
        if (reason is null)
        {
            candidate = Apply(c.Candidate, c.Quote.Audit, "candidateNative");
            Require(candidate.Fill is null);
            outcome = candidate.Outcome == "accepted" ? "workingPaperBuy" : "nativeRejected";
            reason = candidate.Reason;
            if (candidate.UnitCap is { } cap)
                hardCap = cap.Passed ? 100 : 0;
        }
        var after = c.After.Select(a => Apply(a, quotes[(int)a.Line - 1].Audit, "managementNative")).ToArray();
        return new(arm, context, inputSha, requestVeto, applicationVeto, beforeCandidate, outcome, reason,
            receipt, profileAtApplication, utility, hardCap, candidate, opening, inter, after, State());
    }

    private static bool Fresh(Policy policy, long source, long cut) =>
        source <= cut && cut - source <= ((long)policy.MaxQuoteAgeMs * TimeSpan.TicksPerMillisecond);

    private static Utility Score(ReceiptCheck.Probability vector, Policy p)
    {
        BigInteger gross = (BigInteger)vector.TargetFirst * p.TargetGross +
            (BigInteger)vector.StopFirst * p.StopGross + (BigInteger)vector.Timeout * p.TimeoutGross;
        var netIfFilled = gross - (BigInteger)p.CostIfFilled * Million;
        // Not a fourth advisory outcome; the independently assumed no-fill
        // branch pays exact zero. Score is per hypothetical unit, not scaled
        // with native quantity or a recommendation about fills.
        var numerator = netIfFilled * p.FillWeightPpm;
        var denominator = (BigInteger)Million * Million;
        string Text(BigInteger n) => n.ToString(CultureInfo.InvariantCulture);
        return new(Text(gross), Text(netIfFilled), Text(numerator), Text(denominator), p.MinimumUtility,
            numerator >= p.MinimumUtility * denominator);
    }

    private static PhysicalQuote Witness(QuoteEvidence bound)
    {
        var a = bound.Audit;
        var q = a.Quote;
        return new(a.Line, q.Sequence, q.Source, q.Instrument, q.Kind, q.MarketStatus, a.Result, q.EventAtUtc.UtcTicks,
            q.ReceivedAtUtc.UtcTicks, q.Bid, q.Ask, bound.RawSha256);
    }

    private static bool IsSeed(PaperAction a) => a.Type is "submit" && a.Side == "buy" || a.Type is "fill" or "requestCancel" or "confirmCancel";
    private static bool IsManagement(PaperAction a) => a.Type is "submit" && a.Side == "sell" || a.Type is "fill" or "requestCancel" or "confirmCancel";

    private sealed class Ledger() : PaperLedger(TextWriter.Null)
    {
        private int lastIndex;
        private PaperFill? fill;

        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? nativeFill, PaperOrder? nativeOrder, PaperOrder? workingOrder, int position)
        {
            lastIndex = index;
            fill = nativeFill;
        }

        internal PaperFill? At(int index)
        {
            Require(lastIndex == index);
            return fill;
        }
    }

    private static bool Id(string? text) => text is { Length: >= 1 and <= 48 } &&
        text.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');

    private static bool RequestId(string? text) => Id(text) && text is { Length: <= 32 } && char.IsAsciiLetter(text[0]);

    private static void Require(bool condition)
    {
        if (!condition) throw Refuse();
    }

    private static InvalidDataException Refuse() => new("Invalid exact synthetic ordered-advisory evidence.");
}
