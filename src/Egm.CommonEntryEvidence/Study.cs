using System.Globalization;
using System.Text.Json;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.CommonEntryEvidence;

internal static partial class Study
{
    private sealed record MemberProof(string Revision,string ReceiptId,string Source,long Published,long Received,long EffectiveFrom,long EffectiveUntil);
    private sealed record CalendarProof(string ReceiptId,string Source,long Published,long Received,long? Open,long? Cutoff,long? End);
    private sealed record LiquidityProof(string ReceiptId,string Source,long FromOpen,long ThroughInclusive,long Published,long Received);
    private sealed record TradeProof(string Id,int Revision,long Event,long FirstReceipt,int Quantity);
    private sealed record MemberCell(string State,string Reason,MemberProof? Proof);
    private sealed record CalendarCell(string State,string Reason,CalendarProof? Proof);
    private sealed record LiquidityCell(string State,string Reason,int? Count,int? Lots,LiquidityProof? Proof,TradeProof[]? ActiveVersions);
    private sealed record Cells(MemberCell Membership,CalendarCell CivilWindow,LiquidityCell PrintLiquidity);
    private sealed record QuoteView(int Cut,long Source,long Receiver,int BidCents,int AskCents,string RawLfSha256);
    private sealed record Position(int Held,string? Working,int Leaves,long DiagnosticPrincipal);
    private sealed record Admission(string Intent,string Order,long Receiver);
    private sealed record Dispatch(string Intent,string Ruling,NativeEdge? Actual);
    private sealed record NativeEdge(int Ordinal,int Cut,string ActionId,string OrderId,string Type,string Outcome,string Lifecycle,
        int? FillCents,long Source,long Receiver,long? PriorSubmitReceiver,string LedgerLine);
    private sealed record Projection(int Cut,QuoteView Quote,Cells Rules,Dispatch? Decision,Position Position);
    private sealed record Terminal(int CutCount,int ApplyCount,int Fills,Position Position,string LedgerComplete);
    private sealed record Report(int SchemaVersion,string Domain,bool SyntheticOnly,bool ExecutionAuthority,Projection[] Cuts,Terminal Terminal);

    private static Cells Evaluate(Input p,EvidenceClock frame)
    {
        // All three selectors receive the same native scoped frontier, not cached truth values or report joins.
        var member=p.Membership.At(frame);
        var membership=member is null?new MemberCell("unknown","membershipUnavailable",null):
            new(member.State=="approved"?"satisfied":"rejected",member.State=="approved"?"observedApproval":"observedRetirement",
                new(member.Revision,member.ReceiptId,member.Owner.Source,member.Published,member.Received,member.Start,member.End));
        var state=p.Civil.Admit(p.Window,p.Calendar.ObservedReceiptOffsetTicks,frame);
        var c=p.Calendar;var b=p.Window.Bounds;
        string civilReason=state switch
        {
            "admitted"=>"inEntryWindow","sourceOutsideSession"=>"sourceOutsideEntryWindow",
            "receiptOutsideSession"=>"receiptOutsideEntryWindow",_=>state
        };
        var civil=new CalendarCell(state=="admitted"?"satisfied":state is "calendarNotObserved" or "calendarUnresolved"?"unknown":"rejected",
            civilReason,state=="calendarNotObserved"?null:new(c.ReceiptId,c.EvidenceSource,c.SourcePublishedOffsetTicks,
                c.ObservedReceiptOffsetTicks,b?.Open-frame.UtcOrigin,b?.Cutoff-frame.UtcOrigin,b?.End-frame.UtcOrigin));
        var liquidity=p.Trade.Observe(frame,Lookback);
        var eligible=TradeTape.Eligibility(liquidity.Count,liquidity.Lots,MinCount,MinLots);
        var covered=liquidity.Coverage;
        var liquid=new LiquidityCell(eligible=="eligible"?"satisfied":eligible=="coverageUnavailable"?"unknown":"rejected",
            eligible=="eligible"?"liquidityEligible":eligible,liquidity.Count,liquidity.Lots,
            covered is null?null:new(covered.Id,covered.Source,covered.FromOpen,covered.ThroughInclusive,covered.Published,covered.Received),
            liquidity.Versions?.Select(k=>new TradeProof(k.Payload.TradeId,k.Payload.Revision,k.Payload.Event,k.FirstReceipt,k.Payload.Quantity)).ToArray());
        return new(membership,civil,liquid);
    }

