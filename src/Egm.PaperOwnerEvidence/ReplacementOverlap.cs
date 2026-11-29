using System.Diagnostics.CodeAnalysis;
using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;

namespace Egm.PaperOwnerEvidence;

/// <summary>Two fixed native slots in one finite synthetic long-only comparison.</summary>
internal static class ReplacementOverlap
{
    private const string Feed = "synthetic", Symbol = "DEMO";
    private const int CountLimit = 128, UnitLimit = 1_000;
    private static readonly int[] ByteLimits = [4096, 128 << 10, 64 << 10, 64 << 10];
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);

    private sealed record Plan(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc,
        string OwnerId, int MaxQuoteAgeMs, int[] ComparedCaps, string QuoteSha256, string ScenarioSha256, string RosterSha256);
    private sealed record Roster(int SchemaVersion, string Kind, string Scope, string Instrument, string FixtureDateUtc,
        string QuoteSha256, string ScenarioSha256, Version Original, Version Replacement, Binding[] Bindings);
    private sealed record Version(string Role, string OrderId, string OwnerId, string Side, string? PredecessorOrderId);
    private sealed record Binding(int ActionIndex, long PhysicalLine, string Id, string Type, string Role,
        string OrderId, string OwnerId, string? Side, int? Units);
    private sealed record Inputs(Plan Plan, Roster Roster, PaperScenario Scenario, QuoteAudit[] Quotes, int?[] EarlierAction);
    private sealed record VersionState(string OrderId, int Held, int WorkingBuyLeaves, PaperOrder? Order);
    private sealed record Book(VersionState Original, VersionState Replacement, int Held, int GrossWorkingBuyLeaves, int Potential);
    private sealed record Admission(int Cap, int ProposedPotential, bool Passed);
    private sealed record Row(int Index, long PhysicalLine, string Id, string VersionRole, string Type, string OrderId,
        DateTimeOffset EventAtUtc, DateTimeOffset ReceivedAtUtc, QuoteResult QuoteResult,
        string Outcome, string? Reason, int? EarlierActionIndex,
        Admission? AggregateCap, int? NativeApplyIndex, string? NativeOutcome, string? NativeReason, PaperFill? Fill,
        Book Before, Book After);

    internal static void Write(string[] args, Stream output)
    {
        var pins = new[] { args[2], args[4], args[6], args[8] };
        Require(pins.Distinct(StringComparer.Ordinal).Count() == 4);
        var captures = ByteLimits.Select((limit, i) =>
            PinnedSyntheticInput.Read(args[1 + 2 * i], limit, pins[i], "synthetic replacement input")).ToArray();
        WriteCaptured(captures, pins, output, null);
    }

    internal static void WriteCaptured(byte[][] captured, string[] pins, Stream output,
        Action<int, string, string, string?>? enteringNative)
    {
        var input = Preflight(captured, pins);
        var report = new
        {
            schemaVersion = 1, kind = "syntheticNativeReplacementOverlap", syntheticOnly = true,
            instrument = Symbol, ownerId = input.Plan.OwnerId, quoteSource = Feed, input.Plan.FixtureDateUtc,
            orderedPhysicalQuotes = input.Quotes.Length, input.Plan.MaxQuoteAgeMs,
            inputPins = new { planSha256 = pins[0], quoteSha256 = pins[1], scenarioSha256 = pins[2], rosterSha256 = pins[3] },
            original = input.Roster.Original, replacement = input.Roster.Replacement,
            arms = input.Plan.ComparedCaps.Select(cap => Fold(input, cap, enteringNative)).ToArray(),
            completeFixture = true, brokerEffect = false, actualAccountVerified = false, tradingAuthority = false
        };
        var raw = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        Require(raw.Length < 2 << 20);
        output.Write(raw);
        output.WriteByte((byte)'\n');
    }

    private static object Fold(Inputs input, int cap, Action<int, string, string, string?>? enteringNative)
    {
        using var original = new Lane(input.Roster.Original);
        using var replacement = new Lane(input.Roster.Replacement);

        Book ReadBook()
        {
            var old = original.State();
            var next = replacement.State();
            int held = checked(old.Held + next.Held);
            int leaves = checked(old.WorkingBuyLeaves + next.WorkingBuyLeaves);
            int potential = checked(held + leaves);
            Require(potential <= cap);
            return new(old, next, held, leaves, potential);
        }

        var results = new List<Row>(input.Scenario.Actions.Length);
        for (int i = 0; i < input.Scenario.Actions.Length; i++)
        {
            var action = input.Scenario.Actions[i];
            var audit = input.Quotes[checked((int)action.Line - 1)];
            var lane = action.OrderId == input.Roster.Original.OrderId ? original : replacement;
            var before = ReadBook();
            var prior = input.EarlierAction[i];
            string outcome;
            string? reason = null;
            Admission? gate = null;
            EvaluatedPaperAction? applied = null;
            PaperFill? fill = null;

            if (prior.HasValue)
            {
                // A later physical redelivery of any first attempt, even if denied, is never a new route.
                outcome = "duplicate";
                reason = "priorAttempt";
            }
            else
            {
                if (action.Type == "submit")
                {
                    if (lane == replacement && before.Original.Order is not { CancelPending: true, Outstanding: > 0 })
                        reason = "originalNotCancelPending";
                    else if (!audit.EntryDataReady)
                        reason = "entryQuoteNotReady";
                    else
                    {
                        int proposed = checked(before.Potential + action.Units!.Value);
                        gate = new(cap, proposed, proposed <= cap);
                        if (!gate.Passed) reason = "combinedUnitCap";
                    }
                }
                else if (lane.SubmitAudit is not { } submitted)
                {
                    reason = "versionNeverOpened";
                }
                else if (action.Type == "fill")
                {
                    if (audit.Line <= submitted.Line)
                        reason = "fillNotLaterPhysicalQuote";
                    else if (audit.Quote.EventAtUtc <= submitted.Quote.ReceivedAtUtc)
                        reason = "fillSourceNotAfterSubmit";
                }

                if (reason is not null)
                {
                    outcome = "withheld";
                }
                else
                {
                    (applied, fill) = lane.Apply(action, audit, cap, enteringNative);
                    outcome = "nativeObservation";
                }
            }

            var after = ReadBook();
            Require(lane == original ? after.Replacement == before.Replacement : after.Original == before.Original);
            if (applied is null || applied.Value.Outcome != "accepted")
                Require(after == before && fill is null);
            else if (fill is not null)
                Require(after.Held == checked(before.Held + fill.Units) &&
                    after.GrossWorkingBuyLeaves == checked(before.GrossWorkingBuyLeaves - fill.Units) &&
                    after.Potential == before.Potential);
            else if (action.Type == "confirmCancel")
            {
                var priorOrder = lane == original ? before.Original : before.Replacement;
                Require(after.Held == before.Held && after.Potential == before.Potential - priorOrder.WorkingBuyLeaves);
            }
            else if (action.Type == "submit")
                Require(after.Held == before.Held && after.Potential == gate!.ProposedPotential);
            else
                Require(after.Held == before.Held && after.Potential == before.Potential);

            results.Add(new(i + 1, audit.Line, action.Id, lane.Description.Role, action.Type, action.OrderId,
                audit.Quote.EventAtUtc, audit.Quote.ReceivedAtUtc, audit.Result,
                outcome, reason, prior, gate, applied?.Index, applied?.Outcome, applied?.Reason, fill, before, after));
        }

        var end = ReadBook();
        return new
        {
            maxPotentialUnits = cap, terminal = end, results,
            native = new { original = original.Complete(input, cap, enteringNative),
                replacement = replacement.Complete(input, cap, enteringNative) }
        };
    }

    private sealed class Lane : IDisposable
    {
        private readonly StringWriter raw = new(CultureInfo.InvariantCulture);
        private readonly TypedLedger ledger;
        private readonly PaperOrderProcessor engine;
        private PaperOrder? lastOrder;
        private readonly List<PaperAction> dispatch = [];
        private int fills;
        public Version Description { get; }
        public QuoteAudit? SubmitAudit { get; private set; }

        public Lane(Version role)
        {
            Description = role;
            ledger = new(raw);
            // The one aggregate cap is evaluated against both real slots by the caller, not once per lane.
            engine = new(ledger);
        }

        public VersionState State()
        {
            var live = engine.ReadControlState();
            Require(live.EntryControl == PaperEntryControl.Open && live.HeldUnits == (lastOrder?.Filled ?? 0) &&
                live.WorkingOrder == (lastOrder is { Outstanding: > 0 } ? lastOrder : null));
            if (lastOrder is not null)
                Require(lastOrder.OrderId == Description.OrderId && lastOrder.Side == "buy" &&
                    (long)lastOrder.Filled + lastOrder.Outstanding + lastOrder.Canceled == lastOrder.Original);
            return new(Description.OrderId, live.HeldUnits, live.WorkingOrder?.Outstanding ?? 0, lastOrder);
        }

        public (EvaluatedPaperAction, PaperFill?) Apply(PaperAction action, QuoteAudit audit, int cap,
            Action<int, string, string, string?>? enteringNative)
        {
            var prior = State();
            dispatch.Add(action);
            enteringNative?.Invoke(cap, Description.Role, "apply", action.Id);
            var observation = engine.Apply(action, dispatch.Count, audit);
            var (order, fill) = ledger.Take(dispatch.Count);
            Require(action.OrderId == Description.OrderId && observation.Action == action && observation.Audit == audit &&
                observation.Outcome is "accepted" or "rejected" && observation.Filled == (fill is not null) &&
                (action.Type == "fill" && observation.Outcome == "accepted") == (fill is not null));
            if (action.Type == "submit")
            {
                Require(SubmitAudit is null && (observation.Outcome == "accepted") == (order is not null));
                if (order is not null) SubmitAudit = audit;
            }
            if (order is not null) lastOrder = order;
            if (fill is not null)
            {
                Require(observation.Outcome == "accepted" && action.Type == "fill" && order is not null &&
                    fill.Id == action.Id && fill.OrderId == Description.OrderId && fill.Side == "buy" &&
                    fill.Units == action.Units && fill.Price == audit.Quote.Ask &&
                    order.Filled == checked(prior.Held + fill.Units));
                fills++;
            }
            var after = State();
            Require(after.Held == observation.HeldAfter && after.WorkingBuyLeaves == observation.ReservedBuyAfter);
            return (observation, fill);
        }

        public object Complete(Inputs input, int cap, Action<int, string, string, string?>? enteringNative)
        {
            enteringNative?.Invoke(cap, Description.Role, "complete", null);
            engine.Complete(input.Scenario with { Actions = dispatch.ToArray() }, input.Plan.MaxQuoteAgeMs, dispatch.Count);
            return new { applyCount = dispatch.Count, fills, ledgerSha256 = PinnedSyntheticInput.Hash(StrictUtf8.GetBytes(raw.ToString())) };
        }

        public void Dispose() => raw.Dispose();
    }

    private sealed class TypedLedger(StringWriter writer) : PaperLedger(writer)
    {
        private (int Index, PaperOrder? Order, PaperFill? Fill) observed;
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            Require(observed.Index == 0);
            base.Action(index, action, audit, outcome, reason, originalIndex, fill, order, workingOrder, position);
            observed = (index, order, fill);
        }

        public (PaperOrder?, PaperFill?) Take(int index)
        {
            Require(observed.Index == index);
            var values = (observed.Order, observed.Fill);
            observed = default;
            return values;
        }
    }

    private static Inputs Preflight(byte[][] captured, string[] pins)
    {
        Require(captured.Length == 4 && pins.Length == 4 && pins.All(PinnedSyntheticInput.IsPin) &&
            pins.Distinct(StringComparer.Ordinal).Count() == 4);
        for (int i = 0; i < captured.Length; i++)
            Require(captured[i].Length > 0 && captured[i].Length <= ByteLimits[i] &&
                PinnedSyntheticInput.Hash(captured[i]) == pins[i]);
        var plan = JsonSerializer.Deserialize<Plan>(captured[0], Json);
        var roster = JsonSerializer.Deserialize<Roster>(captured[3], Json);
        if (plan is not { SchemaVersion: 1, Kind: "syntheticReplacementOverlapPlan", Source: Feed, Instrument: Symbol,
                MaxQuoteAgeMs: >= 1 and <= 60_000, ComparedCaps.Length: 2 } ||
            roster is not { SchemaVersion: 1, Kind: "syntheticReplacementOverlapRoster",
                Scope: "authoredSingleOwnerReplacement", Instrument: Symbol } ||
            !DateOnly.TryParseExact(plan.FixtureDateUtc, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var day))
            throw Refuse();
        Require(Id(plan.OwnerId) && plan.ComparedCaps[0] > plan.ComparedCaps[1] &&
            plan.ComparedCaps.All(cap => cap is >= 1 and <= UnitLimit));
        Require(plan.QuoteSha256 == pins[1] && plan.ScenarioSha256 == pins[2] && plan.RosterSha256 == pins[3] &&
            roster.QuoteSha256 == pins[1] && roster.ScenarioSha256 == pins[2] && roster.FixtureDateUtc == plan.FixtureDateUtc);
        var original = roster.Original;
        var replacement = roster.Replacement;
        Require(original is { Role: "original", Side: "buy", PredecessorOrderId: null } &&
            replacement is { Role: "replacement", Side: "buy" } &&
            Id(original.OrderId) && Id(replacement.OrderId) &&
            !original.OrderId.Equals(replacement.OrderId, StringComparison.OrdinalIgnoreCase) &&
            original.OwnerId == plan.OwnerId && replacement.OwnerId == plan.OwnerId &&
            replacement.PredecessorOrderId == original.OrderId);

        Require(captured[1][^1] == (byte)'\n' && !captured[1].AsSpan().StartsWith("\uFEFF"u8));
        _ = StrictUtf8.GetCharCount(captured[1]);
        var scenario = PaperScenario.DecodeCaptured(captured[1], captured[2]);
        Require(scenario.Quotes.Length is >= 1 and <= CountLimit && scenario.Actions.Length is >= 2 and <= CountLimit &&
            scenario.Quotes.All(line => line.Length is >= 1 and <= 4096) && roster.Bindings.Length == scenario.Actions.Length);
        var quotes = new QuoteReplayReader(plan.MaxQuoteAgeMs).Read(scenario.Quotes).ToArray();
        Require(quotes.All(a => a.Quote.Source == Feed && a.Quote.Instrument == Symbol &&
            DateOnly.FromDateTime(a.Quote.EventAtUtc.UtcDateTime) == day &&
            DateOnly.FromDateTime(a.Quote.ReceivedAtUtc.UtcDateTime) == day));

        var prior = new int?[scenario.Actions.Length];
        var first = new Dictionary<string, (PaperAction Action, int Index)>(StringComparer.Ordinal);
        var noAliases = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var submitted = new HashSet<string>(StringComparer.Ordinal);
        bool originalCancelAppeared = false;
        for (int i = 0; i < scenario.Actions.Length; i++)
        {
            var action = scenario.Actions[i];
            var binding = roster.Bindings[i];
            var role = action.OrderId == original.OrderId ? original : replacement;
            Require(action.OrderId == role.OrderId && action.Line <= quotes.Length && binding is not null &&
                binding.ActionIndex == i + 1 && binding.PhysicalLine == action.Line && binding.Id == action.Id &&
                binding.Type == action.Type && binding.Role == role.Role && binding.OrderId == role.OrderId &&
                binding.OwnerId == role.OwnerId && binding.Side == action.Side && binding.Units == action.Units &&
                (action.Units is null or >= 1 and <= UnitLimit) && (action.Side is null or "buy"));
            if (first.TryGetValue(action.Id, out var earlier))
            {
                Require(action.SamePayload(earlier.Action));
                prior[i] = earlier.Index;
                continue;
            }
            Require(noAliases.Add(action.Id));
            first.Add(action.Id, (action, i + 1));
            if (action.Type == "submit")
                Require(submitted.Add(role.OrderId) &&
                    (role == original || submitted.Contains(original.OrderId) && originalCancelAppeared));
            else
            {
                Require(submitted.Contains(role.OrderId));
                if (role == original && action.Type == "requestCancel") originalCancelAppeared = true;
            }
        }
        Require(submitted.Count == 2);
        return new(plan, roster, scenario, quotes, prior);
    }

    private static bool Id(string s) => s.Length is >= 1 and <= 32 && char.IsAsciiLetter(s[0]) &&
        s.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');

    private static void Require([DoesNotReturnIf(false)] bool ok)
    {
        if (!ok) throw Refuse();
    }

    private static InvalidDataException Refuse() => new("Expected scoped finite replacement evidence.");
}
