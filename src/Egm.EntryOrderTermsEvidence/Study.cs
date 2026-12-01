using System.Globalization;
using System.Text.Json;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.EntryOrderTermsEvidence;

internal static partial class Study
{
    private static readonly JsonSerializerOptions ResultJson=new(QuoteReplayReader.Json){MaxDepth=16};
    private sealed record MembershipProof(string Revision,string ReceiptId,string Source,long Published,long Received,long From,long UntilExclusive);
    private sealed record CalendarProof(string ReceiptId,string Source,long Published,long Received,long? Open,long? Cutoff,long? End);
    private sealed record PrintProof(string ReceiptId,string Source,long FromOpen,long ThroughInclusive,long Published,long Received);
    private sealed record PrintVersion(string Id,int Revision,long Event,long FirstReceipt,int Quantity);
    private sealed record MemberCell(string State,string Reason,MembershipProof? Proof);
    private sealed record CalendarCell(string State,string Reason,CalendarProof? Proof);
    private sealed record LiquidityCell(string State,string Reason,long Lower,long Upper,int? Count,int? Lots,PrintProof? Proof,PrintVersion[]? Active);
    private sealed record Gates(MemberCell Membership,CalendarCell Calendar,LiquidityCell Prints);
    private sealed record QuoteView(string Result,long Event,long Receiver,int BidCents,int AskCents,string RawLfSha256);
    private sealed record HeldState(int Held,string? Working,int Leaves,int ChargedLeavesCents,int FictionalPrincipalRemainingCents);
    private sealed record Terms(string IntentId,MarketIdentity Market,OwnerIdentity Owner,string ContractId,string ContractVersion,
        OrderVersion OrderVersion,int Units,int LimitCents,int AcceptedCut,long AcceptedEvent,long AcceptedReceipt,string AcceptedQuoteLfSha256);
    private sealed record NativeEdge(int Index,int Cut,string ActionId,string Type,string Outcome,OrderVersion Order,
        string? CommandSide,int Units,int? PaidAskCents,int BookPaidCents,long Event,long Receipt,long? PriorSubmitReceipt,
        PaperOrder NativeOrder,int Held,int ReservedBuy,string LedgerLine);
    private sealed record GridView(int Units,int RequestedLimitCents,int ExactOrderNominalCents,int AskValuedCents,int AskCents,
        bool ValidLimitTick,bool ValidQuantityStep,bool MinOk,int PotentialRoom,bool CapOk,bool LocalCeilingOk,bool AskPermitted);
    private sealed record Decision(string IntentId,string Kind,string Reason,string TermsStatus,GridView? Grid,Terms? Accepted,NativeEdge? Native,int? ReplayedOriginalCut);
    private sealed record CutView(int Cut,QuoteView Quote,Gates Gates,Decision? Decision,HeldState Book);
    private sealed record Terminal(int PhysicalCuts,int NativeApplies,int NativeFills,HeldState Book,string LedgerComplete);
    private sealed record Report(int SchemaVersion,string Domain,bool SyntheticOnly,bool ExecutionAuthority,
        MarketIdentity Market,OwnerIdentity Owner,string ContractVersion,CutView[] Cuts,Terminal Terminal);

    private static Gates Observe(Input input,EvidenceClock at)
    {
        var m=input.Membership.At(at);
        var member=m is null?new MemberCell("unknown","membershipUnavailable",null):
            new(m.State=="approved"?"satisfied":"rejected",m.State=="approved"?"observedApproval":"observedRetirement",
                new(m.Revision,m.ReceiptId,m.Owner.Source,m.Published,m.Received,m.Start,m.End));
        var c=input.Calendar;var b=input.Window.Bounds;
        string civil=input.Civil.Admit(input.Window,c.ObservedReceiptOffsetTicks,at);
        var calendar=new CalendarCell(civil=="admitted"?"satisfied":civil is "calendarNotObserved" or "calendarUnresolved"?"unknown":"rejected",
            civil switch {"admitted"=>"inEntryWindow","sourceOutsideSession"=>"sourceOutsideEntryWindow","receiptOutsideSession"=>"receiptOutsideEntryWindow",_=>civil},
            civil=="calendarNotObserved"?null:new(c.ReceiptId,c.EvidenceSource,c.SourcePublishedOffsetTicks,c.ObservedReceiptOffsetTicks,
                b?.Open-at.UtcOrigin,b?.Cutoff-at.UtcOrigin,b?.End-at.UtcOrigin));
        var t=input.Trade.Observe(at,Lookback);
        var eligibility=TradeTape.Eligibility(t.Count,t.Lots,MinCount,MinLots);
        var coverage=t.Coverage;
        var liquidity=new LiquidityCell(eligibility=="eligible"?"satisfied":eligibility=="coverageUnavailable"?"unknown":"rejected",
            eligibility=="eligible"?"liquidityEligible":eligibility,t.Lower,t.Upper,t.Count,t.Lots,
            coverage is null?null:new(coverage.Id,coverage.Source,coverage.FromOpen,coverage.ThroughInclusive,coverage.Published,coverage.Received),
            t.Versions?.Select(x=>new PrintVersion(x.Payload.TradeId,x.Payload.Revision,x.Payload.Event,x.FirstReceipt,x.Payload.Quantity)).ToArray());
        return new(member,calendar,liquidity);
    }

