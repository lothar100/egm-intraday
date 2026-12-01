using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.NativePositionSlotsEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-native-position-slots-v1";
    private const string Account = "fixture-slot-account", Owner = "fixture-slot-owner", Venue = "VENUE-SLOT";
    private const int Count = 19, Age = 250, Basis = 100, NativeCap = 6, TotalCap = 1000, SlotCap = 2;
    private static readonly DateTimeOffset Origin = Clock("2032-04-05T15:00:00.0000000Z");
    private static readonly BookScope[] Scopes = new[] { "A", "B", "C" }.Select(role =>
        new BookScope(Account, Owner, Venue, role, "SYNTH-SLOT-" + role, "synthetic-position-slot-" + role)).ToArray();
    private const string EnrolledPlan = "6a27d342ebe290b47b3fa8fdb255f026b0908a0189d7dbdef234a1fbc0dae6b1";
    private const string EnrolledContract = "6a2e7cc6e0038c1caea365df1391293a1dfaba564f111334722205174ec738cb";
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions Wire = new() { AllowDuplicateProperties = false, MaxDepth = 12 };
    private static readonly Regex PriceToken = new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z", RegexOptions.CultureInvariant);

    private sealed record BookScope(string Account, string Owner, string Venue, string Role, string Instrument, string Source);
    private sealed record Opening(BookScope Scope, int OpeningHeld, JsonElement? OpeningWorking);
    private sealed record Roster(int SchemaVersion, string Domain, string OriginAtUtc, string Account, string Owner,
        string Venue, int PhysicalFirstCut, int PhysicalLastCut, Opening[] Rows, int ExpectedScopeCount,
        string DeclaredClockOrder, bool UnobservedScopeDoesNotMeanFlat);
    private sealed record Plan(int SchemaVersion, string Domain, string Run, string ContractSha256, string RosterSha256,
        string QuoteASha256, string QuoteBSha256, string QuoteCSha256, string ActionsSha256,
        int FirstPhysicalCut, int LastPhysicalCut);
    private sealed record RawCut(int SchemaVersion, string Domain, int PhysicalCut, string AtUtc,
        string AQuoteRawLfSha256, string BQuoteRawLfSha256, string CQuoteRawLfSha256, JsonElement Observation);
    private abstract record Observation(BookScope Scope);
    private sealed record Proposal(string Type, BookScope Scope, string AttemptId, string NativeId, string OrderId,
        string Side, int Quantity, int LimitCents) : Observation(Scope);
    private sealed record Offer(string Type, BookScope Scope, string FillId, string OrderId, string Side, int Units,
        int OriginQuotePhysicalLine, string OriginRawQuoteSha256) : Observation(Scope);
    private sealed record Cancel(string Type, BookScope Scope, string NativeId, string OrderId) : Observation(Scope);
    private sealed record PriorReceipt(BookScope Scope, string NativeConfirmId, string NativeOrderId,
        int PhysicalCut, int ExpectedCanceledUnits);
    private sealed record TerminalClaim(string Type, BookScope Scope, string ClaimedOrderId, string ClaimedNativeConfirmId,
        int ClaimedCanceledUnits, PriorReceipt ReferencesPriorNativeReceipt) : Observation(Scope);
    private sealed record QuoteCut(QuoteAudit Audit, string Pin, long EventTick, long ReceiptTick, int Ask)
    {
        internal string Valuation => !Audit.EntryDataReady ? "staleQuote" : Ask > Basis ? "askOverBasis" : "ready";
        internal bool FreshAfter(long? fence) => Valuation == "ready" &&
            (fence is not long since || (EventTick > since && ReceiptTick > since));
    }
    private sealed record Cut(int Index, QuoteCut[] Quotes, Observation? Observation);
    private sealed record Prepared(Plan Plan, string PlanPin, string[][] QuoteLines, Cut[] Cuts);

    private static InvalidDataException Refuse() => new("Invalid sealed synthetic native position slot evidence.");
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

    private static int RoleIndex(BookScope scope)
    {
        int index = Array.IndexOf(Scopes, scope);
        Need(index >= 0);
        return index;
    }

    private static QuoteCut[] ReadQuotes(string[] lines, BookScope scope)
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
        return new QuoteReplayReader(Age).Read(lines).Select((audit, index) =>
        {
            var q = audit.Quote;
            long at = (q.ReceivedAtUtc - Origin).Ticks, ev = (q.EventAtUtc - Origin).Ticks;
            int physical = index + 1;
            int ask = Cents(q.Ask);
            bool stale = (scope.Role, physical) is ("C", 14) or ("A", 15);
            Need(q.Source == scope.Source && q.Instrument == scope.Instrument && q.Sequence == physical &&
                audit.Line == physical && q.MarketStatus == MarketStatus.Open &&
                at == checked(1_000_000L * physical) && ev == checked(at - (stale ? 2_510_000 : 100_000)) &&
                Cents(q.Bid) <= ask && ask <= Basis && audit.Result == (stale ? QuoteResult.StaleQuote : QuoteResult.Ready));
            return new QuoteCut(audit, PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(lines[index] + "\n")), ev, at, ask);
        }).ToArray();
    }

    private static Prepared Prepare(string[] args)
    {
        Need(args.Length == 14 && Enumerable.Range(0, 7).All(i => PinnedSyntheticInput.IsPin(args[2 * i + 1])));
        var paths = Enumerable.Range(0, 7).Select(i => args[2 * i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count() == 7 &&
            paths.All(p => Path.IsPathFullyQualified(p) && Path.GetFullPath(p) == p &&
                !p.Contains("//", StringComparison.Ordinal)));
        byte[] At(int n, int limit, string name) => PinnedSyntheticInput.Read(paths[n], limit, args[2 * n + 1], name);
        var plan = Parse<Plan>(Ascii(At(6, 1024, "plan"), 1, 1024)[0]);
        Need(plan is {SchemaVersion: 1, Domain: Domain + "/plan", Run: "closed-potential-position-slots",
            FirstPhysicalCut: 1, LastPhysicalCut: Count} &&
            plan.ContractSha256 == args[1] && plan.RosterSha256 == args[3] && plan.QuoteASha256 == args[5] &&
            plan.QuoteBSha256 == args[7] && plan.QuoteCSha256 == args[9] && plan.ActionsSha256 == args[11]);
        // This protocol is closed, including the published fixed units and limits.
        Need(plan.ContractSha256 == EnrolledContract);
        _ = At(0, 4096, "contract");
        var roster = Parse<Roster>(Ascii(At(1, 2048, "roster"), 1, 2048)[0]);
        Need(roster is {SchemaVersion: 1, Domain: Domain + "/roster", Account: Account, Owner: Owner, Venue: Venue,
            PhysicalFirstCut: 1, PhysicalLastCut: Count, Rows.Length: 3, ExpectedScopeCount: 3,
            DeclaredClockOrder: "physicalAfterThreeSameReceiptRows", UnobservedScopeDoesNotMeanFlat: true} &&
            Clock(roster.OriginAtUtc) == Origin &&
            roster.Rows.SequenceEqual(Scopes.Select(scope => new Opening(scope, 0, null))));
        var lines = Enumerable.Range(0, 3).Select(i => Ascii(At(i + 2, 8192, "role quotes"), Count, 512)).ToArray();
        var books = lines.Select((rows, role) => ReadQuotes(rows, Scopes[role])).ToArray();
        var observations = Ascii(At(5, 16384, "physical cuts"), Count, 1400);
        var cuts = new Cut[Count];
        var attempts = new Dictionary<(int, string), Proposal>();
        var commands = new HashSet<(int, string)>();
        var orders = new Dictionary<(int, string), (int Cut, int Quantity)>();

        for (int i = 0; i < Count; i++)
        {
            int physical = i + 1;
            var d = Parse<RawCut>(observations[i]);
            var q = books.Select(book => book[i]).ToArray();
            Need(d is {SchemaVersion: 1, Domain: Domain + "/cut"} && d.PhysicalCut == physical &&
                q.All(x => Clock(d.AtUtc) == x.Audit.Quote.ReceivedAtUtc) &&
                d.AQuoteRawLfSha256 == q[0].Pin && d.BQuoteRawLfSha256 == q[1].Pin && d.CQuoteRawLfSha256 == q[2].Pin);
            string type = d.Observation.GetProperty("type").GetString() ?? throw Refuse();
            var expected = physical switch
            {
                1 or 19 => ("none", -1),
                3 or 7 => ("offeredBuyFill", 0),
                17 => ("offeredBuyFill", 2),
                6 => ("requestCancel", 0), 8 => ("requestCancel", 1),
                9 => ("confirmCancel", 0), 12 => ("confirmCancel", 1),
                10 => ("observeScopedTerminalClaim", 1),
                2 or 18 => ("buyProposal", 0), 4 => ("buyProposal", 1),
                _ => ("buyProposal", 2)
            };
            Need(type == expected.Item1);
            Observation? op = type switch
            {
                "none" when d.Observation.EnumerateObject().Count() == 1 => null,
                "buyProposal" => Parse<Proposal>(d.Observation),
                "offeredBuyFill" => Parse<Offer>(d.Observation),
                "requestCancel" or "confirmCancel" => Parse<Cancel>(d.Observation),
                "observeScopedTerminalClaim" => Parse<TerminalClaim>(d.Observation),
                _ => throw Refuse()
            };
            int role = op is null ? -1 : RoleIndex(op.Scope);
            Need(role == expected.Item2);
            if (op is Proposal p)
            {
                Need(Tag(p.AttemptId) && Tag(p.NativeId) && Tag(p.OrderId) && p.Side == "buy" && p.LimitCents == Basis &&
                    p.Quantity == (physical == 2 ? 4 : physical == 18 ? 1 : 2));
                if (attempts.TryGetValue((role, p.AttemptId), out var first))
                    Need(physical == 13 && first == p && cuts[4].Observation == first);
                else
                {
                    Need(physical != 13 && commands.Add((role, p.NativeId)) &&
                        orders.TryAdd((role, p.OrderId), (physical, p.Quantity)));
                    attempts.Add((role, p.AttemptId), p);
                }
            }
            else if (op is Offer f)
            {
                Need(Tag(f.FillId) && Tag(f.OrderId) && commands.Add((role, f.FillId)) && f.Side == "buy" &&
                    f.Units == (physical == 17 ? 2 : 1) && f.OriginQuotePhysicalLine == physical &&
                    f.OriginRawQuoteSha256 == q[role].Pin && orders.TryGetValue((role, f.OrderId), out var orig) &&
                    orig.Quantity >= f.Units && orig.Cut == (role == 0 ? 2 : 16));
            }
            else if (op is Cancel c)
            {
                Need(Tag(c.NativeId) && commands.Add((role, c.NativeId)) && Tag(c.OrderId) &&
                    orders.TryGetValue((role, c.OrderId), out var orig) && orig.Cut == (role == 0 ? 2 : 4));
            }
            else if (op is TerminalClaim claim)
            {
                var prior = claim.ReferencesPriorNativeReceipt;
                Need(prior.Scope == Scopes[0] && prior.PhysicalCut == 9 &&
                    cuts[prior.PhysicalCut - 1].Observation is Cancel old && old.Scope == prior.Scope &&
                    old is {Type: "confirmCancel"} && old.OrderId == prior.NativeOrderId && old.NativeId == prior.NativeConfirmId &&
                    claim.ClaimedOrderId == old.OrderId && claim.ClaimedNativeConfirmId == old.NativeId &&
                    claim.ClaimedCanceledUnits == prior.ExpectedCanceledUnits && claim.ClaimedCanceledUnits == 2 &&
                    cuts[7].Observation is Cancel waiting && waiting.Scope == claim.Scope && waiting.OrderId == claim.ClaimedOrderId);
            }
            cuts[i] = new(physical, q, op);
        }
        return new(plan, args[13], lines, cuts);
    }
}
