using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.PaperValuation;
using Egm.Replay;
using Egm.Snapshot;

namespace Egm.FlowNeutralEntryStopEvidence;

internal static partial class Study
{
    private static readonly JsonSerializerOptions ReportJson=new(QuoteReplayReader.Json){MaxDepth=16};
    private sealed record QuoteView(int Cut,string NativeResult,long Event,long Receipt,int RawBidCents,int RawAskCents,string LfSha256);
    private sealed record Position(string Control,int Held,int ContingentBuy,PaperOrder? Working);
    private sealed record MarkAnchor(int Cut,string Phase,int? NativeIndex);
    private sealed record FlowObservation(string ObservationId,string FlowId,string State,string Direction,int AuthoredAmountCents,
        long Source,long Receipt,int SettledDeltaCents,string? PendingParent);
    private sealed record Mark(MarkAnchor Anchor,int Held,int? ReadyBidCents,int BookedTradingCashCents,int SettledDeltaCents,
        int SignedNetSettledCents,int? RawCents,int? NeutralCents,int ObservedHighCents,MarkAnchor ObservedHighAt,int? DrawdownCents);
    private sealed record Stop(int Cut,int ThresholdCents,int DrawdownCents,string NativeDisposition,Position Before,Position After);
    private sealed record NativeAction(int Cut,int Index,string ActionId,string Type,string OrderId,int OrderGeneration,
        string? OriginatingSubmitId,string? CommandSide,int? Units,string Outcome,string? Reason,int? ExecutedPriceCents,
        PaperFill? ActualFill,PaperUnitCapEvaluation? UnitCap,Position Before,Position After,string ExactLedgerLine);
    private sealed record CutReport(QuoteView Quote,FlowObservation? Flow,Mark BeforeMark,Stop? EntryStop,NativeAction[] Actions,Mark[] FillMarks,Position After);
    private sealed record Maximum(int DrawdownCents,MarkAnchor Peak,MarkAnchor Trough);
    private sealed record Completion(int PhysicalQuotes,int NativeApplyIncludingRejects,int ActualNativeFills,int NativeEntryDrainCalls,
        int DeclaredMarks,int UnknownHeldMarks,Maximum ObservedMaximum,Maximum? CompleteDeclaredMaximum,int LastKnownHighCents,
        MarkAnchor LastKnownHighAt,Position EndingBook,string ExactNativeCompleteLine,bool VerifiedFlat);
    private sealed record Result(int SchemaVersion,string Domain,string Profile,MarketKey Market,OwnerKey Owner,string MoneyUnit,
        int ThresholdCents,bool SyntheticOnly,bool FinancialOrDeploymentAuthority,bool ContinuousCoverageClaimed,
        Mark OpeningMark,CutReport[] Cuts,Completion Terminal);

    private sealed record ActionReceipt(int SchemaVersion,string Kind,int Index,long Line,QuoteResult QuoteResult,string Type,string Id,
        string OrderId,string? Side,int? Units,string Outcome,string? Reason,int? OriginalIndex,PaperFill? Fill,PaperOrder? Order,int Position);
    private sealed record NativeComplete(int SchemaVersion,string Kind,int Index,string QuoteSha256,int MaxQuoteAgeMs,int QuoteCount,
        int ActionCount,int FillCount,int Position,string? WorkingOrderId,PaperOrder[] Orders);

    private sealed class Session
    {
        private readonly Prepared data;
        private readonly Action<string,int,string?> edge;
        private readonly StringWriter wire=new(CultureInfo.InvariantCulture);
        private readonly PaperOrderProcessor processor;
        private readonly Dictionary<string,PaperOrder> known=new(StringComparer.Ordinal);
        private int cursor,nativeApplies,fills,drains,declared,unknown,booked,netFlows;
        private BigInteger high=Opening;
        private MarkAnchor peak=new(0,"opening",null);
        private Maximum largest;
        private Stop? priorStop;

