using System.Globalization;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;
using Egm.SyntheticEntryRules;

namespace Egm.OrderTifEvidence;

internal static partial class Study
{
    private static readonly JsonSerializerOptions Output=new(QuoteReplayReader.Json){MaxDepth=17};
    private sealed record Accepted(OrderKey Order,string IntentId,string SubmitId,MarketKey Market,OwnerKey Owner,
        int OriginalUnits,int ImmutableLimitCents,int AcceptingCut,string AcceptingQuoteLfSha256,
        long ActualAcceptingReceiver,long DeadlineReceiver);
    private sealed record Position(string GlobalEntryControl,int Held,int BuyLeaves,int DerivedReservedCents,PaperOrder? Working,Accepted? WorkingTerms);
    private sealed record QuoteView(int Cut,long Event,long Receiver,int RawBidCents,int RawAskCents,string NativeStatus,string RawLfSha256);
    private sealed record NativeEdge(int Cut,int Index,string Origin,string Id,string Type,OrderKey Order,string? CommandSide,int? CommandUnits,
        string Outcome,string? Reason,int? ActualFillCents,PaperFill? ActualFill,PaperUnitCapEvaluation? UnitCap,Position Before,Position After,string ExactLedgerLine);
    private sealed record Expiry(int Cut,string CancelId,Accepted Terms,long ObservedSource,long ObservedReceiver,
        string State,NativeEdge Actual);
    private sealed record Ordinary(string Id,string Kind,OrderKey Order,string Outcome,Accepted? AcceptedTerms,NativeEdge? Native);
    private sealed record CutReport(QuoteView Quote,Expiry? Expiry,Ordinary[] Ordinary,Position After);
    private sealed record Terminal(int PhysicalQuotes,int NativeApplyIncludingRejected,int ActualFills,int ActualExpiryRequests,
        int AcceptedCancelConfirmations,int GlobalEntryControlTransitions,int GrossNativeBuyCostCents,Position Book,
        Accepted[] ObservedAcceptances,string ExactNativeCompleteLine,bool VerifiedFlat);
    private sealed record Report(int SchemaVersion,string Domain,string Profile,MarketKey Market,OwnerKey Owner,
        string ClockBasis,bool SyntheticOnly,bool ExternalAuthority,string ReservationBasis,CutReport[] Cuts,Terminal Terminal);
    private sealed record RawAction(int SchemaVersion,string Kind,int Index,long Line,QuoteResult QuoteResult,string Type,string Id,
        string OrderId,string? Side,int? Units,string Outcome,string? Reason,int? OriginalIndex,PaperFill? Fill,PaperOrder? Order,int Position);
    private sealed record RawComplete(int SchemaVersion,string Kind,int Index,string QuoteSha256,int MaxQuoteAgeMs,
        int QuoteCount,int ActionCount,int FillCount,int Position,string? WorkingOrderId,PaperOrder[] Orders);
    private static T Native<T>(string raw) where T:class=>JsonSerializer.Deserialize<T>(raw,Output)??throw Bad();

    private sealed class Session
    {
        private readonly Prepared data;
        private readonly Action<string,int,string> observe;
        private readonly StringWriter nativeWire=new(CultureInfo.InvariantCulture);
        private readonly PaperOrderProcessor paper;
        private readonly Dictionary<string,PaperOrder> orders=new(StringComparer.Ordinal);
        private readonly Dictionary<string,Accepted> accepted=new(StringComparer.Ordinal);
        private readonly Dictionary<string,Expiry> expires=new(StringComparer.Ordinal);
        private readonly HashSet<string> dispatched=new(StringComparer.Ordinal);
        private int cursor,applies,fills,cancels,grossCents;

