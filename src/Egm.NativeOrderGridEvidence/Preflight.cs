using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.NativeOrderGridEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-native-instrument-order-grid-v1";
    private const string VersionId = "authored-grid-contract-v1";
    private const int Count = 12, Age = 250, Tick = 5, Step = 3, Minimum = 945, NativeCap = 18, CashCeiling = 2500;
    private static readonly Scope Identity = new("fixture-grid-account", "VENUE-GRID-DEMO", "A", "SYNTH-ORDER-GRID",
        "synthetic-order-grid", "grid-epoch-v1", "fixture-grid-owner");
    private static readonly DateTimeOffset Origin = Clock("2032-04-08T15:00:00.0000000Z");
    private const string ImmutableContractPin = "5686336329f29981b8e5a90ec8388c7bb92eefac6e5abf74fb3d07c8b9775cc4";
    private const string EnrolledPlan = "0ae97e5d374f9aa1ee93d44b98bd704a5bf3627a07132219307bb77b4896e07e";
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions Wire = new() { AllowDuplicateProperties = false, MaxDepth = 12 };
    private static readonly Regex PriceToken = new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z", RegexOptions.CultureInvariant);

    private sealed record Scope(string Account, string Venue, string Role, string Instrument, string Source, string Epoch, string Owner);
    private sealed record Contract(int SchemaVersion, string Domain, Scope Scope, string Version, string OriginAtUtc,
        string Currency, bool CashCeilingIsNotBrokerBuyingPower, int OrderTickCents, int OrderQuantityStep, int MinimumOrderValueCents,
        int MaximumNativePotentialUnits, int FixedOpeningOrderCashCeilingCents, int Multiplier, int MaxQuoteAgeMs,
        int FirstPhysicalCut, int LastPhysicalCut, string MinimumOrderBasis, string Limit, string Residual, string NativeAuthority,
        string Managed, string ScopeChange, bool SyntheticOnly);
    private sealed record Opening(int SchemaVersion, string Domain, Scope Scope, string ContractVersion, string OriginAtUtc,
        int SyntheticHeld, JsonElement? Working, int OpeningCashCeilingCents, int UnitMultiplier, string Case);
    private sealed record Plan(int SchemaVersion, string Domain, string Run, int FirstPhysicalCut, int LastPhysicalCut,
        string ContractSha256, string OpeningSha256, string QuotesSha256, string ActionsSha256);
    private sealed record RawCut(int SchemaVersion, string Domain, int PhysicalCut, string ReceivedAtUtc,
        string QuoteRawLfSha256, JsonElement Observation);
    private sealed record OrderVersion(string Id, int Generation);
    private abstract record Observation;
    private sealed record Proposal(string Type, Scope Scope, string ContractVersion, string IntentId, string NativeId,
        OrderVersion OrderVersion, string Side, int Quantity, int LimitCents) : Observation;
    private sealed record Replay(string Type, int OriginalPhysicalCut, Proposal Proposal) : Observation;
    private abstract record Follow(Scope Scope, string ContractVersion, string OriginIntentId, OrderVersion OrderVersion, string NativeId) : Observation;
    private sealed record Offer(string Type, Scope Scope, string ContractVersion, string OriginIntentId, OrderVersion OrderVersion,
        string NativeId, string Side, int Units, int QuotePhysicalLine, string QuoteRawLfSha256) :
        Follow(Scope, ContractVersion, OriginIntentId, OrderVersion, NativeId);
    private sealed record Cancel(string Type, Scope Scope, string ContractVersion, string OriginIntentId, OrderVersion OrderVersion,
        string NativeId) : Follow(Scope, ContractVersion, OriginIntentId, OrderVersion, NativeId);
    private sealed record QuoteCut(QuoteAudit Audit, string Pin, long EventTick, long ReceiptTick, int Ask);
    private sealed record Cut(int Index, QuoteCut Quote, Observation? Observation);
    private sealed record Prepared(Plan Plan, string PlanPin, Contract Policy, string[] QuoteLines, Cut[] Cuts);

    private static InvalidDataException Refuse() => new("Invalid sealed synthetic native instrument order-grid evidence.");
    private static void Need(bool ok) { if (!ok) throw Refuse(); }
    private static DateTimeOffset Clock(string? text)
    {
        if (text is not {Length: 28} || !DateTimeOffset.TryParseExact(text, "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'",
            CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var found))
            throw Refuse();
        return found;
    }
    private static int Cents(decimal n)
    {
        Need(n > 0 && n <= 10000 && decimal.Truncate(n * 100) == n * 100);
        return checked((int)(n * 100));
    }
    private static bool Tag(string? t) => t is {Length: >= 1 and <= 40} &&
        t.All(c => char.IsAsciiLetterOrDigit(c) || c == '-');
    private static string[] Ascii(byte[] bytes, int rows, int max)
    {
        Need(bytes.Length > 1 && bytes[^1] == 10 && bytes.All(x => x is >= 32 and <= 126 or 10));
        var result = Encoding.ASCII.GetString(bytes)[..^1].Split('\n');
        Need(result.Length == rows && result.All(s => s.Length >= 1 && s.Length <= max));
        return result;
    }
    private static T Parse<T>(string data) where T : class => JsonSerializer.Deserialize<T>(data, Json) ?? throw Refuse();
    private static T Parse<T>(JsonElement data) where T : class => data.Deserialize<T>(Json) ?? throw Refuse();




    private static QuoteCut[] ReadQuotes(string[] lines)
    {
        for (int i = 0; i < lines.Length; i++)
        {
            using var doc = JsonDocument.Parse(lines[i], Wire);
            var row = doc.RootElement;
            _ = Clock(row.GetProperty("eventAtUtc").GetString());
            _ = Clock(row.GetProperty("receivedAtUtc").GetString());
            Need(row.GetProperty("kind").GetString() == (i == 0 ? "snapshot" : "update") &&
                row.GetProperty("marketStatus").GetString() == "open" &&
                PriceToken.IsMatch(row.GetProperty("bid").GetRawText()) && PriceToken.IsMatch(row.GetProperty("ask").GetRawText()));
        }
        return new QuoteReplayReader(Age).Read(lines).Select((a, i) =>
        {
            var q = a.Quote;
            long rx = (q.ReceivedAtUtc - Origin).Ticks, ev = (q.EventAtUtc - Origin).Ticks;
            int cut = i + 1, ask = Cents(q.Ask);
            Need(q.Source == Identity.Source && q.Instrument == Identity.Instrument && q.Sequence == cut &&
                a.Line == cut && a.EntryDataReady && a.Result == QuoteResult.Ready && q.MarketStatus == MarketStatus.Open &&
                rx == checked(1_000_000L * cut) && ev > 0 && ev <= rx && Cents(q.Bid) < ask);
            return new QuoteCut(a, PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(lines[i] + "\n")), ev, rx, ask);
        }).ToArray();
    }

    private static Prepared Prepare(string[] args)
    {
        Need(args.Length == 10 && Enumerable.Range(0, 5).All(i => PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths = Enumerable.Range(0, 5).Select(i => args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count() == 5 && paths.All(p => Path.IsPathFullyQualified(p) &&
            Path.GetFullPath(p) == p && !p.Contains("//", StringComparison.Ordinal)));
        byte[] Capture(int i, int limit, string role) => PinnedSyntheticInput.Read(paths[i], limit, args[2*i+1], role);
        var plan = Parse<Plan>(Ascii(Capture(4, 1024, "plan"), 1, 1024)[0]);
        Need(plan is { SchemaVersion: 1, Domain: Domain + "/plan", Run: "closed-native-grid", FirstPhysicalCut: 1, LastPhysicalCut: Count } &&
            plan.ContractSha256 == args[1] && plan.OpeningSha256 == args[3] && plan.QuotesSha256 == args[5] &&
            plan.ActionsSha256 == args[7] && plan.ContractSha256 == ImmutableContractPin);
        var policy = Parse<Contract>(Ascii(Capture(0, 2048, "instrument contract"), 1, 2048)[0]);
        Need(policy is { SchemaVersion: 1, Domain: Domain + "/contract", Version: VersionId, Currency: "fictionalCents",
            CashCeilingIsNotBrokerBuyingPower: true, OrderTickCents: Tick, OrderQuantityStep: Step, MinimumOrderValueCents: Minimum,
            MaximumNativePotentialUnits: NativeCap, FixedOpeningOrderCashCeilingCents: CashCeiling, Multiplier: 1, MaxQuoteAgeMs: Age,
            FirstPhysicalCut: 1, LastPhysicalCut: Count, MinimumOrderBasis: "immutableRequestedLimitTimesSubmittedWholeUnits",
            Limit: "buyMaximumAcceptedPriceNoSilentRoundingOrRepricing", Residual: "existingExecutableLeavesAtAcceptedLimitNotANewOrderMinimum",
            NativeAuthority: "actualNativeApplyAndRetainedAcceptedOrderNoLimitInNativeCommand", Managed: "eligibleSeparatelyBoundNativeAskNoProvider",
            ScopeChange: "notSupported", SyntheticOnly: true } && policy.Scope == Identity && Clock(policy.OriginAtUtc) == Origin);
        var opening = Parse<Opening>(Ascii(Capture(1, 2048, "opening"), 1, 2048)[0]);
        Need(opening is { SchemaVersion: 1, Domain: Domain + "/opening", ContractVersion: VersionId,
            SyntheticHeld: 0, Working: null, OpeningCashCeilingCents: CashCeiling, UnitMultiplier: 1,
            Case: "oneClosedBookCurrentOrderGrid" } && opening.Scope == Identity && Clock(opening.OriginAtUtc) == Origin);

        var lines = Ascii(Capture(2, 8192, "quotes"), Count, 512);
        var quotes = ReadQuotes(lines);
        var tape = Ascii(Capture(3, 16384, "physical tape"), Count, 1400);
        var intents = new Dictionary<string, (Proposal Proposal, int At)>(StringComparer.Ordinal);
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var orders = new HashSet<OrderVersion>();
        var cancelRequested = new HashSet<OrderVersion>();
        var cancelConfirmed = new HashSet<OrderVersion>();
        var result = new Cut[Count];
        for (int i = 0; i < Count; i++)
        {
            int cut = i + 1;
            var d = Parse<RawCut>(tape[i]);
            var q = quotes[i];
            Need(d is { SchemaVersion: 1, Domain: Domain + "/physical" } && d.PhysicalCut == cut &&
                q.Audit.Quote.ReceivedAtUtc == Clock(d.ReceivedAtUtc) && d.QuoteRawLfSha256 == q.Pin);
            string? type = d.Observation.GetProperty("type").GetString();
            Observation? op = type switch
            {
                "none" when d.Observation.EnumerateObject().Count() == 1 => null,
                "buy" => Parse<Proposal>(d.Observation),
                "exactReplay" => Parse<Replay>(d.Observation),
                "observedFill" => Parse<Offer>(d.Observation),
                "requestCancel" or "confirmCancel" => Parse<Cancel>(d.Observation),
                _ => throw Refuse()
            };
            if (op is Proposal p)
            {
                // Positive typed but off-grid values are *valid evidence*, not parse failures.
                Need(p.Scope == Identity && p.ContractVersion == VersionId && Tag(p.IntentId) && Tag(p.NativeId) &&
                    Tag(p.OrderVersion.Id) && p.OrderVersion.Generation == 1 && p.Side == "buy" &&
                    p.Quantity is >= 1 and <= NativeCap && p.LimitCents is >= 1 and <= 10000 &&
                    ids.Add(p.NativeId) && orders.Add(p.OrderVersion) && intents.TryAdd(p.IntentId, (p, cut)));
            }
            else if (op is Replay r)
            {
                var orig = intents[r.Proposal.IntentId];
                Need(orig.At < cut && r.OriginalPhysicalCut == orig.At && orig.Proposal == r.Proposal);
            }
            else if (op is Follow f)
            {
                var known = intents[f.OriginIntentId];
                var original = known.Proposal;
                var earlier = quotes[known.At - 1];
                Need(f.Scope == original.Scope && f.ContractVersion == original.ContractVersion &&
                    f.OrderVersion == original.OrderVersion && Tag(f.NativeId) && ids.Add(f.NativeId) &&
                    known.At < cut && !cancelConfirmed.Contains(f.OrderVersion) &&
                    q.EventTick > earlier.ReceiptTick && q.ReceiptTick > earlier.ReceiptTick);
                if (f is Offer fill)
                    Need(fill.Side == original.Side && fill.Units is >= 1 && fill.Units <= original.Quantity &&
                        fill.QuotePhysicalLine == cut && fill.QuoteRawLfSha256 == q.Pin);
                else if (f is Cancel cancel)
                    Need(cancel.Type == "requestCancel" ? cancelRequested.Add(f.OrderVersion) :
                        cancelRequested.Contains(f.OrderVersion) && cancelConfirmed.Add(f.OrderVersion));
                else throw Refuse();
            }
            result[i] = new(cut, q, op);
        }
        Need(result[0].Observation is null && result[^1].Observation is null);
        return new(plan, args[9], policy, lines, result);
    }
}