        internal Session(Prepared data,Action<string,int,string?> edge)
        {
            this.data=data;this.edge=edge;
            this.processor=new(new PaperLedger(wire),MaxUnits);
            largest=new(0,peak,peak);
            Need(State() is {Control:"open",Held:0,ContingentBuy:0,Working:null});
        }

        private static int Buys(PaperControlState s)=>s.WorkingOrder is {Side:"buy"} w?w.Outstanding:0;
        private Position State()
        {
            var a=processor.ReadControlState();
            Need(a.EntryControl is PaperEntryControl.Open or PaperEntryControl.Draining && a.HeldUnits>=0 &&
                checked(a.HeldUnits+Buys(a))<=MaxUnits);
            return new(a.EntryControl==PaperEntryControl.Open?"open":"draining",a.HeldUnits,Buys(a),a.WorkingOrder);
        }

        private string NextLine()
        {
            var all=wire.ToString();var line=all[cursor..];
            Need(line.Length>1 && line[^1]=='\n' && line.IndexOf('\n')==line.Length-1);
            cursor=all.Length;return line;
        }
        private static T Decode<T>(string raw) where T:class=>JsonSerializer.Deserialize<T>(raw,ReportJson)??throw Bad();
        private static int? Int(BigInteger? x)=>x is { } n?checked((int)n):null;
        private Mark ObserveMark(MarkAnchor anchor,Quote? q,int settlementDelta)
        {
            var b=State();
            int? bid=q is {Native.EntryDataReady:true}?q.Bid:null;
            var m=FlowNeutralMark.At(Opening,booked,netFlows,b.Held,bid is int c?new BigInteger(c):null,high);
            if(m.ChangedHigh)peak=anchor;
            high=m.High;
            int? drop=Int(m.Drop);
            if(drop is null)unknown++;
            else if(drop.Value>largest.DrawdownCents)largest=new(drop.Value,peak,anchor);
            declared++;
            return new(anchor,b.Held,bid,booked,settlementDelta,netFlows,Int(m.Raw),Int(m.Neutral),
                checked((int)high),peak,drop);
        }

        // This is the callback for the actual physical quote, before any same-cut Paper Apply.
        // It is not an action-count boundary and never re-enters through an order result.
        private (FlowObservation? Flow,Mark Mark,Stop? Stop) ObserveQuote(Cut cut)
        {
            var q=cut.Quote;
            FlowObservation? flow=null;
            if(cut.Flow is { } f)
            {
                netFlows=checked(netFlows+f.Delta);
                flow=new(f.Wire.ObservationId,f.Wire.FlowId,f.Wire.State,f.Wire.Direction,f.Amount,
                    f.Source,f.Receipt,f.Delta,f.Wire.MatchingPendingObservationId);
            }
            var mark=ObserveMark(new(q.Cut,"beforeActions",null),q,flow?.SettledDeltaCents??0);
            if(priorStop is not null || mark.DrawdownCents is not int drawdown || drawdown<data.Threshold)return (flow,mark,null);

            var before=State();
            Need(before.Control=="open");
            edge("nativeDrain",q.Cut,null);
            string disposition=processor.ApplyEntryControl(PaperEntryControl.Draining);
            drains++;
            var after=State();
            var expected=before.Working is {Side:"buy"} buy?buy with {CancelPending=true}:before.Working;
            string expectedDisposition=before.Working switch
            {
                null=>"noWorkingOrder", {Side:"sell"}=>"workingSellUntouched",
                {CancelPending:true}=>"buyCancelAlreadyPending", _=>"buyCancelRequested"
            };
            Need(disposition==expectedDisposition && after==before with {Control="draining",Working=expected});
            if(expected is not null)known[expected.OrderId]=expected;
            priorStop=new(q.Cut,data.Threshold,drawdown,disposition,before,after);
            return (flow,mark,priorStop);
        }

