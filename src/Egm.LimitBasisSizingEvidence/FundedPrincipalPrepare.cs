using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static partial class FundedPrincipal
    {
        private const string Domain = "egm-synthetic-funded-principal-v1";
        private const string Origin = "2035-07-21T13:00:00.0000000Z";
        private const string Account = "fixture-funded-principal-account";
        private const string ContractName = "funded-synthetic-cohort-v1";
        private const string Model = "paid-plus-own-leaves-v1";
        private const string Money = "fictionalCents";
        private const string PolicyKind = "fictionalFundedAcquisitionPrincipal";
        private const string PolicySource = "synthetic-funded-policy";
        private const string RequestSource = "synthetic-funded-local-order-a";
        private const string FillSource = "synthetic-funded-execution-a";
        private const string TerminalSource = "synthetic-funded-terminal-a";
        private const int CutCount = 7, QuoteAge = 250, NativeCap = 18, LocalCeiling = 2500, OneMultiplier = 1;
        private const int MaxRole = 20 * 1024, MaxAggregate = 96 * 1024;
        private const long ClosingReceiver = 11_500_000, WindowHorizon = 11_700_000;
        private static readonly long OriginTicks = Utc(Origin);
        private static readonly PortfolioKey Scope = new(Account, ContractName, Model, "synthetic-funded-portfolio-1",
            Money, OneMultiplier, PolicyKind);
        private static readonly Participant[] Participants = [CreateParticipant("A", 1), CreateParticipant("B", 2)];
        private static readonly string[] LocalRoles = ["quotes", "offsets", "calendar", "membership", "prints", "coverage", "allowances"];
        private static readonly string[] RoleNames = ["contract", "policy", "frontiers",
            ..Participants.SelectMany(p => LocalRoles.Select(s => p.Code + "/" + s)), "A/executions"];
        private static readonly Dictionary<string, string> Pins = new(StringComparer.Ordinal)
        {
            ["actual-confirm"] = "3bb1249985a764872906b8e87ff6f35dfe14c034a57d046638b4fece1706a068",
            ["pending-no-confirm"] = "29a0c7a1e82ba46c17a50e5d32dfc7217ead12b35eecf0fb1c45f58f23b9abfb",
            ["global-unknown-with-local-confirm"] = "7c65b024d5aaaac4488e40d41cd03fd83a2ab1ceb9043cfa5608e36584717e5f",
            ["price-improvement"] = "58d085513dcbffcfab5f8bbf21ff3288a98fb33747f993c1fd3fcac81181a55a",
            ["matched-at-limit"] = "cc5ffed6b2227c1330ba168e4ac1d24ee4827d96adc5b7114c3c94bdae8bd33d",
            ["ready-source-tied-fill"] = "ee247c1421a80923808431044f44fb1cb16a859a4fcffac24ab03654bc5627d2",
        };

        private sealed record PortfolioKey(string Account, string ContractId, string ContractVersion, string PortfolioEpoch,
            string Currency, int UnitMultiplier, string PolicyDomain);
        private sealed record Participant(string Code, int Rank, MarketIdentity Market, OwnerIdentity Owner, Sources Sources)
        {
            internal MarketKey MarketScope => new(Market.Venue, Market.Instrument, Market.QuoteSource, Market.MarketEpoch, Market.Currency);
            internal OwnerKey OwnerScope => new(Owner.Account, Owner.Book, Owner.Identity, Owner.MembershipSource);
        }
        private sealed record ContractParticipant(string Participant, int Rank, MarketIdentity Market, OwnerIdentity Owner,
            Sources Sources, int LocalOpeningPrincipalCents, Grid OrderGrid);
        private static readonly Grid ExpectedGrid = new(5, 3, 945, NativeCap, LocalCeiling, OneMultiplier);
        private sealed record ContractWire(int SchemaVersion, string Domain, PortfolioKey Portfolio, string OriginAtUtc,
            int PhysicalCutCount, int MaxQuoteAgeMs, long MaxAllowanceSourceAgeTicks, long TerminalReceiverTicks,
            ContractParticipant[] ScopeRoster, string PolicySource, string ARequestAuthoritySource, string AFillAuthoritySource,
            string ATerminalAuthoritySource, PrintRules PrintRules, bool SyntheticOnly, bool ExecutionAuthority);
        private sealed record PlanWire(int SchemaVersion, string Domain, string Profile, PortfolioKey Portfolio,
            int FirstCut, int LastCut, PlanRole[] Roles);
        private sealed record RosterEntry(string Participant, MarketIdentity Market, OwnerIdentity Owner, int HeldUnits,
            string? WorkingOrder, int ResidentAcquisitionPrincipalCents, int OtherWorkingCommitmentCents);
        private sealed record OpeningWire(int SchemaVersion, string Domain, PortfolioKey Portfolio, string EvidenceSource,
            string InitialAuthorityId, string ObservationId, int PhysicalCut, long SourceOffsetTicks, long ReceiptOffsetTicks,
            int MaximumFundedPrincipalCents, RosterEntry[] Opening);
        private sealed record LossWire(int SchemaVersion, string Domain, PortfolioKey Portfolio, string EvidenceSource,
            string InitialAuthorityId, string ObservationId, int PhysicalCut, long SourceOffsetTicks, long ReceiptOffsetTicks,
            string Reason, JsonElement CurrentOpeningProof);
        private sealed record Candidate(int SchemaVersion, string Domain, PortfolioKey Portfolio, string Participant,
            MarketIdentity Market, OwnerIdentity Owner, int AuthorizedPhysicalCut, long CohortReceiverOffsetTicks, string RawOwnQuoteLfSha256,
            string Side, string IntentId, OrderVersion Order, string NativeSubmitId, string AuthorityId, int ImmutableLimitCents);
        private sealed record ReplayWire(int SchemaVersion, string Domain, PortfolioKey Portfolio, int OriginalPhysicalCut, Candidate Candidate);
        private sealed record QuoteRef(string Participant, MarketIdentity Market, int PhysicalQuoteLine, string RawQuoteLfSha256);
        private sealed record FrontierWire(int SchemaVersion, string Domain, PortfolioKey Portfolio,
            int PhysicalCut, long CohortReceiverOffsetTicks, QuoteRef[] Quotes, bool Terminal, JsonElement[] Ordered);
        private sealed record OwnRef(string Kind, string Participant, string EvidenceId);
        private sealed record LifeWire(int SchemaVersion, string Domain, PortfolioKey Portfolio, string Participant, MarketIdentity Market,
            OwnerIdentity Owner, string ExecutionSource, string EvidenceId, string NativeActionId, OrderVersion Order,
            string LinkedIntentId, string LinkedActualSubmitId, int LinkedAcceptingPhysicalCut, long LinkedAcceptingReceiverOffsetTicks,
            string LinkedAcceptingQuoteLfSha256, int ExpectedImmutableLimitCents, int ObservedAtPhysicalCut, long EventOffsetTicks,
            long ReceiptOffsetTicks, string RawOwnQuoteLfSha256, bool? OneShot = null, string? LinkedRequestNativeId = null,
            int? EligibleWholeUnits = null, string? LinkedAcceptedRequestId = null, string? ExpectedLiveBefore = null);
        private sealed record AllowanceWire(int SchemaVersion, string Domain, PortfolioKey Portfolio,
            MarketIdentity Market, OwnerIdentity Owner, string Participant, int AuthorizedPhysicalCut, string IntentId,
            OrderVersion Order, string AuthorityId, string RawOwnQuoteLfSha256, string EvidenceType, string EvidenceSource,
            string EvidenceId, long SourceOffsetTicks, long ReceiptOffsetTicks, JsonElement Payload);
        private sealed record Funds(AllowanceWire[] Parts, int? Limit, BigInteger? Risk, BigInteger? Stop, BigInteger? Stress,
            BigInteger? Notional, BigInteger? BuyingPower, BigInteger? Participation);
        private sealed record Tape(string Pin, string[] Raw, Quote[] Quotes);
        private sealed record Local(Participant Participant, Tape Tape, MembershipTape Membership, CivilRules Civil,
            CalendarRole Calendar, ResolvedCivilWindow Window, TradeTape Trades, SyntheticBuyGrid Grid,
            Dictionary<int, Funds> Allowances);
        private sealed record Cut(int Physical, long Receiver, bool Terminal, LifeWire? Lifecycle, Candidate? Proposal, ReplayWire? Replay);
        private sealed record Input(string Profile, OpeningWire Opening, LossWire? Loss, Local[] Books, Cut[] Cuts);

        private static Participant CreateParticipant(string code, int rank)
        {
            string suffix = code.ToLowerInvariant();
            string Prefix(string role) => "synthetic-funded-" + role + "-" + suffix;
            return new(code, rank, new("SYNTH-FUNDED-" + code, "VENUE-FUNDED-" + code, Prefix("quote"), "funded-market-" + suffix + "-v1", Money),
                new(Account, Prefix("book"), Prefix("owner"), Prefix("membership")),
                new(Prefix("offsets"), Prefix("calendar"), Prefix("prints"), Prefix("coverage"), Prefix("risk"), Prefix("notional"),
                    Prefix("buyingPower"), Prefix("participation"), Prefix("authorization")));
        }

        private sealed record WireShape(string ScopeDomain, PortfolioKey Portfolio, string UtcDate, long Origin, int Cuts,
            long Close, long Horizon, string CivilIdPrefix, string ZonePrefix, string BPrintDomain, int BPrintPairs);

        private static readonly WireShape OriginalWire = new(Domain, Scope, "2035-07-21T", OriginTicks, CutCount, ClosingReceiver,
            WindowHorizon, "FUN-", "Funded-Synthetic-", Domain, 3);

        private static CivilStamp CivilTime(Stamp stamp, WireShape shape)
        {
            Need(stamp is { Local.Length: 27, Fold: 0, OffsetMinutes: 0 } &&
                stamp.Local.StartsWith(shape.UtcDate, StringComparison.Ordinal));
            Need(DateTime.TryParseExact(stamp.Local, LocalFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out var dt) &&
                dt.Kind == DateTimeKind.Unspecified);
            return new(dt.Ticks, stamp.Fold, stamp.OffsetMinutes);
        }

        private static Tape BindQuotes(Participant p, byte[] raw, string pin, WireShape shape)
        {
            var rows = Lines(raw, shape.Cuts, shape.Cuts, 480);
            for (int i = 0; i < rows.Length; ++i)
            {
                using var d = JsonDocument.Parse(rows[i], Elements);
                var q = d.RootElement;
                Need(q.EnumerateObject().Select(z => z.Name).SequenceEqual(new[] { "schemaVersion", "source", "instrument",
                    "sequence", "kind", "eventAtUtc", "receivedAtUtc", "bid", "ask", "marketStatus" }, StringComparer.Ordinal) &&
                    q.GetProperty("schemaVersion").GetInt32() == 1 &&
                    q.GetProperty("kind").GetString() == (i == 0 ? "snapshot" : "update") &&
                    q.GetProperty("marketStatus").GetString() == (i == shape.Cuts - 1 ? "closed" : "open") &&
                    Price.IsMatch(q.GetProperty("bid").GetRawText()) && Price.IsMatch(q.GetProperty("ask").GetRawText()));
                _ = Utc(q.GetProperty("eventAtUtc").GetString());
                _ = Utc(q.GetProperty("receivedAtUtc").GetString());
            }
            long prevEvent = 0, prevReceipt = 0;
            var audited = new QuoteReplayReader(QuoteAge).Read(rows).Select((a, i) =>
            {
                var q = a.Quote;
                long ev = q.EventAtUtc.UtcTicks - shape.Origin, rc = q.ReceivedAtUtc.UtcTicks - shape.Origin;
                int bid = Cents(q.Bid), ask = Cents(q.Ask);
                Need(a.Line == i + 1 && q.Sequence == i + 1 && q.Source == p.Market.QuoteSource && q.Instrument == p.Market.Instrument &&
                    ev > prevEvent && rc > prevReceipt && ev <= rc && rc <= shape.Close && bid < ask &&
                    (i == 0 ? a.Result == QuoteResult.Ready : i == shape.Cuts - 1 ? a.Result == QuoteResult.MarketClosed :
                        a.Result is QuoteResult.Ready or QuoteResult.StaleQuote));
                prevEvent = ev; prevReceipt = rc;
                return new Quote(i + 1, a, new(p.MarketScope, ev, rc, shape.Origin), bid, ask,
                    PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(rows[i] + "\n")));
            }).ToArray();
            Need(audited.Length == shape.Cuts);
            return new(pin, rows, audited);
        }

        private static Dictionary<int, Funds> BindAllowances(Participant p, Candidate[] current, byte[] data, HashSet<string> ids, WireShape shape)
        {
            string[] types = ["authorization", "risk", "notional", "buyingPower", "participation"];
            var s = p.Sources;
            string[] sources = [s.Authorization, s.Risk, s.Notional, s.BuyingPower, s.Participation];
            int n = 5 * current.Length;
            var rows = Lines(data, n, n, 1450).Select(From<AllowanceWire>).ToArray();
            var mapped = new Dictionary<int, Funds>();
            for (int k = 0; k < current.Length; ++k)
            {
                var a = current[k];
                var set = rows[(5 * k)..(5 * (k + 1))];
                for (int i = 0; i < 5; ++i)
                {
                    var w = set[i];
                    Need(w.SchemaVersion == 1 && w.Domain == shape.ScopeDomain + "/allowance-observation" && w.Portfolio == shape.Portfolio &&
                        w.Market == p.Market && w.Owner == p.Owner && w.Participant == p.Code &&
                        w.AuthorizedPhysicalCut == a.AuthorizedPhysicalCut && w.IntentId == a.IntentId && w.Order == a.Order &&
                        w.AuthorityId == a.AuthorityId && w.RawOwnQuoteLfSha256 == a.RawOwnQuoteLfSha256 && w.EvidenceType == types[i] &&
                        w.EvidenceSource == sources[i] && Id(w.EvidenceId) && ids.Add(w.EvidenceId) && w.SourceOffsetTicks > 0 &&
                        w.SourceOffsetTicks <= w.ReceiptOffsetTicks && w.ReceiptOffsetTicks <= shape.Close);
                }
                int? limit = From<AuthorityAmount>(set[0].Payload).ApprovedLimitCents;
                Need(limit is null || limit is > 0 and <= LocalCeiling && limit == a.ImmutableLimitCents);
                var risk = From<RiskAmount>(set[1].Payload);
                mapped.Add(a.AuthorizedPhysicalCut, new(set, limit, Nat(risk.RemainingRiskCents), Nat(risk.StopCents), Nat(risk.StressCents),
                    Nat(From<NotionalAmount>(set[2].Payload).RemainingNotionalCents),
                    Nat(From<PowerAmount>(set[3].Payload).RemainingPowerCents), Nat(From<ParticipationAmount>(set[4].Payload).RemainingUnits)));
            }
            return mapped;
        }

        private static Local BindLocal(Participant p, Tape q, byte[][] raw, int start, Candidate[] candidates, HashSet<string> ids, WireShape shape)
        {
            var scope = p.MarketScope;
            string coverageId = shape.CivilIdPrefix + p.Code + "-CIVIL-COVER", zone = shape.ZonePrefix + p.Code;
            var off = From<OffsetRole>(Lines(raw[start + 1], 1, 1, MaxRole)[0]);
            Need(off.SchemaVersion == 1 && off.Domain == shape.ScopeDomain + "/offset-coverage" && off.Market == p.Market &&
                off.EvidenceSource == p.Sources.Offsets && off.CoverageId == coverageId && off.SyntheticZone == zone &&
                off.Segments is [{ OffsetMinutes: 0 }]);
            var civil = CivilRules.Bind(scope, p.Sources.Offsets, off.Segments.Select(s =>
                new CivilOffset(scope, off.EvidenceSource, s.Id, Utc(s.UtcFromInclusive), Utc(s.UtcUntilExclusive), s.OffsetMinutes)));
            var cal = From<CalendarRole>(Lines(raw[start + 2], 1, 1, MaxRole)[0]);
            Need(cal.SchemaVersion == 1 && cal.Domain == shape.ScopeDomain + "/calendar-observation" && cal.Market == p.Market &&
                cal.EvidenceSource == p.Sources.Calendar && cal.CoverageId == coverageId && cal.SyntheticZone == zone &&
                Id(cal.ReceiptId) && ids.Add(cal.ReceiptId) && Id(cal.CalendarId) && cal.SourcePublishedOffsetTicks > 0 &&
                cal.SourcePublishedOffsetTicks <= cal.ObservedReceiptOffsetTicks && cal.ObservedReceiptOffsetTicks <= shape.Close);
            var window = civil.Normalize(CivilTime(cal.Open, shape), CivilTime(cal.EntryCutoff, shape), CivilTime(cal.SessionEnd, shape));
            Need(window.Bounds is not null);
            var mm = From<MemberRole>(Lines(raw[start + 3], 1, 1, MaxRole)[0]);
            Need(mm is { SchemaVersion: 1, PhysicalOrdinal: 1 } && mm.Domain == shape.ScopeDomain + "/membership-observation" &&
                mm.Market == p.Market && mm.Owner == p.Owner && Id(mm.ReceiptId) && ids.Add(mm.ReceiptId) &&
                mm.SourcePublishedOffsetTicks > 0 && mm.ObservedReceiptOffsetTicks <= shape.Close &&
                mm.EffectiveUntilEventTicksExclusive <= shape.Horizon);
            var memberships = MembershipTape.Bind(scope, p.OwnerScope,
                [new MembershipFact(scope, p.OwnerScope, mm.ReceiptId, mm.RevisionId, mm.State, mm.EffectiveFromEventTicks,
                    mm.EffectiveUntilEventTicksExclusive, mm.SourcePublishedOffsetTicks, mm.ObservedReceiptOffsetTicks, mm.SupersedesRevisionId)]);
            int coverageCount = p.Code == "A" ? 1 : shape.BPrintPairs;
            string printDomain = p.Code == "A" ? shape.ScopeDomain : shape.BPrintDomain;
            var prints = Lines(raw[start + 4], 2 * coverageCount, 2 * coverageCount, 1400).Select(s =>
            {
                var w = From<TradeRole>(s);
                Need(w.SchemaVersion == 1 && w.Domain == printDomain + "/print-observation" &&
                    w.Market == p.Market && w.EvidenceSource == p.Sources.Prints);
                var f = w.Payload;
                return new PrintObservation(scope, w.EvidenceSource, w.PhysicalOrdinal, w.ObservedReceiptOffsetTicks,
                    new(f.TradeId, f.Revision, f.Observation, f.OriginalEventOffsetTicks, f.VersionSourceOffsetTicks, f.Quantity, f.PriceCents));
            }).ToArray();
            var coverage = Lines(raw[start + 5], coverageCount, coverageCount, 1400).Select(s =>
            {
                var w = From<CoverageRole>(s);
                Need(w.SchemaVersion == 1 && w.Domain == printDomain + "/print-coverage" && w.Market == p.Market &&
                    w.EvidenceSource == p.Sources.Coverage && Id(w.ReceiptId) && ids.Add(w.ReceiptId));
                return new CoverageFact(scope, w.EvidenceSource, w.PhysicalOrdinal, w.ReceiptId, w.FromSourceEventOpenTicks,
                    w.ThroughSourceEventInclusiveTicks, w.SourcePublishedOffsetTicks, w.ObservedReceiptOffsetTicks, w.CoverageKind);
            }).ToArray();
            var trades = TradeTape.Bind(scope, p.Sources.Prints, p.Sources.Coverage, prints, coverage, shape.Close);
            return new(p, q, memberships, civil, cal, window, trades,
                new(ExpectedGrid.PriceTickCents, ExpectedGrid.QuantityStep, ExpectedGrid.MinOrderValueCents, NativeCap, LocalCeiling, OneMultiplier),
                BindAllowances(p, candidates, raw[start + 6], ids, shape));
        }

        private static LifeWire ValidateLifecycle(string row, Candidate origin, Tape a, int ordinal, HashSet<string> ids, string? request,
            WireShape shape, string requestSource, string fillSource, string terminalSource)
        {
            var w = From<LifeWire>(row);
            int cut = ordinal + 2;
            var q = a.Quotes[cut-1];
            Need(w is { SchemaVersion: 1, Participant: "A", LinkedAcceptingPhysicalCut: 2 } && w.Portfolio == shape.Portfolio &&
                w.Market == origin.Market && w.Owner == origin.Owner && w.Order == origin.Order && w.LinkedIntentId == origin.IntentId &&
                w.LinkedActualSubmitId == origin.NativeSubmitId && w.LinkedAcceptingReceiverOffsetTicks == origin.CohortReceiverOffsetTicks &&
                w.LinkedAcceptingQuoteLfSha256 == origin.RawOwnQuoteLfSha256 && w.ExpectedImmutableLimitCents == origin.ImmutableLimitCents &&
                w.ObservedAtPhysicalCut == cut && w.EventOffsetTicks == q.Clock.Event && w.ReceiptOffsetTicks == q.Clock.Receiver &&
                w.RawOwnQuoteLfSha256 == q.Pin && w.ReceiptOffsetTicks > w.LinkedAcceptingReceiverOffsetTicks &&
                Id(w.NativeActionId) && ids.Add(w.NativeActionId) && Id(w.EvidenceId) && ids.Add(w.EvidenceId));
            string[] tail = ordinal switch
            {
                1 => ["oneShot"],
                2 => ["linkedRequestNativeId", "eligibleWholeUnits"],
                3 => ["linkedAcceptedRequestId", "expectedLiveBefore"],
                _ => throw Bad()
            };
            using var d = JsonDocument.Parse(row, Elements);
            Need(d.RootElement.EnumerateObject().Select(x => x.Name).SequenceEqual(new[] { "schemaVersion", "domain", "portfolio",
                "participant", "market", "owner", "executionSource", "evidenceId", "nativeActionId", "order", "linkedIntentId",
                "linkedActualSubmitId", "linkedAcceptingPhysicalCut", "linkedAcceptingReceiverOffsetTicks", "linkedAcceptingQuoteLfSha256",
                "expectedImmutableLimitCents", "observedAtPhysicalCut", "eventOffsetTicks", "receiptOffsetTicks", "rawOwnQuoteLfSha256" }
                .Concat(tail), StringComparer.Ordinal));
            Need(ordinal switch
            {
                1 => w is { OneShot: true } && w.Domain == shape.ScopeDomain + "/owned-requestCancel" && w.ExecutionSource == requestSource,
                2 => w is { EligibleWholeUnits: 3 } && w.Domain == shape.ScopeDomain + "/owned-partial-fill" && w.ExecutionSource == fillSource &&
                    request is not null && w.LinkedRequestNativeId == request,
                3 => w is { ExpectedLiveBefore: "partiallyFilledCancelPending" } &&
                    w.Domain == shape.ScopeDomain + "/owned-confirmCancel" && w.ExecutionSource == terminalSource && request is not null && w.LinkedAcceptedRequestId == request,
                _ => false
            });
            return w;
        }

        private static Input Prepare(string[] args, bool enrolled)
        {
            int pairs = RoleNames.Length + 1;
            Need(args.Length == 2 * pairs && Enumerable.Range(0, pairs).All(i => PinnedSyntheticInput.IsPin(args[2 * i + 1])));
            var path = Enumerable.Range(0, pairs).Select(i => args[2 * i]).ToArray();
            Need(path.Distinct(StringComparer.Ordinal).Count() == pairs &&
                path.All(p => Path.IsPathFullyQualified(p) && p == Path.GetFullPath(p) && !p.Contains("//", StringComparison.Ordinal)));
            if (enrolled) Need(Pins.ContainsValue(args[^1]));
            byte[] Read(int i, string role) => PinnedSyntheticInput.Read(path[i], MaxRole, args[2 * i + 1], role);
            var planBytes = Read(RoleNames.Length, "plan");
            var plan = From<PlanWire>(Lines(planBytes, 1, 1, MaxRole)[0]);
            Need(plan is { SchemaVersion: 1, Domain: Domain + "/plan", FirstCut: 1, LastCut: CutCount } &&
                plan.Portfolio == Scope && plan.Roles.Length == RoleNames.Length);
            Need(Pins.TryGetValue(plan.Profile, out string? sealedPin) && (!enrolled || sealedPin == args[^1]));
            var raw = new byte[RoleNames.Length][];
            int bytes = planBytes.Length;
            for (int i = 0; i < raw.Length; ++i)
            {
                var w = plan.Roles[i];
                Need(w is not null && w.Role == RoleNames[i] && w.Bytes is > 0 and <= MaxRole && w.Sha256 == args[2 * i + 1]);
                bytes = checked(bytes + w.Bytes);
                Need(bytes <= MaxAggregate);
                raw[i] = Read(i, RoleNames[i]);
                Need(raw[i].Length == w.Bytes);
            }
            var c = From<ContractWire>(Lines(raw[0], 1, 1, MaxRole)[0]);
            Need(c is { SchemaVersion: 1, Domain: Domain + "/contract", OriginAtUtc: Origin, PhysicalCutCount: CutCount,
                MaxQuoteAgeMs: QuoteAge, MaxAllowanceSourceAgeTicks: AllowanceAge, TerminalReceiverTicks: ClosingReceiver,
                PolicySource: PolicySource, ARequestAuthoritySource: RequestSource, AFillAuthoritySource: FillSource,
                ATerminalAuthoritySource: TerminalSource, SyntheticOnly: true, ExecutionAuthority: false } && c.Portfolio == Scope &&
                c.PrintRules == new PrintRules(Lookback, MinCount, MinLots) && c.ScopeRoster.SequenceEqual(Participants.Select(p =>
                    new ContractParticipant(p.Code, p.Rank, p.Market, p.Owner, p.Sources, LocalCeiling, ExpectedGrid))));

            var readers = new[] { BindQuotes(Participants[0], raw[3], plan.Roles[3].Sha256, OriginalWire),
                BindQuotes(Participants[1], raw[10], plan.Roles[10].Sha256, OriginalWire) };
            var fronts = Lines(raw[2], CutCount, CutCount, 4200).Select(From<FrontierWire>).ToArray();
            long[] receivers = [300000,3200000,4500000,5600000,8700000,10000000,ClosingReceiver];
            for (int i = 0; i < CutCount; ++i)
            {
                var f = fronts[i];
                Need(f is { SchemaVersion: 1, Domain: Domain + "/cohort-frontier" } && f.Portfolio == Scope &&
                    f.PhysicalCut == i + 1 && f.Terminal == (i == CutCount - 1) && f.Quotes.Length == Participants.Length &&
                    f.CohortReceiverOffsetTicks == receivers[i] && f.Ordered.Length <= 2);
                for (int j = 0; j < Participants.Length; ++j)
                {
                    var q = readers[j].Quotes[i]; var p = Participants[j];
                    Need(f.Quotes[j] == new QuoteRef(p.Code, p.Market, q.Cut, q.Pin) && f.CohortReceiverOffsetTicks == q.Clock.Receiver);
                }
            }

            var policy = Lines(raw[1], 1, 2, MaxRole);
            var o = From<OpeningWire>(policy[0]);
            Need(o is { SchemaVersion: 1, Domain: Domain + "/portfolio-opening", EvidenceSource: PolicySource, PhysicalCut: 1,
                MaximumFundedPrincipalCents: 1889 or 1875 } && o.Portfolio == Scope && Id(o.InitialAuthorityId) && Id(o.ObservationId) &&
                o.SourceOffsetTicks > 0 && o.SourceOffsetTicks <= o.ReceiptOffsetTicks && o.ReceiptOffsetTicks < receivers[0] &&
                o.Opening.SequenceEqual(Participants.Select(p => new RosterEntry(p.Code, p.Market, p.Owner, 0, null, 0, 0))));
            LossWire? loss = policy.Length == 1 ? null : From<LossWire>(policy[1]);
            if (loss is not null)
                Need(loss is { SchemaVersion: 1, Domain: Domain + "/portfolio-reconciliation-unavailable", EvidenceSource: PolicySource,
                    PhysicalCut: 5, Reason: "independentReconciliationUnavailable" } && loss.Portfolio == Scope &&
                    loss.InitialAuthorityId == o.InitialAuthorityId && Id(loss.ObservationId) && loss.ObservationId != o.ObservationId &&
                    loss.SourceOffsetTicks > receivers[3] && loss.SourceOffsetTicks <= loss.ReceiptOffsetTicks &&
                    loss.ReceiptOffsetTicks < receivers[4] && loss.CurrentOpeningProof.ValueKind == JsonValueKind.Null);

            var ids = new HashSet<string>(StringComparer.Ordinal) { o.InitialAuthorityId, o.ObservationId };
            Need(ids.Count == 2 && (loss is null || ids.Add(loss.ObservationId)));
            var generations = new HashSet<int>();
            Candidate ReadCandidate(JsonElement el, int idx, int cut)
            {
                var r = From<Candidate>(el);
                var p = Participants[idx]; var own = readers[idx].Quotes[cut - 1];
                Need(r is { SchemaVersion: 1, Domain: Domain + "/buy-proposal", Side: "buy", ImmutableLimitCents: 105 } &&
                    r.Portfolio == Scope && r.Participant == p.Code && r.Market == p.Market && r.Owner == p.Owner &&
                    r.AuthorizedPhysicalCut == cut && r.CohortReceiverOffsetTicks == own.Clock.Receiver &&
                    r.RawOwnQuoteLfSha256 == own.Pin && r.Order.Generation > 0 && generations.Add(r.Order.Generation) &&
                    new[] { r.IntentId, r.Order.OrderId, r.NativeSubmitId, r.AuthorityId }.All(id => Id(id) && ids.Add(id)));
                return r;
            }
            Need(fronts[0].Ordered.Length == 0 && fronts[1].Ordered.Length == 1 && fronts[2].Ordered.Length == 2 &&
                fronts[3].Ordered.Length == 2 && fronts[4].Ordered.Length is 1 or 2 && fronts[5].Ordered.Length is 0 or 1 &&
                fronts[6].Ordered.Length == 0);
            var a2 = ReadCandidate(fronts[1].Ordered[0], 0, 2);
            var b3 = ReadCandidate(fronts[2].Ordered[1], 1, 3);
            var b4 = ReadCandidate(fronts[3].Ordered[1], 1, 4);
            var b6 = fronts[5].Ordered.Length == 1 ? ReadCandidate(fronts[5].Ordered[0], 1, 6) : null;

            var ext = Lines(raw[^1], 2, 3, 1900);
            var r3 = ValidateLifecycle(ext[0], a2, readers[0], 1, ids, null, OriginalWire, RequestSource, FillSource, TerminalSource);
            var r4 = ValidateLifecycle(ext[1], a2, readers[0], 2, ids, r3.NativeActionId, OriginalWire, RequestSource, FillSource, TerminalSource);
            var r5 = ext.Length == 3 ? ValidateLifecycle(ext[2], a2, readers[0], 3, ids, r3.NativeActionId, OriginalWire, RequestSource, FillSource, TerminalSource) : null;
            Need((fronts[4].Ordered.Length == 2) == (r5 is not null));
            foreach (var l in new[] { r3, r4, r5 }.OfType<LifeWire>())
                Need(From<OwnRef>(fronts[l.ObservedAtPhysicalCut - 1].Ordered[0]) == new OwnRef("ownLifecycleReceipt", "A", l.EvidenceId));
            var replay = From<ReplayWire>(fronts[4].Ordered[^1]);
            Need(replay is { SchemaVersion: 1, Domain: Domain + "/consumed-repeat", OriginalPhysicalCut: 3 } &&
                replay.Portfolio == Scope && replay.Candidate == b3);
            Local[] books = [BindLocal(Participants[0], readers[0], raw, 3, [a2], ids, OriginalWire),
                BindLocal(Participants[1], readers[1], raw, 10, b6 is null ? [b3,b4] : [b3,b4,b6], ids, OriginalWire)];
            var cuts = new[] { new Cut(1,receivers[0],false,null,null,null), new Cut(2,receivers[1],false,null,a2,null),
                new Cut(3,receivers[2],false,r3,b3,null), new Cut(4,receivers[3],false,r4,b4,null), new Cut(5,receivers[4],false,r5,null,replay),
                new Cut(6,receivers[5],false,null,b6,null), new Cut(7,receivers[6],true,null,null,null) };
            return new(plan.Profile, o, loss, books, cuts);
        }
    }
}
