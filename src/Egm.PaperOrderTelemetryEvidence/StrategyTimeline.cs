using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

// Bounded same-run fixture, separate from the published Hour and Symbol Explorer tapes.
internal static class StrategyTimeline
{
    private const int Count=16, StepMs=5000, MaxAge=250, Cap=5;
    private const string Source="synthetic-strategy-timeline", Symbol="TEST";
    private static readonly DateTimeOffset Origin = new(2026,1,7,14,30,0,TimeSpan.Zero);
    private sealed record Strategy(string Key,string Name,string Instrument);
    private static readonly Strategy[] Strategies =
        [new("momentum","Momentum Watch",Symbol),new("range","Range Guard",Symbol)];
    private sealed record Planned(string Owner,PaperAction Action,string Outcome,string? Reason);
    private sealed record OwnerState(string Key,int HeldUnits,string? WorkingOrderId,int WorkingLeaves);
    private sealed record Health(string Event,string Id,string? PreviousFault,long CutMs,string Reason);
    private sealed record Stage(string Node,string State,string Reason);
    private sealed record Cycle(string Owner,string Id,Stage[] Observed,ActionReceipt? Native,int HeldUnits,string? WorkingOrderId);
    private sealed record ActionReceipt(int Index,string Owner,string Id,string OrderId,string Type,string Outcome,
        string? Reason,string? Admission,PaperUnitCapEvaluation? UnitCap,PaperFill? Fill);
    private sealed record Cut(int Index,long CutMs,string QuoteSha256,QuoteResult QuoteResult,string HealthState,
        string? ActiveFault,long? FaultSinceMs,Health? HealthEvent,Cycle[] Cycles,OwnerState[] Owners,bool Complete);

    private static Planned A(int cut,string owner,string type,string id,string order,string? side,int? units,string? rejection=null)=>
        new(owner,new(cut+1,type,id,order,side,units),rejection is null?"accepted":"rejected",rejection);
    private static readonly Planned[] Plan=
    [
        A(1,"momentum","submit","M-cap","M-rejected","buy",7,"potentialUnitCap"),
        A(2,"momentum","submit","M-enter","M-1","buy",3),
        A(2,"range","submit","R-busy","R-rejected","buy",1,"workingOrderExists"),
        A(3,"momentum","fill","M-part","M-1",null,2),
        A(6,"momentum","fill","M-final","M-1",null,1),
        A(7,"momentum","submit","M-exit","M-2","sell",3),
        A(8,"momentum","fill","M-closed","M-2",null,3),
        A(9,"range","submit","R-enter","R-1","buy",2),
        A(10,"range","fill","R-fill","R-1",null,2),
        A(11,"range","submit","R-exit","R-2","sell",2),
        A(12,"range","fill","R-closed","R-2",null,2),
    ];
    private static QuoteEvent Quote(int i)
    {
        var t=Origin.AddMilliseconds(i*(long)StepMs);
        int center=10_000+3*i+(i%3)*8;
        return new(1,Source,Symbol,i+1+(i>=4?1:0),i is 0 or 6?QuoteKind.Snapshot:QuoteKind.Update,
            t.AddMilliseconds(i==13?-651:-18),t,(center-2)/100m,(center+3)/100m,MarketStatus.Open);
    }

    private sealed class Trace() : PaperLedger(TextWriter.Null)
    {
        internal int Count, Terminal;
        internal PaperFill? Fill;
        public override void Action(int index,PaperAction action,QuoteAudit audit,string outcome,string? reason,
            int? originalIndex,PaperFill? fill,PaperOrder? order,PaperOrder? work,int position)
        {
            Require(index==++Count && originalIndex is null);
            Fill=fill;
        }
        public override void Complete(PaperScenario scenario,int age,int actions,int fills,int position,
            string? workingOrderId,IEnumerable<PaperOrder> orders)
        {
            Require(scenario.Quotes.Length==StrategyTimeline.Count && actions==Count && fills==5 &&
                   age==MaxAge && position==0 && workingOrderId is null);
            Terminal++;
        }
    }

