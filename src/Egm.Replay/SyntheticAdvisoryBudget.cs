using System.Text.Json;
using EventWindow = Egm.Replay.SyntheticEventWindowReview;
using TradingStatus = Egm.Replay.SyntheticTradingStatusReview;

namespace Egm.Replay;

internal sealed class SyntheticAdvisoryBudgetRefusal(string message) : IOException(message);

// This is one finite, owned rehearsal. There is no provider adapter or order
// proposal output. Only pre-authored management commands enter the paper processor.
internal static class SyntheticAdvisoryBudget
{
    private const string Instrument = "DEMO";
    private const string Venue = "VENUE-DEMO";
    private const string Clock = "observerAlignedFixtureTicks";
    private const long MaxTick = 1_000_000_000;
    private const int MaxRows = 64;
    private const int MaxCalls = 16;
    private const int NativeQuoteAgeMs = 1;
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions StrictDocument = new() { AllowDuplicateProperties = false, MaxDepth = 12 };

    private sealed record Plan(int SchemaVersion, string Kind, string RunId, string FixtureSha256, int MaxDispatches);
    private sealed record Calendar(string Instrument, string Venue, string ClockBasis, string Mode,
        long CoverageFromTick, long CoverageUntilExclusiveTick, EventWindow.FixturePolicy Policy,
        EventWindow.Observation[] Observations);
    private sealed record Fixture(int SchemaVersion, string Kind, string RunId, string Clock,
        TradingStatus.Case StatusTape, TradingStatus.FixturePolicy StatusPolicy, Calendar Calendar,
        int CountOnlyPaperUnitCap, WireRow[] Rows);
    private sealed record WireRow(long ObserverTick, string Role, Request? Request, NativeAction? Management);
    private sealed record Anchor(int PhysicalOrdinal, string ReceiptId, long NativeLine,
        long Sequence, long SourceTick, long ReceiptTick);
    private sealed record Script(string Behavior, long? ReceiptTick, string? OpaqueReply);
    private sealed record Request(string Id, string StrategyVersion, Anchor Anchor,
        long DeadlineTick, long AssessmentTick, Script Script);
    private sealed record NativeAction(Anchor Anchor, JsonElement Action);
    private sealed record Bound(Anchor Anchor, QuoteAudit Native, TradingStatus.Observation Observation);
    private sealed record Gates(Anchor Anchor, QuoteResult NativeQuoteResult,
        TradingStatus.PaperCut Status, EventWindow.PaperCut Calendar);
    private sealed record RequestInput(string Domain, string RunId, string Clock, string Instrument, string Venue,
        string RequestId, string StrategyVersion, long DeadlineTick, long AssessmentTick, QuoteEvent Quote,
        Gates Gates, TradingStatus.FixturePolicy StatusPolicy, string CalendarMode,
        long CalendarCoverageFromTick, long CalendarCoverageUntilExclusiveTick, EventWindow.FixturePolicy CalendarPolicy);
    private abstract record Row(int Ordinal, long ObserverTick);
    private sealed record RequestRow(int Ordinal, long ObserverTick, Request Request, Gates Gates,
        string RequestSha256, int OriginalOrdinal) : Row(Ordinal, ObserverTick);
    private sealed record ManagementRow(int Ordinal, long ObserverTick, string Role, Bound Quote,
        Gates Gates, PaperAction Action) : Row(Ordinal, ObserverTick);
    private sealed record ManagementProof(int RowOrdinal, string Role, Anchor QuoteAnchor, long ObserverTick,
        string ActionId, string OrderId, string Outcome, string? Reason, int HeldAfter, int ReservedBuyAfter,
        PaperFill? Fill, PaperOrder? Order, PaperOrder? WorkingOrder);
    private sealed record RequestProof(int RowOrdinal, long ObserverTick, string RequestId, string RequestSha256,
        Gates Gates, int FirstRowOrdinal, string RouteStatus, int UsedBefore, int UsedAfter, int? ActualDispatchOrdinal,
        string? FixtureOutcome);

