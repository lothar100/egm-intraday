using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.NativeSameCutEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-native-same-cut-admission-v1";
    private const string Account = "fixture-shared-cut-account", Venue = "VENUE-SHARED-CUT";
    private const int Count = 9, Age = 250, Basis = 100, WholeCap = 300, NativeCap = 5;
    private static readonly DateTimeOffset Origin = Clock("2032-04-07T15:00:00.0000000Z");
    private static readonly Scope[] Scopes = new[] { "A", "B" }.Select(role => new Scope(Account, Venue, role,
        "SYNTH-CUT-" + role, "synthetic-shared-cut-" + role)).ToArray();
    private static readonly Owner Alpha = new("alpha", "alpha-cut-v1"), Beta = new("beta", "beta-cut-v1");
    private const string ContractPin = "9a4f56e938a98f22a338855b3ee566a5fb2a7b4b7d2777cb85c85f88cb6390d9";
    private const string RosterPin = "34c7679e8ed7b11226cf41e1d9d645417cf8993454b43fa02fdf64e90f767e1d";
    private const string PriorityPin = "4be0bb2b195d6d7e81837d9bdcc7d3bcb474d1576935409e55138e61c3944562";
    private static readonly string[] Plans = ["fe72f13ff066adb3b0d8a4311b0bb56873557930dde190e8be70a735ef6e8bde", "8ed31a9c0568206d779c09870d0bc2f7acba6f30bc347f00156dbf9b9d599297", "b96e13bd2f606a961c0433d67f85960aba121958378b018da66bf78a35ad8947"];
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions Wire = new() { AllowDuplicateProperties = false, MaxDepth = 12 };
    private static readonly Regex PriceToken = new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z", RegexOptions.CultureInvariant);

    private sealed record Scope(string Account, string Venue, string Role, string Instrument, string Source);
    private sealed record Owner(string Id, string Version);
    private sealed record Opening(Scope Scope, int Held, JsonElement? Working);
    private sealed record Intent(Scope Scope, Owner Owner, string IntentId, string Bias, string? ActionId, string? OrderId,
        int? Quantity, int? LimitCents, int OriginPhysicalCut);
    private sealed record Membership(int FirstPhysicalCut, string Id, Intent[] Expected);
    private sealed record ReplaySlot(int PhysicalCut, string CohortId, string IntentId);
    private sealed record Roster(int SchemaVersion, string Domain, string Account, string Venue, string OriginAtUtc,
        Opening[] Books, Owner[] Owners, Membership[] Cohorts, ReplaySlot[] ReplaySlots, bool NoUnspecifiedAuthority);
    private sealed record RankRow(int Rank, Scope Scope, Owner Owner, string IntentId, string RawIntentSha256);
    private sealed record Priority(int SchemaVersion, string Domain, string Account, string Venue, string OriginAtUtc,
        string AppliesOnlyTo, string CohortId, int OriginPhysicalCut, RankRow[] Ranks, bool OpposedCohortGetsNoRank);
    private sealed record Plan(int SchemaVersion, string Domain, string Profile, string ContractSha256, string ClosedRosterSha256,
        string PreknownPrioritySha256, string QuoteASha256, string QuoteBSha256, string CutTapeSha256,
        int FirstPhysicalCut, int LastPhysicalCut);
    private sealed record RawCut(int SchemaVersion, string Domain, int PhysicalCut, string AtUtc,
        string QuoteARawLfSha256, string QuoteBRawLfSha256, JsonElement Observation);
    private abstract record Observation;
    private sealed record Cohort(string Type, string CohortId, Intent[] Contenders) : Observation;
    private sealed record Replay(string Type, string OriginalCohortId, Intent Contender) : Observation;
    private abstract record NativeObservation(Scope Scope, Owner Owner, string OriginIntentId, string NativeActionId, string OrderId) : Observation;
    private sealed record Offer(string Type, Scope Scope, Owner Owner, string OriginIntentId, string NativeActionId,
        string OrderId, string Side, int Units, int OriginPhysicalQuoteLine, string OriginQuoteRawLfSha256) :
        NativeObservation(Scope, Owner, OriginIntentId, NativeActionId, OrderId);
    private sealed record Cancel(string Type, Scope Scope, Owner Owner, string OriginIntentId, string NativeActionId,
        string OrderId) : NativeObservation(Scope, Owner, OriginIntentId, NativeActionId, OrderId);
    private sealed record QuoteCut(QuoteAudit Audit, string Pin, long EventTick, long ReceiptTick, int Ask);
    private sealed record Cut(int Index, QuoteCut[] Quotes, Observation? Observation);
    private sealed record Prepared(Plan Plan, string PlanPin, Priority Priority, string[][] QuoteLines, Cut[] Cuts);

    private static InvalidDataException Refuse() => new("Invalid sealed synthetic native same-cut admission evidence.");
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

    private static string IntentPin(Intent i) =>
        PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(JsonSerializer.Serialize(i, Json) + "\n"));

    private static bool ValidIntent(Intent i, int at)
    {
        _ = RoleIndex(i.Scope);
        return (i.Owner == Alpha || i.Owner == Beta) && Tag(i.IntentId) && i.OriginPhysicalCut == at &&
            (i.Bias == "long" && Tag(i.ActionId) && Tag(i.OrderId) && i.Quantity is >= 1 and <= NativeCap &&
                i.LimitCents == Basis ||
             i.Bias == "bearishOnly" && i.ActionId is null && i.OrderId is null && i.Quantity is null && i.LimitCents is null);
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
        return new QuoteReplayReader(Age).Read(lines).Select((a, i) =>
        {
            var q = a.Quote;
            long rx = (q.ReceivedAtUtc - Origin).Ticks, ev = (q.EventAtUtc - Origin).Ticks;
            int cut = i + 1, ask = Cents(q.Ask);
            Need(q.Source == scope.Source && q.Instrument == scope.Instrument && q.Sequence == cut &&
                a.Line == cut && a.EntryDataReady && a.Result == QuoteResult.Ready && q.MarketStatus == MarketStatus.Open &&
                rx == checked(1_000_000L * cut) && ev > 0 && ev <= rx && Cents(q.Bid) < ask && ask <= Basis);
            return new QuoteCut(a, PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(lines[i] + "\n")), ev, rx, ask);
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
        Need(plan is { SchemaVersion: 1, Domain: Domain + "/plan", Profile: "fill" or "cancel" or "permuted-fill",
            FirstPhysicalCut: 1, LastPhysicalCut: Count } &&
            plan.ContractSha256 == args[1] && plan.ClosedRosterSha256 == args[3] && plan.PreknownPrioritySha256 == args[5] &&
            plan.QuoteASha256 == args[7] && plan.QuoteBSha256 == args[9] && plan.CutTapeSha256 == args[11] &&
            plan.ContractSha256 == ContractPin && plan.ClosedRosterSha256 == RosterPin && plan.PreknownPrioritySha256 == PriorityPin);
        _ = Capture(0, 4096, "contract");
        var roster = Parse<Roster>(Ascii(Capture(1, 4096, "closed opening/membership"), 1, 4096)[0]);
        Need(roster is { SchemaVersion: 1, Domain: Domain + "/closed-opening-and-members", Account: Account,
            Venue: Venue, Cohorts.Length: 2, ReplaySlots.Length: 3, NoUnspecifiedAuthority: true } &&
            Clock(roster.OriginAtUtc) == Origin && roster.Books.SequenceEqual(Scopes.Select(s => new Opening(s, 0, null))) &&
            roster.Owners.SequenceEqual([Alpha, Beta]));
        var cohorts = roster.Cohorts.ToDictionary(c => c.FirstPhysicalCut);
        var known = new Dictionary<(string, string), Intent>();
        foreach (var m in roster.Cohorts)
        {
            Need(Tag(m.Id) && m.Expected.Length == 2 && m.FirstPhysicalCut is > 1 and < Count);
            foreach (var i in m.Expected)
                Need(ValidIntent(i, m.FirstPhysicalCut) && known.TryAdd((m.Id, i.IntentId), i));
        }

        var priority = Parse<Priority>(Ascii(Capture(2, 2048, "independent priority"), 1, 2048)[0]);
        Need(priority is { SchemaVersion: 1, Domain: Domain + "/independently-held-priority", Account: Account,
            Venue: Venue, AppliesOnlyTo: "compatibleAfterConflictPrepass", Ranks.Length: 2, OpposedCohortGetsNoRank: true } &&
            Clock(priority.OriginAtUtc) == Origin && priority.Ranks.Select(x => x.Rank).SequenceEqual([1, 2]) &&
            priority.Ranks.Select(x => x.IntentId).Distinct(StringComparer.Ordinal).Count() == 2 &&
            cohorts[priority.OriginPhysicalCut].Id == priority.CohortId);
        foreach (var rr in priority.Ranks)
        {
            var match = known[(priority.CohortId, rr.IntentId)];
            Need(match.Scope == rr.Scope && match.Owner == rr.Owner && match.Bias == "long" &&
                rr.RawIntentSha256 == IntentPin(match));
        }
        var replaySlots = roster.ReplaySlots.ToDictionary(r => r.PhysicalCut);
        string[][] lines = [Ascii(Capture(3, 8192, "A quotes"), Count, 512), Ascii(Capture(4, 8192, "B quotes"), Count, 512)];
        var streams = lines.Select((v, i) => ReadQuotes(v, Scopes[i])).ToArray();
        var tape = Ascii(Capture(5, 16384, "physical tape"), Count, 1700);
        var result = new Cut[Count];
        var actionIds = new HashSet<(int, string)>();
        var cancels = new HashSet<(int, string)>();
        var finishes = new HashSet<(int, string)>();
        var authorizedCompatible = cohorts[priority.OriginPhysicalCut].Expected.ToDictionary(p => p.IntentId, StringComparer.Ordinal);
        int joined = 0, replays = 0;
        for (int i = 0; i < Count; i++)
        {
            int physical = i + 1;
            var d = Parse<RawCut>(tape[i]);
            QuoteCut[] quotes = [streams[0][i], streams[1][i]];
            var at = Clock(d.AtUtc);
            Need(d is { SchemaVersion: 1, Domain: Domain + "/physical" } && d.PhysicalCut == physical &&
                quotes.All(q => q.Audit.Quote.ReceivedAtUtc == at) &&
                d.QuoteARawLfSha256 == quotes[0].Pin && d.QuoteBRawLfSha256 == quotes[1].Pin);
            string? type = d.Observation.GetProperty("type").GetString();
            Observation? op = type switch
            {
                "none" when d.Observation.EnumerateObject().Count() == 1 => null,
                "completeCohort" => Parse<Cohort>(d.Observation),
                "exactReplay" => Parse<Replay>(d.Observation),
                "nativeFill" => Parse<Offer>(d.Observation),
                "requestCancel" or "confirmCancel" => Parse<Cancel>(d.Observation),
                _ => throw Refuse()
            };
            if (cohorts.TryGetValue(physical, out var members))
            {
                var cohort = op as Cohort ?? throw Refuse();
                Need(cohort.CohortId == members.Id && cohort.Contenders.Length == members.Expected.Length &&
                    cohort.Contenders.Select(c => c.IntentId).Distinct(StringComparer.Ordinal).Count() == members.Expected.Length);
                foreach (var contender in cohort.Contenders)
                    Need(ValidIntent(contender, physical) && known[(cohort.CohortId, contender.IntentId)] == contender &&
                        (contender.ActionId is null || actionIds.Add((RoleIndex(contender.Scope), contender.ActionId))));
                joined++;
            }
            else if (replaySlots.TryGetValue(physical, out var slot))
            {
                var retry = op as Replay ?? throw Refuse();
                Need(retry.OriginalCohortId == slot.CohortId && retry.Contender.IntentId == slot.IntentId &&
                    known[(slot.CohortId, slot.IntentId)] == retry.Contender && retry.Contender.OriginPhysicalCut < physical);
                replays++;
            }
            else
            {
                string suffix = (plan.Profile, physical) switch
                {
                    ("cancel", 4) => "requestCancel",
                    ("cancel", 5) => "confirmCancel",
                    ("fill" or "permuted-fill", 4) => "nativeFill",
                    _ => "none"
                };
                Need(type == suffix);
                if (op is NativeObservation follow)
                {
                    var origin = authorizedCompatible[follow.OriginIntentId];
                    int role = RoleIndex(follow.Scope);
                    var q = quotes[role];
                    var admittedQuote = streams[role][origin.OriginPhysicalCut - 1];
                    Need(origin.Scope == follow.Scope && origin.Owner == follow.Owner && origin.OrderId == follow.OrderId &&
                        origin.OriginPhysicalCut < physical && Tag(follow.NativeActionId) && actionIds.Add((role, follow.NativeActionId)));
                    if (op is Offer f)
                    {
                        Need(f.Side == "buy" && f.Units == origin.Quantity && f.OriginPhysicalQuoteLine == physical &&
                            f.OriginQuoteRawLfSha256 == q.Pin && q.Ask <= origin.LimitCents &&
                            q.EventTick > admittedQuote.ReceiptTick && q.ReceiptTick > admittedQuote.ReceiptTick);
                    }
                    else if (op is Cancel c)
                    {
                        var key = (role, c.OrderId);
                        Need(c.Type == "requestCancel" ? cancels.Add(key) : cancels.Contains(key) && finishes.Add(key));
                    }
                    else throw Refuse();
                }
                else Need(op is null);
            }
            result[i] = new(physical, quotes, op);
        }
        Need(joined == cohorts.Count && replays == replaySlots.Count);
        return new(plan, args[13], priority, lines, result);
    }
}
