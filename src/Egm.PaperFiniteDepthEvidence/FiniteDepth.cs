using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;

namespace Egm.PaperFiniteDepthEvidence;

internal static partial class FiniteDepth
{
    private sealed class Pool(Offer offer,int line)
    {
        internal readonly Offer Offer=offer;
        internal readonly int Line=line;
        internal int Accepted;
        internal int Discarded;
        internal int Remaining=offer.Units;
        internal string Ending="retainedAtEof";
        internal void Close(string why)
        {
            Discarded=checked(Discarded+Remaining);Remaining=0;Ending=why;
        }
        internal void Book(int units)
        {
            Need(units>0 && Remaining>=units);
            Remaining=checked(Remaining-units);Accepted=checked(Accepted+units);
        }
        internal object Evidence()
        {
            Need(Offer.Units==checked(Accepted+Discarded+Remaining));
            return new {Offer.Generation,Offer.ObservationId,Offer.AskCents,Offer.SourceAt,Offer.ReceivedAt,
                activationLine=Line,issued=Offer.Units,Accepted,Discarded,Remaining,endingDisposition=Ending};
        }
    }

    private sealed class CapturedLedger(StringWriter wire):PaperLedger(wire)
    {
        internal PaperFill? LastFill { get; private set; }
        internal bool CompleteObserved { get; private set; }
        public override void Action(int index,PaperAction action,QuoteAudit audit,string outcome,string? reason,
            int? originalIndex,PaperFill? fill,PaperOrder? order,PaperOrder? workingOrder,int position)
        {
            Need(!CompleteObserved);
            LastFill=fill;
            base.Action(index,action,audit,outcome,reason,originalIndex,fill,order,workingOrder,position);
        }
        public override void Complete(PaperScenario scenario,int age,int count,int fills,int position,
            string? workingOrderId,IEnumerable<PaperOrder> orders)
        {
            Need(!CompleteObserved);CompleteObserved=true;
            base.Complete(scenario,age,count,fills,position,workingOrderId,orders);
        }
    }
    private sealed record Admission(int Limit,DateTimeOffset AcceptedAt,DateTimeOffset Deadline);

