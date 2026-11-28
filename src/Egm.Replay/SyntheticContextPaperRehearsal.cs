using System.Security.Cryptography;
using System.Text.Json;
using EventWindow = Egm.Replay.SyntheticEventWindowReview;
using TradingStatus = Egm.Replay.SyntheticTradingStatusReview;

namespace Egm.Replay;

// A finite typed rehearsal around the existing processor, not a control path in any runtime.
internal static class SyntheticContextPaperRehearsal
{
    private const string FixtureSha256 = "58674c1b2828bfa62f4daa81ed361fa8ce929ae9ba770f7fe8abf14c75fa78fd";
    private const int CaptureLimit = 256 << 10;
    private const int MaxQuoteAgeMs = 1;
    private sealed record Input(int SchemaVersion, Case[] Cases);
    private sealed record Case(string Id, TradingStatus.Case StatusTape, TradingStatus.FixturePolicy StatusFixturePolicy,
        EventWindow.FixturePolicy EventFixturePolicy, long CoverageFromTick, long CoverageUntilExclusiveTick,
        int MaxPotentialPaperUnits, Calendar[] Calendars, ActionBinding[] NativeHistory, ActionBinding Candidate);
    private sealed record Calendar(string Id, string Mode, string Instrument, string Venue, string ClockBasis,
        EventWindow.Observation[] Observations);
    private sealed record ActionBinding(int AnchorOrdinal, string Role, JsonElement Action);
    private sealed record BoundAction(TradingStatus.Observation Anchor, QuoteAudit Quote, string Role, PaperAction Action);
    private sealed record NativeProof(string Role, string ActionId, string OrderId, string Type, string? Side, int? Units,
        string QuoteReceiptId, long ObserverTick, QuoteResult QuoteGateResult,
        string StatusContext, string CalendarContext, string Outcome, string? Reason,
        int HeldAfter, int ReservedBuyAfter, PaperFill? Fill, PaperOrder? Order, PaperOrder? WorkingOrder);
    private sealed record CandidateProof(string ActionId, string OrderId, string QuoteReceiptId, long ObserverTick,
        QuoteResult QuoteGateResult, TradingStatus.PaperCut StatusProof, EventWindow.PaperCut CalendarProof,
        string Disposition, string? PreApplyVeto, bool NativeApplyCalled,
        int HeldBefore, int HeldAfter, int ReservedBuyBefore, int ReservedBuyAfter, NativeProof? NativeResult);
    private sealed record BranchResult(string Id, string CalendarMode, NativeProof[] NativeHistory, CandidateProof Candidate);
    private sealed record CaseResult(string Id, string Instrument, string Venue, string AuthorityScope,
        BranchResult[] Branches);

