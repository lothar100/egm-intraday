using System.Globalization;
using System.Text.Json;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.NativeUniverseEvidence;

internal static partial class Study
{
    private sealed record NativeAction(int SchemaVersion, string Kind, int Index, long Line, QuoteResult QuoteResult,
        string Type, string Id, string OrderId, string? Side, int? Units, string Outcome, string? Reason,
        int? OriginalIndex, PaperFill? Fill, PaperOrder? Order, int Position);
    private sealed record NativeFinish(int SchemaVersion, string Kind, int Index, string QuoteSha256,
        int MaxQuoteAgeMs, int QuoteCount, int ActionCount, int FillCount, int Position, string? WorkingOrderId,
        PaperOrder[] Orders);
    private sealed record Admission(string Order, string Origin, string Side, int Units, long AcceptedAt);
    private sealed record Position(int Held, string? Working, string? WorkingSide, int Leaves, int ReservedBuyUnits, long DiagnosticPrincipalCents);
    private sealed record NativeEdge(int Index, int Cut, string Id, string Order, string Type, string NativeOutcome, string Side,
        int FillUnits, string? FillFrom, int? FillCents, long ReceiptTicks, long QuoteEventTicks, long? PriorSubmitReceiptTicks,
        string LedgerLine, Position Position);
    private sealed record Terminal(string Book, int Cuts, int ApplyCount, int SubmitCount, int FillCount, Position Position,
        string FinishLedgerLine, PaperOrder[] ClosedOrders, HistoricalFill[] HistoricalFills);
    private sealed record HistoricalFill(string Fill, string Order, string Origin, string Side, int Units, int PriceCents, int Cut);
    private sealed record View(string State, MembershipProof? Proof);
    private sealed record MembershipProof(string Book, string Instrument, string Venue, string ObserverSource, string Revision,
        string ReceiptId, long SourcePublishedTicks, long ViewerReceiptTicks, long EffectiveFromEventTicks, long EffectiveUntilExclusive);
    private sealed record QuoteProjection(int PhysicalLine, string RawLfSha256, long EventTicks, long ReceiptTicks, int BidCents, int AskCents);
    private sealed record Decision(string Book, string Intent, string? EvidenceState, string Ruling, NativeEdge? Native, string? OriginalRuling, int? OriginalCut);
    private sealed record Projection(int Cut, QuoteProjection QuoteA, QuoteProjection QuoteB, View MembershipA, View MembershipB,
        Decision[] Decisions, Position BookA, Position BookB);
    private sealed record Result(int SchemaVersion, string Domain, bool SyntheticOnly, bool ExecutionAuthority, string OriginAtUtc,
        string PrincipalPurpose, Projection[] Cuts, Terminal[] Terminals);

    private static MarketKey SharedMarket(Identity id)=>new(id.Venue,id.Instrument,id.QuoteSource,id.CaptureEpoch,"fictionalCents");
    private static OwnerKey SharedOwner(Identity id)=>new(id.Account,id.Book,id.Owner,id.RosterSource);
    private static View Seen(Roster[] records, Identity book, Quote current)
    {
        // The complete closed raw roster, scope and ownership have already been validated in Prepare.
        // The shared selector receives an owned bound tape, not a cross-book pool.
        var key=SharedMarket(book);
        var folded=MembershipTape.Bind(key,SharedOwner(book),records.Where(r=>r.Identity==book).Select(item=>
            new MembershipFact(SharedMarket(item.Identity),SharedOwner(item.Identity),item.ReceiptId,item.RevisionId,item.State,
                item.EffectiveFromEventTicks,item.EffectiveUntilEventTicksExclusive,item.SourcePublishedTicks,item.ObservedReceiptTicks,
                item.SupersedesRevisionId)));
        var m=folded.At(new(key,current.Event,current.Receipt,0));
        return m is null?new("unavailable",null):new(m.State,new(book.Book,book.Instrument,book.Venue,book.RosterSource,m.Revision,
            m.ReceiptId,m.Published,m.Received,m.Start,m.End));
    }
    private static QuoteProjection Raw(Quote q)=>new(q.Cut,q.Pin,q.Event,q.Receipt,q.Bid,q.Ask);

    private sealed class Book
    {
        private readonly Identity identity;
        private readonly Action<string,string> onApply;
        private readonly StringWriter wire = new(CultureInfo.InvariantCulture);
        private readonly PaperOrderProcessor processor;
        private readonly Dictionary<string,PaperOrder> orders=new(StringComparer.Ordinal);
        private readonly Dictionary<string,HistoricalFill> history=new(StringComparer.Ordinal);
        private PaperOrder? active;
        private Admission? admission;
        private int cursor, applied, fills, submits, held;
        private long principal;
        private bool ended;

