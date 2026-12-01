using System.Globalization;
using System.Text.Json;
using Egm.Replay;

namespace Egm.CivilSessionEvidence;

internal static partial class Study
{
    private sealed record NativeAction(int SchemaVersion,string Kind,int Index,long Line,QuoteResult QuoteResult,
        string Type,string Id,string OrderId,string? Side,int? Units,string Outcome,string? Reason,
        int? OriginalIndex,PaperFill? Fill,PaperOrder? Order,int Position);
    private sealed record NativeFinish(int SchemaVersion,string Kind,int Index,string QuoteSha256,int MaxQuoteAgeMs,
        int QuoteCount,int ActionCount,int FillCount,int Position,string? WorkingOrderId,PaperOrder[] Orders);
    private sealed record Position(int Held,string? Working,int Leaves,long ResearchPrincipalCents);
    private sealed record Admission(string Order,string Intent,long SubmitReceipt);
    private sealed record Edge(int Index,int PhysicalCut,string Id,string Order,string Type,string Outcome,string OrderLifecycle,
        int? FillCents,string NativeEventUtc,string NativeReceiptUtc,string? ActualSubmitReceiptUtc,string NativeLedgerLine);
    private sealed record Terminal(int Cuts,int Applies,int Fills,Position Position,string NativeCompleteLine);
    private sealed record QuoteView(int Cut,string EventUtc,string ReceiptUtc,int BidCents,int AskCents,string RawLfSha256);
    private sealed record Observation(string ScheduleId,string ReceiptId,string SourcePublishedAtUtc,string ObserverReceiptUtc,string CalendarSource,
        string OffsetSource,string Zone,Endpoint Open,Endpoint EntryCutoff,Endpoint SessionEnd);
    private sealed record Decision(string Intent,string Ruling,Edge? Native);
    private sealed record View(int Cut,QuoteView Quote,string WindowState,Observation? Calendar,Decision? Decision,Position Position);
    private sealed record Report(int SchemaVersion,string Domain,bool SyntheticOnly,bool ExecutionAuthority,
        string ResearchPrincipalPurpose,View[] Cuts,Terminal Terminal);

    private static QuoteView Project(Quote q)=>new(q.Cut,UtcText(q.Event),UtcText(q.Receipt),q.BidCents,q.AskCents,q.Pin);
    private static bool Inside(long value,Bounds b)=>b.Open<=value && value<b.Cutoff;
    private static string Gate(Bounds? visible, bool observed,Quote q)
    {
        if(!observed) return "calendarNotObserved";
        if(visible is null)return "calendarUnresolved";
        if(!Inside(q.Event,visible))return "sourceOutsideSession";
        if(!Inside(q.Receipt,visible))return "receiptOutsideSession";
        return "admitted";
    }

    private sealed class Book
    {
        private readonly Action<string> observer;
        private readonly PaperOrderProcessor processor;
        private readonly StringWriter ledger=new(CultureInfo.InvariantCulture);
        private readonly Dictionary<string,PaperOrder> orders=new(StringComparer.Ordinal);
        private PaperOrder? working;
        private Admission? admitted;
        private long principal=InitialPrincipal;
        private int cursor, held, applied, fills;
        private bool ended;
        private Book(Action<string> observer)
        {
            this.observer=observer;
            processor=new(new PaperLedger(ledger),Cap);
            Check();
        }
        internal static Book Open(Action<string> observer)=>new(observer);
        internal Position State=>new(held,working?.OrderId,working?.Outstanding??0,principal);
        internal Admission? Current=>admitted;
        private void Check()
        {
            var read=processor.ReadControlState();
            Need(read.EntryControl==PaperEntryControl.Open && read.WorkingOrder==working && read.HeldUnits==held &&
                (working is null)==(admitted is null) && held+State.Leaves<=Cap && principal>=0);
        }
        private (T Wire,string Bytes) Next<T>() where T:class
        {
            var whole=ledger.ToString(); var current=whole[cursor..];
            Need(current.Length>1 && current[^1]=='\n' && current.IndexOf('\n')==current.Length-1);
            cursor=whole.Length;
            return (Parse<T>(current),current);
        }

