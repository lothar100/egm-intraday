using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.PrivateSizing;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static readonly JsonSerializerOptions ResultJson = new(QuoteReplayReader.Json) { MaxDepth = 20 };
    private sealed record MembershipProof(string Revision,string ReceiptId,string Source,long Published,long Received,long From,long UntilExclusive);
    private sealed record CalendarProof(string ReceiptId,string Source,long Published,long Received,long? Open,long? Cutoff,long? End);
    private sealed record PrintProof(string ReceiptId,string Source,long FromOpen,long ThroughInclusive,long Published,long Received);
    private sealed record PrintVersion(string Id,int Revision,long Event,long FirstReceipt,int Quantity);
    private sealed record MemberCell(string State,string Reason,MembershipProof? Proof);
    private sealed record CalendarCell(string State,string Reason,CalendarProof? Proof);
    private sealed record LiquidityCell(string State,string Reason,long Lower,long Upper,int? Count,int? Lots,PrintProof? Proof,PrintVersion[]? Active);
    private sealed record Gates(MemberCell Membership,CalendarCell Calendar,LiquidityCell Prints);
    private sealed record QuoteView(string Result,long Event,long Receiver,int BidCents,int AskCents,string RawLfSha256);
    private sealed record HeldState(int Held,string? Working,int Leaves,int ChargedLeavesCents,int ProjectedOpeningMinusPaidCents);
    private sealed record Terms(string IntentId,MarketIdentity Market,OwnerIdentity Owner,string ContractId,string ContractVersion,
        OrderVersion OrderVersion,int Units,int LimitCents,int AcceptedCut,long AcceptedEvent,long AcceptedReceipt,string AcceptedQuoteLfSha256);
    private sealed record NativeEdge(int Index,int Cut,string ActionId,string Type,string Outcome,OrderVersion Order,
        string? CommandSide,int Units,int? ActualAskCents,int ProjectedPaidCents,long Event,long Receipt,long? PriorSubmitReceipt,
        PaperOrder NativeOrder,int Held,int ReservedBuy,string LedgerLine);
    private sealed record GridView(int Units,int RequestedLimitCents,int ExactOrderNominalCents,int AskValuedCents,int AskCents,
        bool ValidLimitTick,bool ValidQuantityStep,bool MinOk,int PotentialRoom,bool CapOk,bool LocalCeilingOk,bool AskPermitted);

    private sealed record BoundCell(string Name,string Numerator,string Denominator);
    private sealed record Sizing(string Status,BoundCell[]? Bounds=null,string[]? Binders=null,string? RoundedUnits=null);
    private sealed record Decision(string IntentId,string Kind,string Reason,string Authorization,Sizing Arithmetic,Gates? Gates,
        GridView? Grid,Terms? Accepted,NativeEdge? Native);
    private sealed record CutView(int Cut,QuoteView Quote,Decision? Decision,HeldState Book);
    private sealed record Terminal(int PhysicalCuts,int NativeApplies,int NativeFills,HeldState Book,string LedgerComplete);
    private sealed record Report(int SchemaVersion,string Domain,string Profile,bool SyntheticOnly,bool ExecutionAuthority,
        MarketIdentity Market,OwnerIdentity Owner,CutView[] Cuts,Terminal Terminal);

    private static Gates Observe(Input input,EvidenceClock at) =>
        ObserveGates(input.Membership,input.Civil,input.Calendar,input.Window,input.Trade,at);

    private static Gates ObserveGates(MembershipTape membership,CivilRules rules,CalendarRole calendarRole,
        ResolvedCivilWindow window,TradeTape tape,EvidenceClock at)
    {
        var m=membership.At(at);
        var member=m is null?new MemberCell("unknown","membershipUnavailable",null):
            new(m.State=="approved"?"satisfied":"rejected",m.State=="approved"?"observedApproval":"observedRetirement",
                new(m.Revision,m.ReceiptId,m.Owner.Source,m.Published,m.Received,m.Start,m.End));
        var c=calendarRole;var b=window.Bounds;
        string civil=rules.Admit(window,c.ObservedReceiptOffsetTicks,at);
        var calendar=new CalendarCell(civil=="admitted"?"satisfied":civil is "calendarNotObserved" or "calendarUnresolved"?"unknown":"rejected",
            civil switch {"admitted"=>"inEntryWindow","sourceOutsideSession"=>"sourceOutsideEntryWindow","receiptOutsideSession"=>"receiptOutsideEntryWindow",_=>civil},
            civil=="calendarNotObserved"?null:new(c.ReceiptId,c.EvidenceSource,c.SourcePublishedOffsetTicks,c.ObservedReceiptOffsetTicks,
                b?.Open-at.UtcOrigin,b?.Cutoff-at.UtcOrigin,b?.End-at.UtcOrigin));
        var t=tape.Observe(at,Lookback);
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
        private readonly Action<string,int,string?> edge;
        private readonly StringWriter writer=new(CultureInfo.InvariantCulture);
        private readonly PaperOrderProcessor native;
        private readonly Dictionary<string,PaperOrder> seenOrders=new(StringComparer.Ordinal);
        private PaperOrder? active;
        internal Terms? Bound {get;private set;}
        private int cursor,applies,fills,held,cash=Opening;
        private bool ended;
        internal HeldState State=>new(held,active?.OrderId,active?.Outstanding??0,
            active is null?0:checked(active.Outstanding*(Bound??throw Bad()).LimitCents),cash);
        internal int UnitsAtRisk=>checked(held+State.Leaves);

        internal Book(Action<string,int,string?> edge)
        {
            this.edge=edge;
            edge("construct",0,null);
            native=new(new PaperLedger(writer),Cap);CheckState();
        }

        private void CheckState()
        {
            var current=native.ReadControlState();
            Need(current.EntryControl==PaperEntryControl.Open && current.WorkingOrder==active && current.HeldUnits==held &&
                (active is null)==(Bound is null) && held>=0 && UnitsAtRisk<=Cap &&
                cash>=State.ChargedLeavesCents && (active is null || active.Side=="buy" && active.OrderId==Bound!.OrderVersion.OrderId));
        }
        private string Next()
        {
            var all=writer.ToString();var line=all[cursor..];
            Need(line.Length>1 && line[^1]=='\n' && line.IndexOf('\n')==line.Length-1);
            cursor=all.Length;return line;
        }
        internal NativeEdge Submit(Quote q,Proposal p,int units,int nominal)
        {
            // Only verified acceptance installs otherwise valid immutable terms in the active book.
            Need(Bound is null && active is null && !seenOrders.ContainsKey(p.OrderVersion.OrderId) &&
                cash>=nominal && units>0 && p.Owner==Owner && p.ContractId==ContractId && p.ContractVersion==Version &&
                SyntheticBuyGrid.AskPermitted(q.Ask,p.ImmutableLimitCents));
            var terms=new Terms(p.IntentId,Market,p.Owner,p.ContractId,p.ContractVersion,p.OrderVersion,units,p.ImmutableLimitCents,
                q.Cut,q.Clock.Event,q.Clock.Receiver,q.Pin);
            var edge=Apply(q,new PaperAction(q.Cut,"submit",p.NativeId,p.OrderVersion.OrderId,p.Side,units),terms);
            Need(State.ChargedLeavesCents==nominal);
            return edge;
        }
        internal NativeEdge Fill(Quote q,Offer offer,Terms t)
        {
            Need(Bound==t && active?.Outstanding==t.Units && t.Units>0 &&
                t.Owner==offer.Owner && t.ContractId==offer.ContractId && t.ContractVersion==offer.ContractVersion &&
                t.OrderVersion==offer.OrderVersion && t.IntentId==offer.OriginIntentId && t.Market==Market &&
                q.Pin==offer.RawQuoteLfSha256 && q.Cut==offer.QuotePhysicalLine && q.Cut>t.AcceptedCut &&
                q.Clock.Event>t.AcceptedReceipt && q.Clock.Receiver>t.AcceptedReceipt &&
                SyntheticBuyGrid.AskPermitted(q.Ask,t.LimitCents));
            return Apply(q,new PaperAction(q.Cut,"fill",offer.NativeId,t.OrderVersion.OrderId,null,t.Units),t);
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
            edge(command.Type,q.Cut,command.Id);  // actual next instruction crosses the native Apply edge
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
            Need(!ended && data.QuoteLines.Length==Count && data.Cuts[^1].Quote.Audit.Result==QuoteResult.MarketClosed);
            native.Complete(new PaperScenario(data.QuotePin,data.QuoteLines,[]),Age,applies);
            var line=Next();var c=DecodeNative<Complete>(line);
            Need(c is {SchemaVersion:1,Kind:"complete"} && c.Index==applies+1 && c.QuoteSha256==data.QuotePin &&
                c.MaxQuoteAgeMs==Age && c.QuoteCount==Count && c.ActionCount==applies && c.FillCount==fills &&
                c.Position==held && c.WorkingOrderId==State.Working &&
                c.Orders.SequenceEqual(seenOrders.Values.OrderBy(x=>x.OrderId,StringComparer.Ordinal)));
            ended=true;CheckState();
            edge("complete",Count,null);
            return new(c.QuoteCount,applies,fills,State,line);
        }
    }


    private static string StringN(BigInteger n) => n.ToString(CultureInfo.InvariantCulture);
    private static bool Current(AllowWire e,long received) => e.ReceiptOffsetTicks < received &&
        e.SourceOffsetTicks >= received - AllowanceAge;
    private static Decision Decide(Book book, Input input, Quote q, Proposal p)
    {
        Decision No(string why, string authority="notEvaluated", string arithmetic="notEvaluated", Gates? g=null) =>
            new(p.IntentId,p.Kind,why,authority,new(arithmetic),g,null,null,null);
        if (!q.Audit.EntryDataReady)
            return No("quoteUnavailable");
        var gates=Observe(input,q.Clock);
        var vetoes=new[] {gates.Membership.State,gates.Calendar.State,gates.Prints.State};
        if (vetoes.Any(x=>x!="satisfied"))
            return No(vetoes.Contains("rejected")?"entryEligibilityRejected":"entryEligibilityUnavailable",g:gates);
        var f=input.Funds;
        if (!Current(f.Rows[0],q.Clock.Receiver) || f.ApprovedLimitCents is not int limit)
            return No("authorizationUnavailable","unavailable",g:gates);
        if (!f.Rows.Skip(1).All(e=>Current(e,q.Clock.Receiver)) || f.Risk is null || f.Stop is null || f.Stress is null ||
            f.Notional is null || f.Power is null || f.Participation is null)
            return No("evidenceUnavailable","observed","unavailable",gates);
        if (f.Stop <= 0 || f.Stop >= q.Ask || f.Stop >= limit)
            return No("invalidStop","observed","invalidStop",gates);
        (string Name,BigInteger N,BigInteger D)[] bounds =
            [("risk",f.Risk.Value,limit-f.Stop.Value+f.Stress.Value),("notional",f.Notional.Value,limit),
             ("buyingPower",f.Power.Value,limit),("participation",f.Participation.Value,BigInteger.One)];
        var r=ExactSizingBounds.Floor(bounds,input.Grid.Step);
        var solved=new Sizing("exact",bounds.Select(t=>new BoundCell(t.Name,StringN(t.N),StringN(t.D))).ToArray(),
            r.Binders,StringN(r.Rounded));
        Decision Known(string why,GridView? grid=null,Terms? terms=null,NativeEdge? native=null) =>
            new(p.IntentId,p.Kind,why,"observed",solved,gates,grid,terms,native);
        if (r.MinimumIsZero) return Known("knownZero");
        if (r.Rounded.IsZero) return Known("belowLot");
        if (r.Rounded > int.MaxValue) return Known("outsideNativeRange");
        // The fixed cap cannot admit an amount larger than its own maximum; no multiplication overflow
        // on diagnostic quantities from non-admitted variants.
        if (r.Rounded > Cap) return Known("nativeUnitCap");
        var amount=(int)r.Rounded;
        var m=input.Grid.Measure(amount,limit,q.Ask,book.UnitsAtRisk);
        var inspected=new GridView(amount,limit,m.Nominal,m.AskValued,q.Ask,m.ValidLimitTick,m.ValidQuantityStep,m.MinOk,m.Open,
            m.NativeCapOk,m.CashCapOk,m.AskBelowOrAtLimit);
        string? failed=!m.ValidLimitTick?"offPriceTick":!m.ValidQuantityStep?"offQuantityStep":!m.MinOk?"belowMinimumOrderValue":
            !m.NativeCapOk?"nativeUnitCap":!m.CashCapOk?"openingCeiling":!m.AskBelowOrAtLimit?"askOverSubmittedLimit":
            book.State.Working is not null?"workingOrderExists":m.Nominal>book.State.ProjectedOpeningMinusPaidCents?"localPrincipalUnavailable":null;
        if(failed is not null) return Known(failed,inspected);
        var a=book.Submit(q,p,amount,m.Nominal);
        return Known("entrySubmitted",inspected,book.Bound??throw Bad(),a);
    }

    private static Decision Settle(Book book,Quote q,Offer offer)
    {
        Decision Result(string reason, Terms? term=null,NativeEdge? edge=null) =>
            new(offer.OriginIntentId,offer.Kind,reason,"notEvaluated",new("notEvaluated"),null,null,term,edge);
        var t=book.Bound;
        if(t is null || t.IntentId!=offer.OriginIntentId || t.OrderVersion!=offer.OrderVersion)
            return Result("noAcceptedOrigin");
        if(!q.Audit.EntryDataReady || q.Clock.Event<=t.AcceptedReceipt || q.Clock.Receiver<=t.AcceptedReceipt)
            return Result("fillQuoteUnavailable",t);
        if(!SyntheticBuyGrid.AskPermitted(q.Ask,t.LimitCents))
            return Result("aboveAcceptedLimit",t);
        return Result("actualNativeFill",t,book.Fill(q,offer,t));
    }

    private static Report Execute(string[] args,bool enroll,Action<string,int,string?> edge)
    {
        var input=Prepare(args,enroll);
        var book=new Book(edge);
        var rows=new List<CutView>(Count);
        foreach(var c in input.Cuts)
        {
            var q=c.Quote;
            var before=book.State;
            var decision=c.Intent switch
            {
                Proposal p=>Decide(book,input,q,p),
                Offer f=>Settle(book,q,f),
                _=>(Decision?)null
            };
            if(decision?.Native is null)Need(book.State==before);
            rows.Add(new(q.Cut,new(q.Audit.Result.ToString(),q.Clock.Event,q.Clock.Receiver,q.Bid,q.Ask,q.Pin),decision,book.State));
        }
        var terminal=book.Finish(input);
        Need(terminal.NativeApplies==rows.Count(x=>x.Decision?.Native is not null));
        return new(1,Domain+"/result",input.Profile,true,false,Market,Owner,rows.ToArray(),terminal);
    }
    private static int Main(string[] args)
    {
        if(args.FirstOrDefault()=="rehearse-funded-fenced-reducing-exit")
            return FundedPrincipal.RunReducingExit(args[1..]);
        if(args.FirstOrDefault()=="rehearse-funded-inflight-amendment")
            return FundedPrincipal.RunInFlight(args[1..]);
        if(args.FirstOrDefault()=="rehearse-funded-amendment-fence")
            return FundedPrincipal.RunAmendment(args[1..]);
        if(args.FirstOrDefault()=="rehearse-funded-principal")
            return FundedPrincipal.Run(args[1..]);
        if(args.FirstOrDefault()=="rehearse-shared-budget")
            return SharedBudget.Run(args[1..]);
        if(args.FirstOrDefault()=="rehearse-sized-expiry")
            return Timed.Run(args[1..]);
        string output;
        try
        {
            Need(args.Length==21 && args[0]=="rehearse");
            output=JsonSerializer.Serialize(Execute(args[1..],true,static (_,_,_)=>{}),ResultJson);
        }
        catch(Exception e) when(e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException
            or KeyNotFoundException or OverflowException or NotSupportedException or System.Security.SecurityException)
        {
            Console.Error.Write(Refusal+"\n");
            return 2;
        }
        Console.Out.Write(output+"\n");
        return 0;
    }
}