        private Book(OpeningBook start, Action<string,string> observer)
        {
            identity=start.Identity;
            onApply=observer;
            principal=start.ResearchCashOpeningCents;
            processor=new(new PaperLedger(wire),Cap);
            Check();
        }
        internal static Book Open(OpeningBook opening, Action<string,string> observer)=>new(opening,observer);
        internal Position State=>new(held,active?.OrderId,active?.Side,active?.Outstanding??0,
            active?.Side=="buy"?active.Outstanding:0,principal);
        private void Check()
        {
            var s=processor.ReadControlState();
            Need(s.EntryControl==PaperEntryControl.Open && s.HeldUnits==held && s.WorkingOrder==active &&
                held>=0 && principal>=0 && held+State.ReservedBuyUnits<=Cap &&
                (admission is null)==(active is null));
        }
        internal bool CanEntry(Quote q,int units)=>
            q.Audit.EntryDataReady && active is null && units>0 && held+units<=Cap && principal>=checked(q.Ask*units);
        internal bool OwnOpenFill(string id,int units)=>
            history.TryGetValue(id,out var f) && f.Side=="buy" && f.Units==units && held==units &&
            active is null && !history.Values.Any(x=>x.Side=="sell");
        private (T Data,string Wire) Next<T>() where T:class
        {
            var all=wire.ToString();
            var raw=all[cursor..];
            Need(raw.Length>1 && raw[^1]=='\n' && raw.IndexOf('\n')==raw.Length-1);
            cursor=all.Length;
            return (Parse<T>(raw),raw);
        }
        internal NativeEdge Submit(Quote q,string native,string order,string origin,string side,int units)
        {
            Need((side=="buy" && CanEntry(q,units) || side=="sell" && active is null && held>=units && units>0) &&
                !orders.ContainsKey(order));
            return Apply(q,new PaperAction(q.Cut,"submit",native,order,side,units),origin);
        }
        internal NativeEdge ObserveFill(Quote q,string native,string order,string origin,int units)
        {
            var a=admission??throw Invalid();
            Need(a.Order==order && a.Origin==origin && a.Units==units && active?.Outstanding==units &&
                q.Event>a.AcceptedAt && q.Receipt>a.AcceptedAt);
            return Apply(q,new PaperAction(q.Cut,"fill",native,order,null,units),origin);
        }
        private NativeEdge Apply(Quote q,PaperAction action,string origin)
        {
            Need(!ended && q.Audit.EntryDataReady && q.Audit.Line==q.Cut && q.Audit.Quote.Instrument==identity.Instrument &&
                q.Audit.Quote.Source==identity.QuoteSource);
            onApply(identity.Book,action.Id); // The only call site: counters witness the real native edge.
            var actual=processor.Apply(action,++applied,q.Audit);
            var (row,line)=Next<NativeAction>();
            Need(row is {SchemaVersion:1,Kind:"action",Outcome:"accepted",Reason:null,OriginalIndex:null} &&
                row.QuoteResult==q.Audit.Result && row.Index==applied && row.Line==q.Cut &&
                row.Type==action.Type && row.Id==action.Id && row.OrderId==action.OrderId && row.Units==action.Units && row.Side==action.Side &&
                actual.Action==action && actual.Index==applied && actual.Audit==q.Audit &&
                actual.Outcome==row.Outcome && actual.Reason==row.Reason);
            int units=action.Units??throw Invalid(), fill=0;
            int? cents=null;
            string side;
            long? prior=null;
            PaperOrder expected;
            if(action.Type=="submit")
            {
                side=action.Side??throw Invalid();
                Need(row.Fill is null && !actual.Filled && active is null);
                expected=new(action.OrderId,side,units,0,0,units,"open",false);
                admission=new(action.OrderId,origin,side,units,q.Receipt);
                active=expected;
                submits++;
            }
            else
            {
                Need(action.Type=="fill" && actual.Filled);
                var working=active??throw Invalid();
                var a=admission??throw Invalid();
                var raw=row.Fill??throw Invalid();
                side=a.Side; prior=a.AcceptedAt;
                int filledCents=Cents(raw.Price);
                cents=filledCents;
                Need(raw.Id==action.Id && raw.OrderId==a.Order && raw.Side==side && raw.Units==units &&
                    filledCents==(side=="buy"?q.Ask:q.Bid) && working.Outstanding==units && working.Filled==0);
                expected=working with {Filled=units,Outstanding=0,Lifecycle="filled"};
                held=checked(held+(side=="buy"?units:-units));
                principal=checked(principal+(long)(side=="buy"?-units:units)*filledCents);
                fill=units; fills++;
                Need(history.TryAdd(raw.Id,new(raw.Id,raw.OrderId,origin,side,units,filledCents,q.Cut)));
                active=null; admission=null;
            }
            Need(row.Order==expected && expected.Original==checked(expected.Filled+expected.Canceled+expected.Outstanding));
            orders[expected.OrderId]=expected;
            Need(row.Position==State.Held && actual.HeldAfter==State.Held && actual.ReservedBuyAfter==State.ReservedBuyUnits);
            Check();
            return new(applied,q.Cut,action.Id,action.OrderId,action.Type,row.Outcome,side,fill,
                cents is null?null:side=="buy"?"ask":"bid",cents,q.Receipt,q.Event,prior,line,State);
        }

