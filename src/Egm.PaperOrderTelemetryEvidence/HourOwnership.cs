using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

// Predeclared synthetic attribution on one shared native TEST book. This is
// a companion observer, not an order policy or a second processor/quote fold.
internal sealed class HourOwnership(HourOwnership.Planned[] plan,DateTimeOffset origin,int scenes,int stepMs,int cap,string symbol)
{
    internal sealed record Planned(string Owner,PaperAction Action);
    private sealed record Strategy(string Key,string Name);
    private sealed record Attempt(int Index,long PhysicalLine,int Cut,string Owner,string Id,string OrderId,string Type,
        string Outcome,string? Reason,string[] Stages,string? PriorWorkingOwner,int PriorWorkingLeaves,
        PaperUnitCapEvaluation? NativeCap,PaperFill? Fill);
    private const int Limit=1<<17;
    private static readonly QuoteResult[] QuoteStates=[QuoteResult.Ready,QuoteResult.SequenceGap,QuoteResult.StaleQuote,QuoteResult.MarketHalted];
    private static readonly Strategy[] Owners=[new("momentum","Momentum Watch"),new("range","Range Guard")];
    private readonly StrategyEconomics economics=new(Owners.Select(o=>o.Key),scenes,11);
    private readonly Dictionary<string,string> orders=new(StringComparer.Ordinal);
    private readonly Dictionary<string,int> held=Owners.ToDictionary(o=>o.Key,_=>0,StringComparer.Ordinal);
    private readonly HashSet<string> attempts=new(StringComparer.Ordinal);
    private readonly List<Attempt> actions=[];
    private readonly List<object?[]?> work=[];
    private PaperControlState? lastState;
    private int filled;

    internal void Before(Planned p,PaperControlState native)
    {
        var a=p.Action;
        Need(held.ContainsKey(p.Owner) && attempts.Add(a.Id) && held.Values.Sum()==native.HeldUnits);
        if(a.Type=="submit")
        {
            Need(!orders.ContainsKey(a.OrderId));
            if(a.Side=="sell")Need(a.Units>0 && a.Units<=held[p.Owner]);
        }
        else
        {
            Need(a.Type is "fill" or "requestCancel" or "confirmCancel" &&
                 orders.TryGetValue(a.OrderId,out var owner) && owner==p.Owner &&
                 native.WorkingOrder is { } w && w.OrderId==a.OrderId);
            if(a.Type=="fill" && native.WorkingOrder?.Side=="sell")Need(a.Units>0 && a.Units<=held[p.Owner]);
        }
    }

    internal void After(int cut,Planned p,PaperControlState before,EvaluatedPaperAction receipt,PaperFill? fill,PaperControlState after)
    {
        var a=p.Action;
        Need(receipt.Action==a && receipt.Index==actions.Count+1 && ReferenceEquals(plan[actions.Count],p) &&
             receipt.Audit.Line==a.Line && a.Line==cut+1 &&
             (receipt.Outcome is "accepted" or "rejected") && receipt.Filled==(fill is not null) &&
             receipt.HeldAfter==after.HeldUnits &&
             receipt.ReservedBuyAfter==(after.WorkingOrder is { Side:"buy" } buy?buy.Outstanding:0));
        string? priorOwner=before.WorkingOrder is { } prior?orders[prior.OrderId]:null;
        int priorLeaves=before.WorkingOrder?.Outstanding??0;
        var stages=new List<string>{"quote"};
        if(receipt.Audit.EntryDataReady)
        {
            stages.Add("declaredAttempt");
            if(a.Type=="submit")stages.Add("nativeAdmission");
        }
        else
        {
            Need(receipt.Outcome=="rejected" && receipt.Reason=="quoteNotReady" && receipt.UnitCap is null && fill is null);
        }
        if(receipt.Reason=="workingOrderExists")
            Need(a.Type=="submit" && priorOwner is not null && priorLeaves>0 && receipt.UnitCap is null);
        if(receipt.UnitCap is { } applied)
        {
            Need(receipt.Audit.EntryDataReady && a.Type=="submit" && a.Side=="buy" && priorOwner is null &&
                 applied.HeldBefore==before.HeldUnits && applied.ReservedBuyBefore==0 && applied.Cap==cap &&
                 applied.Passed==(receipt.Outcome=="accepted"));
            stages.Add("nativeCap");
        }
        if(receipt.Outcome=="accepted")
        {
            stages.Add("nativeOrder");
            if(a.Type=="submit")Need(orders.TryAdd(a.OrderId,p.Owner));
        }
        else Need(before==after && fill is null);
        if(fill is not null)
        {
            Need(a.Type=="fill" && receipt.Outcome=="accepted" && fill.Id==a.Id && fill.OrderId==a.OrderId &&
                 orders[a.OrderId]==p.Owner && fill.Units==a.Units && fill.Side==before.WorkingOrder?.Side &&
                 fill.Price==(fill.Side=="buy"?receipt.Audit.Quote.Ask:receipt.Audit.Quote.Bid));
            held[p.Owner]=checked(held[p.Owner]+(fill.Side=="buy"?fill.Units:-fill.Units));
            economics.Fill(p.Owner,fill);filled++;stages.Add("nativeFill");
        }
        Need(held.Values.All(h=>h>=0) && held.Values.Sum()==after.HeldUnits);
        actions.Add(new(receipt.Index,a.Line,cut,p.Owner,a.Id,a.OrderId,a.Type,receipt.Outcome,receipt.Reason,stages.ToArray(),
            priorOwner,priorLeaves,receipt.UnitCap,fill));
    }

