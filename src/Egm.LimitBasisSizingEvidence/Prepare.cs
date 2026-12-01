using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-limit-basis-sizing-v1";
    private const string ContractId = "limit-basis-sizing-c1", Version = "grid-limits-actual-v1";
    private const string Refusal = "Invalid sealed synthetic limit-basis sizing evidence.";
    private const string Origin = "2035-07-09T12:00:00.0000000Z";
    private const string UtcFormat = "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'", LocalFormat = "yyyy-MM-dd'T'HH:mm:ss.fffffff";
    private const int Count = 6, Age = 250, Cap = 18, Opening = 2500, MinCount = 2, MinLots = 5;
    private const long Lookback = 1_000_000, AllowanceAge = 500_000, Horizon = 8_000_000, LastReceiver = 7_700_000;
    private const string CoverageId = "SIZE-CIVIL-COVER", Zone = "Size-Synthetic-Civil";
    private static readonly long OriginTick = Utc(Origin);
    private static readonly MarketIdentity Market = new("SYNTH-LIMIT-SIZE", "VENUE-LIMIT-SIZE", "synthetic-limit-size-quotes", "limit-sizing-v1", "fictionalCents");
    private static readonly OwnerIdentity Owner = new("fixture-limit-size-account", "limit-size-paper-book", "synthetic-limit-size-owner", "synthetic-limit-size-roster");
    private static readonly Sources Source = new("synthetic-limit-size-offsets", "synthetic-limit-size-calendar", "synthetic-limit-size-prints",
        "synthetic-limit-size-print-coverage", "synthetic-limit-size-risk", "synthetic-limit-size-notional",
        "synthetic-limit-size-power", "synthetic-limit-size-participation", "synthetic-limit-size-authorizer");
    private static readonly MarketKey MarketScope = new(Market.Venue, Market.Instrument, Market.QuoteSource, Market.MarketEpoch, Market.Currency);
    private static readonly OwnerKey OwnerScope = new(Owner.Account, Owner.Book, Owner.Identity, Owner.MembershipSource);
    private static readonly JsonSerializerOptions Wire = new(QuoteReplayReader.Json)
    {
        MaxDepth = 12, PropertyNameCaseInsensitive = false, UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
        AllowDuplicateProperties = false, RespectRequiredConstructorParameters = true, RespectNullableAnnotations = true
    };
    private static readonly JsonDocumentOptions Elements = new() { MaxDepth = 12, AllowDuplicateProperties = false };
    private static readonly Regex Price = new(@"\A(?:0|[1-9][0-9]{0,3})\.[0-9]{2}\z", RegexOptions.CultureInvariant);
    private static readonly Dictionary<string, Enrollment> Pins = new(StringComparer.Ordinal)
    {
        ["notional-low"] = new("fadee0e4ce2bf05f41629c39693f83596e49f04107f11972dc75947f9daf83f9", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/notional-low"),
        ["notional-equal"] = new("10cadaa800f562188344281320763519bf91af3c74fe35b0dec833673dd4d435", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/notional-equal"),
        ["min-low"] = new("53e1ebec320f633fff0ccd69f303ad4581a18cb68b8afc1342c64686bb917b3b", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/min-low"),
        ["min-equal"] = new("240d49bd4af6c4632c2955eea6a8855557aad1acb8f6355ccc81ee9f7a2161e4", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/min-equal"),
        ["risk-low"] = new("5f4eee5a16f48ab4540e22789451c5e2758a142e9e83452b943b94f84e7053fb", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/risk-low"),
        ["risk-equal"] = new("5895ee73a1da52e9af2ce78491148daa87f9d6ae84fb4bd183758ea0b0c5b0e0", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/risk-equal"),
        ["known-zero"] = new("00b9c520ee3ad71f6538cc4b231e12f878f6c685c11c7ac2abb5ad320188c6fa", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/known-zero"),
        ["unknown-over-zero"] = new("509016124a4bcb7eb22aaa4ab9e1427b3fbfc4b08bdf9a3b3760c9d1688d6839", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/unknown-over-zero"),
        ["stale-evidence"] = new("efb59f7c66cbf41435205bea65af4bf7932d9e9b595f4b1869083e5bb062a8c0", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/stale-evidence"),
        ["stale-market"] = new("5879b4dbc7ca14f7a1e38a16668f0bc56ed844c0314bab80bf79d81f8de13eb7", "calendar/current", "membership/current", "prints/full", "frontiers/propose-4", "allowances/stale-market"),
        ["over-limit"] = new("aada803067a9fda53356f80be1bda1b5a864d95907ba265cb2f0f142462d6576", "calendar/current", "membership/current", "prints/full", "frontiers/propose-3", "allowances/over-limit"),
        ["unauthorized"] = new("74fa810c69d738f529f97776508dfa89c3d703ebeac1c5304b383688ec101205", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/unauthorized"),
        ["member-veto"] = new("ac96cf9b1239e5941bf4d06471d11e540515dc1cb95b51f9fd666ea2bdac0765", "calendar/current", "membership/retired", "prints/full", "frontiers/propose-2", "allowances/member-veto"),
        ["calendar-veto"] = new("d49163c3d070cfa5343d1bc3bc1ccf9b61ffd72a08696a89814bfb544b24d77d", "calendar/receiver-cutoff", "membership/current", "prints/full", "frontiers/propose-2", "allowances/calendar-veto"),
        ["print-veto"] = new("1350280276f5371a7422e4917a37d310f4a03b67c48fff30366085ef216a333a", "calendar/current", "membership/current", "prints/known-low", "frontiers/propose-2", "allowances/print-veto"),
        ["exact-four-tie"] = new("27fc76b2ff93d4b0e3b48acdf0a363a376efe79d0a8c3b72f268830341b0f600", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/exact-four-tie"),
        ["stop-at-ask"] = new("babd8b01a7ccfc4d761629e1cdf21612bdd5eba09a3369a35b7acec5c14bdfaf", "calendar/current", "membership/current", "prints/full", "frontiers/propose-2", "allowances/stop-at-ask"),
    };

    private sealed record MarketIdentity(string Instrument, string Venue, string QuoteSource, string MarketEpoch, string Currency);
    private sealed record OwnerIdentity(string Account, string Book, [property: JsonPropertyName("owner")] string Identity, string MembershipSource);
    private sealed record Sources(string Offsets, string Calendar, string Prints, string Coverage, string Risk, string Notional,
        string BuyingPower, string Participation, string Authorization);
    private sealed record Grid(int PriceTickCents, int QuantityStep, int MinOrderValueCents, int NativePotentialCapUnits,
        int FixedOpeningOrderCashCeilingCents, int Multiplier);
    private sealed record PrintRules(long OriginalLookbackTicks, int MinDistinctPrints, int MinLots);
    private sealed record Contract(int SchemaVersion, string Domain, MarketIdentity Market, OwnerIdentity Owner, Sources Sources,
        string ContractId, string ContractVersion, string OriginAtUtc, int PhysicalCuts, int MaxQuoteAgeMs, long MaxAllowanceSourceAgeTicks,
        int OpeningHeld, string? OpeningWorkingOrder, int FictionalOpeningPrincipalCents, Grid OrderGrid, PrintRules PrintRules,
        bool SyntheticOnly, bool ExecutionAuthority);
    private sealed record Enrollment(string Pin, string Calendar, string Member, string Prints, string Frontier, string Allowances);
    private sealed record PlanRole(string Role, int Bytes, string Sha256);
    private sealed record Plan(int SchemaVersion, string Domain, string Profile, MarketIdentity Market, OwnerIdentity Owner,
        string ContractId, string ContractVersion, int FirstCut, int LastCut, PlanRole[] Roles);
    private sealed record OffsetRole(int SchemaVersion, string Domain, MarketIdentity Market, string EvidenceSource,
        string CoverageId, string SyntheticZone, OffsetWire[] Segments);
    private sealed record OffsetWire(string Id, string UtcFromInclusive, string UtcUntilExclusive, int OffsetMinutes);
    private sealed record Stamp(string Local, int Fold, int OffsetMinutes);
    private sealed record CalendarRole(int SchemaVersion, string Domain, MarketIdentity Market, string EvidenceSource,
        string CalendarId, string CoverageId, string SyntheticZone, string ReceiptId, long SourcePublishedOffsetTicks,
        long ObservedReceiptOffsetTicks, Stamp Open, Stamp EntryCutoff, Stamp SessionEnd);
    private sealed record MemberRole(int SchemaVersion, string Domain, MarketIdentity Market, OwnerIdentity Owner, int PhysicalOrdinal,
        string RevisionId, string ReceiptId, string State, long EffectiveFromEventTicks, long EffectiveUntilEventTicksExclusive,
        long SourcePublishedOffsetTicks, long ObservedReceiptOffsetTicks, string? SupersedesRevisionId);
    private sealed record TradeRole(int SchemaVersion, string Domain, MarketIdentity Market, string EvidenceSource,
        int PhysicalOrdinal, long ObservedReceiptOffsetTicks, TradeWire Payload);
    private sealed record TradeWire(string TradeId, int Revision, string Observation, long OriginalEventOffsetTicks,
        long VersionSourceOffsetTicks, int Quantity, int? PriceCents);
    private sealed record CoverageRole(int SchemaVersion, string Domain, MarketIdentity Market, string EvidenceSource, int PhysicalOrdinal,
        string ReceiptId, long FromSourceEventOpenTicks, long ThroughSourceEventInclusiveTicks, long SourcePublishedOffsetTicks,
        long ObservedReceiptOffsetTicks, string CoverageKind);
    private sealed record RawFrontier(int SchemaVersion, string Domain, MarketIdentity Market, int PhysicalCut,
        long DecisionReceiptOffsetTicks, string RawQuoteLfSha256, JsonElement? Action, bool Terminal);
    private sealed record OrderVersion(string OrderId, int Generation);
    private abstract record Intent(string Kind);
    private sealed record Proposal(string Kind, OwnerIdentity Owner, string ContractId, string ContractVersion, OrderVersion OrderVersion,
        string Side, string IntentId, string NativeId, string AuthorityId, int ImmutableLimitCents) : Intent(Kind);
    private sealed record Offer(string Kind, OwnerIdentity Owner, string ContractId, string ContractVersion, OrderVersion OrderVersion,
        string Side, string OriginIntentId, string NativeId, int QuotePhysicalLine, string RawQuoteLfSha256) : Intent(Kind);
    private sealed record AllowWire(int SchemaVersion, string Domain, MarketIdentity Market, OwnerIdentity Owner, string ContractId,
        string ContractVersion, string IntentId, int AuthorizedCut, string EvidenceType, string EvidenceSource, string EvidenceId,
        string AuthorityId, long SourceOffsetTicks, long ReceiptOffsetTicks, JsonElement Payload);
    private sealed record AuthorityAmount(int? ApprovedLimitCents);
    private sealed record RiskAmount(string? RemainingRiskCents, string? StopCents, string? StressCents);
    private sealed record NotionalAmount(string? RemainingNotionalCents);
    private sealed record PowerAmount(string? RemainingPowerCents);
    private sealed record ParticipationAmount(string? RemainingUnits);
    private sealed record Allowance(AllowWire[] Rows, int? ApprovedLimitCents, BigInteger? Risk, BigInteger? Stop, BigInteger? Stress,
        BigInteger? Notional, BigInteger? Power, BigInteger? Participation);
    private sealed record Quote(int Cut, QuoteAudit Audit, EvidenceClock Clock, int Bid, int Ask, string Pin);
    private sealed record Cut(Quote Quote, Intent? Intent);
    private sealed record Input(string Profile, Cut[] Cuts, string[] QuoteLines, string QuotePin, MembershipTape Membership,
        CivilRules Civil, CalendarRole Calendar, ResolvedCivilWindow Window, TradeTape Trade, SyntheticBuyGrid Grid, Allowance Funds);

    private static InvalidDataException Bad() => new(Refusal);
    private static void Need([System.Diagnostics.CodeAnalysis.DoesNotReturnIf(false)] bool ok) { if (!ok) throw Bad(); }
    private static T From<T>(string line) where T : class => JsonSerializer.Deserialize<T>(line, Wire) ?? throw Bad();
    private static T From<T>(JsonElement value) where T : class => value.Deserialize<T>(Wire) ?? throw Bad();
    private static bool Id(string? s) => ClosedRules.Id(s);
    private static long Utc(string? s)
    {
        if (s is not { Length: 28 } || !DateTimeOffset.TryParseExact(s, UtcFormat, CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var d)) throw Bad();
        return d.UtcTicks;
    }
    private static CivilStamp StampAsCivil(Stamp stamp)
    {
        if (stamp.Local is not { Length: 27 } || !stamp.Local.StartsWith("2035-07-09T", StringComparison.Ordinal) ||
            stamp.Fold != 0 || stamp.OffsetMinutes != 0 ||
            !DateTime.TryParseExact(stamp.Local, LocalFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out var d)
            || d.Kind != DateTimeKind.Unspecified) throw Bad();
        return new(d.Ticks, stamp.Fold, stamp.OffsetMinutes);
    }
    private static int Cents(decimal price)
    {
        decimal c = price * 100;
        Need(c is > 0 and <= 100_000 && decimal.Truncate(c) == c);
        return checked((int)c);
    }
    private static string[] Lines(byte[] raw, int min, int max, int length)
    {
        Need(raw.Length > 1 && raw[^1] == 10 && raw.All(c => c is (>= 32 and <= 126) or 10));
        var rows = Encoding.ASCII.GetString(raw)[..^1].Split('\n');
        Need(rows.Length >= min && rows.Length <= max && rows.All(s => s.Length > 0 && s.Length <= length));
        return rows;
    }
    private static Quote[] ParseQuotes(string[] rows)
    {
        for (int i = 0; i < rows.Length; ++i)
        {
            using var d = JsonDocument.Parse(rows[i], Elements);
            var row = d.RootElement;
            Need(row.EnumerateObject().Select(p => p.Name).SequenceEqual(new[] { "schemaVersion", "source", "instrument",
                "sequence", "kind", "eventAtUtc", "receivedAtUtc", "bid", "ask", "marketStatus" }, StringComparer.Ordinal) &&
                row.GetProperty("schemaVersion").GetInt32() == 1 && row.GetProperty("kind").GetString() == (i == 0 ? "snapshot" : "update") &&
                row.GetProperty("marketStatus").GetString() == (i == Count - 1 ? "closed" : "open") &&
                Price.IsMatch(row.GetProperty("bid").GetRawText()) && Price.IsMatch(row.GetProperty("ask").GetRawText()));
            _ = Utc(row.GetProperty("eventAtUtc").GetString()); _ = Utc(row.GetProperty("receivedAtUtc").GetString());
        }
        long prevEvent = 0, prevReceipt = 0;
        return new QuoteReplayReader(Age).Read(rows).Select((a, i) =>
        {
            var q = a.Quote;
            long ev = q.EventAtUtc.UtcTicks - OriginTick, rc = q.ReceivedAtUtc.UtcTicks - OriginTick;
            int bid = Cents(q.Bid), ask = Cents(q.Ask);
            Need(a.Line == i + 1 && q.Sequence == i + 1 && q.Source == Market.QuoteSource && q.Instrument == Market.Instrument &&
                bid < ask && ev > prevEvent && rc > prevReceipt && ev <= rc && rc <= LastReceiver &&
                (i == Count - 1 ? a.Result == QuoteResult.MarketClosed
                : a.Result is QuoteResult.Ready or QuoteResult.StaleQuote));
            Need(i != Count - 1 || rc == LastReceiver);
            prevEvent = ev; prevReceipt = rc;
            return new Quote(i + 1, a, new(MarketScope, ev, rc, OriginTick), bid, ask,
                PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(rows[i] + "\n")));
        }).ToArray();
    }
    private static BigInteger? Nat(string? value)
    {
        if (value is null) return null;
        Need(value.Length is > 0 and <= 64 && (value.Length == 1 || value[0] != '0') && value.All(char.IsAsciiDigit));
        return BigInteger.Parse(value, CultureInfo.InvariantCulture);
    }
    private static Allowance ParseAllowance(string[] rows, Proposal proposal, Quote frontier)
    {
        string[] types = ["authorization", "risk", "notional", "buyingPower", "participation"];
        string[] sources = [Source.Authorization, Source.Risk, Source.Notional, Source.BuyingPower, Source.Participation];
        var v = rows.Select(From<AllowWire>).ToArray();
        var ids = new HashSet<string>(StringComparer.Ordinal);
        for (int i = 0; i < v.Length; ++i)
        {
            var x = v[i];
            Need(x.SchemaVersion == 1 && x.Domain == Domain + "/authorization-envelope" && x.Market == Market &&
                x.Owner == Owner && x.ContractId == ContractId && x.ContractVersion == Version &&
                x.IntentId == proposal.IntentId && x.AuthorizedCut == frontier.Cut && x.AuthorityId == proposal.AuthorityId &&
                x.EvidenceType == types[i] && x.EvidenceSource == sources[i] && Id(x.EvidenceId) && ids.Add(x.EvidenceId) &&
                x.SourceOffsetTicks > 0 && x.SourceOffsetTicks <= x.ReceiptOffsetTicks && x.ReceiptOffsetTicks <= LastReceiver);
        }
        var auth = From<AuthorityAmount>(v[0].Payload).ApprovedLimitCents;
        Need(auth is null || auth is > 0 and <= Opening && auth == proposal.ImmutableLimitCents);
        var r = From<RiskAmount>(v[1].Payload);
        return new(v, auth, Nat(r.RemainingRiskCents), Nat(r.StopCents), Nat(r.StressCents),
            Nat(From<NotionalAmount>(v[2].Payload).RemainingNotionalCents),
            Nat(From<PowerAmount>(v[3].Payload).RemainingPowerCents), Nat(From<ParticipationAmount>(v[4].Payload).RemainingUnits));
    }

    private static Input Prepare(string[] args, bool enroll)
    {
        Need(args.Length == 20 && Enumerable.Range(0, 10).All(i => PinnedSyntheticInput.IsPin(args[i * 2 + 1])));
        var paths = Enumerable.Range(0, 10).Select(i => args[i * 2]).ToArray();
        Need(paths.All(p => Path.IsPathFullyQualified(p) && Path.GetFullPath(p) == p &&
            !p.Contains("//", StringComparison.Ordinal)) && paths.Distinct(StringComparer.Ordinal).Count() == 10);
        if (enroll) Need(Pins.Values.Any(x => x.Pin == args[19]));
        byte[] Read(int i, int max, string role) => PinnedSyntheticInput.Read(paths[i], max, args[2 * i + 1], role);
        var plan = From<Plan>(Lines(Read(9, 2600, "plan"), 1, 1, 2600)[0]);
        Need(plan is { SchemaVersion: 1, Domain: Domain + "/plan", ContractId: ContractId, ContractVersion: Version,
            FirstCut: 1, LastCut: Count } && plan.Market == Market && plan.Owner == Owner && plan.Roles.Length == 9);
        if (!Pins.TryGetValue(plan.Profile, out var enrollment) || enroll && enrollment.Pin != args[19]) throw Bad();
        string[] roles = ["contract", "quotes", "offsets", enrollment.Calendar, enrollment.Member, enrollment.Prints,
            "coverage", enrollment.Frontier, enrollment.Allowances];
        int[] max = [2400, 4000, 2400, 2400, 3600, 7200, 4200, 10000, 7000];
        var all = new byte[9][];
        for (int i = 0; i < all.Length; ++i)
        {
            var p = plan.Roles[i];
            Need(p is not null && p.Role == roles[i] && p.Sha256 == args[2 * i + 1] && p.Bytes > 0 && p.Bytes <= max[i]);
            all[i] = Read(i, max[i], roles[i]); Need(all[i].Length == p.Bytes);
        }
        var c = From<Contract>(Lines(all[0], 1, 1, max[0])[0]);
        Need(c == new Contract(1, Domain + "/contract", Market, Owner, Source, ContractId, Version, Origin, Count, Age,
            AllowanceAge, 0, null, Opening, new(5, 3, 945, Cap, Opening, 1), new(Lookback, MinCount, MinLots), true, false));
        var g = c.OrderGrid;
        var grid = new SyntheticBuyGrid(g.PriceTickCents, g.QuantityStep, g.MinOrderValueCents, g.NativePotentialCapUnits,
            g.FixedOpeningOrderCashCeilingCents, g.Multiplier);
        var qLines = Lines(all[1], Count, Count, 450);
        var q = ParseQuotes(qLines);
        var off = From<OffsetRole>(Lines(all[2], 1, 1, max[2])[0]);
        Need(off is { SchemaVersion: 1, Domain: Domain + "/offset-coverage", CoverageId: CoverageId, SyntheticZone: Zone } &&
            off.Market == Market && off.EvidenceSource == Source.Offsets && off.Segments.Length == 1 &&
            off.Segments[0] is { OffsetMinutes: 0 });
        var civil = CivilRules.Bind(MarketScope, Source.Offsets, off.Segments.Select(s =>
            new CivilOffset(MarketScope, off.EvidenceSource, s.Id, Utc(s.UtcFromInclusive), Utc(s.UtcUntilExclusive), s.OffsetMinutes)));
        var cal = From<CalendarRole>(Lines(all[3], 1, 1, max[3])[0]);
        Need(cal is { SchemaVersion: 1, Domain: Domain + "/calendar-observation", CoverageId: CoverageId, SyntheticZone: Zone } &&
            cal.Market == Market && cal.EvidenceSource == Source.Calendar && Id(cal.CalendarId) && Id(cal.ReceiptId) &&
            cal.SourcePublishedOffsetTicks > 0 && cal.SourcePublishedOffsetTicks <= cal.ObservedReceiptOffsetTicks &&
            cal.ObservedReceiptOffsetTicks <= LastReceiver);
        var window = civil.Normalize(StampAsCivil(cal.Open), StampAsCivil(cal.EntryCutoff), StampAsCivil(cal.SessionEnd));
        Need(window.Bounds is not null);
        var members = Lines(all[4], 1, 3, 1100).Select((s, i) =>
        {
            var m = From<MemberRole>(s);
            Need(m is { SchemaVersion: 1, Domain: Domain + "/membership-observation" } && m.Market == Market &&
                m.Owner == Owner && m.PhysicalOrdinal == i + 1 && m.ObservedReceiptOffsetTicks <= LastReceiver &&
                m.EffectiveUntilEventTicksExclusive <= Horizon);
            return new MembershipFact(MarketScope, OwnerScope, m.ReceiptId, m.RevisionId, m.State,
                m.EffectiveFromEventTicks, m.EffectiveUntilEventTicksExclusive, m.SourcePublishedOffsetTicks,
                m.ObservedReceiptOffsetTicks, m.SupersedesRevisionId);
        });
        var membership = MembershipTape.Bind(MarketScope, OwnerScope, members);
        var prints = Lines(all[5], 4, 4, 1100).Select(s =>
        {
            var v = From<TradeRole>(s); var t = v.Payload;
            Need(v is { SchemaVersion: 1, Domain: Domain + "/print-observation" } && v.Market == Market && v.EvidenceSource == Source.Prints);
            return new PrintObservation(MarketScope, v.EvidenceSource, v.PhysicalOrdinal, v.ObservedReceiptOffsetTicks,
                new(t.TradeId, t.Revision, t.Observation, t.OriginalEventOffsetTicks, t.VersionSourceOffsetTicks, t.Quantity, t.PriceCents));
        }).ToArray();
        var coverage = Lines(all[6], 3, 3, 1100).Select(s =>
        {
            var v = From<CoverageRole>(s);
            Need(v is { SchemaVersion: 1, Domain: Domain + "/print-coverage" } && v.Market == Market && v.EvidenceSource == Source.Coverage);
            return new CoverageFact(MarketScope, v.EvidenceSource, v.PhysicalOrdinal, v.ReceiptId, v.FromSourceEventOpenTicks,
                v.ThroughSourceEventInclusiveTicks, v.SourcePublishedOffsetTicks, v.ObservedReceiptOffsetTicks, v.CoverageKind);
        }).ToArray();
        var trade = TradeTape.Bind(MarketScope, Source.Prints, Source.Coverage, prints, coverage, LastReceiver);
        var frontier = Lines(all[7], Count, Count, 1700);
        var cuts = new Cut[Count];
        Proposal? proposal = null; Quote? at = null; bool hasOffer = false;
        for (int i = 0; i < Count; ++i)
        {
            var x = From<RawFrontier>(frontier[i]); var z = q[i];
            Need(x is { SchemaVersion: 1, Domain: Domain + "/native-frontier" } && x.Market == Market &&
                x.PhysicalCut == z.Cut && x.DecisionReceiptOffsetTicks == z.Clock.Receiver && x.RawQuoteLfSha256 == z.Pin &&
                x.Terminal == (i == Count - 1) && (!x.Terminal || x.Action is null));
            Intent? intent = null;
            if (x.Action is JsonElement a)
            {
                switch (a.GetProperty("kind").GetString())
                {
                    case "buySizingProposal":
                        var p = From<Proposal>(a);
                        Need(proposal is null && z.Cut is >= 2 and <= 4 && p.Owner == Owner && p.ContractId == ContractId &&
                            p.ContractVersion == Version && p.OrderVersion.Generation == 1 && Id(p.OrderVersion.OrderId) &&
                            p.Side == "buy" && Id(p.IntentId) && Id(p.NativeId) && Id(p.AuthorityId) && p.ImmutableLimitCents is > 0 and <= Opening);
                        proposal = p; at = z; intent = p;
                        break;
                    case "linkedFullRemainderOffer":
                        var f = From<Offer>(a);
                        Need(proposal is not null && at is not null && !hasOffer && f.Owner == Owner && f.ContractId == ContractId &&
                            f.ContractVersion == Version && f.OrderVersion == proposal.OrderVersion && f.OriginIntentId == proposal.IntentId &&
                            f.Side == "buy" && Id(f.NativeId) && f.NativeId != proposal.NativeId && z.Cut == 5 &&
                            f.QuotePhysicalLine == z.Cut && f.RawQuoteLfSha256 == z.Pin && z.Clock.Event > at.Clock.Receiver &&
                            z.Clock.Receiver > at.Clock.Receiver && z.Audit.Result == QuoteResult.Ready);
                        hasOffer = true; intent = f;
                        break;
                    default: throw Bad();
                }
            }
            cuts[i] = new(z, intent);
        }
        Need(proposal is not null && at is not null && hasOffer && q.Length == Count);
        var funds = ParseAllowance(Lines(all[8], 5, 5, 1700), proposal, at);
        return new(plan.Profile, cuts, qLines, args[3], membership, civil, cal, window, trade, grid, funds);
    }
}