        internal Session(Prepared data,Action<string,int,string> observe)
        {
            this.data=data;this.observe=observe;
            paper=new(new PaperLedger(nativeWire),Capacity);
            Need(NativeState() is {HeldUnits:0,WorkingOrder:null});
        }
        private PaperControlState NativeState()
        {
            var s=paper.ReadControlState();
            Need(s.EntryControl==PaperEntryControl.Open && s.HeldUnits>=0 &&
                (s.WorkingOrder is null || s.WorkingOrder is {Side:"buy",Outstanding:>0}) &&
                checked(s.HeldUnits+(s.WorkingOrder?.Outstanding??0))<=Capacity);
            return s;
        }
        private Position Project(PaperControlState s)
        {
            if(s.WorkingOrder is not { } o)return new("open",s.HeldUnits,0,0,null,null);
            if(!accepted.TryGetValue(o.OrderId,out var t))throw Bad();
            Need(o.Original==t.OriginalUnits && Market==t.Market && Owner==t.Owner && o.Side=="buy");
            // Local diagnostic terms only. This is not native cash, buying power, or a broker reserve.
            int reserve=checked(o.Outstanding*t.ImmutableLimitCents);
            Need(reserve<=Ceiling);
            return new("open",s.HeldUnits,o.Outstanding,reserve,o,t);
        }
        private Position State()=>Project(NativeState());
        private string Next()
        {
            var all=nativeWire.ToString();var line=all[cursor..];
            Need(line.Length>1 && line[^1]=='\n' && line.IndexOf('\n')==line.Length-1);
            cursor=all.Length;return line;
        }

        private Expiry? ObservePhysicalReceiver(Quote q)
        {
            var before=State();var t=before.WorkingTerms;
            if(t is null || q.Receiver<t.DeadlineReceiver || expires.ContainsKey(t.Order.OrderId))return null;
            Need(q.Cut>t.AcceptingCut && q.Receiver>t.ActualAcceptingReceiver && before.Working is {CancelPending:false} &&
                t.Market==Market && t.Owner==Owner);
            var source=data.Terms[t.Order];
            // An owned stale quote still carries the authenticated receiver for cancellation only.
            // The order slot and risk stay live until an actual native terminal receipt.
            var actual=Apply(q,source,"expiryRequest",new PaperAction(q.Cut,"requestCancel",source.ExpiryCancelNativeId,t.Order.OrderId,null,null));
            Need(actual.Outcome=="accepted" && actual.Before==before && actual.After is {Working.CancelPending:true} &&
                actual.After.Held==before.Held && actual.After.BuyLeaves==before.BuyLeaves &&
                actual.After.DerivedReservedCents==before.DerivedReservedCents);
            var expiry=new Expiry(q.Cut,source.ExpiryCancelNativeId,t,q.Event,q.Receiver,"cancelRequestedUnresolved",actual);
            expires.Add(t.Order.OrderId,expiry);
            return expiry;
        }

        private Ordinary Dispatch(Quote q,ActionWire a)
        {
            var terms=data.Terms[a.Order];
            switch(a.Kind)
            {
                case "operatorSubmit":
                {
                    Need(q.Native.EntryDataReady && SyntheticBuyGrid.AskPermitted(q.Ask,terms.LimitCents) &&
                        terms.AcceptedQuotePhysicalCut==q.Cut && terms.RequiredActualAcceptingReceiptTicks==q.Receiver);
                    // No wrapper rejection for the existing slot in this fixture: measure the true native B2 rejection.
                    var submission=Apply(q,terms,"ordinaryOperator",new PaperAction(q.Cut,"submit",a.ActionId,a.Order.OrderId,a.Side,a.Units));
                    return new(a.ActionId,a.Kind,a.Order,submission.Reason??"accepted",submission.Outcome=="accepted"?accepted[a.Order.OrderId]:null,submission);
                }
                case "executionFillNotice":
                {
                    var live=State();
                    if(live.WorkingTerms is not { } t || t.Order!=a.Order || t.SubmitId!=a.LinkedAcceptedSubmitId)
                        return new(a.ActionId,a.Kind,a.Order,"noAcceptedOpenOrigin",null,null);
                    Need(q.Native.EntryDataReady && q.Event>t.ActualAcceptingReceiver && q.Receiver>t.ActualAcceptingReceiver &&
                        a.Units is >0 && a.Units<=live.BuyLeaves);
                    if(!SyntheticBuyGrid.AskPermitted(q.Ask,t.ImmutableLimitCents))
                        return new(a.ActionId,a.Kind,a.Order,"aboveAcceptedLimit",t,null);
                    var fill=Apply(q,terms,"executionNotice",new PaperAction(q.Cut,"fill",a.ActionId,a.Order.OrderId,null,a.Units));
                    return new(a.ActionId,a.Kind,a.Order,fill.Outcome,t,fill);
                }
                case "executionCancelConfirmNotice":
                {
                    var live=State();
                    var t=live.WorkingTerms??throw Bad();
                    Need(t.Order==a.Order && t.SubmitId==a.LinkedAcceptedSubmitId &&
                        a.LinkedCancelRequestIdentity==terms.ExpiryCancelNativeId);
                    // A well-formed scoped observation is not proof of a preceding cancel. Invoke native in both cases.
                    var cancel=Apply(q,terms,"executionNotice",new PaperAction(q.Cut,"confirmCancel",a.ActionId,a.Order.OrderId,null,null));
                    return new(a.ActionId,a.Kind,a.Order,cancel.Reason??"accepted",t,cancel);
                }
                default:throw Bad();
            }
        }