    private sealed class Book
    {
        private readonly Action<string> beforeApply;
        private readonly StringWriter writer=new(CultureInfo.InvariantCulture);
        private readonly PaperOrderProcessor native;
        private readonly Dictionary<string,PaperOrder> seenOrders=new(StringComparer.Ordinal);
        private PaperOrder? active;
        internal Terms? Bound {get;private set;}
        private int cursor,applies,fills,held,cash=InitialCash;
        private bool ended;
        internal HeldState State=>new(held,active?.OrderId,active?.Outstanding??0,
            active is null?0:checked(active.Outstanding*(Bound??throw Bad()).LimitCents),cash);
        internal int UnitsAtRisk=>checked(held+State.Leaves);

        internal Book(Action<string> beforeApply)
        {
            this.beforeApply=beforeApply;native=new(new PaperLedger(writer),MaxPotential);CheckState();
        }

        private void CheckState()
        {
            var current=native.ReadControlState();
            Need(current.EntryControl==PaperEntryControl.Open && current.WorkingOrder==active && current.HeldUnits==held &&
                (active is null)==(Bound is null) && held>=0 && UnitsAtRisk<=MaxPotential &&
                cash>=State.ChargedLeavesCents && (active is null || active.Side=="buy" && active.OrderId==Bound!.OrderVersion.OrderId));
        }
        private string Next()
        {
            var all=writer.ToString();var line=all[cursor..];
            Need(line.Length>1 && line[^1]=='\n' && line.IndexOf('\n')==line.Length-1);
            cursor=all.Length;return line;
        }
        internal NativeEdge Submit(Quote q,Proposal p,int nominal)
        {
            // Only verified acceptance installs otherwise valid immutable terms in the active book.
            Need(Bound is null && active is null && !seenOrders.ContainsKey(p.OrderVersion.OrderId) &&
                cash>=nominal && p.Owner==Owner && p.ContractId==ContractId && p.ContractVersion==Version &&
                SyntheticBuyGrid.AskPermitted(q.Ask,p.ImmutableLimitCents));
            var terms=new Terms(p.IntentId,Market,p.Owner,p.ContractId,p.ContractVersion,p.OrderVersion,p.Units,p.ImmutableLimitCents,
                q.Cut,q.Clock.Event,q.Clock.Receiver,q.Pin);
            var edge=Apply(q,new PaperAction(q.Cut,"submit",p.NativeId,p.OrderVersion.OrderId,p.Side,p.Units),terms);
            Need(State.ChargedLeavesCents==nominal);
            return edge;
        }
        internal NativeEdge Fill(Quote q,Offer offer,Terms t)
        {
            Need(Bound==t && active?.Outstanding==offer.Units && t.Units==offer.Units &&
                t.Owner==offer.Owner && t.ContractId==offer.ContractId && t.ContractVersion==offer.ContractVersion &&
                t.OrderVersion==offer.OrderVersion && t.IntentId==offer.OriginIntentId && t.Market==Market &&
                q.Pin==offer.RawQuoteLfSha256 && q.Cut==offer.QuotePhysicalLine && q.Cut>t.AcceptedCut &&
                q.Clock.Event>t.AcceptedReceipt && q.Clock.Receiver>t.AcceptedReceipt &&
                SyntheticBuyGrid.AskPermitted(q.Ask,t.LimitCents));
            return Apply(q,new PaperAction(q.Cut,"fill",offer.NativeId,t.OrderVersion.OrderId,null,offer.Units),t);
        }
        private sealed record ActionReceipt(int SchemaVersion,string Kind,int Index,long Line,QuoteResult QuoteResult,string Type,string Id,
            string OrderId,string? Side,int? Units,string Outcome,string? Reason,int? OriginalIndex,PaperFill? Fill,PaperOrder Order,int Position);
        private sealed record Complete(int SchemaVersion,string Kind,int Index,string QuoteSha256,int MaxQuoteAgeMs,int QuoteCount,
            int ActionCount,int FillCount,int Position,string? WorkingOrderId,PaperOrder[] Orders);
        private static T DecodeNative<T>(string raw) where T:class=>JsonSerializer.Deserialize<T>(raw,ResultJson)??throw Bad();
        private NativeEdge Apply(Quote q,PaperAction command,Terms terms)
        {
            Need(!ended && q.Audit.Line==q.Cut && q.Audit.EntryDataReady && q.Audit.Quote.Instrument==terms.Market.Instrument &&
                q.Audit.Quote.Source==terms.Market.QuoteSource);
            int quantity=command.Units??throw Bad(); var index=checked(applies+1);
            beforeApply(command.Id);  // sole real pre-Apply edge, true local processor immediately follows
            var result=native.Apply(command,index,q.Audit);
            var line=Next();var row=DecodeNative<ActionReceipt>(line);
            Need(row is {SchemaVersion:1,Kind:"action",Outcome:"accepted",Reason:null,OriginalIndex:null} &&
                row.Index==index && row.Line==q.Cut && row.QuoteResult==q.Audit.Result && row.Type==command.Type &&
                row.Id==command.Id && row.OrderId==command.OrderId && row.Side==command.Side && row.Units==quantity &&
                result.Action==command && result.Audit==q.Audit && result.Index==index && result.Outcome==row.Outcome && result.Reason is null);
            int paid=0,nextHeld=held;
            int? cents=null;long? prior=null;
            PaperOrder expect;
            if(command.Type=="submit")
            {
                Need(command.Side=="buy" && row.Fill is null && !result.Filled && active is null && Bound is null);
                expect=new(command.OrderId,"buy",quantity,0,0,quantity,"open",false);
            }
            else
            {
                Need(command.Type=="fill" && command.Side is null && result.Filled);
                var old=active??throw Bad();var fill=row.Fill??throw Bad();
                int price=Cents(fill.Price);
                Need(fill.Id==command.Id && fill.OrderId==command.OrderId && fill.Side=="buy" && fill.Units==quantity &&
                    old.Outstanding==quantity && old.Original==quantity && old.Filled==0 && old.Canceled==0 && !old.CancelPending &&
                    price==q.Ask && SyntheticBuyGrid.AskPermitted(price,terms.LimitCents));
                prior=terms.AcceptedReceipt;cents=price; paid=checked(quantity*price);
                expect=old with {Filled=quantity,Outstanding=0,Lifecycle="filled"};
                nextHeld=checked(held+quantity);
            }
            Need(row.Order==expect && expect.Original==checked(expect.Filled+expect.Canceled+expect.Outstanding) &&
                row.Position==nextHeld && result.HeldAfter==nextHeld && result.ReservedBuyAfter==expect.Outstanding);
            applies=index;held=nextHeld;cash=checked(cash-paid);
            if(cents is not null)fills++;
            active=expect.Outstanding==0?null:expect;Bound=active is null?null:terms;
            seenOrders[command.OrderId]=expect;
            CheckState();
            return new(applies,q.Cut,command.Id,command.Type,row.Outcome,terms.OrderVersion,command.Side,quantity,cents,paid,
                q.Clock.Event,q.Clock.Receiver,prior,expect,held,result.ReservedBuyAfter,line);
        }
        internal Terminal Finish(Input data)
        {
            Need(!ended && data.Quotes.Length==Count && data.Cuts[^1].Quote.Audit.Result==QuoteResult.MarketClosed);
            native.Complete(new PaperScenario(data.QuotePin,data.Quotes,[]),Age,applies);
            var line=Next();var c=DecodeNative<Complete>(line);
            Need(c is {SchemaVersion:1,Kind:"complete"} && c.Index==applies+1 && c.QuoteSha256==data.QuotePin &&
                c.MaxQuoteAgeMs==Age && c.QuoteCount==Count && c.ActionCount==applies && c.FillCount==fills &&
                c.Position==held && c.WorkingOrderId==State.Working &&
                c.Orders.SequenceEqual(seenOrders.Values.OrderBy(x=>x.OrderId,StringComparer.Ordinal)));
            ended=true;CheckState();
            return new(c.QuoteCount,applies,fills,State,line);
        }
    }