    private static void Require(bool yes)
    {
        if(!yes) throw new InvalidDataException("Same-run strategy timeline did not match native causal receipts.");
    }

    internal static void Write(Stream output,bool captureEconomics=false)
    {
        var quotes=Enumerable.Range(0,Count).Select(i=>JsonSerializer.Serialize(Quote(i),QuoteReplayReader.Json)).ToArray();
        string quotePin=PinnedSyntheticInput.Hash(Encoding.UTF8.GetBytes(string.Join('\n',quotes)+'\n'));
        string planPin=PinnedSyntheticInput.Hash(JsonSerializer.SerializeToUtf8Bytes(new{Strategies,Plan,Cap},QuoteReplayReader.Json));
        string run=PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(quotePin+"\n"+planPin+"\n"));
        var scenario=new PaperScenario(quotePin,quotes,Plan.Select(p=>p.Action).ToArray());
        var writer=new Trace();var native=new PaperOrderProcessor(writer,Cap);
        var ownerOrders=new Dictionary<string,string>(StringComparer.Ordinal);
        var held=Strategies.ToDictionary(s=>s.Key,_=>0,StringComparer.Ordinal);
        var ids=new HashSet<string>(StringComparer.Ordinal);
        var cuts=new List<Cut>();
        var economics=captureEconomics?new StrategyEconomics(Strategies.Select(s=>s.Key)):null;
        string? activeFault=null;
        long? faultSince=null;
        int applied=0;
        foreach(var q in new QuoteReplayReader(MaxAge).Read(quotes))
        {
            int i=cuts.Count;
            long clock=i*(long)StepMs;
            Require(q.Line==i+1 && q.Quote.Instrument==Symbol && q.Quote.Source==Source &&
                    q.Quote.ReceivedAtUtc==Origin.AddMilliseconds(clock));
            Health? change=null;
            if(!q.EntryDataReady && activeFault is null)
            {
                Require(q.Result is QuoteResult.SequenceGap or QuoteResult.StaleQuote);
                activeFault=$"quote-{i}";
                faultSince=clock;
                change=new("fault",activeFault,null,clock,q.Result.ToString());
            }
            else if(q.EntryDataReady && activeFault is not null)
            {
                change=new("recovery",$"quote-{i}",activeFault,clock,"nativeQuoteReady");
                activeFault=null;faultSince=null;
            }

            var cycles=new List<Cycle>();
            foreach(var strategy in Strategies)
            {
                var actions=Plan.Where(p=>p.Owner==strategy.Key && p.Action.Line==q.Line).ToArray();
                Require(actions.Length<=1);
                var act=actions.SingleOrDefault();
                var stages=new List<Stage>{new("quote",q.EntryDataReady?"ready":"blocked",q.Result.ToString())};
                ActionReceipt? evidence=null;
                if(q.EntryDataReady)
                {
                    stages.Add(new("decision",act is null?"noTrade":act.Action.Type=="submit"?"candidate":"manage",
                        act is null?"noFixtureCandidate":"declaredFixtureAction"));
                    if(act is not null)
                    {
                        var a=act.Action;
                        Require(ids.Add(a.Id));
                        if(a.Type=="submit")
                            Require(!ownerOrders.ContainsKey(a.OrderId) && (a.Side!="sell" || a.Units<=held[strategy.Key]));
                        else
                            Require(ownerOrders.TryGetValue(a.OrderId,out var owner) && owner==strategy.Key &&
                                native.ReadControlState().WorkingOrder?.OrderId==a.OrderId);
                        var priorWorking=native.ReadControlState().WorkingOrder;
                        var receipt=native.Apply(a,++applied,q);
                        Require(receipt.Index==applied && receipt.Outcome==act.Outcome && receipt.Reason==act.Reason &&
                            receipt.Filled==(writer.Fill is not null));
                        string? admission=null;
                        if(a.Type=="submit")
                        {
                            bool occupied=priorWorking is not null;
                            Require((receipt.Reason=="workingOrderExists")==occupied);
                            admission=occupied?"occupied":"slotPassed";
                            stages.Add(new("admission",occupied?"blocked":"passed",
                                occupied?"nativeWorkingOrderSlotOccupied":"nativeWorkingOrderSlotPassed"));
                        }
                        if(receipt.UnitCap is { } cap)
                            stages.Add(new("risk",cap.Passed?"passed":"blocked","nativePotentialUnitCap"));
                        if(receipt.Outcome=="accepted")
                            stages.Add(new("order","accepted",a.Type));
                        if(a.Type=="submit" && receipt.Outcome=="accepted")
                            Require(ownerOrders.TryAdd(a.OrderId,strategy.Key));
                        if(writer.Fill is { } fill)
                        {
                            Require(a.Type=="fill" && ownerOrders[a.OrderId]==strategy.Key && fill.Id==a.Id && fill.OrderId==a.OrderId &&
                                fill.Units==a.Units && fill.Price==(fill.Side=="buy"?q.Quote.Ask:q.Quote.Bid));
                            held[strategy.Key]+=fill.Side=="buy"?fill.Units:-fill.Units;
                            economics?.Fill(strategy.Key,fill);
                            stages.Add(new("fill","accepted","nativeExecutionCallback"));
                        }
                        evidence=new(applied,strategy.Key,a.Id,a.OrderId,a.Type,receipt.Outcome,receipt.Reason,admission,receipt.UnitCap,writer.Fill);
                    }
                }
                else Require(act is null);
                var current=native.ReadControlState();
                Require(held.Values.All(x=>x>=0) && held.Values.Sum()==current.HeldUnits);
                var working=current.WorkingOrder is { } open && ownerOrders[open.OrderId]==strategy.Key?open.OrderId:null;
                cycles.Add(new(strategy.Key,$"{strategy.Key}:{i}",stages.ToArray(),evidence,held[strategy.Key],working));
            }
            var nativeWorking=native.ReadControlState().WorkingOrder;
            var owners=Strategies.Select(s=>
            {
                var w=nativeWorking is { } open && ownerOrders[open.OrderId]==s.Key?open:null;
                return new OwnerState(s.Key,held[s.Key],w?.OrderId,w?.Outstanding??0);
            }).ToArray();
            var linePin=PinnedSyntheticInput.Hash(Encoding.UTF8.GetBytes(quotes[i]));
            economics?.FinishCut(i,clock,linePin,q,held);
            cuts.Add(new(i,clock,linePin,q.Result,
                activeFault is null?"healthy":"quoteInterrupted",activeFault,faultSince,change,cycles.ToArray(),owners,false));
        }
        Require(cuts.Count==Count && applied==Plan.Length && activeFault is null);
        native.Complete(scenario,MaxAge,applied);
        Require(writer.Terminal==1);
        cuts[^1]=cuts[^1] with { Complete=true };
        var raw=JsonSerializer.SerializeToUtf8Bytes(new{schemaVersion=1,kind="sealedSyntheticStrategyTimeline",syntheticOnly=true,
            runId=run,quoteSha256=quotePin,planSha256=planPin,originUtc=Origin,stepMs=StepMs,instrument=Symbol,
            nativeTerminal=true,strategies=Strategies,cuts},QuoteReplayReader.Json);
        Require(raw.Length<1<<17);
        byte[]? second=economics?.Complete(run,quotePin,planPin,Symbol,PinnedSyntheticInput.Hash([..raw,(byte)'\n']));
        output.Write(raw);output.WriteByte((byte)'\n');
        if(second is not null) { output.Write(second);output.WriteByte((byte)'\n'); }
    }
}