    private sealed class Book
    {
        private readonly Action<string> edge;
        private readonly StringWriter stream=new(CultureInfo.InvariantCulture);
        private readonly PaperOrderProcessor native;
        private readonly Dictionary<string,PaperOrder> orders=new(StringComparer.Ordinal);
        private int read,applies,fills,held;
        private long cash=StartPrincipal;
        private PaperOrder? working;
        private Admission? admission;
        private bool ended;
        private Book(Action<string> watch){edge=watch;native=new(new PaperLedger(stream),MaxPosition);CheckState();}
        internal static Book Open(Action<string> watch)=>new(watch);
        internal Admission? Current=>admission;
        internal Position State=>new(held,working?.OrderId,working?.Outstanding??0,cash);
        private void CheckState()
        {
            var actual=native.ReadControlState();
            Need(actual.EntryControl==PaperEntryControl.Open && actual.WorkingOrder==working && actual.HeldUnits==held &&
                (admission is null)==(working is null) && held>=0 && cash>=0 && held+State.Leaves<=MaxPosition);
        }
        private string Next()
        {
            var all=stream.ToString();var line=all[read..];
            Need(line.Length>1 && line[^1]=='\n' && line.IndexOf('\n')==line.Length-1);
            read=all.Length;return line;
        }
        internal NativeEdge Place(Quote q,Entry e)
        {
            Need(working is null && !orders.ContainsKey(e.OrderId) && held+e.Quantity<=MaxPosition &&
                cash>=checked(e.Quantity*q.Ask));
            return Apply(q,new PaperAction(q.Cut,"submit",e.NativeId,e.OrderId,e.Side,e.Quantity),e.IntentId);
        }
        internal NativeEdge Fill(Quote q,LinkedFill f)
        {
            var known=admission??throw Bad();
            Need(known.Intent==f.OriginIntentId && known.Order==f.OrderId && working?.Outstanding==f.Quantity &&
                known.Receiver<q.Clock.Event && known.Receiver<q.Clock.Receiver);
            return Apply(q,new PaperAction(q.Cut,"fill",f.NativeId,f.OrderId,null,f.Quantity),f.OriginIntentId);
        }
        private sealed record ActionReceipt(int SchemaVersion,string Kind,int Index,long Line,QuoteResult QuoteResult,
            string Type,string Id,string OrderId,string? Side,int? Units,string Outcome,string? Reason,int? OriginalIndex,
            PaperFill? Fill,PaperOrder Order,int Position);
        private NativeEdge Apply(Quote q,PaperAction command,string intent)
        {
            Need(!ended && q.Audit.EntryDataReady && q.Audit.Quote.Instrument==q.Clock.Market.Instrument &&
                q.Audit.Quote.Source==q.Clock.Market.QuoteSource);
            edge(command.Id);
            var result=native.Apply(command,++applies,q.Audit);
            string line=Next(); var row=From<ActionReceipt>(line);
            Need(row is {SchemaVersion:1,Kind:"action",Outcome:"accepted",Reason:null,OriginalIndex:null} &&
                row.Line==q.Cut && row.Index==applies && row.QuoteResult==q.Audit.Result &&
                row.Type==command.Type && row.Id==command.Id && row.OrderId==command.OrderId && row.Side==command.Side && row.Units==command.Units &&
                result.Action==command && result.Audit==q.Audit && result.Index==applies && result.Outcome==row.Outcome && result.Reason is null);
            var qty=command.Units??throw Bad();
            int? paid=null;long? prior=null;PaperOrder expected;
            if(command.Type=="submit")
            {
                Need(command.Side=="buy" && row.Fill is null && !result.Filled && working is null);
                expected=new(command.OrderId,"buy",qty,0,0,qty,"open",false);
                working=expected;admission=new(intent,command.OrderId,q.Clock.Receiver);
            }
            else
            {
                Need(command.Type=="fill" && result.Filled);
                var old=working??throw Bad();var f=row.Fill??throw Bad();
                int cents=Cents(f.Price);
                Need(f.Id==command.Id && f.OrderId==command.OrderId && f.Side=="buy" && f.Units==qty &&
                    old.Outstanding==qty && old.Filled==0 && cents==q.Ask);
                prior=(admission??throw Bad()).Receiver;paid=cents;
                expected=old with {Filled=qty,Outstanding=0,Lifecycle="filled"};
                held=checked(held+qty);cash=checked(cash-(long)qty*cents);fills++;
                working=null;admission=null;
            }
            Need(row.Order==expected && row.Position==held && result.HeldAfter==held && result.ReservedBuyAfter==State.Leaves);
            orders[command.OrderId]=expected;
            CheckState();
            return new(applies,q.Cut,command.Id,command.OrderId,command.Type,row.Outcome,expected.Lifecycle,paid,
                q.Clock.Event,q.Clock.Receiver,prior,line);
        }
        private sealed record Complete(int SchemaVersion,string Kind,int Index,string QuoteSha256,int MaxQuoteAgeMs,
            int QuoteCount,int ActionCount,int FillCount,int Position,string? WorkingOrderId,PaperOrder[] Orders);
        internal Terminal Finish(Input p)
        {
            Need(!ended && p.Quotes.Length==p.Cuts.Length);
            native.Complete(new PaperScenario(p.QuotePin,p.Quotes,[]),Age,applies);
            string line=Next();var last=From<Complete>(line);
            Need(last is {SchemaVersion:1,Kind:"complete"} && last.Index==applies+1 && last.QuoteSha256==p.QuotePin &&
                last.MaxQuoteAgeMs==Age && last.QuoteCount==p.Cuts.Length && last.ActionCount==applies && last.FillCount==fills &&
                last.Position==held && last.WorkingOrderId==State.Working && last.Orders.SequenceEqual(orders.Values.OrderBy(o=>o.OrderId,StringComparer.Ordinal)));
            ended=true;CheckState();return new(last.QuoteCount,applies,fills,State,line);
        }
    }