    // Witnesses are private test seams at the one actual Apply edge and after
    // each real cut. The CLI has no way to request or disclose a pending offer.
    private static void Run(string[] args,Stream output,Action? beforeApply,Action<int,bool>? afterCut)
    {
        var p=Prepare(args); // Complete closed preflight, also for ignored rows.
        using var buffer=new StringWriter(CultureInfo.InvariantCulture){NewLine="\n"};
        var ledger=new CapturedLedger(buffer);
        var native=new PaperOrderProcessor(ledger,Cap);
        var actions=new List<PaperAction>();
        var admissions=new Dictionary<string,Admission>(StringComparer.Ordinal);
        var pools=new List<Pool>();
        var rows=new List<object>(p.Rows.Length);
        Pool? active=null;
        int effective=0,fillCount=0;
        bool expired=false;

        EvaluatedPaperAction Apply(PaperAction action,QuoteAudit quote)
        {
            beforeApply?.Invoke();
            var result=native.Apply(action,actions.Count+1,quote);
            actions.Add(action);
            return result;
        }

        foreach(var cut in p.Rows)
        {
            var audit=cut.Audit;var quote=audit.Quote;int line=checked((int)audit.Line);
            if(!cut.Ignore)
            {
                effective=line;
                if(cut.Discard is { } why)
                {
                    Need(active is not null);
                    active!.Close(why);active=null;
                }
                if(cut.Activate is { } offer)
                {
                    Need(active is null);
                    active=new(offer,line);pools.Add(active);
                }
            }
            int? remainingBefore=active?.Remaining;
            var working=native.ReadControlState().WorkingOrder;
            string reason="ignoredNativeRow";
            PaperFill? fill=null;
            if(!cut.Ignore)
            {
                expired=false;
                if(working is null)reason="noWorking";
                else
                {
                    Need(working.Side=="buy" && admissions.ContainsKey(working.OrderId));
                    var admission=admissions[working.OrderId];
                    expired=quote.ReceivedAtUtc>admission.Deadline;
                    if(!audit.EntryDataReady)reason="nativeQuoteBlocked";
                    else if(expired)reason="afterDeadline";
                    else if(quote.EventAtUtc<=admission.AcceptedAt || quote.ReceivedAtUtc<=admission.AcceptedAt)
                        reason="beforeOriginalSubmit";
                    else if(Cents(quote.Ask)>admission.Limit)reason="limitNotMarketable";
                    else if(active is null)reason="depthUnavailable";
                    else if(active.Remaining==0)reason="knownZero";
                    else
                    {
                        Need(active.Offer.AskCents==Cents(quote.Ask));
                        int qty=Math.Min(working.Outstanding,active.Remaining);
                        string id=FormattableString.Invariant($"fd.{p.Run}.{active.Offer.Generation}.{line}.{working.OrderId}");
                        var response=Apply(new(line,"fill",id,working.OrderId,null,qty),audit);
                        fill=ledger.LastFill;
                        Need(response is {Outcome:"accepted",Filled:true} && fill is not null && fill.Id==id &&
                            fill.OrderId==working.OrderId && fill.Side=="buy" && fill.Units==qty && fill.Price==quote.Ask);
                        active.Book(qty);fillCount=checked(fillCount+1);reason="fill";
                    }
                }
            }

            string? controlOutcome=null,controlReason=null;
            if(cut.Command is { } command)
            {
                var a=command.Action;
                var response=Apply(a,audit);
                controlOutcome=response.Outcome;controlReason=response.Reason;
                Need(!response.Filled && ledger.LastFill is null && response.Outcome is "accepted" or "rejected");
                if(a.Type=="submit" && response.Outcome=="accepted")
                    Need(admissions.TryAdd(a.OrderId,new(command.Limit!.Value,quote.ReceivedAtUtc,command.Deadline!.Value)));
            }
            var state=native.ReadControlState();
            rows.Add(new {line,nativeQuote=audit.Result,effectiveLine=effective,quote.Sequence,
                nativeSourceAt=quote.EventAtUtc,nativeReceivedAt=quote.ReceivedAtUtc,
                timeExpiredForCurrentAdmission=expired,activeGeneration=active?.Offer.Generation,
                availableObservationId=active?.Offer.ObservationId,knownDisplayUnits=active?.Offer.Units,
                usableUnits=active?.Remaining,remainingBeforeOpportunity=remainingBefore,
                disposition=reason,actualFill=fill,controlId=cut.Command?.Action.Id,controlOutcome,controlReason,
                held=state.HeldUnits,workingOrder=state.WorkingOrder,buyLeaves=state.WorkingOrder?.Outstanding??0,
                cancelPending=state.WorkingOrder?.CancelPending??false});
            afterCut?.Invoke(line,cut.Pending);
        }
        Need(rows.Count==p.Quotes.Length && !ledger.CompleteObserved);
        native.Complete(new PaperScenario(p.QuoteSha,p.Quotes,actions.ToArray()),NativeAge,actions.Count);
        Need(ledger.CompleteObserved);
        string raw=buffer.ToString();
        Need(raw.Count(c=>c=='\n')==actions.Count+1 && raw[^1]=='\n');
        var final=native.ReadControlState();
        byte[] result=JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion=1,kind="conservedAuthoredSyntheticDepth",syntheticOnly=true,
            liquidityEstimated=false,calibratedToVenue=false,tradingAuthority=false,
            run=p.Run,quoteSha256=p.QuoteSha,depthSha256=p.DepthSha,planSha256=p.PlanSha,
            rows,pools=pools.Select(x=>x.Evidence()).ToArray(),nativeApplyCount=actions.Count,actualAcceptedFillCount=fillCount,
            nativeLedgerJsonl=raw,nativeComplete=true,held=final.HeldUnits,workingOrder=final.WorkingOrder,
            buyLeaves=final.WorkingOrder?.Outstanding??0
        },Json);
        Need(result.Length<256<<10);
        output.Write(result);output.WriteByte(10);
    }

    internal static int Main(string[] args)
    {
        if(args.Length!=7 || args[0]!="rehearse")
        {
            Console.Error.WriteLine("Usage: Egm.PaperFiniteDepthEvidence rehearse <quotes> <pin> <depth> <pin> <plan> <pin>");
            return 2;
        }
        try{Run(args[1..],Console.OpenStandardOutput(),null,null);return 0;}
        catch(Exception e) when(e is IOException or InvalidDataException or ArgumentException or
            KeyNotFoundException or InvalidOperationException or JsonException or OverflowException)
        {
            Console.Error.WriteLine("Conserved depth refused: expected closed, matching synthetic evidence.");
            return 1;
        }
    }
}