    // The observer is test-only and cannot supply receipts or make a routing
    // decision. The public CLI always passes null. It observes the actual entry
    // to the sealed callback, not an inferred route counter.
    internal static void Write(string planPath, string savedPlanPin, string fixturePath, string savedFixturePin,
        Stream output, Action<string, string>? onDispatch = null)
    {
        if (!PinnedSyntheticInput.IsPin(savedPlanPin) || !PinnedSyntheticInput.IsPin(savedFixturePin))
            throw new SyntheticAdvisoryBudgetRefusal("expected independently retained lowercase SHA-256 pins");
        var planBytes = PinnedSyntheticInput.Read(planPath, 4 << 10, savedPlanPin, "advisory budget plan");
        if (JsonSerializer.Deserialize<Plan>(planBytes, Json) is not
            { SchemaVersion: 1, Kind: "syntheticAdvisoryBudgetPlan", MaxDispatches: >= 0 and <= MaxCalls } plan ||
            !Tag(plan.RunId) || plan.FixtureSha256 != savedFixturePin)
            throw new SyntheticAdvisoryBudgetRefusal("invalid fixture-only budget plan or fixture binding");
        var fixtureBytes = PinnedSyntheticInput.Read(fixturePath, 128 << 10, savedFixturePin, "advisory budget fixture");
        if (JsonSerializer.Deserialize<Fixture>(fixtureBytes, Json) is not
            { SchemaVersion: 1, Kind: "syntheticAdvisoryBudgetFixture", Clock: Clock,
              CountOnlyPaperUnitCap: >= 1 and <= 100, Rows.Length: >= 1 and <= MaxRows } fixture ||
            fixture.RunId != plan.RunId || fixture.StatusTape is not
                { Instrument: Instrument, Venue: Venue, AuthorityScope: "venue", Queries: not null, Observations: not null } ||
            fixture.Calendar is not { Instrument: Instrument, Venue: Venue, ClockBasis: Clock, Observations: not null } calendar ||
            calendar.CoverageFromTick < 0 || calendar.CoverageUntilExclusiveTick > MaxTick ||
            calendar.CoverageFromTick >= calendar.CoverageUntilExclusiveTick)
            throw new SyntheticAdvisoryBudgetRefusal("invalid finite fixture scope, clock or row inventory");

        CheckQuoteTokens(fixtureBytes);
        TradingStatus.ValidatePaperTape(fixture.StatusTape, fixture.StatusPolicy);
        EventWindow.ValidatePaperTape(calendar.Policy, calendar.Mode, calendar.Observations);
        var rows = Preflight(fixture);
        // Prevalidate native management semantics, not just syntactic action
        // shape. Neither a bad suffix nor an impossible native role may invoke
        // the advisory callback. The actual ordered run uses a fresh processor.
        var checkedManagement = new ManagementRun(fixture.CountOnlyPaperUnitCap);
        var expectedManagement = rows.OfType<ManagementRow>().Select(checkedManagement.Apply).ToArray();

        var management = new ManagementRun(fixture.CountOnlyPaperUnitCap);
        var actualManagement = new List<ManagementProof>(expectedManagement.Length);
        var requests = new List<RequestProof>();
        int used = 0;
        foreach (var row in rows)
        {
            if (row is ManagementRow action)
            {
                actualManagement.Add(management.Apply(action));
                continue;
            }

            var request = (RequestRow)row;
            int before = used;
            int? dispatchOrdinal = null;
            string? outcome = null;
            string route;
            if (request.OriginalOrdinal != request.Ordinal)
                route = "duplicateTransport";
            else if (request.Gates.NativeQuoteResult != QuoteResult.Ready || !request.Gates.Status.NoContextVeto ||
                request.Gates.Calendar.EntryEffect == "vetoNewRiskFromThisContext")
                route = "inputVeto";
            else if (used == plan.MaxDispatches)
                route = "fixtureBudgetExhausted";
            else
            {
                // Charge before entering the callback, even if it throws or
                // never supplies a usable receipt, and never refund or retry.
                dispatchOrdinal = ++used;
                route = "dispatchedToFixture";
                outcome = InvokeFixture(request, onDispatch);
            }
            requests.Add(new(request.Ordinal, request.ObserverTick, request.Request.Id, request.RequestSha256,
                request.Gates, request.OriginalOrdinal, route, before, used, dispatchOrdinal, outcome));
        }

        if (!actualManagement.SequenceEqual(expectedManagement))
            throw new SyntheticAdvisoryBudgetRefusal("native management diverged from preflight");
        var report = new
        {
            schemaVersion = 1, kind = "syntheticAdvisoryBudgetRehearsal",
            fixture.RunId, fixture.Clock, instrument = Instrument, venue = Venue, nanosecondsPerTick = 100,
            budgetScope = "oneFiniteRun", plan.MaxDispatches, usedDispatches = used, requests,
            nativeManagement = actualManagement,
            syntheticOnly = true, noModelInference = true, providerCallsMade = 0, advisoryOrderApplications = 0,
            tradingAuthority = false
        };
        var bytes = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static Row[] Preflight(Fixture fixture)
    {
        var quotes = new Dictionary<int, Bound>();
        var nativeGate = new QuoteGate(TimeSpan.FromMilliseconds(NativeQuoteAgeMs));
        foreach (var row in fixture.StatusTape.Observations)
        {
            if (row?.Quote is { } quote)
            {
                if (TradingStatus.MatchedNativeQuote(fixture.StatusTape, row) is not { } q)
                    throw new SyntheticAdvisoryBudgetRefusal("native quote row disagrees with the exact run scope");
                int line = quotes.Count + 1;
                quotes.Add(row.PhysicalOrdinal, new(
                    new(row.PhysicalOrdinal, row.ReceiptId, line, quote.SourceSequence, quote.SourceTick, row.ObserverReceivedTick),
                    new(1, line, NativeQuoteAgeMs, q, nativeGate.Observe(q)), row));
            }
            else if (row?.Status is not
                { Source: "fixture-status", Instrument: Instrument, Venue: Venue, Scope: "venue" })
                throw new SyntheticAdvisoryBudgetRefusal("status row disagrees with the exact run scope");
        }

        var firstById = new Dictionary<string, RequestRow>(StringComparer.Ordinal);
        var nativeIds = new HashSet<(bool, string)>();
        var result = new Row[fixture.Rows.Length];
        long lastTick = -1;
        int lastAnchoredOrdinal = 0;
        bool beganAdvisory = false;
        for (int i = 0; i < result.Length; i++)
        {
            if (fixture.Rows[i] is not { } row ||
                row.ObserverTick < lastTick || row.ObserverTick > MaxTick)
                throw new SyntheticAdvisoryBudgetRefusal("invalid chronological fixture row");
            lastTick = row.ObserverTick;
            if (row is { Role: "advisory", Request: { } request, Management: null })
            {
                beganAdvisory = true;
                CheckRequest(request);
                if (firstById.TryGetValue(request.Id, out var first))
                {
                    if (first.Request != request)
                        throw new SyntheticAdvisoryBudgetRefusal("changed reuse of an immutable advisory request");
                    result[i] = first with { Ordinal = i + 1, ObserverTick = row.ObserverTick };
                    continue;
                }
                var bound = Bind(quotes, request.Anchor, row.ObserverTick, ref lastAnchoredOrdinal);
                var gates = Evaluate(fixture, bound);
                var envelope = new RequestInput("egm-fixture-advisory-budget-v1", fixture.RunId, fixture.Clock,
                    Instrument, Venue, request.Id, request.StrategyVersion, request.DeadlineTick, request.AssessmentTick,
                    bound.Native.Quote, gates, fixture.StatusPolicy, fixture.Calendar.Mode,
                    fixture.Calendar.CoverageFromTick, fixture.Calendar.CoverageUntilExclusiveTick, fixture.Calendar.Policy);
                var digest = PinnedSyntheticInput.Hash(JsonSerializer.SerializeToUtf8Bytes(envelope, Json));
                var item = new RequestRow(i + 1, row.ObserverTick, request, gates, digest, i + 1);
                firstById.Add(request.Id, item);
                result[i] = item;
            }
            else if (row is { Request: null, Management: { } management })
            {
                var bound = Bind(quotes, management.Anchor, row.ObserverTick, ref lastAnchoredOrdinal);
                var action = PaperScenario.ParseAction(management.Action);
                if (action.Line != bound.Native.Line || !nativeIds.Add((action.Operator, action.Id)))
                    throw new SyntheticAdvisoryBudgetRefusal("invalid native management anchor or duplicate action identity");
                bool supported = row.Role switch
                {
                    "historicalSeed" => !beganAdvisory &&
                        (action is { Type: "submit", Side: "buy" } || action.Type == "fill"),
                    "reducing" => action is { Type: "submit", Side: "sell" } || action.Type == "fill",
                    "cancelLifecycle" => action.Type is "requestCancel" or "confirmCancel",
                    _ => false
                };
                if (!supported)
                    throw new SyntheticAdvisoryBudgetRefusal("unexpected native management role");
                result[i] = new ManagementRow(i + 1, row.ObserverTick, row.Role, bound, Evaluate(fixture, bound), action);
            }
            else
                throw new SyntheticAdvisoryBudgetRefusal("unexpected fixture row variant");
        }
        return result;
    }

    private static void CheckRequest(Request request)
    {
        if (!Tag(request.Id) || !Tag(request.StrategyVersion) || request.Anchor is null ||
            request.DeadlineTick <= request.Anchor.ReceiptTick || request.DeadlineTick > MaxTick ||
            request.AssessmentTick < request.DeadlineTick || request.AssessmentTick > MaxTick ||
            (request.Script switch
            {
                { Behavior: "return", ReceiptTick: >= 0 and <= MaxTick, OpaqueReply.Length: <= 1024 } => false,
                { Behavior: "missing" or "error", ReceiptTick: null, OpaqueReply: null } => false,
                _ => true
            }))
            throw new SyntheticAdvisoryBudgetRefusal("invalid exact advisory request or scripted callback envelope");
    }

    private static Bound Bind(Dictionary<int, Bound> quotes, Anchor? anchor, long tick, ref int lastOrdinal)
    {
        if (anchor is null || anchor.PhysicalOrdinal <= lastOrdinal || anchor.ReceiptTick != tick ||
            !quotes.TryGetValue(anchor.PhysicalOrdinal, out var bound) || bound.Anchor != anchor)
            throw new SyntheticAdvisoryBudgetRefusal("row did not bind an advancing exact observed quote anchor");
        lastOrdinal = anchor.PhysicalOrdinal;
        return bound;
    }

    private static Gates Evaluate(Fixture f, Bound quote) => new(quote.Anchor, quote.Native.Result,
        TradingStatus.InspectOwnQuoteAnchor(f.StatusTape, f.StatusPolicy, quote.Observation),
        EventWindow.InspectBeforePaperAnchor(f.Calendar.Policy, f.Calendar.Mode, f.Calendar.Observations,
            quote.Anchor.ReceiptTick, f.Calendar.CoverageFromTick, f.Calendar.CoverageUntilExclusiveTick));

    private sealed record Reply(int SchemaVersion, string Kind, string RequestId);
    private sealed class ScriptedFailure : Exception;

    private static Script Dispatch(RequestRow row, Action<string, string>? observeDispatch)
    {
        // The exact command, including its immutable input digest, reaches
        // this finite callback boundary. The reply has no probability field.
        observeDispatch?.Invoke(row.Request.Id, row.RequestSha256);
        return row.Request.Script.Behavior == "error" ? throw new ScriptedFailure() : row.Request.Script;
    }

    private static string InvokeFixture(RequestRow row, Action<string, string>? onDispatch)
    {
        var request = row.Request;
        Script reply;
        try { reply = Dispatch(row, onDispatch); }
        catch (ScriptedFailure) { return "fixtureErrorAbstain"; }

        // Only assessment-visible response metadata or bytes are inspected.
        if (reply.ReceiptTick is not { } at || at > request.AssessmentTick)
            return "missingAtAssessmentAbstain";
        if (at < request.Anchor.ReceiptTick)
            return "beforeDispatchAbstain";
        if (at >= request.DeadlineTick)
            return "lateReceiptAbstain";
        try
        {
            var parsed = JsonSerializer.Deserialize<Reply>(reply.OpaqueReply!, Json);
            return parsed is { SchemaVersion: 1, Kind: "fixtureCallbackAcknowledgment" } && parsed.RequestId == request.Id
                ? "fixtureAcknowledgmentOnly" : "malformedOrForeignReplyAbstain";
        }
        catch (JsonException) { return "malformedOrForeignReplyAbstain"; }
    }

    private static bool Tag(string? text) => text is { Length: >= 1 and <= 48 } &&
        text.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');

    private static void CheckQuoteTokens(byte[] bytes)
    {
        using var doc = JsonDocument.Parse(bytes, StrictDocument);
        foreach (var observation in doc.RootElement.GetProperty("statusTape").GetProperty("observations").EnumerateArray())
        {
            if (observation.GetProperty("quote") is not { ValueKind: JsonValueKind.Object } quote)
                continue;
            foreach (string field in new[] { "bid", "ask" })
            {
                var raw = quote.GetProperty(field).GetRawText().AsSpan().TrimStart('-');
                int dot = raw.IndexOf('.');
                var whole = dot < 0 ? raw : raw[..dot];
                var cents = dot < 0 ? ReadOnlySpan<char>.Empty : raw[(dot + 1)..];
                if (whole.Length is < 1 or > 7 || cents.Length > 2 ||
                    whole.ContainsAnyExceptInRange('0', '9') || cents.ContainsAnyExceptInRange('0', '9'))
                    throw new SyntheticAdvisoryBudgetRefusal("expected exact bounded fixture quote prices without rounding");
            }
        }
    }

    private sealed class ManagementRun(int cap)
    {
        private readonly ManagementLedger ledger = new();
        private PaperOrderProcessor? processor;
        private int index;

        internal ManagementProof Apply(ManagementRow row)
        {
            var order = ledger.Working;
            string requiredSide = row.Role == "historicalSeed" ? "buy" : "sell";
            if (row.Role != "cancelLifecycle" &&
                (!row.Gates.Status.NoContextVeto || !row.Quote.Native.EntryDataReady ||
                row.Action.Type == "fill" && (order?.Side != requiredSide || order.OrderId != row.Action.OrderId)))
                throw new SyntheticAdvisoryBudgetRefusal("native fill, seed or reduction lacks its own quote or order evidence");
            ledger.ClearCurrent();
            processor ??= new(ledger, cap);
            var actual = processor.Apply(row.Action, ++index, row.Quote.Native);
            if (actual.Outcome != "accepted" || ledger.ActionIndex != index || actual.Filled != (ledger.Fill is not null))
                throw new SyntheticAdvisoryBudgetRefusal("native management did not accept its exact authored action");
            return new(row.Ordinal, row.Role, row.Quote.Anchor, row.ObserverTick, row.Action.Id, row.Action.OrderId,
                actual.Outcome, actual.Reason, actual.HeldAfter, actual.ReservedBuyAfter, ledger.Fill, ledger.Order, ledger.Working);
        }
    }

    private sealed class ManagementLedger() : PaperLedger(TextWriter.Null)
    {
        internal int? ActionIndex { get; private set; }
        internal PaperFill? Fill { get; private set; }
        internal PaperOrder? Order { get; private set; }
        internal PaperOrder? Working { get; private set; }
        internal void ClearCurrent() { ActionIndex = null; Fill = null; Order = null; }

        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            if (ActionIndex is not null)
                throw new SyntheticAdvisoryBudgetRefusal("native management emitted a duplicate action");
            ActionIndex = index;
            Fill = fill;
            Order = order;
            Working = workingOrder;
        }
    }
}