        private NativeEdge Apply(Quote q,Term t,string origin,PaperAction command)
        {
            var before=NativeState();var beforeView=Project(before);
            var no=checked(applies+1);
            Need(q.Native.Line==q.Cut && command.Line==q.Cut && command.OrderId==t.Order.OrderId &&
                (q.Native.EntryDataReady || command.Type=="requestCancel") && dispatched.Add(command.Id));
            orders.TryGetValue(command.OrderId,out var old);
            observe(origin=="expiryRequest"?"expiryApply":"ordinaryApply",q.Cut,command.Id);
            var actual=paper.Apply(command,no,q.Native); // sole physical native Apply, including both true rejections
            applies=no;
            var after=NativeState();
            var line=Next();var row=Native<RawAction>(line);
            Need(row is {SchemaVersion:1,Kind:"action",OriginalIndex:null} &&
                row.Index==no && row.Line==q.Cut && row.QuoteResult==q.Native.Result && row.Type==command.Type &&
                row.Id==command.Id && row.OrderId==command.OrderId && row.Side==command.Side && row.Units==command.Units &&
                actual.Index==no && actual.Action==command && actual.Audit==q.Native && actual.Outcome==row.Outcome &&
                actual.Reason==row.Reason && actual.Filled==(row.Fill is not null) && actual.HeldAfter==after.HeldUnits &&
                row.Position==after.HeldUnits && actual.ReservedBuyAfter==(after.WorkingOrder?.Outstanding??0));
            PaperOrder? expected;var expectedState=before;
            int? px=null;
            if(row.Outcome=="accepted" && row.Reason is null)
            {
                switch(command.Type)
                {
                    case "submit":
                        Need(before.WorkingOrder is null && old is null && row.Fill is null && command.Units==t.Quantity &&
                            command.Side==t.Side && q.Sha256==t.AcceptedQuoteLfSha256 && q.Cut==t.AcceptedQuotePhysicalCut &&
                            q.Receiver==t.RequiredActualAcceptingReceiptTicks && q.Receiver<t.DeadlineReceiverOffsetTicks);
                        expected=new(command.OrderId,"buy",t.Quantity,0,0,t.Quantity,"open",false);
                        expectedState=before with {WorkingOrder=expected};
                        Need(after==expectedState && row.Order==expected);
                        Need(accepted.TryAdd(command.OrderId,new(t.Order,t.IntentId,command.Id,Market,Owner,t.Quantity,t.LimitCents,
                            q.Cut,q.Sha256,q.Receiver,t.DeadlineReceiverOffsetTicks)));
                        break;
                    case "fill":
                        Need(old is not null && before.WorkingOrder==old && row.Fill is not null && accepted.ContainsKey(old.OrderId));
                        var f=row.Fill;int cents=Cents(f.Price),rem=checked(old.Outstanding-f.Units);
                        Need(f.Id==command.Id && f.OrderId==command.OrderId && f.Side=="buy" && f.Units==command.Units &&
                            f.Units>0 && rem>=0 && cents==q.Ask && SyntheticBuyGrid.AskPermitted(cents,t.LimitCents));
                        expected=old with {Filled=checked(old.Filled+f.Units),Outstanding=rem,
                            Lifecycle=rem==0?"filled":"partial",CancelPending=rem!=0&&old.CancelPending};
                        expectedState=before with {HeldUnits=checked(before.HeldUnits+f.Units),WorkingOrder=rem==0?null:expected};
                        fills++;px=cents;grossCents=checked(grossCents+f.Units*cents);
                        break;
                    case "requestCancel":
                        Need(origin=="expiryRequest" && old is {CancelPending:false} && before.WorkingOrder==old && row.Fill is null &&
                            command.Id==t.ExpiryCancelNativeId && !expires.ContainsKey(old.OrderId));
                        expected=old with {CancelPending=true};
                        expectedState=before with {WorkingOrder=expected};
                        break;
                    case "confirmCancel":
                        Need(old is {CancelPending:true,Canceled:0} && before.WorkingOrder==old && row.Fill is null &&
                            expires.TryGetValue(old.OrderId,out var issued) && issued.CancelId==t.ExpiryCancelNativeId);
                        expected=old with {Canceled=old.Outstanding,Outstanding=0,Lifecycle="canceled",CancelPending=false};
                        expectedState=before with {WorkingOrder=null};cancels++;
                        break;
                    default:throw Bad();
                }
            }
            else
            {
                Need(row.Outcome=="rejected" && row.Fill is null);
                Need(row.Reason switch
                {
                    "cancelNotPending"=>command.Type=="confirmCancel" && old is {CancelPending:false} && before.WorkingOrder==old &&
                        !expires.ContainsKey(old.OrderId),
                    "workingOrderExists"=>command.Type=="submit" && old is null && before.WorkingOrder is not null &&
                        !accepted.ContainsKey(command.OrderId),
                    _=>false
                });
                expected=old;
            }
            Need(after==expectedState && row.Order==expected &&
                (expected is null || expected.Original==checked(expected.Filled+expected.Canceled+expected.Outstanding)));
            if(expected is not null)orders[expected.OrderId]=expected;
            return new(q.Cut,no,origin,command.Id,command.Type,t.Order,command.Side,command.Units,row.Outcome,row.Reason,px,
                row.Fill,actual.UnitCap,beforeView,Project(after),line);
        }