        internal Terminal Finish(string[] quoteLines,string pin)
        {
            Need(!ended && quoteLines.Length==CutCount);
            processor.Complete(new PaperScenario(pin,quoteLines,[]),Age,applied);
            var (t,line)=Next<NativeFinish>();
            var known=orders.Values.OrderBy(x=>x.OrderId,StringComparer.Ordinal).ToArray();
            Need(t is {SchemaVersion:1,Kind:"complete"} && t.Index==applied+1 && t.QuoteSha256==pin && t.MaxQuoteAgeMs==Age &&
                t.QuoteCount==CutCount && t.ActionCount==applied && t.FillCount==fills && t.Position==held &&
                t.WorkingOrderId==State.Working && t.Orders.SequenceEqual(known));
            ended=true;
            Check();
            return new(identity.Book,CutCount,applied,submits,fills,State,line,known,history.Values.ToArray());
        }
    }

    // The harness uses this actual dispatcher with a counted call observer; never expose a relaxed CLI.
    private static Result Execute(string[] args,bool enrolled,Action<string,string> observe)
    {
        var p=Prepare(args,enrolled);
        var a=Book.Open(p.Opening.Books[0],observe);
        var b=Book.Open(p.Opening.Books[1],observe);
        var attempted=new Dictionary<string,(int Cut,string OriginalRuling)>(StringComparer.Ordinal);
        var projection=new List<Projection>();
        bool reducingAuthorizationConsumed=false;
        foreach(var cut in p.Cuts)
        {
            var va=Seen(p.Roster,A,cut.A); var vb=Seen(p.Roster,B,cut.B);
            var offers=new List<Decision>();
            foreach(var op in cut.Actions)
            {
                switch(op)
                {
                    case Entry e:
                    {
                        bool isA=e.Identity==A;
                        var book=isA?a:b; var q=isA?cut.A:cut.B; var view=isA?va:vb;
                        // Consume the fresh identity before either approval or native dispatch. Retry never re-evaluates.
                        Need(attempted.TryAdd(e.AttemptId,(cut.Index,"notConcluded")));
                        var state=view.State;
                        string ruling=state switch
                        {
                            "unavailable"=>"membershipUnavailable", "retired"=>"membershipRetired",
                            "approved"=>book.CanEntry(q,e.Quantity)?"entrySubmitted":"nativePreconditionsUnavailable",
                            _=>throw Invalid()
                        };
                        var edge=ruling=="entrySubmitted"?book.Submit(q,e.NativeId,e.OrderId,e.AttemptId,e.Side,e.Quantity):null;
                        attempted[e.AttemptId]=(cut.Index,ruling);
                        offers.Add(new(e.Identity.Book,e.AttemptId,view.State,ruling,edge,null,null));
                        break;
                    }
                    case Fill f:
                    {
                        bool isA=f.Identity==A;
                        var edge=(isA?a:b).ObserveFill(isA?cut.A:cut.B,f.NativeId,f.OrderId,f.OriginId,f.Quantity);
                        offers.Add(new(f.Identity.Book,f.OriginId,(isA?va:vb).State,"nativeFill",edge,null,null));
                        break;
                    }
                    case Reduce r:
                    {
                        Need(!reducingAuthorizationConsumed && r.AuthorizationId==p.Authority.AuthorizationId && r.Identity==A &&
                            va.State=="retired" && a.OwnOpenFill(r.AcquiredNativeFillId,r.Quantity));
                        reducingAuthorizationConsumed=true;
                        var edge=a.Submit(cut.A,r.NativeId,r.OrderId,r.AuthorizationId,r.Side,r.Quantity);
                        offers.Add(new("A",r.AuthorizationId,va.State,"independentlyAuthorizedReducingSubmit",edge,null,null));
                        break;
                    }
                    case Retry retry:
                    {
                        var old=attempted[retry.Original.AttemptId];
                        Need(old.Cut==retry.OriginalPhysicalCut);
                        offers.Add(new(retry.Original.Identity.Book,retry.Original.AttemptId,null,"exactReplayNoDispatch",null,old.OriginalRuling,old.Cut));
                        break;
                    }
                }
            }
            projection.Add(new(cut.Index,Raw(cut.A),Raw(cut.B),va,vb,offers.ToArray(),a.State,b.State));
        }
        return new(1,Domain+"/result",true,false,Origin,"fictionalPrincipalFromObservedNativeFillsNotBuyingPower",
            projection.ToArray(),[a.Finish(p.QuoteLines[0],p.QuotePins[0]),b.Finish(p.QuoteLines[1],p.QuotePins[1])]);
    }

    private static int Main(string[] args)
    {
        string output;
        try { output=JsonSerializer.Serialize(Execute(args,true,static(_,_)=>{}),Json); }
        catch(Exception e) when(e is ArgumentException or IOException or InvalidDataException or JsonException or
            InvalidOperationException or KeyNotFoundException or OverflowException or NotSupportedException)
        {
            Console.Error.Write(Refusal+"\n"); return 2;
        }
        Console.Out.Write(output+"\n");
        return 0;
    }
}