    internal static void Write(string path, Stream output)
    {
        var bytes = PaperScenario.ReadBounded(path, "syntheticContextPaperFixtureLimit", CaptureLimit);
        if (!Convert.ToHexStringLower(SHA256.HashData(bytes)).Equals(FixtureSha256, StringComparison.Ordinal))
            throw new InvalidDataException("Expected exact pinned context-to-paper assay fixture.");
        var input = JsonSerializer.Deserialize<Input>(bytes, QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Cases.Length: >= 1 and <= 16 })
            throw new InvalidDataException("Expected bounded synthetic context-to-paper cases.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var cases = input.Cases.Select(c =>
        {
            if (c is null || !Tag(c.Id) || !ids.Add(c.Id) || c.StatusTape is null ||
                c.CoverageFromTick < 0 || c.CoverageUntilExclusiveTick <= c.CoverageFromTick ||
                c.MaxPotentialPaperUnits is < 1 or > 100 || c.Calendars.Length is < 1 or > 12 ||
                c.NativeHistory.Length > 16)
                throw new InvalidDataException("Invalid owned synthetic context-to-paper case.");
            TradingStatus.ValidatePaperTape(c.StatusTape, c.StatusFixturePolicy);
            var anchors = NativeQuotes(c.StatusTape);
            var history = c.NativeHistory.Select(a => Bind(a, anchors)).ToArray();
            var candidate = Bind(c.Candidate, anchors);
            if (candidate is not { Role: "candidate", Action.Type: "submit", Action.Side: "buy" } ||
                history.Any(h => h.Anchor.PhysicalOrdinal >= candidate.Anchor.PhysicalOrdinal ||
                    h.Anchor.ObserverReceivedTick >= candidate.Anchor.ObserverReceivedTick ||
                    h.Action.OrderId == candidate.Action.OrderId || h.Action.Id == candidate.Action.Id))
                throw new InvalidDataException("Candidate must be one later new buy with no scripted fill or prior ID.");
            for (int i = 1; i < history.Length; ++i)
                if (history[i-1].Anchor.PhysicalOrdinal >= history[i].Anchor.PhysicalOrdinal)
                    throw new InvalidDataException("History must follow unique exact quote anchor order.");

            var branches = new HashSet<string>(StringComparer.Ordinal);
            var evaluated = c.Calendars.Select(calendar =>
            {
                if (calendar is null || !Tag(calendar.Id) || !branches.Add(calendar.Id) ||
                    !Tag(calendar.Instrument) || !Tag(calendar.Venue) ||
                    calendar.ClockBasis is not ("observerAlignedFixtureTicks" or "comparisonUnproven"))
                    throw new InvalidDataException("Invalid paired calendar branch binding.");
                EventWindow.ValidatePaperTape(c.EventFixturePolicy, calendar.Mode, calendar.Observations);
                return Run(c, calendar, history, candidate);
            }).ToArray();
            return new CaseResult(c.Id, c.StatusTape.Instrument, c.StatusTape.Venue, c.StatusTape.AuthorityScope, evaluated);
        }).ToArray();

        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticContextPaperRehearsal", syntheticOnly = true,
            fixtureSha256 = FixtureSha256, executionBasis = "isolatedExistingPaperProcessor",
            newRiskVetoBoundary = "beforeNativeApply", candidateFillAvailable = false,
            liveAuthorization = false, productionRoutingEnabled = false,
            providerCallsMade = 0, externalOrdersSent = 0, actualProtectionVerified = false,
            cases
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static Dictionary<int, (TradingStatus.Observation Anchor, QuoteAudit Audit)> NativeQuotes(TradingStatus.Case c)
    {
        var gate = new QuoteGate(TimeSpan.FromMilliseconds(MaxQuoteAgeMs));
        var result = new Dictionary<int, (TradingStatus.Observation, QuoteAudit)>();
        foreach (var row in c.Observations)
        {
            if (TradingStatus.MatchedNativeQuote(c, row) is { } q)
                result.Add(row.PhysicalOrdinal, (row, new(1, result.Count + 1, MaxQuoteAgeMs, q, gate.Observe(q))));
        }
        return result;
    }

    private static BoundAction Bind(ActionBinding a, Dictionary<int, (TradingStatus.Observation Anchor, QuoteAudit Audit)> anchors)
    {
        if (a is null || !anchors.TryGetValue(a.AnchorOrdinal, out var anchored))
            throw new InvalidDataException("Expected action at an exact scoped native quote receipt ordinal.");
        var action = PaperScenario.ParseAction(a.Action);
        if (action.Line != anchored.Audit.Line)
            throw new InvalidDataException("Action quote line and physical receipt ordinal disagree.");
        return new(anchored.Anchor, anchored.Audit, a.Role, action);
    }

    private static EventWindow.PaperCut EventCut(Case c, Calendar calendar, long at)
    {
        // The event tape scope cannot inherit status's trust or clock comparability.
        string effect = calendar.Mode == "optional" ? "unchanged" : "vetoNewRiskFromThisContext";
        if (c.StatusTape.Instrument != calendar.Instrument || c.StatusTape.Venue != calendar.Venue)
            return new("calendarScopeUnproved", effect, null);
        if (calendar.ClockBasis != "observerAlignedFixtureTicks")
            return new("calendarClockComparisonUnproven", effect, null);
        return EventWindow.InspectBeforePaperAnchor(c.EventFixturePolicy, calendar.Mode,
            calendar.Observations, at, c.CoverageFromTick, c.CoverageUntilExclusiveTick);
    }

