using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.NativeStrategyAllocationEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-native-strategy-allocation-v1";
    private const string Account = "fixture-allocation-account", Venue = "VENUE-ALLOCATION";
    private const int Count = 19, Age = 250, Basis = 100, NativeCap = 6, TotalCap = 700;
    private static readonly DateTimeOffset Origin = Clock("2032-04-06T15:00:00.0000000Z");
    private static readonly Scope[] Scopes = new[] { "A", "B" }.Select(role => new Scope(Account, Venue, role,
        "SYNTH-ALLOC-" + role, "synthetic-allocation-" + role)).ToArray();
    private static readonly OwnerSpec[] Owners =
    [
        new("manual", "manual-opening-v1", "manual", null), new("alpha", "alpha-strategy-v1", "strategy", 300),
        new("beta", "beta-strategy-v1", "strategy", 400)
    ];
    private const string PlanPin = "2c356d0caafebbd88e335948286668bee5cafc5915a545552384720d95f50378";
    private const string ContractPin = "e666aee1c05280263e49e42ca2c00c7afabaee13f49ab3ea09d357292dac99b2";
    private const string ImmutableOwnerWitnessPin = "957a6c281fc9b11ca096179a9b7f650ccde02774cf4f4174fdb5a6850d9e3161";
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions Wire = new() { AllowDuplicateProperties = false, MaxDepth = 12 };
    private static readonly Regex PriceToken = new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z", RegexOptions.CultureInvariant);

    private sealed record Scope(string Account, string Venue, string Role, string Instrument, string Source);
    private sealed record Owner(string Id, string Version);
    private sealed record OwnerSpec(string Id, string Version, string Kind, int? HardCapCents)
    {
        internal Owner Identity => new(Id, Version);
    }
    private sealed record Opening(Scope Scope, int OpeningHeld, JsonElement? OpeningWorking);
    private sealed record Roster(int SchemaVersion, string Domain, string Account, string Venue, string OriginAtUtc,
        Opening[] Roles, OwnerSpec[] Owners, int HardCapCents, bool ScopeAssignmentsAreClosed);
    private sealed record Version(string Id, int Generation);
    private sealed record WitnessRow(Scope Scope, Owner Owner, Version OrderVersion, int FirstPhysicalCut, string IntentId,
        string SubmitNativeId, string Side, int Units, int LimitCents);
    private sealed record OwnerWitness(int SchemaVersion, string Domain, string Account, string Venue, string OriginAtUtc,
        WitnessRow[] Rows, bool FixedOwnerWitnessNotMutableLabels);
    private sealed record Plan(int SchemaVersion, string Domain, string Run, string ContractSha256, string RosterSha256,
        string IndependentOwnerWitnessSha256, string QuotesASha256, string QuotesBSha256, string ActionsSha256,
        int FirstPhysicalCut, int LastPhysicalCut);
    private sealed record RawCut(int SchemaVersion, string Domain, int PhysicalCut, string AtUtc,
        string QuoteARawLfSha256, string QuoteBRawLfSha256, JsonElement Observation);
    private abstract record Observation(Scope Scope, Owner Owner, Version OrderVersion, string ActionId);
    private sealed record Proposal(string Type, Scope Scope, Owner Owner, Version OrderVersion, string IntentId,
        string ActionId, string Side, int Units, int LimitCents) : Observation(Scope, Owner, OrderVersion, ActionId);
    private sealed record Offer(string Type, Scope Scope, Owner Owner, Version OrderVersion, string ActionId,
        string Side, int Units, int OriginPhysicalLine, string OriginQuoteRawLfSha256)
        : Observation(Scope, Owner, OrderVersion, ActionId);
    private sealed record Cancel(string Type, Scope Scope, Owner Owner, Version OrderVersion, string ActionId)
        : Observation(Scope, Owner, OrderVersion, ActionId);
    private sealed record QuoteCut(QuoteAudit Audit, string Pin, long EventTick, long ReceiptTick, int Ask);
    private sealed record Cut(int Index, QuoteCut[] Quotes, Observation? Observation);
    private sealed record Prepared(Plan Plan, string[][] QuoteLines, Cut[] Cuts, WitnessRow[] WitnessRows);

    private static InvalidDataException Refuse() => new("Invalid sealed synthetic native strategy allocation evidence.");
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


    private static int RoleIndex(Scope scope)
    {
        int n = Array.IndexOf(Scopes, scope);
        Need(n >= 0);
        return n;
    }

    private static int OwnerIndex(Owner owner)
    {
        int n = Array.FindIndex(Owners, spec => spec.Identity == owner);
        Need(n >= 0);
        return n;
    }

    private static QuoteCut[] ReadQuotes(string[] lines, Scope scope)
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
        return new QuoteReplayReader(Age).Read(lines).Select((audit, i) =>
        {
            var q = audit.Quote;
            long at = (q.ReceivedAtUtc - Origin).Ticks, ev = (q.EventAtUtc - Origin).Ticks;
            int n = i + 1, ask = Cents(q.Ask);
            Need(q.Source == scope.Source && q.Instrument == scope.Instrument && q.Sequence == n &&
                audit.Line == n && audit.EntryDataReady && audit.Result == QuoteResult.Ready &&
                q.MarketStatus == MarketStatus.Open && at == checked(1_000_000L * n) &&
                ev == checked(at - 100_000) && Cents(q.Bid) < ask && ask <= Basis);
            return new QuoteCut(audit, PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(lines[i] + "\n")), ev, at, ask);
        }).ToArray();
    }

    private static Prepared Prepare(string[] args)
    {
        Need(args.Length == 14 && Enumerable.Range(0, 7).All(i => PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths = Enumerable.Range(0, 7).Select(i => args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count() == 7 && paths.All(p => Path.IsPathFullyQualified(p) &&
            Path.GetFullPath(p) == p && !p.Contains("//", StringComparison.Ordinal)));
        byte[] Capture(int i, int limit, string role) => PinnedSyntheticInput.Read(paths[i], limit, args[2*i+1], role);
        var plan = Parse<Plan>(Ascii(Capture(6, 1024, "plan"), 1, 1024)[0]);
        Need(plan is { SchemaVersion: 1, Domain: Domain + "/plan", Run: "closed-per-strategy-native-allocation",
            FirstPhysicalCut: 1, LastPhysicalCut: Count } &&
            plan.ContractSha256 == args[1] && plan.RosterSha256 == args[3] && plan.IndependentOwnerWitnessSha256 == args[5] &&
            plan.QuotesASha256 == args[7] && plan.QuotesBSha256 == args[9] && plan.ActionsSha256 == args[11] &&
            plan.ContractSha256 == ContractPin && plan.IndependentOwnerWitnessSha256 == ImmutableOwnerWitnessPin);
        _ = Capture(0, 4096, "contract");
        var roster = Parse<Roster>(Ascii(Capture(1, 2048, "opening roster"), 1, 2048)[0]);
        Need(roster is { SchemaVersion: 1, Domain: Domain + "/roster", Account: Account, Venue: Venue,
            HardCapCents: TotalCap, ScopeAssignmentsAreClosed: true } && Clock(roster.OriginAtUtc) == Origin &&
            roster.Roles.SequenceEqual(Scopes.Select(s => new Opening(s, 0, null))) && roster.Owners.SequenceEqual(Owners));
        var witness = Parse<OwnerWitness>(Ascii(Capture(2, 4096, "independent ownership witness"), 1, 4096)[0]);
        Need(witness is { SchemaVersion: 1, Domain: Domain + "/independent-owner-witness", Account: Account,
            Venue: Venue, Rows.Length: 7, FixedOwnerWitnessNotMutableLabels: true } && Clock(witness.OriginAtUtc) == Origin);
        var immutable = new Dictionary<(int, Version), WitnessRow>();
        foreach (var w in witness.Rows)
        {
            Need(Tag(w.OrderVersion.Id) && w.OrderVersion.Generation == 1 &&
                Tag(w.IntentId) && Tag(w.SubmitNativeId) && w.Side == "buy" && w.LimitCents == Basis &&
                w.FirstPhysicalCut is > 1 and < Count && w.Units is >= 1 and <= NativeCap);
            _ = OwnerIndex(w.Owner);
            Need(immutable.TryAdd((RoleIndex(w.Scope), w.OrderVersion), w));
        }

        string[][] lines = [Ascii(Capture(3, 8192, "A quotes"), Count, 512), Ascii(Capture(4, 8192, "B quotes"), Count, 512)];
        var streams = lines.Select((stream, i) => ReadQuotes(stream, Scopes[i])).ToArray();
        var actions = Ascii(Capture(5, 16384, "physical cuts"), Count, 1400);
        var cuts = new Cut[Count];
        var firsts = new Dictionary<(int, string), Proposal>();
        var nativeIds = new HashSet<(int, string)>();
        var offers = new Dictionary<(int, Version), int>();
        var requests = new HashSet<(int, Version)>();
        var confirms = new HashSet<(int, Version)>();
        for (int i = 0; i < Count; i++)
        {
            int physical = i + 1;
            var d = Parse<RawCut>(actions[i]);
            QuoteCut[] quotes = [streams[0][i], streams[1][i]];
            var at = Clock(d.AtUtc);
            Need(d is { SchemaVersion: 1, Domain: Domain + "/cut" } && d.PhysicalCut == physical &&
                quotes.All(q => q.Audit.Quote.ReceivedAtUtc == at) &&
                d.QuoteARawLfSha256 == quotes[0].Pin && d.QuoteBRawLfSha256 == quotes[1].Pin);
            var type = d.Observation.GetProperty("type").GetString();
            Observation? op = type switch
            {
                "none" when d.Observation.EnumerateObject().Count() == 1 => null,
                "authoredManualOpening" or "buyProposal" => Parse<Proposal>(d.Observation),
                "fillEvidence" => Parse<Offer>(d.Observation),
                "requestCancel" or "confirmCancel" => Parse<Cancel>(d.Observation),
                _ => throw Refuse()
            };
            if (op is not null)
            {
                Need(physical > 1 && physical < Count && Tag(op.ActionId));
                int role = RoleIndex(op.Scope);
                int owner = OwnerIndex(op.Owner);
                var key = (role, op.OrderVersion);
                Need(immutable.TryGetValue(key, out var found));
                var w = found ?? throw Refuse();
                Need(w.Scope == op.Scope && w.Owner == op.Owner);
                if (op is Proposal p)
                {
                    Need((owner == 0) == (p.Type == "authoredManualOpening") && w.IntentId == p.IntentId &&
                        w.SubmitNativeId == p.ActionId && w.Side == p.Side && w.Units == p.Units && w.LimitCents == p.LimitCents);
                    if (firsts.TryGetValue((role, p.IntentId), out var original))
                        Need(owner != 0 && physical > w.FirstPhysicalCut && original == p);
                    else
                    {
                        Need(w.FirstPhysicalCut == physical && nativeIds.Add((role, p.ActionId)));
                        firsts.Add((role, p.IntentId), p);
                    }
                }
                else
                {
                    Need(w.FirstPhysicalCut < physical && firsts.ContainsKey((role, w.IntentId)) &&
                        nativeIds.Add((role, op.ActionId)) && !confirms.Contains(key));
                    if (op is Offer f)
                    {
                        var q = quotes[role];
                        var submit = streams[role][w.FirstPhysicalCut - 1];
                        int total = checked(offers.GetValueOrDefault(key) + f.Units);
                        Need(f.Side == w.Side && f.Units > 0 && total <= w.Units && f.OriginPhysicalLine == physical &&
                            f.OriginQuoteRawLfSha256 == q.Pin && q.EventTick > submit.ReceiptTick &&
                            q.ReceiptTick > submit.ReceiptTick && q.Ask <= w.LimitCents);
                        offers[key] = total;
                    }
                    else if (op is Cancel c)
                    {
                        Need(owner != 0 && offers.GetValueOrDefault(key) < w.Units &&
                            (c.Type == "requestCancel" ? requests.Add(key) : requests.Contains(key) && confirms.Add(key)));
                    }
                }
            }
            cuts[i] = new(physical, quotes, op);
        }
        Need(firsts.Count == immutable.Count && cuts[0].Observation is null && cuts[^1].Observation is null);
        return new(plan, lines, cuts, witness.Rows);
    }
}