    private sealed record Seen(int Cut,Proposal Original,string Result);
    private static Decision DecideNew(Book book,SyntheticBuyGrid grid,Quote q,Gates gates,Proposal p)
    {
        var states=new[]{gates.Membership.State,gates.Calendar.State,gates.Prints.State};
        if(states.Any(x=>x!="satisfied"))
            return new(p.IntentId,p.Kind,states.Contains("rejected")?"withheldRejected":"withheldUnknown","notEvaluated",null,null,null,null);
        var m=grid.Measure(p.Units,p.ImmutableLimitCents,q.Ask,book.UnitsAtRisk);
        var view=new GridView(p.Units,p.ImmutableLimitCents,m.Nominal,m.AskValued,q.Ask,m.ValidLimitTick,m.ValidQuantityStep,m.MinOk,m.Open,
            m.NativeCapOk,m.CashCapOk,m.AskBelowOrAtLimit);
        string? rejection=!m.ValidLimitTick?"offPriceTick":!m.ValidQuantityStep?"offQuantityStep":!m.MinOk?"belowMinimumOrderValue":
            !m.NativeCapOk?"nativeUnitCap":!m.CashCapOk?"openingCeiling":!m.AskBelowOrAtLimit?"askOverSubmittedLimit":
            book.State.Working is not null?"workingOrderExists":m.Nominal>book.State.FictionalPrincipalRemainingCents?"localPrincipalUnavailable":null;
        if(rejection is not null)return new(p.IntentId,p.Kind,rejection,"rejected",view,null,null,null);
        var action=book.Submit(q,p,m.Nominal);
        var accepted=book.Bound??throw Bad();
        return new(p.IntentId,p.Kind,"entrySubmitted","satisfied",view,accepted,action,null);
    }