    internal void FinishCut(int index,string quoteSha,QuoteAudit q,PaperControlState state)
    {
        long cut=index*(long)stepMs;
        Need(index==work.Count && q.Line==index+1 && q.Quote.Instrument==symbol && q.Quote.Source=="synthetic-hour" &&
             q.Quote.ReceivedAtUtc==origin.AddMilliseconds(cut) && held.Values.Sum()==state.HeldUnits);
        var w=state.WorkingOrder;
        if(w is not null)Need(w.Outstanding>0 && orders.ContainsKey(w.OrderId));
        work.Add(w is null?null:new object?[]{orders[w.OrderId],w.OrderId,w.Side,w.Outstanding,w.CancelPending});
        economics.FinishCut(index,cut,quoteSha,q,held);
        lastState=state;
    }

    internal byte[] Complete(string quoteSha,string hourSha,int nativeActions,int nativeFills)
    {
        Need(work.Count==scenes && nativeActions==plan.Length && actions.Count==nativeActions &&
             filled==nativeFills && lastState is { HeldUnits:0,WorkingOrder:null });
        economics.RequireComplete();
        string planSha=PinnedSyntheticInput.Hash(JsonSerializer.SerializeToUtf8Bytes(new {owners=Owners,plan,cap},QuoteReplayReader.Json));
        string run=PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes("sealed-hour-owner-v1\n"+hourSha+"\n"+quoteSha+"\n"+planSha+"\n"));
        var raw=JsonSerializer.SerializeToUtf8Bytes(new {
            schemaVersion=1,kind="sealedSyntheticPaperHourOwners",syntheticOnly=true,nativeTerminal=true,
            runId=run,legacyHourSha256=hourSha,quoteSha256=quoteSha,ownershipPlanSha256=planSha,
            originUtc=origin,symbol,stepMs,durationMs=(scenes-1L)*stepMs,
            accountWideCapUnits=cap,sharedWorkingOrderSlots=1,nativeActions,nativeFills,
            feePolicy=StrategyEconomics.FeePolicy,currency="syntheticQuoteUnits",centsPerUnit=100,allocation="chronologicalFifo",
            forecastInfluencedPaper=false,owners=Owners,
            quoteStates=QuoteStates,
            cutFields=new[]{"index","rawQuoteSha256","quoteStateIndex","markBidCents","markedQuoteAgeMs","working","owners"},
            workingFields=new[]{"owner","orderId","side","leaves","cancelPending"},
            ownerFields=StrategyEconomics.CompactOwnerFields,
            allocationFields=new[]{"cut","owner","entryFillId","exitFillId","units","netRealizedCents"},
            cuts=economics.CompactCuts(work,state=>
            {
                int index=Array.IndexOf(QuoteStates,state);Need(index>=0);return index;
            }),actions,allocations=economics.CompactAllocations()
        },QuoteReplayReader.Json);
        Need(raw.Length<Limit);
        return raw;
    }

    private static void Need(bool yes)
    {
        if(!yes)throw new InvalidDataException("Hour owner attribution disagrees with the declared native run.");
    }
}
