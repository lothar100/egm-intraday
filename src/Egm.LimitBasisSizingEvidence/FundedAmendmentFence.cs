using System.Text;
using System.Text.Json;
using Egm.Replay;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static partial class FundedPrincipal
    {
        private static partial class AmendmentFence
        {
            private const string Route = "egm-synthetic-funded-amendment-fence-v1";
            private const string Wire = "egm-synthetic-amend-fence-amendment-fence-v1";
            private const string Stamp = "2035-07-23T13:00:00.0000000Z";
            private const string AccountName = "fixture-amend-fence-account";
            private const string PolicyAuthority = "synthetic-amend-fence-policy";
            private const string RequestAuthority = "synthetic-amend-fence-local-order-a";
            private const string FillAuthority = "synthetic-amend-fence-execution-a";
            private const string TerminalAuthority = "synthetic-amend-fence-terminal-a";
            private const string CorrectionAuthority = "synthetic-amend-fence-correction-a";
            private const string CoverageAuthority = "synthetic-amend-fence-watermark-a";
            private const string Protocol = "owned-native-price-only-v1";
            private const string RootReceiptPin = "332558da5e5c49e632f97db8fce87a61509b3def31c7cf16944ed49160de6d73";
            private const int Cuts = 8, OriginalFillUnits = 3, OriginalFillPrice = 105;
            private const long Closing = 12_500_000, Horizon = 12_800_000;
            private static readonly long[] Receivers = [300000,3200000,4500000,5600000,8700000,10000000,11000000,Closing];
            private static readonly PortfolioKey Portfolio = new(AccountName, "amendment-fence-cohort-v1", "price-only-fence-v1",
                "synthetic-amend-fence-portfolio-1", Money, OneMultiplier, "fictionalAcquisitionPrincipalWithCorrectionFence");
            private static readonly WireShape Shape = new(Wire, Portfolio, "2035-07-23T", Utc(Stamp), Cuts, Closing, Horizon,
                "AMF-", "Amendment-Fence-Synthetic-", Route, 2);
            private static readonly Participant[] Owners = [ParticipantAt("A", 1), ParticipantAt("B", 2)];
            private static readonly string[] Roles = [..RoleNames, "corrections", "watermarks"];
            private static readonly Dictionary<string, string> Enrollment = new(StringComparer.Ordinal)
            {
                ["complete-no-correction"] = "87efeafe342eca5400e1b1b85690974b54bdd803da1da7d900f40dbd823d27c3",
                ["at-cut-correction"] = "f624974c93819c003071e7a4f85dbf2d727c97459c028f9841f0e9a61cb47e39",
                ["prior-correction-sticky"] = "57dca9e51b08fc5d37e4a5cf4203247be769309cddfe4b21fe518e6580fba67b",
                ["incomplete-coverage"] = "009273ec76771c488492a4c6be5dd9ba80d82d90cd58537f06818491c9ddc0c8",
                ["complete-late-native-positive"] = "0b6f5f9a7aea677591829da88405dffb8c6c473febeccc051d9beb518ed65961",
            };

            private sealed record Contract(int SchemaVersion, string Domain, PortfolioKey Portfolio, string OriginAtUtc,
                int PhysicalCutCount, int MaxQuoteAgeMs, long MaxAllowanceSourceAgeTicks, long TerminalReceiverTicks,
                ContractParticipant[] ScopeRoster, string PolicySource, string ARequestAuthoritySource, string AFillAuthoritySource,
                string ATerminalAuthoritySource, PrintRules PrintRules, bool SyntheticOnly, bool ExecutionAuthority,
                string CorrectionSource, string CoverageSource, string CorrectionProtocol);
            private sealed record Trial(string Profile, OpeningWire Opening, Local[] Books, Cut[] Frames, Delivery[] Deliveries,
                Watermark[] Watermarks);
            private sealed record Root(Candidate AcceptedCandidate, LifeWire Fill, Quote FillQuote);
            private sealed record PriceCorrection(string AmendmentId, int LogicalSequence, string ParentId, long SourceEventOffsetTicks,
                long OriginalObservedReceiptOffsetTicks, int CorrectedWholeUnits, int CorrectedPriceCents);
            private sealed record Delivery(int PhysicalOrdinal, long PhysicalReceiptOffsetTicks, PriceCorrection Amendment, string RawDeliveryObjectSha256);
            private sealed record Watermark(string Identity, int DecisionCut, long DecisionReceiptOffsetTicks, long ThroughInclusive,
                long SourceOffsetTicks, long ReceiptOffsetTicks, int LogicalHighwater, string RawLfSha256);

            private static Participant ParticipantAt(string code, int rank)
            {
                string s = code.ToLowerInvariant();
                string Role(string role) => $"synthetic-amend-fence-{role}-{s}";
                return new(code, rank, new("SYNTH-AMEND-FENCE-" + code, "VENUE-AMEND-FENCE-" + code, Role("quote"),
                    "amend-fence-market-" + s + "-v1", Money),
                    new(AccountName, Role("book"), Role("owner"), Role("membership")),
                    new(Role("offsets"), Role("calendar"), Role("prints"), Role("coverage"), Role("risk"), Role("notional"),
                        Role("buyingPower"), Role("participation"), Role("authorization")));
            }

            private static void Names(JsonElement row, IEnumerable<string> expected) =>
                Need(row.ValueKind == JsonValueKind.Object &&
                    row.EnumerateObject().Select(p => p.Name).SequenceEqual(expected, StringComparer.Ordinal));

            private static readonly string[] RootNames = ["schemaVersion","domain","portfolio","market","owner","participant","order","side",
                "acceptedIntentId","acceptedSubmitId","acceptedSubmitCut","acceptedSubmitReceiptOffsetTicks","acceptedSubmitQuoteLfSha256",
                "rootNativeFillId","rootNativeFillCut","rootNativeFillSequence","rootNativeFillLfSha256","rootQuoteLfSha256",
                "rootNativeFillEventOffsetTicks","rootNativeFillReceiptOffsetTicks","originalWholeUnits","originalPriceCents","evidenceSource"];

            private static long Number(JsonElement e, string name) => e.GetProperty(name).GetInt64();
            private static string? String(JsonElement e, string name) => e.GetProperty(name).GetString();

            private static void CheckRoot(JsonElement e, Root r, string domain, string source, params string[] tail)
            {
                Names(e, RootNames.Concat(tail));
                var a = r.AcceptedCandidate;
                var f = r.Fill;
                var q = r.FillQuote;
                Need(Number(e, "schemaVersion") == 1 && String(e, "domain") == Route + "/" + domain &&
                    From<PortfolioKey>(e.GetProperty("portfolio")) == Portfolio &&
                    From<MarketIdentity>(e.GetProperty("market")) == a.Market &&
                    From<OwnerIdentity>(e.GetProperty("owner")) == a.Owner &&
                    From<OrderVersion>(e.GetProperty("order")) == a.Order && String(e, "participant") == a.Participant &&
                    String(e, "side") == a.Side && String(e, "acceptedIntentId") == a.IntentId &&
                    String(e, "acceptedSubmitId") == a.NativeSubmitId && Number(e, "acceptedSubmitCut") == a.AuthorizedPhysicalCut &&
                    Number(e, "acceptedSubmitReceiptOffsetTicks") == a.CohortReceiverOffsetTicks &&
                    String(e, "acceptedSubmitQuoteLfSha256") == a.RawOwnQuoteLfSha256 &&
                    String(e, "rootNativeFillId") == f.NativeActionId && Number(e, "rootNativeFillCut") == q.Cut &&
                    Number(e, "rootNativeFillSequence") == 3 && String(e, "rootNativeFillLfSha256") == RootReceiptPin &&
                    String(e, "rootQuoteLfSha256") == q.Pin && Number(e, "rootNativeFillEventOffsetTicks") == q.Clock.Event &&
                    Number(e, "rootNativeFillReceiptOffsetTicks") == q.Clock.Receiver &&
                    Number(e, "originalWholeUnits") == OriginalFillUnits && Number(e, "originalPriceCents") == OriginalFillPrice &&
                    String(e, "evidenceSource") == source);
            }

            private static Delivery[] BindCorrections(byte[] bytes, Root root, HashSet<string> ids)
            {
                using var doc = JsonDocument.Parse(Lines(bytes, 1, 1, MaxRole)[0], Elements);
                var e = doc.RootElement;
                CheckRoot(e, root, "correction-capture", CorrectionAuthority, "protocol", "deliveries");
                Need(String(e, "protocol") == Protocol);
                var list = e.GetProperty("deliveries");
                Need(list.ValueKind == JsonValueKind.Array && list.GetArrayLength() is 0 or 2);
                var result = new List<Delivery>(2);
                long previous = root.FillQuote.Clock.Receiver;
                foreach (var d in list.EnumerateArray())
                {
                    Names(d, ["physicalOrdinal","physicalReceiptOffsetTicks","amendment"]);
                    int ord = checked((int)Number(d, "physicalOrdinal"));
                    long receipt = Number(d, "physicalReceiptOffsetTicks");
                    Need(ord == result.Count + 1 && receipt > previous && receipt <= Closing);
                    var a = d.GetProperty("amendment");
                    CheckRoot(a, root, "typed-price-only-correction", CorrectionAuthority, "amendmentId", "logicalSequence",
                        "parentKind", "parentId", "sourceEventOffsetTicks", "originalObservedReceiptOffsetTicks",
                        "correctedWholeUnits", "correctedPriceCents");
                    string? id = String(a, "amendmentId"), parent = String(a, "parentId");
                    long first = Number(a, "originalObservedReceiptOffsetTicks"), source = Number(a, "sourceEventOffsetTicks");
                    long units = Number(a, "correctedWholeUnits"), price = Number(a, "correctedPriceCents");
                    Need(id == "AMF-CORRECTION1" && parent == root.Fill.NativeActionId &&
                        String(a, "parentKind") == "rootNativeFill" && Number(a, "logicalSequence") == 1 &&
                        source > root.FillQuote.Clock.Receiver && source <= first && first > Receivers[4] && first <= receipt &&
                        units == OriginalFillUnits && price is > 0 and <= LocalCeiling && price != OriginalFillPrice);
                    var amended = new PriceCorrection(id!, 1, parent!, source, first, (int)units, (int)price);
                    if (ord == 1) Need(ids.Add(id!) && first == receipt);
                    else Need(amended == result[0].Amendment);
                    result.Add(new(ord, receipt, amended, PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(d.GetRawText()))));
                    previous = receipt;
                }
                return result.ToArray();
            }

            private static Watermark[] BindWatermarks(byte[] raw, Root root, Delivery[] deliveries, HashSet<string> ids)
            {
                var rows = Lines(raw, 2, 2, 2700);
                var parsed = new Watermark[2];
                long start = root.FillQuote.Clock.Receiver, lastEnd = start, lastReceived = start;
                for (int i = 0; i < rows.Length; ++i)
                {
                    using var doc = JsonDocument.Parse(rows[i], Elements);
                    var e = doc.RootElement;
                    CheckRoot(e, root, "correction-watermark", CoverageAuthority, "correctionSource", "protocol", "physicalOrdinal",
                        "watermarkIdentity", "forDecisionCut", "decisionReceiptOffsetTicks", "sourceReceiptWindowStartExclusive",
                        "sourceReceiptWindowThroughInclusive", "closedLogicalHighwater", "watermarkSourceOffsetTicks",
                        "watermarkReceiptOffsetTicks", "declaredCoverage");
                    string? id = String(e, "watermarkIdentity");
                    int cut = i + 6;
                    long decision = Receivers[cut - 1], through = Number(e, "sourceReceiptWindowThroughInclusive"),
                        receipt = Number(e, "watermarkReceiptOffsetTicks"), source = Number(e, "watermarkSourceOffsetTicks"),
                        high = Number(e, "closedLogicalHighwater");
                    // Same-tick semantics: a first correction at 'through' precedes this watermark.
                    // Physical retries are not new logical amendments.
                    int observed = deliveries.Where(d => d.PhysicalReceiptOffsetTicks <= through)
                        .Select(d => d.Amendment.LogicalSequence).Distinct().Count();
                    Need(String(e, "correctionSource") == CorrectionAuthority && String(e, "protocol") == Protocol &&
                        Number(e, "physicalOrdinal") == i + 1 && id == $"AMF-WMARK-{cut}" && ids.Add(id!) &&
                        Number(e, "forDecisionCut") == cut && Number(e, "decisionReceiptOffsetTicks") == decision &&
                        Number(e, "sourceReceiptWindowStartExclusive") == start && through > lastEnd && through <= receipt &&
                        receipt > lastReceived && receipt < decision && source > start && source <= receipt &&
                        high == observed && String(e, "declaredCoverage") == "completeThroughPhysicalReceipt");
                    parsed[i] = new(id!, cut, decision, through, source, receipt, observed,
                        PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(rows[i] + "\n")));
                    lastEnd = through; lastReceived = receipt;
                }
                return parsed;
            }

            private static (PlanWire Plan, byte[][] Raw) ReadEnrollment(string[] args, bool enforceEnrollment, string[] roles,
                Dictionary<string, string> enrolled, string planDomain, int cutCount)
            {
                int pairs = roles.Length + 1;
                Need(args.Length == pairs * 2 && Enumerable.Range(0, pairs).All(i => PinnedSyntheticInput.IsPin(args[i * 2 + 1])));
                var paths = Enumerable.Range(0, pairs).Select(i => args[2 * i]).ToArray();
                Need(paths.Distinct(StringComparer.Ordinal).Count() == pairs &&
                    paths.All(p => Path.IsPathFullyQualified(p) && p == Path.GetFullPath(p) && !p.Contains("//", StringComparison.Ordinal)));
                if (enforceEnrollment) Need(enrolled.ContainsValue(args[^1]));
                byte[] Read(int index, string role) => PinnedSyntheticInput.Read(paths[index], MaxRole, args[index * 2 + 1], role);
                var pb = Read(roles.Length, "plan");
                var plan = From<PlanWire>(Lines(pb, 1, 1, MaxRole)[0]);
                Need(plan is { SchemaVersion: 1, FirstCut: 1 } && plan.Domain == planDomain && plan.LastCut == cutCount && plan.Roles.Length == roles.Length &&
                    plan.Portfolio == Portfolio && enrolled.TryGetValue(plan.Profile, out string? pin) &&
                    (!enforceEnrollment || pin == args[^1]));
                var raw = new byte[roles.Length][];
                int bytes = pb.Length;
                for (int i = 0; i < raw.Length; ++i)
                {
                    var entry = plan.Roles[i];
                    Need(entry is not null && entry.Role == roles[i] && entry.Bytes is > 0 and <= MaxRole &&
                        entry.Sha256 == args[2 * i + 1]);
                    bytes = checked(bytes + entry.Bytes);
                    Need(bytes <= MaxAggregate);
                    raw[i] = Read(i, roles[i]);
                    Need(raw[i].Length == entry.Bytes);
                }
                return (plan, raw);
            }

            private static Trial PrepareTrial(string[] args, bool enforceEnrollment)
            {
                var (plan, raw) = ReadEnrollment(args, enforceEnrollment, Roles, Enrollment, Route + "/plan", Cuts);
                var c = From<Contract>(Lines(raw[0], 1, 1, MaxRole)[0]);
                Need(c is { SchemaVersion: 1, Domain: Wire + "/contract", OriginAtUtc: Stamp, PhysicalCutCount: Cuts,
                    MaxQuoteAgeMs: QuoteAge, MaxAllowanceSourceAgeTicks: AllowanceAge, TerminalReceiverTicks: Closing,
                    PolicySource: PolicyAuthority, ARequestAuthoritySource: RequestAuthority, AFillAuthoritySource: FillAuthority,
                    ATerminalAuthoritySource: TerminalAuthority, SyntheticOnly: true, ExecutionAuthority: false,
                    CorrectionSource: CorrectionAuthority, CoverageSource: CoverageAuthority, CorrectionProtocol: Protocol } &&
                    c.Portfolio == Portfolio && c.PrintRules == new PrintRules(Lookback, MinCount, MinLots) &&
                    c.ScopeRoster.SequenceEqual(Owners.Select(p =>
                        new ContractParticipant(p.Code, p.Rank, p.Market, p.Owner, p.Sources, LocalCeiling, ExpectedGrid))));
                var opening = From<OpeningWire>(Lines(raw[1], 1, 1, MaxRole)[0]);
                Need(opening is { SchemaVersion: 1, Domain: Wire + "/portfolio-opening", EvidenceSource: PolicyAuthority,
                    PhysicalCut: 1, MaximumFundedPrincipalCents: 1889 } && opening.Portfolio == Portfolio &&
                    Id(opening.InitialAuthorityId) && Id(opening.ObservationId) && opening.SourceOffsetTicks > 0 &&
                    opening.SourceOffsetTicks <= opening.ReceiptOffsetTicks && opening.ReceiptOffsetTicks < Receivers[0] &&
                    opening.Opening.SequenceEqual(Owners.Select(p => new RosterEntry(p.Code, p.Market, p.Owner, 0, null, 0, 0))));
                var identifiers = new HashSet<string>(StringComparer.Ordinal) {opening.InitialAuthorityId, opening.ObservationId};
                Need(identifiers.Count == 2);
                Tape[] books = [BindQuotes(Owners[0], raw[3], plan.Roles[3].Sha256, Shape),
                    BindQuotes(Owners[1], raw[10], plan.Roles[10].Sha256, Shape)];
                var front = Lines(raw[2], Cuts, Cuts, 4200).Select(From<FrontierWire>).ToArray();
                for (int i = 0; i < Cuts; ++i)
                {
                    var f = front[i];
                    Need(f is { SchemaVersion: 1, Domain: Route + "/cohort-frontier", Quotes.Length: 2, Ordered.Length: <= 2 } &&
                        f.Portfolio == Portfolio && f.PhysicalCut == i + 1 && f.Terminal == (i == Cuts - 1) &&
                        f.CohortReceiverOffsetTicks == Receivers[i]);
                    for (int j = 0; j < Owners.Length; ++j)
                    {
                        var q = books[j].Quotes[i]; var p = Owners[j];
                        Need(f.Quotes[j] == new QuoteRef(p.Code, p.Market, q.Cut, q.Pin) && q.Clock.Receiver == f.CohortReceiverOffsetTicks);
                    }
                }
                Need(front[0].Ordered.Length == 0 && front[1].Ordered.Length == 1 &&
                    front.Skip(2).Take(3).All(f => f.Ordered.Length == 1) &&
                    front[5].Ordered.Length <= 1 && front[7].Ordered.Length == 0);
                var generations = new HashSet<int>();
                Candidate Proposal(JsonElement e, int book, int cut)
                {
                    var p = Owners[book]; var q = books[book].Quotes[cut - 1];
                    var b = From<Candidate>(e);
                    Need(b is { SchemaVersion: 1, Domain: Wire + "/buy-proposal", Side: "buy", ImmutableLimitCents: 105 } &&
                        b.Portfolio == Portfolio && b.Participant == p.Code && b.Market == p.Market && b.Owner == p.Owner &&
                        b.AuthorizedPhysicalCut == cut && b.CohortReceiverOffsetTicks == q.Clock.Receiver && b.RawOwnQuoteLfSha256 == q.Pin &&
                        b.Order.Generation > 0 && generations.Add(b.Order.Generation) &&
                        new[] { b.IntentId, b.Order.OrderId, b.NativeSubmitId, b.AuthorityId }.All(id => Id(id) && identifiers.Add(id)));
                    return b;
                }
                var a = Proposal(front[1].Ordered[0], 0, 2);
                var lifecycle = Lines(raw[17], 3, 3, 1900);
                LifeWire Life(int i, string? request)
                {
                    var r = ValidateLifecycle(lifecycle[i], a, books[0], i + 1, identifiers, request, Shape,
                        RequestAuthority, FillAuthority, TerminalAuthority);
                    Need(From<OwnRef>(front[r.ObservedAtPhysicalCut - 1].Ordered[0]) == new OwnRef("ownLifecycleReceipt", "A", r.EvidenceId));
                    return r;
                }
                var r3 = Life(0, null); var r4 = Life(1, r3.NativeActionId); var r5 = Life(2, r3.NativeActionId);
                var aq4 = books[0].Quotes[3];
                // Independent enrollment binds the expected canonical root before native construction.
                // Raw native bytes are additionally checked after the genuine scoped fill, not synthesized from this expectation.
                Need(a is { IntentId: "AMF-INTENT-A2", NativeSubmitId: "AMF-SUBMIT-A2", Order: { OrderId: "AMF-ORDER-A2", Generation: 1 } } &&
                    r4 is { NativeActionId: "AMF-FILL-A", EligibleWholeUnits: OriginalFillUnits } &&
                    aq4 is { Ask: OriginalFillPrice, Audit.EntryDataReady: true } && aq4.Clock.Event > Receivers[1]);
                var root = new Root(a, r4, aq4);
                var deliveries = BindCorrections(raw[18], root, identifiers);
                var watermarks = BindWatermarks(raw[19], root, deliveries, identifiers);
                var b6 = front[5].Ordered.Length == 0 ? null : Proposal(front[5].Ordered[0], 1, 6);
                ReplayWire? replay = null;
                Candidate? b7 = null;
                if (front[6].Ordered.Length == 2)
                {
                    replay = From<ReplayWire>(front[6].Ordered[0]);
                    Need(replay is {SchemaVersion: 1, Domain: Route + "/consumed-repeat", OriginalPhysicalCut: 6} &&
                        replay.Portfolio == Portfolio && b6 is not null && replay.Candidate == b6);
                    b7 = Proposal(front[6].Ordered[1], 1, 7);
                }
                else if (front[6].Ordered.Length == 1)
                    b7 = Proposal(front[6].Ordered[0], 1, 7);
                var candidates = new[] { b6, b7 }.OfType<Candidate>().ToArray();
                Need(candidates.Length >= 1);
                Local[] local = [BindLocal(Owners[0], books[0], raw, 3, [a], identifiers, Shape),
                    BindLocal(Owners[1], books[1], raw, 10, candidates, identifiers, Shape)];
                var cuts = new[] {new Cut(1,Receivers[0],false,null,null,null), new Cut(2,Receivers[1],false,null,a,null),
                    new Cut(3,Receivers[2],false,r3,null,null), new Cut(4,Receivers[3],false,r4,null,null),
                    new Cut(5,Receivers[4],false,r5,null,null), new Cut(6,Receivers[5],false,null,b6,null),
                    new Cut(7,Receivers[6],false,null,b7,replay), new Cut(8,Receivers[7],true,null,null,null)};
                return new(plan.Profile, opening, local, cuts, deliveries, watermarks);
            }

            private sealed record CorrectionView(Watermark Coverage, Delivery? First, Delivery? Repeat);
            private static (CorrectionView Observation, bool Unreconciled, string Status) ObserveCorrection(
                Delivery[] deliveries, Watermark w, long receiver, bool unreconciled)
            {
                var arrived = deliveries.Where(d => d.PhysicalReceiptOffsetTicks < receiver).ToArray();
                var projected = new CorrectionView(w, arrived.ElementAtOrDefault(0), arrived.ElementAtOrDefault(1));
                unreconciled |= projected.First is not null;
                return (projected, unreconciled, unreconciled ? "correctionUnreconciled" :
                    w.ThroughInclusive == receiver - 1 ? "known" : "correctionCoverageUnavailable");
            }

            private sealed record FrameView(int Cut, long ReceiverOffsetTicks, bool Terminal, string PolicyStatus, CorrectionView? Corrections,
                Funded? BeforeLocal, LifeDecision? Local, Funded? AfterLocal, ReplayDisposition? Replay, Decision? NewCandidate, Funded? Final,
                ObservedBook[] NativeBooks);
            private sealed record Result(int SchemaVersion, string Domain, string Profile, PortfolioKey Portfolio, bool SyntheticOnly,
                bool ExecutionAuthority, int AuthorizedOpeningCapCents, FrameView[] Cuts, NativeTerminal[] Terminals);

            internal static string Evaluate(string[] args, bool enrolled, Action<string, string?, int, string?> trace)
            {
                var trial = PrepareTrial(args, enrolled); // No native construction or outward report before the entire input is checked.
                using var a = new Book(trial.Books[0], trace, Shape);
                using var b = new Book(trial.Books[1], trace, Shape);
                Book[] books = [a,b];
                var consumed = new Dictionary<string, (Candidate Candidate, Decision? Decision)>(StringComparer.Ordinal);
                int cap = trial.Opening.MaximumFundedPrincipalCents;
                var frames = new List<FrameView>(Cuts);
                bool authenticRootSeen = false;
                bool unreconciled = false;
                foreach (var f in trial.Frames)
                {
                    Quote[] q = [a.Observe(f.Physical), b.Observe(f.Physical)];
                    Need(q.All(x => x.Clock.Receiver == f.Receiver));
                    CorrectionView? observed = null;
                    string status = f.Terminal ? "notEvaluated" : "known";
                    if (f.Physical is 6 or 7)
                    {
                        Need(authenticRootSeen);
                        (observed, unreconciled, status) = ObserveCorrection(trial.Deliveries, trial.Watermarks[f.Physical - 6], f.Receiver, unreconciled);
                    }
                    bool known = status == "known";
                    var before = AccountReading(books, cap, known);
                    var life = f.Lifecycle is null ? null : a.Own(f.Lifecycle, q[0]);
                    if (f.Physical == 4)
                    {
                        Need(life?.Edge is { } actual && actual.After.Held == OriginalFillUnits &&
                            actual.After.ActualPaidCents == checked(OriginalFillUnits * OriginalFillPrice) &&
                            PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(actual.RawLine)) == RootReceiptPin);
                        authenticRootSeen = true;
                    }
                    var after = AccountReading(books, cap, known);
                    ReplayDisposition? repeat = null;
                    if (f.Replay is {} replay)
                    {
                        Need(consumed.TryGetValue(replay.Candidate.IntentId, out var old) && old.Candidate == replay.Candidate && old.Decision is not null);
                        trace("replay", old.Candidate.Participant, f.Physical, old.Candidate.IntentId);
                        repeat = new(old.Candidate.IntentId, replay.OriginalPhysicalCut, old.Decision.Disposition);
                    }
                    Decision? next = null;
                    if (f.Proposal is {} p)
                    {
                        Need(consumed.TryAdd(p.IntentId, (p, null)));
                        trace("consume", p.Participant, f.Physical, p.IntentId);
                        if (after is null)
                            next = new(p.Participant, p.IntentId, unreconciled ? "withheldCorrection" : "withheldCoverage");
                        else
                        {
                            var j = p.Participant == "A" ? 0 : 1;
                            trace("evaluate", p.Participant, f.Physical, p.IntentId);
                            next = FundedPrincipal.Evaluate(trial.Books[j], books[j], p, q[j], after);
                        }
                        consumed[p.IntentId] = (p, next);
                    }
                    var final = AccountReading(books, cap, known);
                    if (life?.Edge is null) Need(before == after);
                    if (next?.Edge is null) Need(after == final);
                    var exposed = q.Select((x, i) => new ObservedBook(Owners[i].Code,
                        new(x.Audit.Result.ToString(), x.Clock.Event, x.Clock.Receiver, x.Bid, x.Ask, x.Pin), books[i].Read())).ToArray();
                    frames.Add(new(f.Physical, f.Receiver, f.Terminal, status, observed, before, life, after, repeat, next, final, exposed));
                }
                NativeTerminal[] terminals = [a.Finish(),b.Finish()];
                Need(authenticRootSeen && consumed.Count == trial.Frames.Count(f => f.Proposal is not null));
                return JsonSerializer.Serialize(new Result(1, Route + "/result", trial.Profile, Portfolio, true, false, cap,
                    frames.ToArray(), terminals), ResultJson) + "\n";
            }
        }

        // Closed product route: only the independently enrolled exact capture, with no test switch.
        private static string EvaluateAmendmentText(string[] args, bool enrolled, Action<string, string?, int, string?> trace) =>
            AmendmentFence.Evaluate(args, enrolled, trace);

        internal static int RunAmendment(string[] args)
        {
            string answer;
            try { answer = EvaluateAmendmentText(args, true, static (_, _, _, _) => { }); }
            catch (Exception e) when (e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException
                or OverflowException or KeyNotFoundException or FormatException or NotSupportedException or System.Security.SecurityException)
            {
                Console.Error.Write("Invalid sealed synthetic funded amendment fence evidence.\n");
                return 2;
            }
            Console.Out.Write(answer);
            return 0;
        }
    }
}