    private static Decision DecideFill(Book book,Quote q,Offer offer)
    {
        var t=book.Bound;
        if(t is null || t.IntentId!=offer.OriginIntentId || t.OrderVersion!=offer.OrderVersion)
            return new(offer.OriginIntentId,offer.Kind,"noAcceptedOrigin","notApplicable",null,null,null,null);
        string? denial=q.Clock.Event<=t.AcceptedReceipt?"sourceNotStrictlyAfterAcceptingReceipt":
            q.Clock.Receiver<=t.AcceptedReceipt?"receiverNotStrictlyAfterAcceptingReceipt":
            !SyntheticBuyGrid.AskPermitted(q.Ask,t.LimitCents)?"aboveAcceptedLimit":null;
        if(denial is not null)return new(offer.OriginIntentId,offer.Kind,denial,"immutableTermsRetained",null,t,null,null);
        var edge=book.Fill(q,offer,t);
        return new(offer.OriginIntentId,offer.Kind,"actualNativeFill","immutableTermsRetained",null,t,edge,null);
    }

    private static Report Execute(string[] args,bool requireEnrollment,Action<string> edge)
    {
        var data=Prepare(args,requireEnrollment); // no native book or call exists before full immutable raw inputs pass
        var book=new Book(edge);
        var history=new Dictionary<string,Seen>(StringComparer.Ordinal);
        var rows=new List<CutView>(Count);
        foreach(var physical in data.Cuts)
        {
            var q=physical.Quote;var old=book.State;var goals=Observe(data,q.Clock);
            Decision? d=null;
            switch(physical.Intent)
            {
                case Proposal p:
                    history.Add(p.IntentId,new(q.Cut,p,"pending")); // Consume even on a negative decision, before returning it.
                    d=DecideNew(book,data.Grid,q,goals,p);
                    history[p.IntentId]=new(q.Cut,p,d.Reason);
                    break;
                case Offer f:
                    d=DecideFill(book,q,f); // No reinterpretation of a prior actual order as today's entry proposal.
                    break;
                case Replay r:
                    var was=history[r.Original.IntentId];
                    Need(was.Cut==r.OriginalPhysicalCut && was.Original==r.Original && was.Result!="pending");
                    d=new(r.Original.IntentId,r.Kind,"replayed:"+was.Result,"notReevaluated",null,null,null,was.Cut);
                    break;
            }
            if(d?.Native is null)Need(book.State==old);
            rows.Add(new(q.Cut,new(q.Audit.Result==QuoteResult.Ready?"ready":"marketClosed",q.Clock.Event,q.Clock.Receiver,q.Bid,q.Ask,q.Pin),
                goals,d,book.State));
        }
        var terminal=book.Finish(data);
        Need(terminal.NativeApplies==rows.Count(x=>x.Decision?.Native is not null));
        return new(1,Domain+"/result",true,false,Market,Owner,Version,rows.ToArray(),terminal);
    }

    private static int Main(string[] args)
    {
        string result;
        try
        {
            Need(args.Length==19 && args[0]=="rehearse");
            result=JsonSerializer.Serialize(Execute(args[1..],true,static _=>{}),ResultJson);
        }
        catch(Exception e) when(e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException or
            KeyNotFoundException or OverflowException or NotSupportedException or System.Security.SecurityException)
        {
            Console.Error.Write(Refusal+"\n");return 2;
        }
        Console.Out.Write(result+"\n");
        return 0;
    }
}