        private NativeAction Apply(Quote q,ActionWire a)
        {
            var before=State();
            var index=checked(nativeApplies+1);
            Need(q.Native.EntryDataReady && a.PhysicalActionOrdinal==index && a.NativeQuoteLfSha256==q.Sha256);
            var command=new PaperAction(q.Cut,a.Kind,a.NativeActionId,a.OrderId,a.Side,a.Units);
            known.TryGetValue(command.OrderId,out var original);
            edge("nativeApply",q.Cut,a.NativeActionId);
            var applied=processor.Apply(command,index,q.Native);
            nativeApplies=index;
            string line=NextLine();var row=Decode<ActionReceipt>(line);
            Need(row is {SchemaVersion:1,Kind:"action",OriginalIndex:null} &&
                row.Index==index && row.Line==q.Cut && row.QuoteResult==q.Native.Result && row.Type==command.Type &&
                row.Id==command.Id && row.OrderId==command.OrderId && row.Side==command.Side && row.Units==command.Units &&
                applied.Index==index && applied.Action==command && applied.Audit==q.Native && applied.Outcome==row.Outcome &&
                applied.Reason==row.Reason && applied.Filled==(row.Fill is not null));
            var after=State();int? cents=null;
            PaperOrder? expectedOrder;var expectedAfter=before;
            if(row.Outcome=="accepted" && row.Reason is null)
            {
                switch(command.Type)
                {
                    case "submit":
                        Need(original is null && before.Working is null && row.Fill is null &&
                            (command.Side!="buy" || before.Control=="open"));
                        int amount=command.Units??throw Bad();
                        expectedOrder=new(command.OrderId,command.Side??throw Bad(),amount,0,0,amount,"open",false);
                        expectedAfter=before with {Working=expectedOrder,ContingentBuy=command.Side=="buy"?amount:0};
                        break;
                    case "fill":
                        Need(original is not null && before.Working==original && row.Fill is not null);
                        var f=row.Fill;int px=Cents(f.Price);
                        Need(f.Id==command.Id && f.OrderId==command.OrderId && f.Side==original.Side && f.Units==command.Units &&
                            f.Units>0 && f.Units<=original.Outstanding && px==(f.Side=="buy"?q.Ask:q.Bid));
                        int remaining=checked(original.Outstanding-f.Units), nextHeld=checked(before.Held+(f.Side=="buy"?f.Units:-f.Units));
                        expectedOrder=original with {Filled=checked(original.Filled+f.Units),Outstanding=remaining,
                            Lifecycle=remaining==0?"filled":"partial",CancelPending=remaining!=0 && original.CancelPending};
                        expectedAfter=before with {Held=nextHeld,Working=remaining==0?null:expectedOrder,
                            ContingentBuy=f.Side=="buy"?remaining:0};
                        cents=px;
                        booked=checked(booked+(f.Side=="buy"?-1:1)*f.Units*px);
                        fills++;
                        break;
                    case "requestCancel":
                        Need(original is {CancelPending:false} && before.Working==original && row.Fill is null);
                        expectedOrder=original with {CancelPending=true};expectedAfter=before with {Working=expectedOrder};
                        break;
                    case "confirmCancel":
                        Need(original is {CancelPending:true,Canceled:0} && before.Working==original && row.Fill is null);
                        expectedOrder=original with {Canceled=original.Outstanding,Outstanding=0,Lifecycle="canceled",CancelPending=false};
                        expectedAfter=before with {Working=null,ContingentBuy=0};
                        break;
                    default:throw Bad();
                }
            }
            else
            {
                Need(row.Outcome=="rejected" && row.Fill is null);
                Need(row.Reason switch
                {
                    "entriesDraining"=>command.Type=="submit" && command.Side=="buy" && before.Control=="draining" && original is null,
                    "workingOrderExists"=>command.Type=="submit" && original is null && before.Working is not null,
                    "alreadyPending"=>command.Type=="requestCancel" && original is {CancelPending:true} && before.Working==original,
                    _=>false
                });
                expectedOrder=original;
            }
            Need(after==expectedAfter && row.Order==expectedOrder && row.Position==after.Held &&
                applied.HeldAfter==after.Held && applied.ReservedBuyAfter==after.ContingentBuy &&
                (expectedOrder is null || expectedOrder.Original==checked(expectedOrder.Filled+expectedOrder.Canceled+expectedOrder.Outstanding)));
            if(expectedOrder is not null)known[expectedOrder.OrderId]=expectedOrder;
            return new(q.Cut,index,a.NativeActionId,a.Kind,a.OrderId,a.OrderGeneration,a.OriginatingSubmitNativeId,a.Side,a.Units,
                row.Outcome,row.Reason,cents,row.Fill,applied.UnitCap,before,after,line);
        }