        internal Report Run()
        {
            var output=new List<CutReport>(Count);
            foreach(var cut in data.Cuts)
            {
                var q=cut.Quote;
                var due=ObservePhysicalReceiver(q); // on one physical receiver before its separately sealed ordinary actions
                var ordinary=new List<Ordinary>();
                foreach(var a in cut.OrdinaryActions)
                {
                    var before=State();var result=Dispatch(q,a);
                    if(result.Native is null)Need(State()==before);
                    ordinary.Add(result);
                }
                var label=q.Native.Result switch
                {
                    QuoteResult.Ready=>"ready",QuoteResult.StaleQuote=>"staleQuote",QuoteResult.MarketClosed=>"marketClosed",_=>throw Bad()
                };
                output.Add(new(new(q.Cut,q.Event,q.Receiver,q.Bid,q.Ask,label,q.Sha256),due,ordinary.ToArray(),State()));
            }
            Need(output.Count==Count && data.Cuts[^1].Quote.Native.Result==QuoteResult.MarketClosed);
            paper.Complete(new PaperScenario(data.QuotePin,data.QuoteLines,[]),Age,applies);
            var line=Next();var last=Native<RawComplete>(line);var book=State();
            Need(last is {SchemaVersion:1,Kind:"complete"} && last.Index==applies+1 && last.QuoteSha256==data.QuotePin &&
                last.MaxQuoteAgeMs==Age && last.QuoteCount==Count && last.ActionCount==applies && last.FillCount==fills &&
                last.Position==book.Held && last.WorkingOrderId==book.Working?.OrderId &&
                last.Orders.SequenceEqual(orders.Values.OrderBy(o=>o.OrderId,StringComparer.Ordinal)));
            var finish=new Terminal(Count,applies,fills,expires.Count,cancels,0,grossCents,book,
                accepted.Values.OrderBy(o=>o.Order.Generation).ToArray(),line,false);
            return new(1,Domain+"/result",data.Profile,Market,Owner,Clock,true,false,
                "actualNativeBuyLeavesTimesImmutableAcceptedLimitCentsNotNativeCash",output.ToArray(),finish);
        }
    }

    private static Report Execute(string[] args,bool enforcePlan,Action<string,int,string> edge)
    {
        var data=Prepare(args,enforcePlan);
        return new Session(data,edge).Run();
    }
    private static int Main(string[] args)
    {
        string report;
        try
        {
            Need(args.Length==11 && args[0]=="rehearse");
            report=JsonSerializer.Serialize(Execute(args[1..],true,static (_,_,_)=>{}),Output);
        }
        catch(Exception e) when(e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException or
            KeyNotFoundException or OverflowException or NotSupportedException or System.Security.SecurityException)
        {
            Console.Error.Write(Error+"\n");return 2;
        }
        Console.Out.Write(report+"\n");
        return 0;
    }
}
