using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static partial class FundedPrincipal
    {
        private sealed record WorkingReceipt(int SchemaVersion, string Domain, PortfolioKey Portfolio, string Participant,
            MarketIdentity Market, OwnerIdentity Owner, string ExecutionSource, int PhysicalOrdinal, int ObservedAtPhysicalCut,
            int CutSlot, string EvidenceId, string NativeActionId, OrderVersion Order, string Side, string LinkedIntentId,
            string LinkedActualSubmitId, int LinkedAcceptingPhysicalCut, long LinkedAcceptingEventOffsetTicks,
            long LinkedAcceptingReceiverOffsetTicks, string LinkedAcceptingQuoteLfSha256, int ExpectedImmutableLimitCents,
            long EventOffsetTicks, long ReceiptOffsetTicks, string RawOwnQuoteLfSha256, bool? OneShot = null,
            string? ExpectedLiveBefore = null, int? EligibleWholeUnits = null, string? LinkedAcceptedRequestId = null,
            bool? ExpectedCancelPending = null, string? LinkedLastAcceptedFillId = null);

        private sealed partial class Book
        {
            private string? actualWorkingFill;

            internal LifeDecision OwnWorking(WorkingReceipt e, Quote q)
            {
                var before = Read();
                var acceptedTerms = before.ActualAccepted;
                var working = before.Working;
                Need(data.Participant.Code == "B" && acceptedTerms is not null && working is not null &&
                    e.Participant == acceptedTerms.Participant && e.Market == acceptedTerms.Market && e.Owner == acceptedTerms.Owner &&
                    e.Order == acceptedTerms.Order && e.Side == working.Side && e.LinkedIntentId == acceptedTerms.IntentId &&
                    e.LinkedActualSubmitId == acceptedTerms.NativeId && e.LinkedAcceptingPhysicalCut == acceptedTerms.Cut &&
                    e.LinkedAcceptingEventOffsetTicks == acceptedTerms.Event && e.LinkedAcceptingReceiverOffsetTicks == acceptedTerms.Receiver &&
                    e.LinkedAcceptingQuoteLfSha256 == acceptedTerms.RawQuoteLfSha256 &&
                    e.ExpectedImmutableLimitCents == acceptedTerms.LimitCents && e.ObservedAtPhysicalCut == q.Cut &&
                    e.RawOwnQuoteLfSha256 == q.Pin && e.EventOffsetTicks == q.Clock.Event && e.ReceiptOffsetTicks == q.Clock.Receiver &&
                    q.Clock.Event > acceptedTerms.Receiver && q.Clock.Receiver > acceptedTerms.Receiver);

                string command;
                PaperOrder expected;
                PaperFill? fill = null;
                int? units = null;
                int nextHeld = held, nextPaid = paid;
                if (e.OneShot == true)
                {
                    Need(actualRequest is null && actualWorkingFill is null &&
                        working is { Lifecycle: "open", CancelPending: false, Filled: 0, Outstanding: > 0 });
                    command = "requestCancel";
                    expected = working with { CancelPending = true };
                }
                else if (e.EligibleWholeUnits is int qty)
                {
                    Need(actualWorkingFill is null && working.Filled == 0 && qty > 0 && qty < working.Outstanding &&
                        e.ExpectedCancelPending == working.CancelPending && e.LinkedAcceptedRequestId == actualRequest &&
                        working.CancelPending == (actualRequest is not null) && q.Audit.EntryDataReady &&
                        SyntheticBuyGrid.AskPermitted(q.Ask, acceptedTerms.LimitCents));
                    command = "fill";
                    units = qty;
                    expected = working with { Filled = checked(working.Filled + qty), Outstanding = checked(working.Outstanding - qty),
                        Lifecycle = "partial" };
                    fill = new(e.NativeActionId, working.OrderId, "buy", qty, q.Audit.Quote.Ask);
                    nextHeld = checked(held + qty);
                }
                else
                {
                    Need(actualRequest is not null && e.LinkedAcceptedRequestId == actualRequest && actualWorkingFill is not null &&
                        e.LinkedLastAcceptedFillId == actualWorkingFill &&
                        working is { Lifecycle: "partial", CancelPending: true, Outstanding: > 0 });
                    // A bound terminal confirmation neither computes nor consults a current price.
                    command = "confirmCancel";
                    expected = working with { Canceled = checked(working.Canceled + working.Outstanding), Outstanding = 0,
                        Lifecycle = "canceled", CancelPending = false };
                }
                var cmd = new PaperAction(q.Cut, command, e.NativeActionId, working.OrderId, null, units);
                var actual = Apply(cmd, q);
                if (fill is not null)
                {
                    Need(actual.Receipt.Fill is { } booked && booked == fill);
                    var bookedFill = actual.Receipt.Fill ?? throw Bad();
                    nextPaid = checked(paid + checked(bookedFill.Units * Cents(bookedFill.Price)));
                }
                var edge = Accept(cmd, q, before, expected, fill, nextHeld, nextPaid, acceptedTerms, actual);
                if (command == "requestCancel") actualRequest = actual.Receipt.Id;
                if (fill is not null) actualWorkingFill = actual.Receipt.Id;
                return new(command, "accepted", e.EvidenceId, edge);
            }
        }

        private static partial class AmendmentFence
        {
            internal static string EvaluateInFlight(string[] args, bool enrolled, Action<string, string?, int, string?> trace) =>
                InFlightStudy.Evaluate(args, enrolled, trace);

            private static partial class InFlightStudy
            {
                private const string FlightRoute = "egm-synthetic-funded-inflight-amendment-v1";
                private const string FlightProtocol = "owned-working-order-receipts-v1";
                private const string BRequestAuthority = "synthetic-amend-fence-inflight-request-b";
                private const string BFillAuthority = "synthetic-amend-fence-inflight-execution-b";
                private const string BTerminalAuthority = "synthetic-amend-fence-inflight-terminal-b";
                private const int FlightCuts = 9;
                private const long FlightClosing = 14_500_000;
                private static readonly long[] FlightReceivers = [..Receivers[..7],13_600_000,FlightClosing];
                private static readonly WireShape FlightShape = Shape with { Cuts = FlightCuts, Close = FlightClosing };
                private static readonly string[] FlightRoles = [..Roles, "B/executions"];
                private static readonly Dictionary<string, string> FlightEnrollment = new(StringComparer.Ordinal)
                {
                    ["request-fill-confirm"] = "be4be98e93f51bb1c66b7cea87e5103d13e3676b72000b5334eb3e0ed65376ad",
                    ["fill-no-request"] = "54f560686c7a1d3169962f42f3de32230bcc4593aca0ba4027cccb4e30ab56b2"
                };
                private sealed record FlightContract(int SchemaVersion, string Domain, PortfolioKey Portfolio, string OriginAtUtc,
                    int PhysicalCutCount, int MaxQuoteAgeMs, long MaxAllowanceSourceAgeTicks, long TerminalReceiverTicks,
                    ContractParticipant[] ScopeRoster, string PolicySource, string ARequestAuthoritySource, string AFillAuthoritySource,
                    string ATerminalAuthoritySource, PrintRules PrintRules, bool SyntheticOnly, bool ExecutionAuthority,
                    string CorrectionSource, string CoverageSource, string CorrectionProtocol, string BLifecycleProtocol,
                    string BRequestAuthoritySource, string BFillAuthoritySource, string BTerminalAuthoritySource);
                private sealed record FlightTrial(string Profile, OpeningWire Opening, Local[] Books, Cut[] Frames, Delivery[] Deliveries,
                    Watermark[] Watermarks, WorkingReceipt[] WorkingReceipts, ReductionCapture? Reduction);

                private static readonly string[] WorkingFields =
                    ["schemaVersion","domain","portfolio","participant","market","owner","executionSource","physicalOrdinal",
                     "observedAtPhysicalCut","cutSlot","evidenceId","nativeActionId","order","side","linkedIntentId","linkedActualSubmitId",
                     "linkedAcceptingPhysicalCut","linkedAcceptingEventOffsetTicks","linkedAcceptingReceiverOffsetTicks",
                     "linkedAcceptingQuoteLfSha256","expectedImmutableLimitCents","eventOffsetTicks","receiptOffsetTicks","rawOwnQuoteLfSha256"];

                private static WorkingReceipt[] BindWorkingReceipts(byte[] raw, bool requestArm, Candidate accepting, Tape tape,
                    FrontierWire[] front, HashSet<string> ids)
                {
                    int count = requestArm ? 3 : 1;
                    var rows = Lines(raw, count, count, 2800);
                    var result = new WorkingReceipt[count];
                    string? request = null, fill = null;
                    var acceptedQuote = tape.Quotes[5];
                    for (int i = 0; i < rows.Length; ++i)
                    {
                        using var doc = JsonDocument.Parse(rows[i], Elements);
                        var el = doc.RootElement;
                        string kind = requestArm ? i switch { 0 => "request", 1 => "fill", _ => "confirm" } : "fill";
                        string[] tail = kind switch
                        {
                            "request" => ["oneShot","expectedLiveBefore"],
                            "fill" => ["eligibleWholeUnits","linkedAcceptedRequestId","expectedCancelPending"],
                            _ => ["linkedAcceptedRequestId","linkedLastAcceptedFillId","expectedLiveBefore"]
                        };
                        Names(el, WorkingFields.Concat(tail));
                        var e = From<WorkingReceipt>(el);
                        int cut = kind == "confirm" ? 8 : 7;
                        int slot = requestArm && kind == "fill" ? 2 : 1;
                        var q = tape.Quotes[cut - 1];
                        string authority = kind switch { "request" => BRequestAuthority, "fill" => BFillAuthority, _ => BTerminalAuthority };
                        Need(e is { SchemaVersion: 1, Participant: "B", Side: "buy", LinkedAcceptingPhysicalCut: 6 } &&
                            e.Domain == FlightRoute + "/owned-" + kind && e.Portfolio == Portfolio &&
                            e.Market == accepting.Market && e.Owner == accepting.Owner && e.Order == accepting.Order &&
                            e.ExecutionSource == authority && e.PhysicalOrdinal == i + 1 && e.ObservedAtPhysicalCut == cut && e.CutSlot == slot &&
                            e.LinkedIntentId == accepting.IntentId && e.LinkedActualSubmitId == accepting.NativeSubmitId &&
                            e.LinkedAcceptingEventOffsetTicks == acceptedQuote.Clock.Event &&
                            e.LinkedAcceptingReceiverOffsetTicks == accepting.CohortReceiverOffsetTicks &&
                            e.LinkedAcceptingQuoteLfSha256 == accepting.RawOwnQuoteLfSha256 &&
                            e.ExpectedImmutableLimitCents == accepting.ImmutableLimitCents && e.EventOffsetTicks == q.Clock.Event &&
                            e.ReceiptOffsetTicks == q.Clock.Receiver && e.RawOwnQuoteLfSha256 == q.Pin &&
                            q.Clock.Event > acceptedQuote.Clock.Receiver && q.Clock.Receiver > acceptedQuote.Clock.Receiver &&
                            Id(e.EvidenceId) && ids.Add(e.EvidenceId) && Id(e.NativeActionId) && ids.Add(e.NativeActionId));
                        Need(front[cut-1].Ordered.Length >= slot &&
                            From<OwnRef>(front[cut-1].Ordered[slot-1]) == new OwnRef("ownWorkingLifecycleReceipt", "B", e.EvidenceId));
                        switch (kind)
                        {
                            case "request":
                                Need(e is { OneShot: true, ExpectedLiveBefore: "openUnfilled" });
                                request = e.NativeActionId;
                                break;
                            case "fill":
                                Need(e.EligibleWholeUnits == 3 && e.LinkedAcceptedRequestId == request &&
                                    e.ExpectedCancelPending == (request is not null) && q.Audit.EntryDataReady &&
                                    SyntheticBuyGrid.AskPermitted(q.Ask, accepting.ImmutableLimitCents));
                                fill = e.NativeActionId;
                                break;
                            case "confirm":
                                Need(request is not null && e.LinkedAcceptedRequestId == request && fill is not null &&
                                    e.LinkedLastAcceptedFillId == fill && e.ExpectedLiveBefore == "partiallyFilledCancelPending" &&
                                    q.Audit.Result == QuoteResult.StaleQuote);
                                break;
                        }
                        result[i] = e;
                    }
                    return result;
                }

                private static FlightTrial PrepareFlight(string[] args, bool enrolled, bool reducing = false)
                {
                    string domain = reducing ? ReductionRoute : FlightRoute;
                    WireShape shape = reducing ? ReductionShape : FlightShape;
                    long[] receivers = reducing ? ReductionReceivers : FlightReceivers;
                    int cuts = shape.Cuts;
                    var (plan, raw) = ReadEnrollment(args, enrolled, reducing ? ReductionRoles : FlightRoles,
                        reducing ? ReductionEnrollment : FlightEnrollment, domain + "/plan", cuts);
                    string contractLine = Lines(raw[0], 1, 1, MaxRole)[0];
                    var c = reducing ? ReadReductionContract(contractLine) : From<FlightContract>(contractLine);
                    Need(c is { SchemaVersion: 1, OriginAtUtc: Stamp,
                        MaxQuoteAgeMs: QuoteAge, MaxAllowanceSourceAgeTicks: AllowanceAge,
                        PolicySource: PolicyAuthority, ARequestAuthoritySource: RequestAuthority, AFillAuthoritySource: FillAuthority,
                        ATerminalAuthoritySource: TerminalAuthority, SyntheticOnly: true, ExecutionAuthority: false,
                        CorrectionSource: CorrectionAuthority, CoverageSource: CoverageAuthority, CorrectionProtocol: Protocol,
                        BLifecycleProtocol: FlightProtocol, BRequestAuthoritySource: BRequestAuthority, BFillAuthoritySource: BFillAuthority,
                        BTerminalAuthoritySource: BTerminalAuthority } && c.Portfolio == Portfolio && c.Domain == domain + "/contract" &&
                        c.PhysicalCutCount == cuts && c.TerminalReceiverTicks == shape.Close &&
                        c.PrintRules == new PrintRules(Lookback, MinCount, MinLots) && c.ScopeRoster.SequenceEqual(Owners.Select(p =>
                            new ContractParticipant(p.Code, p.Rank, p.Market, p.Owner, p.Sources, LocalCeiling, ExpectedGrid))));
                    var opening = From<OpeningWire>(Lines(raw[1], 1, 1, MaxRole)[0]);
                    Need(opening is { SchemaVersion: 1, Domain: Wire + "/portfolio-opening", EvidenceSource: PolicyAuthority,
                        PhysicalCut: 1, MaximumFundedPrincipalCents: 1889 } && opening.Portfolio == Portfolio &&
                        Id(opening.InitialAuthorityId) && Id(opening.ObservationId) && opening.SourceOffsetTicks > 0 &&
                        opening.SourceOffsetTicks <= opening.ReceiptOffsetTicks && opening.ReceiptOffsetTicks < receivers[0] &&
                        opening.Opening.SequenceEqual(Owners.Select(p => new RosterEntry(p.Code, p.Market, p.Owner, 0, null, 0, 0))));
                    var identifiers = new HashSet<string>(StringComparer.Ordinal) {opening.InitialAuthorityId,opening.ObservationId};
                    Need(identifiers.Count == 2);
                    Tape[] tapes = [BindQuotes(Owners[0], raw[3], plan.Roles[3].Sha256, shape),
                        BindQuotes(Owners[1], raw[10], plan.Roles[10].Sha256, shape)];
                    var front = Lines(raw[2], cuts, cuts, 4200).Select(From<FrontierWire>).ToArray();
                    bool requestArm = plan.Profile == "request-fill-confirm";
                    bool mandate = reducing && plan.Profile != "no-reducing-authority";
                    int[] orderedCounts = reducing ? [0,1,1,1,1,1,1,mandate?1:0,mandate?1:0,0]
                        : [0,1,1,1,1,1,requestArm?2:1,requestArm?1:0,0];
                    for (int i = 0; i < cuts; ++i)
                    {
                        var f = front[i];
                        var frontierDomain = (i < 6 ? Route : i == 6 ? FlightRoute : domain) + "/cohort-frontier";
                        Need(f is { SchemaVersion: 1, Quotes.Length: 2 } && f.Domain == frontierDomain && f.Portfolio == Portfolio &&
                            f.PhysicalCut == i+1 && f.CohortReceiverOffsetTicks == receivers[i] &&
                            f.Terminal == (i == cuts-1) && f.Ordered.Length == orderedCounts[i]);
                        for (int j = 0; j < 2; ++j)
                        {
                            var q=tapes[j].Quotes[i]; var p=Owners[j];
                            Need(f.Quotes[j] == new QuoteRef(p.Code,p.Market,q.Cut,q.Pin) && q.Clock.Receiver == f.CohortReceiverOffsetTicks);
                        }
                    }
                    Candidate Proposal(int book, int cut, string token, int generation)
                    {
                        var b = From<Candidate>(front[cut-1].Ordered[0]); var p=Owners[book]; var q=tapes[book].Quotes[cut-1];
                        Need(b is { SchemaVersion: 1, Domain: Wire + "/buy-proposal", Side: "buy", ImmutableLimitCents: 105 } &&
                            b.Portfolio == Portfolio && b.Participant == p.Code && b.Market == p.Market && b.Owner == p.Owner &&
                            b.AuthorizedPhysicalCut == cut && b.CohortReceiverOffsetTicks == q.Clock.Receiver && b.RawOwnQuoteLfSha256 == q.Pin &&
                            b.IntentId == "AMF-INTENT-"+token && b.Order == new OrderVersion("AMF-ORDER-"+token,generation) &&
                            b.NativeSubmitId == "AMF-SUBMIT-"+token && b.AuthorityId == "AMF-AUTH-"+token &&
                            new[] {b.IntentId,b.Order.OrderId,b.NativeSubmitId,b.AuthorityId}.All(identifiers.Add));
                        return b;
                    }
                    var a2=Proposal(0,2,"A2",1); var b6=Proposal(1,6,"B6",4);
                    var lifecycle = Lines(raw[17], 3, 3, 1900);
                    LifeWire Life(int i, string? request)
                    {
                        var l = ValidateLifecycle(lifecycle[i], a2, tapes[0], i + 1, identifiers, request, shape,
                            RequestAuthority, FillAuthority, TerminalAuthority);
                        Need(From<OwnRef>(front[l.ObservedAtPhysicalCut-1].Ordered[0]) == new OwnRef("ownLifecycleReceipt","A",l.EvidenceId));
                        return l;
                    }
                    var x3=Life(0,null); var x4=Life(1,x3.NativeActionId); var x5=Life(2,x3.NativeActionId);
                    var aq4=tapes[0].Quotes[3];
                    Need(x4 is { NativeActionId: "AMF-FILL-A", EligibleWholeUnits: OriginalFillUnits } &&
                        aq4 is { Ask: OriginalFillPrice, Audit.EntryDataReady: true } && aq4.Clock.Event > receivers[1]);
                    var root=new Root(a2,x4,aq4);
                    var deliveries=BindCorrections(raw[18],root,identifiers);
                    var marks=BindWatermarks(raw[19],root,deliveries,identifiers);
                    Need(deliveries.Length == 2 && deliveries[0].PhysicalReceiptOffsetTicks == receivers[5] &&
                        deliveries[1].PhysicalReceiptOffsetTicks < receivers[6] && marks[0].ThroughInclusive == receivers[5]-1 &&
                        marks[1].ThroughInclusive == receivers[6]-1 && marks[0].LogicalHighwater == 0 && marks[1].LogicalHighwater == 1);
                    var working=BindWorkingReceipts(raw[20],requestArm,b6,tapes[1],front,identifiers);
                    Local[] books=[BindLocal(Owners[0],tapes[0],raw,3,[a2],identifiers,shape),
                        BindLocal(Owners[1],tapes[1],raw,10,[b6],identifiers,shape)];
                    var reduction = reducing ? BindReduction(raw[21], mandate, a2, x4, x5, books[0], front, identifiers) : null;
                    var frames = receivers.Select((r, i) => new Cut(i + 1, r, i + 1 == cuts,
                        i switch { 2 => x3, 3 => x4, 4 => x5, _ => null },
                        i switch { 1 => a2, 5 => b6, _ => null }, null)).ToArray();
                    return new(plan.Profile,opening,books,frames,deliveries,marks,working,reduction);
                }

                private sealed record FlightFrame(int Cut, long ReceiverOffsetTicks, bool Terminal, string PolicyStatus, CorrectionView? Corrections,
                    CorrectionView? PriorObservedCorrection, Funded? BeforeLocal, LifeDecision? Local, LifeDecision[] BOwned,
                    Funded? AfterLocal, Decision? NewCandidate, Funded? Final, ObservedBook[] NativeBooks);
                private sealed record FlightResult(int SchemaVersion, string Domain, string Profile, PortfolioKey Portfolio, bool SyntheticOnly,
                    bool ExecutionAuthority, int AuthorizedOpeningCapCents, FlightFrame[] Cuts, NativeTerminal[] Terminals);

                internal static string Evaluate(string[] args, bool enrolled, Action<string, string?, int, string?> trace)
                {
                    var trial=PrepareFlight(args,enrolled);
                    var result=RunTrial(trial,trace);
                    return JsonSerializer.Serialize(result.Flight,ResultJson)+"\n";
                }

                private static (FlightResult Flight, ReductionCut[] Reductions) RunTrial(FlightTrial trial,
                    Action<string, string?, int, string?> trace)
                {
                    var shape = trial.Reduction is null ? FlightShape : ReductionShape;
                    using var a=new Book(trial.Books[0],trace,shape);
                    using var b=new Book(trial.Books[1],trace,shape);
                    Book[] books=[a,b];
                    var output=new List<FlightFrame>(shape.Cuts);
                    var outcomes = new List<ReductionCut>(3);
                    var consumed=new HashSet<string>(StringComparer.Ordinal);
                    int cap=trial.Opening.MaximumFundedPrincipalCents;
                    bool originalSeen=false, unreconciled=false;
                    CorrectionView? soleObservation=null;
                    foreach(var f in trial.Frames)
                    {
                        Quote[] q=[a.Observe(f.Physical),b.Observe(f.Physical)];
                        Need(q.All(x=>x.Clock.Receiver==f.Receiver));
                        CorrectionView? now=null, prior=null;
                        string status=f.Terminal ? "notEvaluated" : unreconciled ? "correctionUnreconciled" : "known";
                        if(f.Physical is 6 or 7)
                        {
                            Need(originalSeen);
                            (now,unreconciled,status)=ObserveCorrection(trial.Deliveries,trial.Watermarks[f.Physical-6],f.Receiver,unreconciled);
                            if(unreconciled)
                            {
                                soleObservation=now;
                                trace("fence",null,f.Physical,now?.First?.Amendment.AmendmentId);
                            }
                        }
                        else if(!f.Terminal && unreconciled) prior=soleObservation;
                        bool known=status=="known";
                        var before=AccountReading(books,cap,known);
                        var aEvent=f.Lifecycle is null ? null : a.Own(f.Lifecycle,q[0]);
                        if(f.Physical==4)
                        {
                            Need(aEvent?.Edge is {} original && original.After.Held==OriginalFillUnits &&
                                original.After.ActualPaidCents==checked(OriginalFillUnits*OriginalFillPrice) &&
                                PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(original.RawLine))==RootReceiptPin);
                            originalSeen=true;
                        }
                        if (trial.Reduction is {} captured)
                        {
                            if (f.Physical == 5) VerifyClosedRoot(aEvent, captured.Root);
                            if (f.Physical >= 8)
                            {
                                Need(unreconciled && !known && originalSeen);
                                outcomes.Add(ObserveReduction(captured, trial.Books[0], a, q[0], f.Terminal));
                            }
                        }
                        var bEvents=new List<LifeDecision>(2);
                        foreach(var e in trial.WorkingReceipts.Where(x=>x.ObservedAtPhysicalCut==f.Physical))
                        {
                            Need(unreconciled && !known);
                            bEvents.Add(b.OwnWorking(e,q[1]));
                        }
                        var after=AccountReading(books,cap,known);
                        Decision? next=null;
                        if(f.Proposal is {} proposal)
                        {
                            Need(after is not null && known && consumed.Add(proposal.IntentId));
                            int slot=proposal.Participant=="A"?0:1;
                            trace("consume",proposal.Participant,f.Physical,proposal.IntentId);
                            trace("evaluate",proposal.Participant,f.Physical,proposal.IntentId);
                            next=FundedPrincipal.Evaluate(trial.Books[slot],books[slot],proposal,q[slot],after);
                            Need(next.Edge is not null && next.Disposition=="admitted");
                        }
                        var final=AccountReading(books,cap,known);
                        var view=q.Select((x,i)=>new ObservedBook(Owners[i].Code,
                            new(x.Audit.Result.ToString(),x.Clock.Event,x.Clock.Receiver,x.Bid,x.Ask,x.Pin),books[i].Read())).ToArray();
                        output.Add(new(f.Physical,f.Receiver,f.Terminal,status,now,prior,before,aEvent,bEvents.ToArray(),after,next,final,view));
                    }
                    NativeTerminal[] terminal=[a.Finish(),b.Finish()];
                    Need(originalSeen && unreconciled && consumed.Count==2);
                    return (new FlightResult(1,(trial.Reduction is null ? FlightRoute : ReductionRoute)+"/result",
                        trial.Profile,Portfolio,true,false,cap,output.ToArray(),terminal), outcomes.ToArray());
                }
            }
        }

        private static string EvaluateInFlightText(string[] args, bool enrolled, Action<string, string?, int, string?> trace) =>
            AmendmentFence.EvaluateInFlight(args,enrolled,trace);

        internal static int RunInFlight(string[] args)
        {
            string answer;
            try { answer=EvaluateInFlightText(args,true,static (_,_,_,_)=>{}); }
            catch(Exception e) when(e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException
                or OverflowException or KeyNotFoundException or FormatException or NotSupportedException or System.Security.SecurityException)
            {
                Console.Error.Write("Invalid sealed synthetic funded in-flight amendment evidence.\n");
                return 2;
            }
            Console.Out.Write(answer);
            return 0;
        }
    }
}