        internal Result Run()
        {
            var opening=ObserveMark(new(0,"opening",null),null,0);
            var cuts=new List<CutReport>(Count);
            foreach(var physical in data.Cuts)
            {
                var q=physical.Quote;
                var (flow,before,stop)=ObserveQuote(physical);
                var actions=new List<NativeAction>();var fillsAtCut=new List<Mark>();
                foreach(var a in physical.Actions)
                {
                    var outcome=Apply(q,a);
                    actions.Add(outcome);
                    if(outcome.ActualFill is not null)
                        fillsAtCut.Add(ObserveMark(new(q.Cut,"afterFill",outcome.Index),q,0));
                }
                var label=q.Native.Result switch
                {
                    QuoteResult.Ready=>"ready",QuoteResult.StaleQuote=>"staleQuote",QuoteResult.MarketClosed=>"marketClosed",_=>throw Bad()
                };
                cuts.Add(new(new(q.Cut,label,q.Event,q.Receipt,q.Bid,q.Ask,q.Sha256),flow,before,stop,actions.ToArray(),fillsAtCut.ToArray(),State()));
            }
            Need(cuts.Count==Count && data.Cuts[^1].Quote.Native.Result==QuoteResult.MarketClosed && drains<=1);
            processor.Complete(new PaperScenario(data.QuoteSha256,data.QuoteLines,[]),Age,nativeApplies);
            var last=NextLine();var end=Decode<NativeComplete>(last);var book=State();
            Need(end is {SchemaVersion:1,Kind:"complete"} && end.Index==nativeApplies+1 && end.QuoteSha256==data.QuoteSha256 &&
                end.MaxQuoteAgeMs==Age && end.QuoteCount==cuts.Count && end.ActionCount==nativeApplies && end.FillCount==fills &&
                end.Position==book.Held && end.WorkingOrderId==book.Working?.OrderId &&
                end.Orders.SequenceEqual(known.Values.OrderBy(x=>x.OrderId,StringComparer.Ordinal)));
            var finish=new Completion(cuts.Count,nativeApplies,fills,drains,declared,unknown,largest,unknown==0?largest:null,
                checked((int)high),peak,book,last,false);
            return new(1,Domain+"/result",data.Profile,Market,Owner,"fictionalIntegralCents",data.Threshold,true,false,false,opening,cuts.ToArray(),finish);
        }
    }

    private static Result Execute(string[] args,bool enforcePlan,Action<string,int,string?> edge)
    {
        var data=Prepare(args,enforcePlan); // Strict full capture before any native order/control state.
        return new Session(data,edge).Run();
    }

    private static int Main(string[] args)
    {
        string result;
        try
        {
            Need(args.Length==11 && args[0]=="rehearse");
            result=JsonSerializer.Serialize(Execute(args[1..],true,static (_,_,_)=>{}),ReportJson);
        }
        catch(Exception e) when(e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException or
            KeyNotFoundException or OverflowException or NotSupportedException or System.Security.SecurityException)
        {
            Console.Error.Write(Error+"\n");return 2;
        }
        Console.Out.Write(result+"\n");
        return 0;
    }
}