    private static Report Execute(string[] args,bool requireEnrollment,Action<string> observer)
    {
        var p=Prepare(args,requireEnrollment);
        var book=Book.Open(observer);
        var rows=new List<Projection>();
        foreach(var cut in p.Cuts)
        {
            var q=cut.Quote;var g=Evaluate(p,q.Clock);Dispatch? d=null;
            switch(cut.Action)
            {
                case Entry e:
                    var flags=new[]{g.Membership.State,g.CivilWindow.State,g.PrintLiquidity.State};
                    if(flags.All(x=>x=="satisfied"))d=new(e.IntentId,"entrySubmitted",book.Place(q,e));
                    else d=new(e.IntentId,flags.Contains("rejected")?"withheldRejected":"withheldUnknown",null);
                    break;
                case LinkedFill f:
                    d=book.Current is { } a && a.Intent==f.OriginIntentId
                        ?new(f.OriginIntentId,"actualFill",book.Fill(q,f)):new(f.OriginIntentId,"noAcceptedOrigin",null);
                    break;
            }
            rows.Add(new(q.Cut,new(q.Cut,q.Clock.Event,q.Clock.Receiver,q.Bid,q.Ask,q.Pin),g,d,book.State));
        }
        return new(1,Domain+"/result",true,false,rows.ToArray(),book.Finish(p));
    }

    private static int Main(string[] args)
    {
        string data;
        try {data=JsonSerializer.Serialize(Execute(args,true,static _=>{}),Json);}
        catch(Exception e) when(e is ArgumentException or IOException or InvalidDataException or JsonException or
            InvalidOperationException or KeyNotFoundException or OverflowException or NotSupportedException)
        {
            Console.Error.Write(Error+"\n");return 2;
        }
        Console.Out.Write(data+"\n");return 0;
    }
}