    private static BranchResult Run(Case c, Calendar calendar, BoundAction[] history, BoundAction candidate)
    {
        var ledger = new ProofLedger();
        var paper = new PaperOrderProcessor(ledger, c.MaxPotentialPaperUnits);
        int held = 0, reserved = 0;
        var native = new List<NativeProof>();
        bool auditedHistoryStarted = false;
        foreach (var h in history)
        {
            var action = h.Action;
            var s = TradingStatus.InspectOwnQuoteAnchor(c.StatusTape, c.StatusFixturePolicy, h.Anchor);
            var e = EventCut(c, calendar, h.Anchor.ObserverReceivedTick);
            switch (h.Role)
            {
                case "historicalSeed" when !auditedHistoryStarted &&
                    (action is { Type: "submit", Side: "buy" } ||
                     action.Type == "fill" && ledger.Working is { Side: "buy" } buy && buy.OrderId == action.OrderId):
                case "reducing" when action is { Type: "submit", Side: "sell" } ||
                    action.Type == "fill" && ledger.Working is { Side: "sell" } sell && sell.OrderId == action.OrderId:
                    if (!s.NoContextVeto || !h.Quote.EntryDataReady)
                        throw new InvalidDataException("Historical fill or reducing action lacks independent current tradable quote evidence.");
                    break;
                case "cancelLifecycle" when action.Type is "requestCancel" or "confirmCancel":
                    break; // Native lifecycle evidence is not a quote-dependent newly executable trade.
                default:
                    throw new InvalidDataException("Unexpected authored native history role.");
            }
            auditedHistoryStarted |= h.Role != "historicalSeed";
            var proof = Apply(paper, ledger, native.Count + 1, h, s, e);
            if (proof.Outcome != "accepted")
                throw new InvalidDataException("Authored historical seed/reducing/cancel evidence was not accepted by the native processor.");
            held = proof.HeldAfter;
            reserved = proof.ReservedBuyAfter;
            native.Add(proof);
        }

        var status = TradingStatus.InspectOwnQuoteAnchor(c.StatusTape, c.StatusFixturePolicy, candidate.Anchor);
        var evt = EventCut(c, calendar, candidate.Anchor.ObserverReceivedTick);
        string? veto = !status.NoContextVeto ? "statusContextVeto" :
            evt.EntryEffect == "vetoNewRiskFromThisContext" ? "requiredCalendarContextVeto" : null;
        // The route's veto is not a native rejection. Do not call Apply or turn an omitted action
        // into a native lifecycle observation. There is no fill after this isolated final proposal.
        var nativeResult = veto is null ? Apply(paper, ledger, native.Count + 1, candidate, status, evt) : null;
        if (nativeResult?.Fill is not null)
            throw new InvalidDataException("The final synthetic buy proposal may not report a fill.");
        string disposition = nativeResult is null ? "vetoedBeforeApply" :
            nativeResult.Outcome == "accepted" ? "workingPaperBuy" : "nativeRejected";
        var result = new CandidateProof(candidate.Action.Id, candidate.Action.OrderId, candidate.Anchor.ReceiptId,
            candidate.Anchor.ObserverReceivedTick, candidate.Quote.Result, status, evt, disposition, veto, nativeResult is not null,
            held, nativeResult?.HeldAfter ?? held, reserved, nativeResult?.ReservedBuyAfter ?? reserved, nativeResult);
        return new(calendar.Id, calendar.Mode, native.ToArray(), result);
    }

    private static NativeProof Apply(PaperOrderProcessor paper, ProofLedger ledger, int index, BoundAction binding,
        TradingStatus.PaperCut status, EventWindow.PaperCut evt)
    {
        ledger.Begin();
        var actual = paper.Apply(binding.Action, index, binding.Quote);
        if (ledger.LastIndex != index || actual.Filled != (ledger.Fill is not null))
            throw new InvalidDataException("Native processor callback did not bind the applied action.");
        var a = actual.Action;
        return new(binding.Role, a.Id, a.OrderId, a.Type, a.Side, a.Units, binding.Anchor.ReceiptId,
            binding.Anchor.ObserverReceivedTick, actual.Audit.Result, status.ContextStatus, evt.ContextStatus,
            actual.Outcome, actual.Reason, actual.HeldAfter, actual.ReservedBuyAfter, ledger.Fill, ledger.Order, ledger.Working);
    }

    private sealed class ProofLedger() : PaperLedger(TextWriter.Null)
    {
        public int? LastIndex { get; private set; }
        public PaperFill? Fill { get; private set; }
        public PaperOrder? Order { get; private set; }
        public PaperOrder? Working { get; private set; }
        public void Begin() { LastIndex = null; Fill = null; Order = null; }
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            if (LastIndex is not null) throw new InvalidDataException("Duplicate native paper callback.");
            LastIndex = index;
            Fill = fill;
            Order = order;
            Working = workingOrder;
        }
    }

    private static bool Tag(string? value) => value is { Length: >= 1 and <= 48 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');
}