        internal Edge Place(Quote q,Entry e)
        {
            Need(working is null && held+e.Units<=Cap && principal>=checked(e.Units*q.AskCents) &&
                !orders.ContainsKey(e.OrderId));
            return Apply(q,new PaperAction(q.Cut,"submit",e.NativeId,e.OrderId,e.Side,e.Units),e.IntentId);
        }
        internal Edge Fill(Quote q,LinkedFill f)
        {
            var a=admitted??throw Bad();
            Need(a.Order==f.OrderId && a.Intent==f.OriginIntentId && working?.Outstanding==f.Units &&
                a.SubmitReceipt<q.Event && a.SubmitReceipt<q.Receipt);
            return Apply(q,new PaperAction(q.Cut,"fill",f.NativeId,f.OrderId,null,f.Units),f.OriginIntentId);
        }
        private Edge Apply(Quote q,PaperAction op,string intent)
        {
            Need(!ended && q.Audit.EntryDataReady && q.Audit.Line==q.Cut && q.Audit.Quote.Instrument==Identity.Instrument &&
                q.Audit.Quote.Source==Identity.QuoteSource);
            observer(op.Id);  // Sole real simulated edge; the detached guard measures even failed native calls.
            var outcome=processor.Apply(op,++applied,q.Audit);
            var (row,wire)=Next<NativeAction>();
            Need(row is {SchemaVersion:1,Kind:"action",Outcome:"accepted",Reason:null,OriginalIndex:null} &&
                row.QuoteResult==q.Audit.Result && row.Index==applied && row.Line==q.Cut &&
                row.Type==op.Type && row.Id==op.Id && row.OrderId==op.OrderId && row.Units==op.Units && row.Side==op.Side &&
                outcome.Action==op && outcome.Index==applied && outcome.Audit==q.Audit && outcome.Outcome==row.Outcome &&
                outcome.Reason==row.Reason);
            int units=op.Units??throw Bad(); int? fillCents=null; string? prior=null;
            PaperOrder expected;
            if(op.Type=="submit")
            {
                Need(row.Fill is null && !outcome.Filled && working is null && op.Side=="buy");
                expected=new(op.OrderId,"buy",units,0,0,units,"open",false);
                admitted=new(op.OrderId,intent,q.Receipt);
                working=expected;
            }
            else
            {
                Need(op.Type=="fill" && outcome.Filled);
                var received=row.Fill??throw Bad();var a=admitted??throw Bad();var old=working??throw Bad();
                int cents=Cents(received.Price);
                Need(received.Id==op.Id && received.OrderId==a.Order && received.Side=="buy" && received.Units==units &&
                    cents==q.AskCents && old.Outstanding==units && old.Filled==0);
                prior=UtcText(a.SubmitReceipt);
                fillCents=cents;
                expected=old with {Filled=units,Outstanding=0,Lifecycle="filled"};
                held=checked(held+units);
                principal=checked(principal-(long)cents*units);
                fills++;working=null;admitted=null;
            }
            Need(row.Order==expected && expected.Original==checked(expected.Filled+expected.Canceled+expected.Outstanding) &&
                outcome.HeldAfter==held && row.Position==held && outcome.ReservedBuyAfter==State.Leaves);
            orders[op.OrderId]=expected;
            Check();
            return new(applied,q.Cut,op.Id,op.OrderId,op.Type,row.Outcome,expected.Lifecycle,fillCents,UtcText(q.Event),UtcText(q.Receipt),prior,wire);
        }
        internal Terminal Finish(Input p)
        {
            Need(!ended && p.RawQuotes.Length==p.Cuts.Length);
            processor.Complete(new PaperScenario(p.QuotePin,p.RawQuotes,[]),Age,applied);
            var (t,w)=Next<NativeFinish>();
            Need(t is {SchemaVersion:1,Kind:"complete"} && t.QuoteSha256==p.QuotePin &&
                t.QuoteCount==p.Cuts.Length && t.MaxQuoteAgeMs==Age && t.ActionCount==applied && t.FillCount==fills &&
                t.Index==applied+1 && t.Position==held && t.WorkingOrderId==State.Working &&
                t.Orders.SequenceEqual(orders.Values.OrderBy(o=>o.OrderId,StringComparer.Ordinal)));
            ended=true;
            Check();
            return new(t.QuoteCount,applied,fills,State,w);
        }
    }

    private static Report Execute(string[] args,bool requireEnrolled,Action<string> observe)
    {
        var p=Prepare(args,requireEnrolled);
        var book=Book.Open(observe);
        var views=new List<View>();
        foreach(var line in p.Cuts)
        {
            var q=line.Quote;
            bool observed=p.CalendarReceipt is long receipt && receipt<q.Receipt;
            var c=p.Calendar;
            var w=p.Window;
            var bound=observed?w.Bounds:null;
            Observation? proof=observed?new(c.ScheduleId,c.ReceiptId??throw Bad(),c.SourcePublishedAtUtc,c.ObserverReceiptUtc??throw Bad(),
                c.Scope.CalendarSource,c.Scope.OffsetSource,c.Scope.Zone,w.Open,w.EntryCutoff,w.SessionEnd):null;
            var state=!observed?"unknown":bound is null?"unresolved":"selected";
            var gate=Gate(bound,observed,q);
            Decision? decision=null;
            switch(line.Action)
            {
                case Entry e:
                    decision=gate=="admitted"?new(e.IntentId,"entrySubmitted",book.Place(q,e)):new(e.IntentId,gate,null);
                    break;
                case LinkedFill f:
                    if(book.Current is not { } accepted || accepted.Intent!=f.OriginIntentId)
                        decision=new(f.OriginIntentId,"noAcceptedOrigin",null);
                    else
                        decision=gate=="admitted"?new(f.OriginIntentId,"actualFill",book.Fill(q,f)):new(f.OriginIntentId,gate,null);
                    break;
            }
            views.Add(new(q.Cut,Project(q),state,proof,decision,book.State));
        }
        return new(1,Domain+"/result",true,false,"fictionalPrincipalFromActualNativeFillsNotBuyingPower",views.ToArray(),book.Finish(p));
    }

    private static int Main(string[] args)
    {
        string data;
        try { data=JsonSerializer.Serialize(Execute(args,true,static _=>{}),Json); }
        catch(Exception e) when(e is ArgumentException or IOException or InvalidDataException or JsonException or
            InvalidOperationException or KeyNotFoundException or OverflowException or NotSupportedException)
        {
            Console.Error.Write(Refusal+"\n"); return 2;
        }
        Console.Out.Write(data+"\n"); return 0;
    }
}
