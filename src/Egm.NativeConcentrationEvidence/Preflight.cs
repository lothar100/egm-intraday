using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.NativeConcentrationEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-native-concentration-v1";
    private const string Account = "fixture-concentration-account", Owner = "fixture-owner-abc", Venue = "VENUE-FIX";
    private const string Red = "cluster-red", Blue = "cluster-blue";
    private const int Count = 17, Age = 250, Base = 100, NativeCap = 6, TotalCap = 500, GroupCap = 400;
    private static readonly DateTimeOffset Origin = Clock("2032-04-04T15:00:00.0000000Z");
    private static readonly BookScope ScopeA = new(Account, Owner, Venue, "A", "SYNTH-ALPHA", "synthetic-concentration-A");
    private static readonly BookScope ScopeB = new(Account, Owner, Venue, "B", "SYNTH-BETA", "synthetic-concentration-B");
    private static readonly BookScope[] Scopes = [ScopeA, ScopeB];
    private static readonly string[] Pins =
    [
        "bb39c9012cd397c3c10d40fb897a3ecefa5e2fabe4c2128927699b059b131996",
        "43469a934c440e10779ad10d96d506d34d60c8692df30b41b40b739ffc40414e",
        "7256bc8c35e9f9d8d7d65e3dfb7cd515e49f99288e91c60fd566493a49c70757"
    ];
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions Wire = new() { AllowDuplicateProperties = false, MaxDepth = 12 };
    private static readonly Regex PriceToken = new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z", RegexOptions.CultureInvariant);

    private sealed record BookScope(string Account, string Owner, string Venue, string Role, string Instrument, string Source);
    private sealed record MarkTerms(int BasisCentsA, int BasisCentsB, int MaxQuoteAgeMs);
    private sealed record Policy(int SchemaVersion, string Domain, string ScopeKind, string Account, string Owner, string Venue,
        string OriginAtUtc, BookScope[] Books, string Currency, int UnitMultiplier, MarkTerms Marks,
        int MaximumNativePotentialUnitsPerBook, int AccountGrossCapCents, int CategoryGrossCapCents,
        string DecisionFrontier, string Eligibility, string Exposure, string MissingRelevantCategory,
        string UnexposedUnproposedUnknownCategory, string PendingCancel, string ActualTerminalCancel, string AttemptIdentity,
        string RecoveryFreshness, string ActivationOutsideScope, bool TradeOrCorrelationClaim,
        string[] AdmissionPrecedence, string QuoteDataWindow);
    private sealed record CategoryMembership(BookScope Scope, string Membership, string? Category);
    private sealed record CategoryRole(int SchemaVersion, string Domain, string DeclaredPolicyId, string OriginAtUtc,
        string Account, string Owner, string Venue, int CategoryGrossCapCents, int FirstPhysicalCut, int LastPhysicalCut,
        CategoryMembership[] Rows, string CategoryBasis, bool ClassificationIsNotCorrelation);
    private sealed record Plan(int SchemaVersion, string Domain, string Run, string ContractSha256, string QuoteASha256,
        string QuoteBSha256, string ActionsSha256, string CategoriesSha256, int FirstPhysicalCut, int LastPhysicalCut);
    private sealed record RawCut(int SchemaVersion, string Domain, int PhysicalCut, string AtUtc,
        string QuoteARawLfSha256, string QuoteBRawLfSha256, JsonElement Observation);
    private abstract record Observation(BookScope Scope);
    private sealed record Proposal(string Type, BookScope Scope, string AttemptId, string NativeId, string OrderId, string Side,
        int Quantity, int LimitCents) : Observation(Scope);
    private sealed record Offer(string Type, BookScope Scope, string FillId, string OrderId, string Side, int Units,
        int OriginQuotePhysicalLine, string OriginRawQuoteSha256) : Observation(Scope);
    private sealed record Cancel(string Type, BookScope Scope, string NativeId, string OrderId) : Observation(Scope);
    private sealed record QuoteCut(QuoteAudit Audit, string Pin, long EventTick, long ReceiptTick, int Ask)
    {
        internal string Valuation => !Audit.EntryDataReady ? "staleQuote" : Ask > Base ? "askOverBasis" : "ready";
    }
    private sealed record Cut(int Index, QuoteCut A, QuoteCut B, Observation? Observation);
    private sealed record Prepared(Plan Plan, string PlanPin, Policy Policy, CategoryRole Categories,
        string[] QuotesA, string[] QuotesB, Cut[] Cuts);

    private static InvalidDataException Refuse() => new("Invalid sealed synthetic concentration evidence.");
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
            var target = ((scope == ScopeA && physical == 8) || (scope == ScopeB && physical == 9)) ?
                QuoteResult.StaleQuote : QuoteResult.Ready;
            Need(q.Source == scope.Source && q.Instrument == scope.Instrument && q.Sequence == physical &&
                audit.Line == physical && q.MarketStatus == MarketStatus.Open &&
                at == checked(1_000_000L * physical) && ev > 0 && ev <= at && Cents(q.Bid) <= ask &&
                audit.Result == target);
            Need((scope == ScopeA && physical == 10) || (scope == ScopeB && physical == 11) ? ask == 101 : ask <= Base);
            return new QuoteCut(audit, PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(lines[index] + "\n")), ev, at, ask);
        }).ToArray();
    }

    private static Prepared Prepare(string[] args)
    {
        Need(args.Length == 12 && Enumerable.Range(0, 6).All(i => PinnedSyntheticInput.IsPin(args[2 * i + 1])));
        var paths = Enumerable.Range(0, 6).Select(i => args[2 * i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count() == 6 &&
            paths.All(p => Path.IsPathFullyQualified(p) && Path.GetFullPath(p) == p &&
                !p.Contains("//", StringComparison.Ordinal)));
        byte[] At(int n, int limit, string name) => PinnedSyntheticInput.Read(paths[n], limit, args[2 * n + 1], name);
        var policy = Parse<Policy>(Ascii(At(0, 4096, "policy"), 1, 4096)[0]);
        var qa = Ascii(At(1, 8192, "A quotes"), Count, 512);
        var qb = Ascii(At(2, 8192, "B quotes"), Count, 512);
        var observations = Ascii(At(3, 16384, "physical cuts"), Count, 1024);
        var groups = Parse<CategoryRole>(Ascii(At(4, 2048, "categories"), 1, 2048)[0]);
        var plan = Parse<Plan>(Ascii(At(5, 1024, "plan"), 1, 1024)[0]);
        Need(plan is {SchemaVersion: 1, Domain: Domain + "/plan", Run: "same" or "separate" or "unavailable",
            FirstPhysicalCut: 1, LastPhysicalCut: Count} &&
            plan.ContractSha256 == args[1] && plan.QuoteASha256 == args[3] && plan.QuoteBSha256 == args[5] &&
            plan.ActionsSha256 == args[7] && plan.CategoriesSha256 == args[9]);
        Need(policy is {SchemaVersion: 1, Domain: Domain + "/contract", ScopeKind: "fictionalLongOnlyTwoNativeBooks",
            Account: Account, Owner: Owner, Venue: Venue, Currency: "syntheticCents", UnitMultiplier: 1,
            Marks: { BasisCentsA: Base, BasisCentsB: Base, MaxQuoteAgeMs: Age },
            MaximumNativePotentialUnitsPerBook: NativeCap, AccountGrossCapCents: TotalCap, CategoryGrossCapCents: GroupCap,
            DecisionFrontier: "twoPhysicalQuoteRowsAtCommonReceiptBeforeIntent",
            Eligibility: "bothReadyAndBothAskAtOrBelowFixedBasisBeforeComparingAnyWholeOrCategoryValues",
            Exposure: "heldPlusExecutableBuyLeavesTimesFixedBasisNoSellCredit",
            MissingRelevantCategory: "keepWholeValuationButNoNewEntry",
            UnexposedUnproposedUnknownCategory: "noContributionDoesNotBlockOtherKnownCategory",
            PendingCancel: "retainsAllExistingExecutableBuyLeaves", ActualTerminalCancel: "releasesOnlyPreviouslyReservedActuallyCanceledBuyLeaves",
            AttemptIdentity: "firstExactTypedProposalStableAcrossLaterObservationsNoRedispatch",
            RecoveryFreshness: "newBEntryAfterActualTerminalCancelUsesBothNativeQuotesEachStrictlyAfterThatActualTerminalCancelReceipt",
            ActivationOutsideScope: "none", TradeOrCorrelationClaim: false, QuoteDataWindow: "exact17SealedPhysicalPairsWithCompleteEof"} &&
            Clock(policy.OriginAtUtc) == Origin && policy.Books.SequenceEqual(Scopes));
        Need(policy.AdmissionPrecedence.SequenceEqual(["bindTypedScope", "terminalOriginalAttemptNoRedispatch",
            "bothCurrentNativeValuationInputsOrWholeUnavailable", "ifReleaseExistsFreshBHasStrictPostTerminalEventAndReceiptOnBothBooks",
            "wholeCapInclusive", "knownRelevantCategories", "relevantCategoryCapInclusive", "actualNativeApply"]));
        Need(groups is {SchemaVersion: 1, Domain: Domain + "/categories", DeclaredPolicyId: "authored-category-evidence-v1",
            Account: Account, Owner: Owner, Venue: Venue, CategoryGrossCapCents: GroupCap, FirstPhysicalCut: 1,
            LastPhysicalCut: Count, Rows.Length: 2, CategoryBasis: "independentlyAuthoredFixtureNotInferredOrEstimated",
            ClassificationIsNotCorrelation: true} && Clock(groups.OriginAtUtc) == Origin);
        Need(groups.Rows[0] == new CategoryMembership(ScopeA, "known", Red) &&
            groups.Rows[1] == (plan.Run == "unavailable" ? new CategoryMembership(ScopeB, "unavailable", null) :
                new CategoryMembership(ScopeB, "known", plan.Run == "same" ? Red : Blue)));

        var bookA = ReadQuotes(qa, ScopeA); var bookB = ReadQuotes(qb, ScopeB);
        var cuts = new Cut[Count];
        var attempts = new Dictionary<string, Proposal>(StringComparer.Ordinal);
        var orderIds = new HashSet<string>(StringComparer.Ordinal);
        var commands = new HashSet<string>(StringComparer.Ordinal);
        var plannedOrders = new Dictionary<string, (BookScope Scope, int Units, int Cut)>(StringComparer.Ordinal);

        for (int i = 0; i < Count; i++)
        {
            int physical = i + 1;
            var d = Parse<RawCut>(observations[i]);
            var a = bookA[i]; var b = bookB[i];
            Need(d is {SchemaVersion: 1, Domain: Domain + "/cut"} && d.PhysicalCut == physical &&
                Clock(d.AtUtc) == a.Audit.Quote.ReceivedAtUtc && a.ReceiptTick == b.ReceiptTick &&
                d.QuoteARawLfSha256 == a.Pin && d.QuoteBRawLfSha256 == b.Pin);
            string type = d.Observation.GetProperty("type").GetString() ?? throw Refuse();
            var expectedType = physical switch
            {
                1 or 17 => "none",
                3 or 5 or 16 => "offeredBuyFill",
                6 => "requestCancel",
                12 => "confirmCancel",
                _ => "buyProposal"
            };
            Need(type == expectedType);
            Observation? op = type switch
            {
                "none" when d.Observation.EnumerateObject().Count() == 1 => null,
                "buyProposal" => Parse<Proposal>(d.Observation),
                "offeredBuyFill" => Parse<Offer>(d.Observation),
                "requestCancel" or "confirmCancel" => Parse<Cancel>(d.Observation),
                _ => throw Refuse()
            };
            if (op is not null)
                Need(op.Scope == (physical is 2 or 3 or 6 or 12 ? ScopeA : ScopeB));

            if (op is Proposal p)
            {
                Need(Tag(p.AttemptId) && Tag(p.NativeId) && Tag(p.OrderId) &&
                    p.Side == "buy" && p.LimitCents == Base && p.Quantity == (p.Scope == ScopeA ? 3 : 2));
                if (attempts.TryGetValue(p.AttemptId, out var first))
                    Need(physical == 13 && first == p && p.AttemptId == "CB1");
                else
                {
                    Need(physical != 13 && orderIds.Add(p.OrderId) && commands.Add(p.NativeId));
                    attempts.Add(p.AttemptId, p);
                    plannedOrders.Add(p.OrderId, (p.Scope, p.Quantity, physical));
                }
            }
            else if (op is Offer f)
            {
                Need(Tag(f.FillId) && Tag(f.OrderId) && commands.Add(f.FillId) && f.Side == "buy" &&
                    f.Units == 2 && f.OriginQuotePhysicalLine == physical &&
                    f.OriginRawQuoteSha256 == (f.Scope == ScopeA ? a.Pin : b.Pin));
                Need(plannedOrders.TryGetValue(f.OrderId, out var orig) && orig.Scope == f.Scope &&
                    orig.Units >= f.Units && orig.Cut < physical);
            }
            else if (op is Cancel c)
            {
                Need(Tag(c.NativeId) && commands.Add(c.NativeId) && c.OrderId == "A0" &&
                    plannedOrders.TryGetValue(c.OrderId, out var orig) && orig.Scope == ScopeA && orig.Cut == 2 &&
                    (physical == 6 ? c.NativeId == "CAN1" : c.NativeId == "CAN2"));
            }
            cuts[i] = new(physical, a, b, op);
        }
        Need(cuts[3].Observation is Proposal { AttemptId: "CB1", NativeId: "SB1", OrderId: "B1" } &&
            cuts[13].Observation is Proposal { AttemptId: "CB-LATE", NativeId: "SB-LATE", OrderId: "B-LATE" } &&
            cuts[14].Observation is Proposal { AttemptId: "CB7", NativeId: "SB7", OrderId: "B7" } &&
            cuts[15].Observation is Offer { FillId: "FB7", OrderId: "B7" });
        Need(bookA[7].EventTick == 5_490_000 && bookB[8].EventTick == 6_490_000 &&
            bookA[11].ReceiptTick == 12_000_000 && bookB[12].EventTick == bookA[11].ReceiptTick &&
            bookB[13].EventTick == bookA[11].ReceiptTick && bookB[13].Valuation == "ready" &&
            bookA[14].EventTick > bookA[11].ReceiptTick && bookB[14].EventTick > bookA[11].ReceiptTick);
        return new(plan, args[11], policy, groups, qa, qb, cuts);
    }
}
