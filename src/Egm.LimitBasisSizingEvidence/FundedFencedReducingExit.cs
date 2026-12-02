using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static partial class FundedPrincipal
    {
        private static string LinePin(string rawLf) => PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(rawLf));

        private sealed record ReductionRoot(OrderVersion BuyOrder, string BuySubmitId, string OriginalNativeBuyFillId,
            int OriginalNativeBuyFillCut, int OriginalNativeBuyFillIndex, string OriginalNativeBuyFillLfSha256,
            int OriginalNativeWholeUnits, int OriginalNativePriceCents, string ClosedBuyConfirmId, int ClosedBuyConfirmCut,
            int ClosedBuyConfirmIndex, string ClosedBuyConfirmLfSha256);
        private sealed record SaleAccepted(string Intent, string Authority, OrderVersion Order, string NativeId, int Index, int Cut,
            long Event, long Receiver, string QuotePin, string ReceiptPin);
        private sealed record SaleEconomics(int OriginalNativePaidCents, int WorkingSellLeaves, int BasisConsumedCents, int OwnProceedsCents,
            int LocalResidualBasisCents, int GrossOnlyCents, int? GlobalSpendableCents);

        private sealed partial class Book
        {
            private PaperOrder? sale;
            private SaleAccepted? saleTerms;
            private int proceeds;
            internal SaleAccepted? ActualSale => saleTerms;

            private LocalState ReadReducingState(PaperOrder? working, PaperEntryControl control, int nativeHeld)
            {
                var original = last;
                var sell = sale;
                Need(data.Participant.Code == "A" && accepted is {} buy && saleTerms is {} terms &&
                    original is { Side: "buy", Outstanding: 0, Lifecycle: "canceled", CancelPending: false } &&
                    sell is { Side: "sell", CancelPending: false, Canceled: 0, Original: > 0 } &&
                    buy.Order.OrderId == original.OrderId && buy.Order != terms.Order && sell.OrderId == terms.Order.OrderId &&
                    sell.Original == checked(sell.Filled + sell.Outstanding) && sell.Original < original.Filled &&
                    held == checked(original.Filled - sell.Filled) && held == nativeHeld && held >= sell.Outstanding &&
                    control == PaperEntryControl.Open && working == (sell.Outstanding == 0 ? null : sell));
                // ActualAccepted here is still the earlier acquisition (with its immutable buy-limit evidence).
                // The new accepted sale is reported separately and has no buy commitment.
                return new(held, working, sell, accepted, paid, 0);
            }

            internal SaleEconomics ReducingEconomics(ReductionRoot root)
            {
                Need(data.Participant.Code == "A" && last is { Side: "buy", Lifecycle: "canceled", Outstanding: 0 } &&
                    last.OrderId == root.BuyOrder.OrderId && last.Filled == root.OriginalNativeWholeUnits &&
                    paid == checked(root.OriginalNativeWholeUnits * root.OriginalNativePriceCents));
                int consumed = checked((sale?.Filled ?? 0) * root.OriginalNativePriceCents);
                var state = Read();
                Need(checked(state.Held * root.OriginalNativePriceCents) == checked(paid - consumed));
                return new(paid, sale?.Outstanding ?? 0, consumed, proceeds, checked(paid - consumed),
                    checked(proceeds - consumed), null);
            }

            private NativeEdge CommitSale(PaperAction cmd, Quote q, LocalState before, PaperOrder expected,
                PaperFill? fill, int nextHeld, SaleAccepted terms,
                (EvaluatedPaperAction Actual, LedgerAction Receipt, string Line) edge)
            {
                var (actual, wire, line) = edge;
                var state = native.ReadControlState();
                Need(actual.UnitCap is null && actual.ReservedBuyAfter == 0 && actual.HeldAfter == nextHeld &&
                    actual.Filled == (fill is not null) && wire.Fill == fill && wire.Order == expected && wire.Position == nextHeld &&
                    state.EntryControl == PaperEntryControl.Open && state.HeldUnits == nextHeld &&
                    state.WorkingOrder == (expected.Outstanding == 0 ? null : expected));
                if (fill is not null)
                {
                    var booked = wire.Fill ?? throw Bad();
                    proceeds = checked(proceeds + checked(booked.Units * Cents(booked.Price)));
                    fills++;
                }
                applies = actual.Index;
                sale = expected;
                saleTerms = terms;
                held = nextHeld;
                return new(data.Participant.Code, q.Cut, cmd.Id, line, before, Read());
            }

            internal NativeEdge AuthorizeSale(Quote q, ReductionRoot root, OrderVersion generation, string intent, string authority,
                string nativeId, int requiredHeld, int units)
            {
                var before = Read();
                Need(data.Participant.Code == "A" && sale is null && saleTerms is null && generation != root.BuyOrder &&
                    before.ActualAccepted?.Order == root.BuyOrder && before.ActualAccepted.NativeId == root.BuySubmitId &&
                    before.LastNativeOrder is { Side: "buy", Lifecycle: "canceled", Outstanding: 0 } &&
                    before.Working is null && before.Held == requiredHeld && units > 0 && units < requiredHeld && q.Audit.EntryDataReady);
                var cmd = new PaperAction(q.Cut, "submit", nativeId, generation.OrderId, "sell", units);
                var edge = Apply(cmd, q);
                var terms = new SaleAccepted(intent, authority, generation, edge.Receipt.Id, edge.Receipt.Index, q.Cut,
                    q.Clock.Event, q.Clock.Receiver, q.Pin, LinePin(edge.Line));
                return CommitSale(cmd, q, before, new(generation.OrderId, "sell", units, 0, 0, units, "open", false),
                    null, before.Held, terms, edge);
            }

            internal NativeEdge BookSale(Quote q, SaleAccepted linked, string nativeId, int units)
            {
                var before = Read();
                var working = before.Working;
                Need(data.Participant.Code == "A" && linked == saleTerms && working is { Side: "sell", Lifecycle: "open",
                    Filled: 0, CancelPending: false } && working.OrderId == linked.Order.OrderId &&
                    units > 0 && units == working.Outstanding && units < before.Held && q.Audit.EntryDataReady &&
                    q.Clock.Event > linked.Receiver && q.Clock.Receiver > linked.Receiver);
                var cmd = new PaperAction(q.Cut, "fill", nativeId, working.OrderId, null, units);
                var expected = working with { Lifecycle = "filled", Outstanding = 0, Filled = units };
                var fill = new PaperFill(cmd.Id, cmd.OrderId, "sell", units, q.Audit.Quote.Bid);
                return CommitSale(cmd, q, before, expected, fill, checked(before.Held - units), linked, Apply(cmd, q));
            }
        }

        private static partial class AmendmentFence
        {
            internal static string EvaluateReducing(string[] args, bool enrolled, Action<string, string?, int, string?> trace) =>
                InFlightStudy.EvaluateReduction(args, enrolled, trace);

            internal static string TestReductionMembershipBoundary(long end, long receipt, long ev, long receiver) =>
                InFlightStudy.TestMembershipBoundary(end,receipt,ev,receiver);

            private static partial class InFlightStudy
            {
                private const string ReductionRoute = "egm-synthetic-funded-fenced-reducing-exit-v1";
                private const string ReductionProtocol = "explicit-own-reducing-sell-v1";
                private const string SaleAuthority = "synthetic-amend-fence-independent-reducing-sell-a";
                private const string SaleFillAuthority = "synthetic-amend-fence-owned-reducing-fill-a";
                private const string ClosedBuyPin = "6d59afeacfcf917318cd349e0971f4f071d0fff2b380cd07229d13635680d1d7";
                private const string SaleSubmitPin = "52316c5a65cd7c698ecad1677002ee706b12ad8c831b381f1561b1adc9eae9ff";
                private const long SaleOpen = 11_900_000, SaleClose = 15_500_000;
                private static WireShape ReductionShape => FlightShape with { Cuts = 10, Close = SaleClose, Horizon = SaleClose };
                private static long[] ReductionReceivers => [..FlightReceivers, SaleClose];
                private static string[] ReductionRoles => [..FlightRoles, "A/reduction"];
                private static readonly Dictionary<string, string> ReductionEnrollment = new(StringComparer.Ordinal)
                {
                    ["owned-reduce-two"] = "b3928c4cda2b9f0dfb944fcf2f528a92d95bee55d3308348afdcaec3062c6c0c",
                    ["no-reducing-authority"] = "1f69fbc7c8e9056c1c8c18089a7e0b217ad5c905a218c3569020eb839f8775b7",
                    ["expired-approval-no-sell"] = "d5bef22438b627462370c7ce90187d520a88f9fd947a9f73f6fe78b87cadf308"
                };
                private static readonly string[] ContractShared =
                    ["schemaVersion","domain","portfolio","originAtUtc","physicalCutCount","maxQuoteAgeMs","maxAllowanceSourceAgeTicks",
                     "terminalReceiverTicks","scopeRoster","policySource","aRequestAuthoritySource","aFillAuthoritySource",
                     "aTerminalAuthoritySource","printRules","syntheticOnly","executionAuthority","correctionSource","coverageSource",
                     "correctionProtocol","bLifecycleProtocol","bRequestAuthoritySource","bFillAuthoritySource","bTerminalAuthoritySource"];
                private static readonly string[] RootFields =
                    ["buyOrder","buySubmitId","originalNativeBuyFillId","originalNativeBuyFillCut","originalNativeBuyFillIndex",
                     "originalNativeBuyFillLfSha256","originalNativeWholeUnits","originalNativePriceCents","closedBuyConfirmId",
                     "closedBuyConfirmCut","closedBuyConfirmIndex","closedBuyConfirmLfSha256"];
                private static readonly string[] CommonFields = ["schemaVersion","domain","portfolio","participant","market","owner"];
                private static readonly string[] EdgeFields = ["evidenceSource","physicalOrdinal","cutSlot","cut","outputSide"];
                private static readonly string[] SaleTermFields =
                    ["intentId","authorityId","nativeActionId","order","wholeUnits","positiveLocalHeldRequirement","requiresEmptyOwnSlot",
                     "rawOwnQuoteLfSha256","authoritySourceOffsetTicks","authorityObservedReceiptOffsetTicks","pairedReceiverOffsetTicks","priorImmutableBuy"];
                private static readonly string[] SaleFillFields =
                    ["evidenceId","nativeActionId","order","eligibleWholeUnits","linkedIntentId","linkedAuthorityId","linkedNativeSubmitId",
                     "linkedNativeSubmitIndex","linkedNativeSubmitCut","linkedNativeSubmitLfSha256","linkedNativeSubmitQuoteLfSha256",
                     "linkedNativeSubmitEventOffsetTicks","linkedNativeSubmitReceiverOffsetTicks","rawOwnQuoteLfSha256",
                     "eventOffsetTicks","receiptOffsetTicks"];

                private sealed record SaleIntent(string Intent, string Authority, string NativeId, OrderVersion Order,
                    int Units, int RequiredHeld, string ReceiptQuotePin, long Source, long Observed, long Receiver);
                private sealed record SaleOffer(string EvidenceId, string NativeId, int Units, SaleAccepted Linked,
                    string QuotePin, long Event, long Receiver);
                private sealed record ReductionCapture(ReductionRoot Root, SaleIntent? Intent, SaleOffer? Offer);
                private sealed record ReductionCut(int Cut, string? Membership, bool? MandateObserved, bool? CapacityOffered,
                    string? Disposition, SaleAccepted? AcceptedSale, NativeEdge? Edge, SaleEconomics LocalEconomics);
                private sealed record ReductionResult(int SchemaVersion, string Domain, string Profile, PortfolioKey Portfolio,
                    bool SyntheticOnly, bool ExecutionAuthority, int AuthorizedOpeningCapCents, FlightFrame[] Cuts,
                    ReductionCut[] OwnedReductionCuts, NativeTerminal[] Terminals);

                private static FlightContract ReadReductionContract(string line)
                {
                    using var doc = JsonDocument.Parse(line, Elements);
                    var e = doc.RootElement;
                    Names(e, ContractShared.Concat(["aReductionAuthoritySource","aReductionFillSource","aReductionProtocol",
                        "aReductionWindowOpenTicks","aReductionWindowCloseExclusiveTicks","localAccountingBasis","aReductionMembershipPolicy"]));
                    Need(String(e, "aReductionAuthoritySource") == SaleAuthority && String(e, "aReductionFillSource") == SaleFillAuthority &&
                        String(e, "aReductionProtocol") == ReductionProtocol && Number(e, "aReductionWindowOpenTicks") == SaleOpen &&
                        Number(e, "aReductionWindowCloseExclusiveTicks") == SaleClose &&
                        String(e, "localAccountingBasis") == "single-retained-native-acquisition-lot-cents" &&
                        String(e, "aReductionMembershipPolicy") == "strict-observed-current-approved-A-on-submit-and-fill");
                    string common = string.Join(",", e.EnumerateObject().Take(ContractShared.Length).Select(p => p.ToString()));
                    return From<FlightContract>("{" + common + "}");
                }

                private static ReductionRoot BindRoot(JsonElement row)
                {
                    Names(row, RootFields);
                    return From<ReductionRoot>(row);
                }

                private static CivilBounds? ReductionBounds(Local book) => book.Window.Bounds is {} bounds &&
                    bounds.Cutoff == checked(Shape.Origin + SaleOpen) && bounds.End == checked(Shape.Origin + SaleClose) ? bounds : null;

                private static bool SaleWindow(Local book, Quote quote)
                {
                    var clock = quote.Clock;
                    return clock.Market == book.Participant.MarketScope && ReductionBounds(book) is {} bounds &&
                        book.Calendar.ObservedReceiptOffsetTicks < clock.Receiver &&
                        bounds.Cutoff <= clock.EventUtc && clock.EventUtc < bounds.End &&
                        bounds.Cutoff <= clock.ReceiverUtc && clock.ReceiverUtc < bounds.End;
                }

                private static string SaleMembership(MembershipTape tape, EvidenceClock clock) =>
                    tape.At(clock)?.State switch { "approved" => "approved", "retired" => "membershipRetired", _ => "membershipUnavailable" };

                internal static string TestMembershipBoundary(long end, long receipt, long ev, long receiver)
                {
                    var p = Owners[0];
                    var evidence = MembershipTape.Bind(p.MarketScope,p.OwnerScope,
                        [new(p.MarketScope,p.OwnerScope,"AMF-BOUNDARY-RECEIPT","AMF-BOUNDARY-REV","approved",0,end,1,receipt,null)]);
                    return SaleMembership(evidence,new(p.MarketScope,ev,receiver,Shape.Origin));
                }

                private static void Common(JsonElement row, Local local, string kind, IEnumerable<string> fields)
                {
                    Names(row, CommonFields.Concat(fields));
                    Need(Number(row, "schemaVersion") == 1 && String(row, "domain") == ReductionRoute + "/" + kind &&
                        From<PortfolioKey>(row.GetProperty("portfolio")) == Portfolio && String(row, "participant") == "A" &&
                        From<MarketIdentity>(row.GetProperty("market")) == local.Participant.Market &&
                        From<OwnerIdentity>(row.GetProperty("owner")) == local.Participant.Owner);
                }

                private static void SaleBoundary(JsonElement row, Local book, string kind, string source, int ordinal, int cut,
                    IEnumerable<string> fields)
                {
                    Common(row, book, "owned-reducing-sell-" + kind, EdgeFields.Concat(fields));
                    Need(String(row, "evidenceSource") == source && Number(row, "physicalOrdinal") == ordinal &&
                        Number(row, "cutSlot") == 1 && Number(row, "cut") == cut && String(row, "outputSide") == "sell" &&
                        SaleWindow(book, book.Tape.Quotes[cut - 1]));
                }

                private static ReductionCapture BindReduction(byte[] raw, bool mandate, Candidate a2, LifeWire a4, LifeWire a5,
                    Local book, FrontierWire[] frontiers, HashSet<string> ids)
                {
                    using var doc = JsonDocument.Parse(Lines(raw, 1, 1, MaxRole)[0], Elements);
                    var e = doc.RootElement;
                    Common(e, book, "local-reduction-capture", ["protocol","priorImmutableBuy","ordered"]);
                    Need(ReductionBounds(book) is not null);
                    Need(String(e, "protocol") == ReductionProtocol);
                    var root = BindRoot(e.GetProperty("priorImmutableBuy"));
                    Need(root == new ReductionRoot(a2.Order,a2.NativeSubmitId,a4.NativeActionId,4,3,RootReceiptPin,OriginalFillUnits,
                        OriginalFillPrice,a5.NativeActionId,5,4,ClosedBuyPin));
                    var list = e.GetProperty("ordered");
                    Need(list.ValueKind == JsonValueKind.Array && list.GetArrayLength() == (mandate ? 2 : 0));
                    if (!mandate) return new(root, null, null);

                    var a8 = list[0]; var a9 = list[1];
                    var q8 = book.Tape.Quotes[7]; var q9 = book.Tape.Quotes[8];
                    SaleBoundary(a8, book, "intent", SaleAuthority, 1, 8, SaleTermFields);
                    SaleBoundary(a9, book, "fill", SaleFillAuthority, 2, 9, SaleFillFields);
                    var generation = From<OrderVersion>(a8.GetProperty("order"));
                    var intent = String(a8,"intentId"); var mandateId = String(a8,"authorityId"); var action = String(a8,"nativeActionId");
                    long source = Number(a8,"authoritySourceOffsetTicks"), receipt = Number(a8,"authorityObservedReceiptOffsetTicks");
                    int units = checked((int)Number(a8,"wholeUnits"));
                    int required = checked((int)Number(a8,"positiveLocalHeldRequirement"));
                    Need(intent == "AMF-REDUCE-A8" && mandateId == "AMF-A-REDUCTION-MANDATE" && action == "AMF-SELL-A8" &&
                        generation == new OrderVersion("AMF-ORDER-AEXIT8",2) && generation != root.BuyOrder &&
                        new[] {intent, mandateId, action, generation.OrderId}.All(ids.Add) && BindRoot(a8.GetProperty("priorImmutableBuy")) == root &&
                        units == 2 && required == root.OriginalNativeWholeUnits && units < required && a8.GetProperty("requiresEmptyOwnSlot").GetBoolean() &&
                        q8.Audit.EntryDataReady && String(a8,"rawOwnQuoteLfSha256") == q8.Pin &&
                        source > book.Tape.Quotes[6].Clock.Receiver && source <= receipt && receipt < q8.Clock.Receiver &&
                        Number(a8,"pairedReceiverOffsetTicks") == q8.Clock.Receiver &&
                        From<OwnRef>(frontiers[7].Ordered[0]) == new OwnRef("ownReducingReceipt","A",mandateId));
                    var accepted = new SaleAccepted(intent,mandateId,generation,action,5,8,q8.Clock.Event,q8.Clock.Receiver,q8.Pin,SaleSubmitPin);
                    var capacity = String(a9,"evidenceId"); var fill = String(a9,"nativeActionId");
                    int offered = checked((int)Number(a9,"eligibleWholeUnits"));
                    Need(capacity == "AMF-SELL-CAPACITY-A9" && fill == "AMF-SELLFILL-A9" && ids.Add(capacity) && ids.Add(fill) &&
                        From<OrderVersion>(a9.GetProperty("order")) == accepted.Order && offered == units &&
                        String(a9,"linkedIntentId") == accepted.Intent && String(a9,"linkedAuthorityId") == accepted.Authority &&
                        String(a9,"linkedNativeSubmitId") == accepted.NativeId && Number(a9,"linkedNativeSubmitIndex") == accepted.Index &&
                        Number(a9,"linkedNativeSubmitCut") == accepted.Cut && String(a9,"linkedNativeSubmitLfSha256") == accepted.ReceiptPin &&
                        String(a9,"linkedNativeSubmitQuoteLfSha256") == accepted.QuotePin &&
                        Number(a9,"linkedNativeSubmitEventOffsetTicks") == accepted.Event &&
                        Number(a9,"linkedNativeSubmitReceiverOffsetTicks") == accepted.Receiver &&
                        String(a9,"rawOwnQuoteLfSha256") == q9.Pin && Number(a9,"eventOffsetTicks") == q9.Clock.Event &&
                        Number(a9,"receiptOffsetTicks") == q9.Clock.Receiver &&
                        q9.Audit.EntryDataReady && q9.Clock.Event > accepted.Receiver && q9.Clock.Receiver > accepted.Receiver &&
                        From<OwnRef>(frontiers[8].Ordered[0]) == new OwnRef("ownReducingReceipt","A",capacity));
                    return new(root,new(intent,mandateId,action,generation,units,required,q8.Pin,source,receipt,q8.Clock.Receiver),
                        new(capacity,fill,offered,accepted,q9.Pin,q9.Clock.Event,q9.Clock.Receiver));
                }

                private static void VerifyClosedRoot(LifeDecision? closed, ReductionRoot root)
                {
                    Need(closed?.Edge is {} actual && actual.Cut == root.ClosedBuyConfirmCut && actual.ActionId == root.ClosedBuyConfirmId &&
                        LinePin(actual.RawLine) == root.ClosedBuyConfirmLfSha256 &&
                        actual.After is { Working: null, LastNativeOrder.Lifecycle: "canceled", LastNativeOrder.Outstanding: 0 } &&
                        actual.After.ActualAccepted?.Order == root.BuyOrder && actual.After.Held == root.OriginalNativeWholeUnits);
                }

                private static ReductionCut ObserveReduction(ReductionCapture capture, Local local, Book a, Quote q, bool terminal)
                {
                    ReductionCut Result(string? membership, bool? mandate, bool? capacity, string? status, NativeEdge? edge = null) =>
                        new(q.Cut,membership,mandate,capacity,status,a.ActualSale,edge,a.ReducingEconomics(capture.Root));
                    if (terminal) return Result(null,null,null,null);

                    string current = SaleMembership(local.Membership,q.Clock);
                    var before = a.Read();
                    if (q.Cut == 8)
                    {
                        if (capture.Intent is not {} intent) return Result(current,false,null,"noMandate");
                        Need(SaleWindow(local,q) && q.Audit.EntryDataReady && q.Pin == intent.ReceiptQuotePin &&
                            intent.Source <= intent.Observed && intent.Observed < q.Clock.Receiver && intent.Receiver == q.Clock.Receiver &&
                            before.Working is null && before.Held == intent.RequiredHeld);
                        if (current != "approved") return Result(current,true,null,"withheldMembership");
                        var edge = a.AuthorizeSale(q,capture.Root,intent.Order,intent.Intent,intent.Authority,intent.NativeId,
                            intent.RequiredHeld,intent.Units);
                        Need(a.ActualSale == capture.Offer?.Linked);
                        return Result(current,true,null,"admittedOwnedSell",edge);
                    }

                    Need(q.Cut == 9);
                    if (capture.Offer is not {} offer) return Result(current,null,false,"noOffer");
                    if (a.ActualSale is not {} actual) return Result(current,null,true,"noAcceptedOwnedSell");
                    Need(actual == offer.Linked && SaleWindow(local,q) && q.Audit.EntryDataReady && q.Pin == offer.QuotePin &&
                        q.Clock.Event == offer.Event && q.Clock.Receiver == offer.Receiver &&
                        q.Clock.Event > actual.Receiver && q.Clock.Receiver > actual.Receiver &&
                        before.Working is { Side: "sell", CancelPending: false } && before.Working.OrderId == actual.Order.OrderId);
                    if (current != "approved") return Result(current,null,true,"withheldMembership");
                    return Result(current,null,true,"acceptedOwnedSellFill",a.BookSale(q,actual,offer.NativeId,offer.Units));
                }

                internal static string EvaluateReduction(string[] args, bool enrolled, Action<string, string?, int, string?> trace)
                {
                    var trial = PrepareFlight(args,enrolled,reducing:true);
                    var (flight,own) = RunTrial(trial,trace);
                    Need(own.Length == 3);
                    return JsonSerializer.Serialize(new ReductionResult(flight.SchemaVersion,flight.Domain,flight.Profile,flight.Portfolio,
                        flight.SyntheticOnly,flight.ExecutionAuthority,flight.AuthorizedOpeningCapCents,flight.Cuts,own,flight.Terminals),ResultJson)+"\n";
                }
            }
        }

        private static string EvaluateReducingText(string[] args, bool enrolled, Action<string, string?, int, string?> trace) =>
            AmendmentFence.EvaluateReducing(args,enrolled,trace);

        private static string TestReductionMembershipBoundary(long end, long membershipReceipt, long eventOffset, long receiver) =>
            AmendmentFence.TestReductionMembershipBoundary(end,membershipReceipt,eventOffset,receiver);

        internal static int RunReducingExit(string[] args)
        {
            string answer;
            try { answer=EvaluateReducingText(args,true,static (_,_,_,_)=>{}); }
            catch(Exception e) when(e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException
                or OverflowException or KeyNotFoundException or FormatException or NotSupportedException or System.Security.SecurityException)
            {
                Console.Error.Write("Invalid sealed synthetic funded fenced reducing exit evidence.\n");
                return 2;
            }
            Console.Out.Write(answer);
            return 0;
        }
    }
}
