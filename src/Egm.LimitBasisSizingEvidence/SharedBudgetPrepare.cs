using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static partial class SharedBudget
    {
        private const string Domain = "egm-synthetic-shared-budget-v1";
        private const string Origin = "2035-07-19T13:00:00.0000000Z";
        private const string AccountId = "fixture-shared-budget-account";
        private const string RankId = "shared-budget-static-rank-01";
        private const string Currency = "fictionalCents";
        private const string ContractId = "cohort-shared-budget-01";
        private const string Version = "dual-market-grid-v1";
        private const string AccountSource = "synthetic-shared-budget-account-opening";
        private const int Count = 4, Age = 250, UnitCap = 18, Opening = 2500, Multiplier = 1;
        private const int RoleLimit = 8192, TotalLimit = 81920;
        private const long DecisionReceiver = 3_200_000, LastReceiver = 7_200_000, Horizon = 7_500_000;
        private static readonly long UtcOrigin = Utc(Origin);
        private static readonly PortfolioKey Portfolio = new(AccountId, ContractId, Version, RankId, Currency, Multiplier,
            "shared-budget-portfolio-v1");
        private static readonly Participant[] Ranked = [ParticipantAt("A", 1, 900), ParticipantAt("B", 2, 945)];
        private static readonly string[] PerBookRoles = ["quotes", "offsets", "calendar", "membership", "prints", "coverage", "allowances"];
        private static readonly string[] Roles = ["contract", "accountOpening", "frontiers",
            ..Ranked.SelectMany(p => PerBookRoles.Select(r => p.Code + "/" + r))];
        private static readonly Dictionary<string, string> Plans = new(StringComparer.Ordinal)
        {
            ["equal-below-min"] = "90d11a0ba0447030d1f3c03a6cf0c7bbc577fa81ce6c68a18a2532d1f498bea9",
            ["equal-at-min"] = "0f81e9d4ddd6d25dff377e74ba4d89e9f28b04148412cdd06c35d70fff47dd17",
            ["equal-one-below-lot"] = "e40f0895c83694954dd6effdefa6fb75b5ec225117197b25d5d43affca824b7c",
            ["equal-at-lot"] = "d4ea5025662399d84ba00698f2496a77ebb92fac4bed3094ff1b70efe3745b78",
            ["different-below-min"] = "7190e28cff048423ba4b431a08fec872568e1d19bbdc2ffde0643d284661230c",
            ["different-at-min"] = "1d7154a620f43f6db7760c0001604f434cc6d81068f8fa7a763c56ef54070171",
            ["a-local-receipt-tie"] = "3f6307fb05cdcaf6a45a5862713e790fbb07d498b2f9a29a9b09a5fd9a47e491",
            ["a-local-source-stale"] = "c5af80cab657537ab4256f7d1dcdefb324fccaddf949d4ed2c79815f83cbd904",
            ["a-native-quote-stale"] = "de9ad5189bf1386d9bc4d2623923214c8a906ba34758da16b88489fdd9cd78cd",
            ["global-opening-unknown"] = "5b4699c6b81b04ebb5f10b424a6a4741f76c361f37914806809daaa4c02b5d79",
            ["global-roster-unknown"] = "07aae266bd738e790c7e82fa873ce402aae48061c47742afe1c7406517abf76e",
            ["arrival-permuted"] = "8a76b3e584e79542844b048949a6648bda135740db31b7a755d66b5f50aa05fa",
        };

        private sealed record PortfolioKey(string Account, string ContractId, string ContractVersion, string RankId,
            string Currency, int Multiplier, string PortfolioEpoch);
        private sealed record Participant(string Code, int Rank, MarketIdentity Market, OwnerIdentity Owner, Sources Sources,
            int FictionalLocalOpeningCents, Grid OrderGrid, PrintRules PrintRules)
        {
            // Used only after the exact expected participant wire is converted, never from an arrival label.
            internal MarketKey MarketKey => new(Market.Venue, Market.Instrument, Market.QuoteSource, Market.MarketEpoch, Market.Currency);
            internal OwnerKey OwnerKey => new(Owner.Account, Owner.Book, Owner.Identity, Owner.MembershipSource);
        }
        private sealed record ParticipantWire(string Participant, int Rank, MarketIdentity Market, OwnerIdentity Owner, Sources Sources,
            int FictionalLocalOpeningCents, Grid OrderGrid, PrintRules PrintRules);
        private sealed record RawContract(int SchemaVersion, string Domain, PortfolioKey Portfolio, string OriginAtUtc,
            int PhysicalCuts, int MaxQuoteAgeMs, long MaxAllowanceSourceAgeTicks, long LastReceiverOffsetTicks, string OpeningShape,
            bool SyntheticOnly, bool ExecutionAuthority, ParticipantWire[] Participants);
        private sealed record PlanWire(int SchemaVersion, string Domain, string Profile, PortfolioKey Portfolio,
            int FirstCut, int LastCut, PlanRole[] Roles);
        private sealed record RosterEntry(string Participant, MarketIdentity Market, OwnerIdentity Owner);
        private sealed record OpeningEntry(string Participant, MarketIdentity Market, OwnerIdentity Owner, int HeldUnits,
            string? WorkingOrder, int OtherWorkingCommitmentsCents);
        private sealed record OpeningWire(int SchemaVersion, string Domain, PortfolioKey Portfolio, string EvidenceSource,
            string ReceiptId, long SourceOffsetTicks, long ReceiptOffsetTicks, int AuthorizedCohortCut,
            int MaximumWorkingBuyCommitmentCents, RosterEntry[]? ClosedRoster, OpeningEntry[]? Opening);
        private sealed record Candidate(int SchemaVersion, string Domain, string Participant, MarketIdentity Market,
            OwnerIdentity Owner, string ContractId, string ContractVersion, string RankId, int AuthorizedCut, string Side,
            string IntentId, OrderVersion Order, string NativeSubmitId, string AuthorityId, int ImmutableLimitCents);
        private sealed record Repeat(int SchemaVersion, string Domain, int OriginalCut, Candidate Candidate);
        private sealed record QuoteReference(string Participant, MarketIdentity Market, int PhysicalQuoteLine, string RawQuoteLfSha256);
        private sealed record Frontier(int SchemaVersion, string Domain, PortfolioKey Portfolio, int PhysicalCut,
            long DecisionReceiptOffsetTicks, QuoteReference[] Quotes, bool Terminal, JsonElement[] Deliveries);
        private sealed record AllowanceWire(int SchemaVersion, string Domain, MarketIdentity Market, OwnerIdentity Owner,
            string Participant, string ContractId, string ContractVersion, string IntentId, OrderVersion Order, int AuthorizedCut,
            string AuthorityId, string EvidenceType, string EvidenceSource, string EvidenceId, long SourceOffsetTicks,
            long ReceiptOffsetTicks, JsonElement Payload);
        private sealed record Funds(AllowanceWire[] Evidence, int? Limit, BigInteger? Risk, BigInteger? Stop,
            BigInteger? Stress, BigInteger? Notional, BigInteger? BuyingPower, BigInteger? Participation);
        private sealed record Quotes(string Pin, string[] Raw, Quote[] Audit);
        private sealed record Local(Participant Participant, Quotes Quotes, MembershipTape Membership, CivilRules Civil,
            CalendarRole Calendar, ResolvedCivilWindow Window, TradeTape Trade, SyntheticBuyGrid Grid, Candidate Candidate, Funds Funds);
        private sealed record Prepared(string Profile, OpeningWire Opening, Local[] Ranked, Frontier[] Frontiers,
            string[] FirstArrival, string[] RepeatArrival);

        private static Participant ParticipantAt(string code, int rank, int minimum)
        {
            var name = code.ToLowerInvariant();
            string Source(string role) => "synthetic-shared-budget-" + role + "-" + name;
            return new(code, rank, new("SYNTH-SHARED-BUDGET-" + code, "VENUE-SHARED-BUDGET-" + code,
                Source("quotes"), "shared-budget-v1-" + name, Currency),
                new(AccountId, Source("book"), Source("owner"), Source("membership")),
                new(Source("offsets"), Source("calendar"), Source("prints"), Source("coverage"), Source("risk"),
                    Source("notional"), Source("buyingPower"), Source("participation"), Source("authorization")),
                Opening, new(5, 3, minimum, UnitCap, Opening, Multiplier), new(Lookback, MinCount, MinLots));
        }

        private static CivilStamp CivilTime(Stamp stamp)
        {
            Need(stamp is { Local.Length: 27, Fold: 0, OffsetMinutes: 0 } && stamp.Local.StartsWith("2035-07-19T", StringComparison.Ordinal) &&
                DateTime.TryParseExact(stamp.Local, LocalFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out _));
            var d = DateTime.ParseExact(stamp.Local, LocalFormat, CultureInfo.InvariantCulture, DateTimeStyles.None);
            Need(d.Kind == DateTimeKind.Unspecified);
            return new(d.Ticks, stamp.Fold, stamp.OffsetMinutes);
        }

        private static Quotes ReadQuoteRole(Participant book, byte[] data, string pin)
        {
            var rows = Lines(data, Count, Count, 500);
            for (int i = 0; i < rows.Length; ++i)
            {
                using var doc = JsonDocument.Parse(rows[i], Elements);
                var row = doc.RootElement;
                Need(row.EnumerateObject().Select(p => p.Name).SequenceEqual(new[] { "schemaVersion", "source", "instrument",
                    "sequence", "kind", "eventAtUtc", "receivedAtUtc", "bid", "ask", "marketStatus" }, StringComparer.Ordinal) &&
                    row.GetProperty("schemaVersion").GetInt32() == 1 &&
                    row.GetProperty("kind").GetString() == (i == 0 ? "snapshot" : "update") &&
                    row.GetProperty("marketStatus").GetString() == (i == Count - 1 ? "closed" : "open") &&
                    Price.IsMatch(row.GetProperty("bid").GetRawText()) && Price.IsMatch(row.GetProperty("ask").GetRawText()));
                _ = Utc(row.GetProperty("eventAtUtc").GetString());
                _ = Utc(row.GetProperty("receivedAtUtc").GetString());
            }
            long prevEvent = 0, prevReceiver = 0;
            var audit = new QuoteReplayReader(Age).Read(rows).Select((a, i) =>
            {
                var raw = a.Quote;
                long ev = raw.EventAtUtc.UtcTicks - UtcOrigin, recv = raw.ReceivedAtUtc.UtcTicks - UtcOrigin;
                int bid = Cents(raw.Bid), ask = Cents(raw.Ask);
                Need(a.Line == i + 1 && raw.Sequence == i + 1 && raw.Source == book.Market.QuoteSource &&
                    raw.Instrument == book.Market.Instrument && bid < ask && ev > prevEvent && recv > prevReceiver &&
                    ev <= recv && recv <= LastReceiver && (i == Count - 1 ? a.Result == QuoteResult.MarketClosed
                        : a.Result is QuoteResult.Ready or QuoteResult.StaleQuote));
                prevEvent = ev;
                prevReceiver = recv;
                return new Quote(i + 1, a, new(book.MarketKey, ev, recv, UtcOrigin), bid, ask,
                    PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(rows[i] + "\n")));
            }).ToArray();
            Need(audit.Length == Count);
            return new(pin, rows, audit);
        }

        private static Funds ReadFunds(Participant book, Candidate proposal, byte[] data, HashSet<string> seen)
        {
            string[] types = ["authorization", "risk", "notional", "buyingPower", "participation"];
            var s = book.Sources;
            string[] sources = [s.Authorization, s.Risk, s.Notional, s.BuyingPower, s.Participation];
            var rows = Lines(data, 5, 5, 1450).Select(From<AllowanceWire>).ToArray();
            for (int i = 0; i < rows.Length; ++i)
            {
                var r = rows[i];
                Need(r is { SchemaVersion: 1, Domain: Domain + "/allowance-observation", AuthorizedCut: 2 } &&
                    r.Market == book.Market && r.Owner == book.Owner && r.Participant == book.Code &&
                    r.ContractId == ContractId && r.ContractVersion == Version && r.IntentId == proposal.IntentId &&
                    r.Order == proposal.Order && r.AuthorityId == proposal.AuthorityId && r.EvidenceType == types[i] &&
                    r.EvidenceSource == sources[i] && Id(r.EvidenceId) && seen.Add(r.EvidenceId) &&
                    r.SourceOffsetTicks > 0 && r.SourceOffsetTicks <= r.ReceiptOffsetTicks && r.ReceiptOffsetTicks <= LastReceiver);
            }
            int? limit = From<AuthorityAmount>(rows[0].Payload).ApprovedLimitCents;
            Need(limit is null || limit is > 0 and <= Opening && limit == proposal.ImmutableLimitCents);
            var risk = From<RiskAmount>(rows[1].Payload);
            return new(rows, limit, Nat(risk.RemainingRiskCents), Nat(risk.StopCents), Nat(risk.StressCents),
                Nat(From<NotionalAmount>(rows[2].Payload).RemainingNotionalCents),
                Nat(From<PowerAmount>(rows[3].Payload).RemainingPowerCents),
                Nat(From<ParticipationAmount>(rows[4].Payload).RemainingUnits));
        }

        private static Local BindLocal(Participant p, Quotes quotes, Candidate candidate, byte[][] raw, int start, HashSet<string> seen)
        {
            var market = p.MarketKey;
            string coverageId = "SB-" + p.Code + "-CIVIL-COVER", zone = "SharedBudget-Synthetic-" + p.Code;
            var off = From<OffsetRole>(Lines(raw[start + 1], 1, 1, 1450)[0]);
            Need(off is { SchemaVersion: 1, Domain: Domain + "/offset-coverage" } && off.Market == p.Market &&
                off.EvidenceSource == p.Sources.Offsets && off.CoverageId == coverageId && off.SyntheticZone == zone &&
                off.Segments is [{ OffsetMinutes: 0 }]);
            var civil = CivilRules.Bind(market, p.Sources.Offsets,
                off.Segments.Select(s => new CivilOffset(market, off.EvidenceSource, s.Id,
                    Utc(s.UtcFromInclusive), Utc(s.UtcUntilExclusive), s.OffsetMinutes)));
            var cal = From<CalendarRole>(Lines(raw[start + 2], 1, 1, 1450)[0]);
            Need(cal is { SchemaVersion: 1, Domain: Domain + "/calendar-observation" } && cal.Market == p.Market &&
                cal.EvidenceSource == p.Sources.Calendar && cal.CoverageId == coverageId && cal.SyntheticZone == zone &&
                Id(cal.ReceiptId) && seen.Add(cal.ReceiptId) && Id(cal.CalendarId) && cal.SourcePublishedOffsetTicks > 0 &&
                cal.SourcePublishedOffsetTicks <= cal.ObservedReceiptOffsetTicks && cal.ObservedReceiptOffsetTicks <= LastReceiver);
            var window = civil.Normalize(CivilTime(cal.Open), CivilTime(cal.EntryCutoff), CivilTime(cal.SessionEnd));
            Need(window.Bounds is not null);

            var member = From<MemberRole>(Lines(raw[start + 3], 1, 1, 1450)[0]);
            Need(member is { SchemaVersion: 1, Domain: Domain + "/membership-observation", PhysicalOrdinal: 1 } &&
                member.Market == p.Market && member.Owner == p.Owner && Id(member.ReceiptId) && seen.Add(member.ReceiptId) &&
                member.SourcePublishedOffsetTicks > 0 && member.ObservedReceiptOffsetTicks <= LastReceiver &&
                member.EffectiveUntilEventTicksExclusive <= Horizon);
            var membership = MembershipTape.Bind(market, p.OwnerKey,
                [new MembershipFact(market, p.OwnerKey, member.ReceiptId, member.RevisionId, member.State,
                    member.EffectiveFromEventTicks, member.EffectiveUntilEventTicksExclusive, member.SourcePublishedOffsetTicks,
                    member.ObservedReceiptOffsetTicks, member.SupersedesRevisionId)]);
            var prints = Lines(raw[start + 4], 2, 2, 1450).Select(s =>
            {
                var w = From<TradeRole>(s);
                Need(w is { SchemaVersion: 1, Domain: Domain + "/print-observation" } &&
                    w.Market == p.Market && w.EvidenceSource == p.Sources.Prints);
                var t = w.Payload;
                return new PrintObservation(market, w.EvidenceSource, w.PhysicalOrdinal, w.ObservedReceiptOffsetTicks,
                    new(t.TradeId, t.Revision, t.Observation, t.OriginalEventOffsetTicks, t.VersionSourceOffsetTicks, t.Quantity, t.PriceCents));
            }).ToArray();
            var cover = From<CoverageRole>(Lines(raw[start + 5], 1, 1, 1450)[0]);
            Need(cover is { SchemaVersion: 1, Domain: Domain + "/print-coverage", PhysicalOrdinal: 1 } &&
                cover.Market == p.Market && cover.EvidenceSource == p.Sources.Coverage &&
                Id(cover.ReceiptId) && seen.Add(cover.ReceiptId));
            var trade = TradeTape.Bind(market, p.Sources.Prints, p.Sources.Coverage, prints,
                [new CoverageFact(market, cover.EvidenceSource, cover.PhysicalOrdinal, cover.ReceiptId, cover.FromSourceEventOpenTicks,
                    cover.ThroughSourceEventInclusiveTicks, cover.SourcePublishedOffsetTicks, cover.ObservedReceiptOffsetTicks, cover.CoverageKind)],
                LastReceiver);
            var g = p.OrderGrid;
            return new(p, quotes, membership, civil, cal, window, trade,
                new(g.PriceTickCents, g.QuantityStep, g.MinOrderValueCents, g.NativePotentialCapUnits,
                    g.FixedOpeningOrderCashCeilingCents, g.Multiplier),
                candidate, ReadFunds(p, candidate, raw[start + 6], seen));
        }

        private static Prepared Prepare(string[] args, bool enroll)
        {
            int pairs = Roles.Length + 1;
            Need(args.Length == 2 * pairs && Enumerable.Range(0, pairs).All(i => PinnedSyntheticInput.IsPin(args[i * 2 + 1])));
            var paths = Enumerable.Range(0, pairs).Select(i => args[i * 2]).ToArray();
            Need(paths.Distinct(StringComparer.Ordinal).Count() == paths.Length &&
                paths.All(p => Path.IsPathFullyQualified(p) && p == Path.GetFullPath(p) && !p.Contains("//", StringComparison.Ordinal)));
            if (enroll) Need(Plans.ContainsValue(args[^1]));
            byte[] Read(int i, string role) => PinnedSyntheticInput.Read(paths[i], RoleLimit, args[i * 2 + 1], role);
            var planRaw = Read(Roles.Length, "plan");
            var plan = From<PlanWire>(Lines(planRaw, 1, 1, RoleLimit)[0]);
            Need(plan is { SchemaVersion: 1, Domain: Domain + "/plan", FirstCut: 1, LastCut: Count } &&
                plan.Portfolio == Portfolio && plan.Roles.Length == Roles.Length);
            Need(Plans.TryGetValue(plan.Profile, out var planPin));
            if (enroll) Need(planPin == args[^1]);
            int total = planRaw.Length;
            var raw = new byte[Roles.Length][];
            for (int i = 0; i < Roles.Length; ++i)
            {
                var role = plan.Roles[i];
                Need(role is not null && role.Role == Roles[i] && role.Bytes is > 0 and <= RoleLimit &&
                    role.Sha256 == args[i * 2 + 1]);
                total = checked(total + role.Bytes);
                Need(total <= TotalLimit);
                raw[i] = Read(i, Roles[i]);
                Need(raw[i].Length == role.Bytes);
            }
            var c = From<RawContract>(Lines(raw[0], 1, 1, RoleLimit)[0]);
            Need(c is { SchemaVersion: 1, Domain: Domain + "/contract", OriginAtUtc: Origin, PhysicalCuts: Count,
                MaxQuoteAgeMs: Age, MaxAllowanceSourceAgeTicks: AllowanceAge, LastReceiverOffsetTicks: LastReceiver,
                OpeningShape: "flatOrExplicitlyUnknown", SyntheticOnly: true, ExecutionAuthority: false } && c.Portfolio == Portfolio &&
                c.Participants.SequenceEqual(Ranked.Select(p => new ParticipantWire(p.Code, p.Rank, p.Market, p.Owner, p.Sources,
                    p.FictionalLocalOpeningCents, p.OrderGrid, p.PrintRules))));
            var o = From<OpeningWire>(Lines(raw[1], 1, 1, RoleLimit)[0]);
            Need(o is { SchemaVersion: 1, Domain: Domain + "/account-opening-observation", EvidenceSource: AccountSource,
                AuthorizedCohortCut: 2, MaximumWorkingBuyCommitmentCents: > 0 and <= Opening } && o.Portfolio == Portfolio &&
                Id(o.ReceiptId) && o.SourceOffsetTicks > 0 && o.SourceOffsetTicks <= o.ReceiptOffsetTicks &&
                o.ReceiptOffsetTicks < DecisionReceiver &&
                (o.ClosedRoster is null || o.ClosedRoster.SequenceEqual(Ranked.Select(p => new RosterEntry(p.Code, p.Market, p.Owner)))) &&
                (o.Opening is null || o.Opening.SequenceEqual(Ranked.Select(p => new OpeningEntry(p.Code, p.Market, p.Owner, 0, null, 0)))));

            var fronts = Lines(raw[2], Count, Count, 2900).Select(From<Frontier>).ToArray();
            Quotes[] quotes = [ReadQuoteRole(Ranked[0], raw[3], plan.Roles[3].Sha256),
                ReadQuoteRole(Ranked[1], raw[10], plan.Roles[10].Sha256)];
            long prev = 0;
            for (int i = 0; i < Count; ++i)
            {
                var f = fronts[i];
                Need(f is { SchemaVersion: 1, Domain: Domain + "/cohort-frontier" } && f.Portfolio == Portfolio &&
                    f.PhysicalCut == i + 1 && f.DecisionReceiptOffsetTicks > prev && f.Terminal == (i == Count - 1) &&
                    f.Quotes.Length == Ranked.Length && f.Deliveries.Length == (i is 1 or 2 ? Ranked.Length : 0));
                for (int j = 0; j < Ranked.Length; ++j)
                {
                    var q = quotes[j].Audit[i];
                    var p = Ranked[j];
                    Need(f.Quotes[j] == new QuoteReference(p.Code, p.Market, q.Cut, q.Pin) && q.Clock.Receiver == f.DecisionReceiptOffsetTicks);
                }
                prev = f.DecisionReceiptOffsetTicks;
            }
            Need(fronts[1].DecisionReceiptOffsetTicks == DecisionReceiver && fronts[^1].DecisionReceiptOffsetTicks == LastReceiver);

            var first = fronts[1].Deliveries.Select(From<Candidate>).ToArray();
            var replay = fronts[2].Deliveries.Select(From<Repeat>).ToArray();
            Need(first.Select(p => p.Participant).Distinct(StringComparer.Ordinal).Count() == Ranked.Length &&
                replay.Select(p => p.Candidate.Participant).Distinct(StringComparer.Ordinal).Count() == Ranked.Length);
            var ids = new HashSet<string>(StringComparer.Ordinal) { o.ReceiptId };
            var generations = new HashSet<int>();
            var bound = new Local[Ranked.Length];
            for (int j = 0; j < Ranked.Length; ++j)
            {
                var book = Ranked[j];
                var p = first.Single(f => f.Participant == book.Code);
                Need(p is { SchemaVersion: 1, Domain: Domain + "/proposal", ContractId: ContractId, ContractVersion: Version,
                    RankId: RankId, AuthorizedCut: 2, Side: "buy", ImmutableLimitCents: > 0 and <= Opening } &&
                    p.Market == book.Market && p.Owner == book.Owner && p.Order.Generation > 0 && generations.Add(p.Order.Generation) &&
                    new[] { p.IntentId, p.Order.OrderId, p.NativeSubmitId, p.AuthorityId }.All(q => Id(q) && ids.Add(q)) &&
                    replay.Single(r => r.Candidate.Participant == book.Code) is
                        { SchemaVersion: 1, Domain: Domain + "/consumed-candidate-repeat", OriginalCut: 2 } r && r.Candidate == p);
                bound[j] = BindLocal(book, quotes[j], p, raw, 3 + j * PerBookRoles.Length, ids);
            }
            return new(plan.Profile, o, bound, fronts, first.Select(f => f.Participant).ToArray(),
                replay.Select(r => r.Candidate.Participant).ToArray());
        }
    }
}
