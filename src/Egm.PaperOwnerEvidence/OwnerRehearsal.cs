using System.Diagnostics.CodeAnalysis;
using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;

namespace Egm.PaperOwnerEvidence;

internal static class OwnerRehearsal
{
    private const string Source = "synthetic", Instrument = "DEMO", OwnershipSource = "authoredSyntheticOwnership";
    private const int Limit = 128;
    private static readonly int[] ByteLimits = [4096, 128 << 10, 64 << 10, 64 << 10];
    private static readonly UTF8Encoding Utf8 = new(false, true);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };

    private sealed record Plan(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc,
        int MaxQuoteAgeMs, int MaxPotentialUnits, string QuoteSha256, string ScenarioSha256, string OwnershipSha256);
    private sealed record Ownership(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc,
        string QuoteSha256, string ScenarioSha256, Owner[] Owners, Binding[] Bindings);
    private sealed record Owner(string Id, string Kind);
    private sealed record Binding(int ActionIndex, long PhysicalLine, string Id, string Type, string OrderId, string OwnerId,
        string? Side, int? Units);
    private sealed record Version(string OwnerId, string Side);
    private sealed record Inputs(Plan Plan, PaperScenario Scenario, QuoteAudit[] Audit, Owner[] Owners, Binding[] Bindings,
        Dictionary<string, Version> Versions);
    private sealed record OwnerBook(string Id, string Kind, int HeldUnits, int ExecutableSellLeaves, int AvailableToReduce);
    private sealed record Book(int HeldUnits, int ContingentBuyUnits, PaperOrder? Working, string? WorkingOwnerId, OwnerBook[] Owners);
    private sealed record Decision(int ActionIndex, long PhysicalLine, string Id, string Type, string OrderId, string OwnerId,
        string? Side, int? Units, QuoteResult QuoteResult, string Outcome, string? Reason,
        int? NativeApplyIndex, int? OriginalActionIndex, PaperFill? Fill, PaperOrder? NativeOrder,
        Book Before, Book After);

    internal static void Write(string[] args, Stream output)
    {
        var pins = new[] { args[2], args[4], args[6], args[8] };
        var labels = new[] { "ownership plan", "ownership quotes", "ownership scenario", "ownership roster" };
        Require(pins.Distinct(StringComparer.Ordinal).Count() == 4);
        var captured = labels.Select((role, i) =>
            PinnedSyntheticInput.Read(args[1 + 2 * i], ByteLimits[i], pins[i], role)).ToArray();
        WriteCaptured(captured, pins, output, null);
    }

    // Observe actual Apply and Complete calls in tests. All captured input must first preflight.
    internal static void WriteCaptured(byte[][] captured, string[] pins, Stream output, Action<string, string>? enteringNative)
    {
        var input = Preflight(captured, pins);
        using var legacy = new StringWriter(CultureInfo.InvariantCulture);
        var ledger = new AttributionLedger(legacy);
        var paper = new PaperOrderProcessor(ledger, input.Plan.MaxPotentialUnits);
        var owned = input.Owners.ToDictionary(o => o.Id, _ => 0, StringComparer.Ordinal);
        var orderCreated = new HashSet<string>(StringComparer.Ordinal);
        var prior = new Dictionary<string, Decision>(StringComparer.Ordinal);
        var results = new List<Decision>(input.Bindings.Length);
        int applyCount = 0, actualFills = 0;

        Book ReadBook()
        {
            var state = paper.ReadControlState();
            Require(state.EntryControl == PaperEntryControl.Open && owned.Values.Sum(v => (long)v) == state.HeldUnits);
            var working = state.WorkingOrder;
            string? workingOwner = null;
            if (working is not null)
            {
                Require(orderCreated.Contains(working.OrderId) && working.Outstanding > 0);
                var version = input.Versions[working.OrderId];
                Require(version.Side == working.Side);
                workingOwner = version.OwnerId;
            }

            var owners = input.Owners.Select(owner =>
            {
                int held = owned[owner.Id];
                int sell = workingOwner == owner.Id && working is { Side: "sell" } ? working.Outstanding : 0;
                Require(held >= sell && sell >= 0);
                return new OwnerBook(owner.Id, owner.Kind, held, sell, held - sell);
            }).ToArray();
            return new(state.HeldUnits, working is { Side: "buy" } ? working.Outstanding : 0, working, workingOwner, owners);
        }

        int next = 0;
        foreach (var audit in input.Audit)
        {
            // A quote-only cut cannot mutate the paper book. Confirm the
            // same owner/working invariants at every physical observation.
            _ = ReadBook();
            while (next < input.Bindings.Length && input.Bindings[next].PhysicalLine == audit.Line)
            {
                int i = next++;
                var action = input.Scenario.Actions[i];
                var binding = input.Bindings[i];
                var before = ReadBook();
                Decision Result(string outcome, string? reason, int? nativeIndex = null, int? original = null,
                    PaperFill? fill = null, PaperOrder? order = null, Book? after = null) =>
                    new(binding.ActionIndex, binding.PhysicalLine, action.Id, action.Type, action.OrderId, binding.OwnerId,
                        action.Side, action.Units, audit.Result, outcome, reason, nativeIndex, original, fill, order,
                        before, after ?? before);

                if (prior.TryGetValue(action.Id, out var first))
                {
                    // A retry cannot re-evaluate an old refusal, consume another claim,
                    // or show historical shares as today's accepted reservation.
                    results.Add(Result("duplicateOriginalDecision", first.Reason, original: first.ActionIndex));
                    continue;
                }

                Decision decision;
                if (action is { Type: "submit", Side: "sell", Units: { } quantity } &&
                    quantity > before.Owners.Single(o => o.Id == binding.OwnerId).AvailableToReduce)
                {
                    decision = Result("withheldBeforeNative", "insufficientOwnerAvailableUnits");
                }
                else if (action.Type != "submit" && !orderCreated.Contains(action.OrderId))
                {
                    decision = Result("withheldBeforeNative", "versionNeverCreated");
                }
                else
                {
                    int index = ++applyCount;
                    enteringNative?.Invoke("apply", action.Id);
                    var native = paper.Apply(action, index, audit);
                    var (fill, order) = ledger.Take(index);
                    Require(native.Filled == (fill is not null) && native.Audit.Line == binding.PhysicalLine);
                    if (action.Type == "submit" && native.Outcome == "accepted")
                        Require(orderCreated.Add(action.OrderId) && order is not null && order.Side == action.Side);
                    if (fill is not null)
                    {
                        Require(native.Outcome == "accepted" && fill.Id == binding.Id && fill.OrderId == binding.OrderId &&
                            fill.Side == input.Versions[fill.OrderId].Side && fill.Units == action.Units &&
                            fill.Units > 0 && fill.Price > 0);
                        int delta = fill.Side == "buy" ? fill.Units : -fill.Units;
                        owned[binding.OwnerId] = checked(owned[binding.OwnerId] + delta);
                        actualFills++;
                    }
                    var after = ReadBook();
                    Require(after.HeldUnits == native.HeldAfter && after.ContingentBuyUnits == native.ReservedBuyAfter);
                    decision = Result(native.Outcome, native.Reason, index, fill: fill, order: order, after: after);
                }

                prior.Add(action.Id, decision);
                results.Add(decision);
            }
        }
        Require(next == input.Bindings.Length);

        enteringNative?.Invoke("complete", "");
        paper.Complete(input.Scenario, input.Plan.MaxQuoteAgeMs, applyCount);
        var report = new
        {
            schemaVersion = 1, kind = "syntheticOwnerScopedPaperReductions", syntheticOnly = true,
            source = Source, instrument = Instrument, input.Plan.FixtureDateUtc,
            basis = "flatOriginUnitsBookedOnlyFromOwnerBoundNativeFills",
            input.Plan.MaxQuoteAgeMs, input.Plan.MaxPotentialUnits,
            inputPins = new { planSha256 = pins[0], quoteSha256 = pins[1], scenarioSha256 = pins[2], ownershipSha256 = pins[3] },
            physicalQuoteCount = input.Audit.Length, results, nativeApplyCount = applyCount, actualFills,
            nativeDispatchedLedgerSha256 = PinnedSyntheticInput.Hash(Utf8.GetBytes(legacy.ToString())),
            completedFixture = true, finalBook = ReadBook(),
            realAccountVerified = false, brokerOrderSent = false, tradingAuthority = false
        };
        var bytes = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        Require(bytes.Length < 1 << 20);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static Inputs Preflight(byte[][] captured, string[] pins)
    {
        Require(captured.Length == 4 && pins.Length == 4 && pins.All(PinnedSyntheticInput.IsPin) &&
            pins.Distinct(StringComparer.Ordinal).Count() == 4);
        for (int i = 0; i < captured.Length; i++)
            Require(captured[i].Length > 0 && captured[i].Length <= ByteLimits[i] &&
                PinnedSyntheticInput.Hash(captured[i]) == pins[i]);
        var p = JsonSerializer.Deserialize<Plan>(captured[0], Json);
        var roster = JsonSerializer.Deserialize<Ownership>(captured[3], Json);
        if (p is not { SchemaVersion: 1, Kind: "syntheticPaperOwnerPlan", Source: Source, Instrument: Instrument,
                MaxQuoteAgeMs: >= 1 and <= 60_000, MaxPotentialUnits: > 0 } ||
            roster is not { SchemaVersion: 1, Kind: "syntheticPaperOwnerRoster", Source: OwnershipSource,
                Instrument: Instrument, Owners.Length: >= 2 and <= 8 } ||
            !DateOnly.TryParseExact(p.FixtureDateUtc, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var day))
            throw Refuse();
        Require(p.QuoteSha256 == pins[1] && p.ScenarioSha256 == pins[2] && p.OwnershipSha256 == pins[3] &&
            roster.QuoteSha256 == pins[1] && roster.ScenarioSha256 == pins[2] && roster.FixtureDateUtc == p.FixtureDateUtc);

        var ownerIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var owner in roster.Owners)
            Require(owner is not null && Id(owner.Id) && ownerIds.Add(owner.Id) &&
                (owner.Id == "manual" ? owner.Kind == "manual" : owner.Kind == "strategy" &&
                    !owner.Id.Equals("manual", StringComparison.OrdinalIgnoreCase)));
        Require(ownerIds.Contains("manual"));
        var canonicalOwners = roster.Owners.OrderBy(o => o.Id, StringComparer.Ordinal).ToArray();
        var exactOwnerIds = canonicalOwners.Select(o => o.Id).ToHashSet(StringComparer.Ordinal);

        _ = Utf8.GetCharCount(captured[1]);
        var scenario = PaperScenario.DecodeCaptured(captured[1], captured[2]);
        Require(scenario.Quotes.Length is >= 1 and <= Limit && scenario.Actions.Length <= Limit &&
            roster.Bindings.Length == scenario.Actions.Length && scenario.Quotes.All(row => row.Length is > 0 and <= 4096));
        var audits = new QuoteReplayReader(p.MaxQuoteAgeMs).Read(scenario.Quotes).ToArray();
        Require(audits.All(a => a.Quote.Source == Source && a.Quote.Instrument == Instrument &&
            DateOnly.FromDateTime(a.Quote.EventAtUtc.UtcDateTime) == day &&
            DateOnly.FromDateTime(a.Quote.ReceivedAtUtc.UtcDateTime) == day));

        var versions = new Dictionary<string, Version>(StringComparer.Ordinal);
        // A single closed namespace per identity type, with exact explicit scope.
        // Prevent confusing a case-changed claim/version with its original in the rehearsal.
        var orderNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var actionNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var actions = new Dictionary<string, PaperAction>(StringComparer.Ordinal);
        for (int i = 0; i < scenario.Actions.Length; i++)
        {
            var a = scenario.Actions[i];
            var b = roster.Bindings[i];
            Require(b is not null && b.ActionIndex == i + 1 && a.Line <= audits.Length && b.PhysicalLine == a.Line &&
                b.Id == a.Id && b.Type == a.Type && b.OrderId == a.OrderId && b.Side == a.Side && b.Units == a.Units &&
                exactOwnerIds.Contains(b.OwnerId));
            if (actions.TryGetValue(a.Id, out var original))
            {
                Require(a.SamePayload(original));
            }
            else
            {
                Require(actionNames.Add(a.Id));
                actions.Add(a.Id, a);
                if (a.Type == "submit")
                {
                    Require(orderNames.Add(a.OrderId));
                    versions.Add(a.OrderId, new(b.OwnerId, a.Side!));
                }
            }

            Require(versions.TryGetValue(a.OrderId, out var version) && version.OwnerId == b.OwnerId &&
                (a.Type != "submit" || version.Side == a.Side));
        }
        return new(p, scenario, audits, canonicalOwners, roster.Bindings, versions);
    }

    private sealed class AttributionLedger(StringWriter output) : PaperLedger(output)
    {
        private int observedIndex;
        private PaperFill? latestFill;
        private PaperOrder? latestOrder;
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? working, int position)
        {
            base.Action(index, action, audit, outcome, reason, originalIndex, fill, order, working, position);
            (observedIndex, latestFill, latestOrder) = (index, fill, order);
        }

        internal (PaperFill?, PaperOrder?) Take(int index)
        {
            Require(observedIndex == index);
            var found = (latestFill, latestOrder);
            (observedIndex, latestFill, latestOrder) = (0, null, null);
            return found;
        }
    }

    private static bool Id(string s) => s.Length is >= 1 and <= 32 && char.IsAsciiLetter(s[0]) &&
        s.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');

    private static void Require([DoesNotReturnIf(false)] bool condition)
    {
        if (!condition) throw Refuse();
    }

    private static InvalidDataException Refuse() => new("Expected bounded scoped synthetic ownership evidence.");
}
