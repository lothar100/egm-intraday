using System.Globalization;
using System.Text.Json;
using System.Diagnostics;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal static class StrategyTimelineProjection
{
    internal const string EvidenceSha="b294f397252bf44897f8dae8e214a46f715697d8a7fcf7a5b628e37cbadd2bad";
    private const string Scope="Synthetic strategy receipt rehearsal; no live strategy, market connection or return estimate.";
    private const string ClockScope="Elapsed fixture time, not elapsed cloud service time; intra-cut stages have no recorded duration.";
    private static readonly (string Key,string Label)[] Nodes=
        [("quote","Quote"),("decision","Decision"),("admission","Native admission"),("risk","Hard rule"),("order","Paper order"),("fill","Fill receipt")];
    private sealed record Strategy(string Key,string Name,string Instrument);
    private sealed record Book(string Key,int HeldUnits,string? WorkingOrderId,int WorkingLeaves);
    private sealed record Health(string Event,string Id,string? PreviousFault,long CutMs,string Reason);
    private sealed record Stage(string Node,string State,string Reason);
    private sealed record Fill(string Id,string OrderId,string Side,int Units,decimal Price);
    private sealed record NativeAction(int Index,string Owner,string Id,string OrderId,string Type,string Outcome,
        string? Reason,string? Admission,PaperUnitCapEvaluation? UnitCap,Fill? Fill);
    private sealed record Submission(string Owner,string ActionId,int Cut);
    private sealed record Cycle(string Owner,string Id,Stage[] Observed,NativeAction? Native,int HeldUnits,string? WorkingOrderId)
    {
        internal Submission? FillOrigin { get; set; }
    }
    private sealed record Cut(int Index,long CutMs,string QuoteSha256,string QuoteResult,string HealthState,string? ActiveFault,
        long? FaultSinceMs,Health? HealthEvent,Cycle[] Cycles,Book[] Owners,bool Complete);
    private sealed record Document(int SchemaVersion,string Kind,bool SyntheticOnly,string RunId,string QuoteSha256,string PlanSha256,
        DateTimeOffset OriginUtc,int StepMs,string Instrument,bool NativeTerminal,Strategy[] Strategies,Cut[] Cuts);
    internal sealed record NodeView(string Key,string Label,bool Observed,string? State,string? Reason);
    internal sealed record StrategyRow(string Key,string Name,string Symbol,string Status,string? CurrentStage,
        string StatusReason,long? BlockedForMs,int HeldUnits,string? WorkingOrderId,int WorkingLeaves,string PaperPnl,
        NodeView[] Nodes);

    internal static bool IsMode(string? mode) =>
        mode is "--native-strategies-timeline-plan" or "--native-strategy-timeline-detail" or "--gtk-strategies-timeline"
          or "--gtk-strategies-timeline-with-notifications" or "--native-strategies-notifications-summary"
          or "--gtk-strategies-timeline-with-economics" or "--native-strategies-economics";

    private static void Need(bool yes)
    {
        if(!yes) throw new InvalidDataException("Expected the complete matched synthetic strategy timeline.");
    }

    private static Document Open(string path)
    {
        var raw=OmarchyPalette.ReadStableRegular(path,1<<17);
        Need(SnapshotCodec.Hash(raw)==EvidenceSha);
        var d=JsonSerializer.Deserialize<Document>(raw,SnapshotCodec.Json) ?? throw new InvalidDataException();
        Validate(d);
        return d;
    }

    private static void Validate(Document d)
    {
        Need(d is { SchemaVersion:1,Kind:"sealedSyntheticStrategyTimeline",SyntheticOnly:true,NativeTerminal:true,
                   StepMs:5000,Instrument:"TEST",Strategies.Length:2,Cuts.Length:16 } &&
             d.OriginUtc.Offset==TimeSpan.Zero && d.Strategies.Select(s=>s.Key).SequenceEqual(["momentum","range"]));
        Need(d.Strategies.All(s=>s.Instrument==d.Instrument));
        var orders=new Dictionary<string,Submission>(StringComparer.Ordinal);
        var held=d.Strategies.ToDictionary(s=>s.Key,_=>0,StringComparer.Ordinal);
        var actionIds=new HashSet<string>(StringComparer.Ordinal);
        string? fault=null;long? faultStart=null;
        int actions=0,fills=0;
        for(int i=0;i<d.Cuts.Length;i++)
        {
            var cut=d.Cuts[i];
            Need(cut.Index==i && cut.CutMs==i*(long)d.StepMs && cut.Complete==(i==d.Cuts.Length-1));
            bool ready=cut.QuoteResult=="ready";
            if(cut.HealthEvent is { } e)
            {
                Need(e.CutMs==cut.CutMs && e.Id==$"quote-{i}");
                if(e.Event=="fault")
                {
                    Need(!ready && fault is null && e.PreviousFault is null);
                    fault=e.Id;faultStart=cut.CutMs;
                }
                else
                {
                    Need(e.Event=="recovery" && ready && fault is not null && e.PreviousFault==fault);
                    fault=null;faultStart=null;
                }
            }
            Need(cut.ActiveFault==fault && cut.FaultSinceMs==faultStart &&
                (cut.HealthState=="healthy" && ready && fault is null || cut.HealthState=="quoteInterrupted" && !ready && fault is not null));
            Need(cut.Cycles.Length==d.Strategies.Length && cut.Owners.Length==d.Strategies.Length);
            for(int j=0;j<d.Strategies.Length;j++)
            {
                var key=d.Strategies[j].Key;var cycle=cut.Cycles[j];var book=cut.Owners[j];
                Need(cycle.Owner==key && cycle.Id==$"{key}:{i}" && book.Key==key &&
                    cycle.Observed.Length>=1 && cycle.Observed[0].Node=="quote" &&
                    cycle.Observed[0].State==(ready?"ready":"blocked"));
                var ordinals=cycle.Observed.Select(s=>Array.FindIndex(Nodes,x=>x.Key==s.Node)).ToArray();
                Need(ordinals[0]==0 && ordinals.Zip(ordinals.Skip(1)).All(pair=>pair.First<pair.Second) &&
                    cycle.Observed.Any(s=>s.Node=="decision")==ready &&
                    cycle.Observed.Any(s=>s.Node=="order")== (cycle.Native is { Outcome:"accepted" }));
                if(cycle.Native is { } a)
                {
                    Need(ready && a.Owner==key && a.Index==++actions && actionIds.Add(a.Id) &&
                        (a.Admission is not null)==cycle.Observed.Any(s=>s.Node=="admission") &&
                        (a.UnitCap is not null)==cycle.Observed.Any(s=>s.Node=="risk") &&
                        (a.Fill is not null)==cycle.Observed.Any(s=>s.Node=="fill") &&
                        (a.Fill is not null)==(a.Outcome=="accepted" && a.Type=="fill"));
                    var risk=cycle.Observed.SingleOrDefault(s=>s.Node=="risk");
                    if(a.UnitCap is { } cap) Need(risk?.State==(cap.Passed?"passed":"blocked"));
                    if(a.Type=="submit")
                    {
                        var admission=cycle.Observed.SingleOrDefault(s=>s.Node=="admission");
                        Need(a.Reason=="workingOrderExists" ? a.Admission=="occupied" && admission?.State=="blocked" &&
                                a.UnitCap is null && a.Outcome=="rejected" :
                            a.Admission=="slotPassed" && admission?.State=="passed");
                    }
                    else Need(a.Admission is null);
                    if(a.Reason=="potentialUnitCap") Need(a.Outcome=="rejected" && a.UnitCap is { Passed:false } &&
                        cycle.Observed[^1].Node=="risk");
                    if(a.Type=="submit" && a.Outcome=="accepted") Need(orders.TryAdd(a.OrderId,new(key,a.Id,i)));
                    if(a.Fill is { } f)
                    {
                        fills++;
                        Need(a.Type=="fill" && a.Outcome=="accepted" && f.Id==a.Id && f.OrderId==a.OrderId &&
                             f.Units>0 && f.Price>0 && f.Side is "buy" or "sell");
                        Need(orders.TryGetValue(f.OrderId,out var origin) && origin.Owner==key && origin.Cut<i);
                        cycle.FillOrigin=origin;
                        held[key]+=f.Side=="buy"?f.Units:-f.Units;
                    }
                }
                Need(held[key]==book.HeldUnits && held[key]==cycle.HeldUnits && held[key]>=0 && book.WorkingLeaves>=0 &&
                    (book.WorkingOrderId is not null)==(book.WorkingLeaves>0) && book.WorkingOrderId==cycle.WorkingOrderId);
                if(book.WorkingOrderId is { } working)
                    Need(orders.TryGetValue(working,out var submission) && submission.Owner==key);
            }
            Need(cut.Owners.Count(o=>o.WorkingOrderId is not null)<=1);
        }
        Need(actions==11 && fills==5 && fault is null && held.Values.All(x=>x==0));
    }

    private static StrategyRow Row(Strategy strategy,Cut cut)
    {
        var cycle=cut.Cycles.Single(c=>c.Owner==strategy.Key);
        var book=cut.Owners.Single(c=>c.Key==strategy.Key);
        var outcome=(cut.Complete,cut.ActiveFault,cycle.Native,book.WorkingOrderId) switch
        {
            (true,_,_,_)=>("Complete","Verified terminal; not a new action."),
            (_,not null,_,_)=>("Quote blocked",QuoteReason(cut.QuoteResult)),
            (_,_,{ Outcome:"rejected",Reason:"potentialUnitCap" },_)=>("Blocked by hard rule","The native unit-cap check blocked this candidate."),
            (_,_,{ Outcome:"rejected",Reason:"workingOrderExists" },_)=>("Blocked by working order","A native working order already uses the slot; the cap was not evaluated."),
            (_,_,{ Fill:not null },_)=>("Simulated fill recorded","Accepted native fill belongs to this strategy's bound order."),
            (_,_,{ Type:"submit",Outcome:"accepted" },_)=>("Paper order working","Native accepted a working order; no fill is implied."),
            (_,_,_,not null)=>("Waiting for fill","A previous bound order is still working; ordinary waiting."),
            _=>("Waiting · no trade","No candidate at this cut; this is not a fault."),
        };
        return new(strategy.Key,strategy.Name,strategy.Instrument,outcome.Item1,cycle.Observed.LastOrDefault()?.Node,outcome.Item2,
            cut.FaultSinceMs is long fault?cut.CutMs-fault:null,book.HeldUnits,book.WorkingOrderId,book.WorkingLeaves,
            "Unavailable: this rehearsal does not bind owner cost basis, fees and current marks.",ProjectNodes(cycle));
    }

    private static NodeView[] ProjectNodes(Cycle cycle) => Nodes.Select(n=>
    {
        var stage=cycle.Observed.SingleOrDefault(x=>x.Node==n.Key);
        return new NodeView(n.Key,n.Label,stage is not null,stage?.State,stage?.Reason);
    }).ToArray();

    private static string QuoteReason(string value) => value switch
    {
        "sequenceGap"=>"A native quote sequence gap blocked progress.",
        "snapshotRequired"=>"The native reader still needs a recovery snapshot.",
        "staleQuote"=>"The native quote arrived past the fixture age bound.",
        _=>"Native quote readiness is unavailable."
    };

    internal static int Run(string[] args)
    {
        if(args[0] is "--gtk-strategies-timeline" or "--gtk-strategies-timeline-with-notifications" or "--native-strategies-notifications-summary"
            or "--gtk-strategies-timeline-with-economics" or "--native-strategies-economics")
        {
            bool economics=args[0] is "--gtk-strategies-timeline-with-economics" or "--native-strategies-economics";
            if(args.Length!=(economics?3:2)) return 2;
            try
            {
                var scene=economics?Gui.CaptureWithEconomics(args[1],args[2]):Gui.Capture(args[1]);
                if(args[0]=="--native-strategies-economics")
                {
                    global::Preview.Emit(scene.EconomicsSummary(),Console.OpenStandardOutput());
                    return 0;
                }
                if(args[0]=="--native-strategies-notifications-summary")
                {
                    var notices=scene.Notifications();
                    global::Preview.Emit(new { schemaVersion=1,kind="syntheticStrategyNotificationsVerified",syntheticOnly=true,
                        counts=Enumerable.Range(0,scene.Last+1).Select(notices.Unread),
                        sameCutSix=notices.Items(notices.Open(6),6).Where(x=>x.Notice.Cut==6).Select(x=>x.Notice.Kind),
                        diskPersistence=false,externalNotifications=false },Console.OpenStandardOutput());
                    return 0;
                }
                return GtkDesktop.RunStrategies(scene,economics || args[0]=="--gtk-strategies-timeline-with-notifications");
            }
            catch(Exception failure) when(failure is IOException or InvalidDataException or UnauthorizedAccessException or
                JsonException or InvalidOperationException or ArgumentException or OverflowException or
                DllNotFoundException or EntryPointNotFoundException)
            {
                Console.Error.WriteLine("Strategies timeline refused: expected the exact sealed fixture before GTK.");
                return 1;
            }
        }
        bool detail=args[0]=="--native-strategy-timeline-detail";
        if(args.Length!=(detail?4:3) || !int.TryParse(args[2],NumberStyles.None,CultureInfo.InvariantCulture,out int index))
            return 2;
        try
        {
            var doc=Open(args[1]);
            Need(index>=0 && index<doc.Cuts.Length);
            var t=doc.Cuts[index];
            var health=new { state=t.HealthState, fault=t.ActiveFault, elapsedMs=t.CutMs,
                blockedSinceMs=t.FaultSinceMs, change=t.HealthEvent };
            object result;
            if(!detail)
            {
                result=new { schemaVersion=1,kind="syntheticStrategiesTimelinePlan",syntheticOnly=true,scope=Scope,clock=ClockScope,
                    doc.RunId,cut=index,health,nodes=Nodes.Select(n=>n.Label),initialView="strategies",selectedStrategy=(string?)null,
                    detailOpensAutomatically=false,rows=doc.Strategies.Select(strategy=>Row(strategy,t)) };
            }
            else
            {
                var s=doc.Strategies.SingleOrDefault(x=>x.Key==args[3]) ?? throw new InvalidDataException();
                var row=Row(s,t);var cycle=t.Cycles.Single(c=>c.Owner==s.Key);
                result=new { schemaVersion=1,kind="syntheticStrategyTimelineDetail",syntheticOnly=true,scope=Scope,clock=ClockScope,
                    doc.RunId,cut=index,health,row,cycleId=cycle.Id,native=cycle.Native,
                    nativeRulePercent=cycle.Native?.UnitCap is { } cap?(cap.Passed?100:0):(int?)null,
                    jevProbabilities=(int[]?)null };
            }
            global::Preview.Emit(result,Console.OpenStandardOutput());
            return 0;
        }
        catch(Exception e) when(e is IOException or InvalidDataException or UnauthorizedAccessException or JsonException or
            InvalidOperationException or ArgumentException or OverflowException)
        {
            Console.Error.WriteLine("Strategies timeline refused: expected the exact sealed fixture and explicit selected row.");
            return 1;
        }
    }

    internal sealed class Gui
    {
        private readonly Document doc;
        private readonly StrategyEconomicsProjection? finance;
        private Gui(Document doc,StrategyEconomicsProjection? finance) {this.doc=doc;this.finance=finance;}
        internal static Gui Capture(string path)=>new(Open(path),null);
        internal static Gui CaptureWithEconomics(string path,string economics)
        {
            var doc=Open(path);
            return new(doc,StrategyEconomicsProjection.Open(economics,doc.RunId,doc.QuoteSha256,
                doc.PlanSha256,doc.OriginUtc,doc.Cuts.Select(c=>new StrategyEconomicsProjection.BoundCut(c.Index,c.CutMs,
                   c.QuoteSha256,c.QuoteResult,c.Owners.Select(b=>(b.Key,b.HeldUnits)).ToArray())).ToArray()));
        }
        internal object EconomicsSummary()
        {
            var ledger=finance ?? throw new InvalidOperationException();
            var end=ledger.At(Last);
            return new {schemaVersion=1,kind="syntheticStrategiesEconomicsVerified",syntheticOnly=true,doc.RunId,
                timelineSha256=EvidenceSha,economicsSha256=StrategyEconomicsProjection.EvidenceSha,
                currency="syntheticQuoteUnits",cuts=Last+1,terminalRealizedCents=end.Owners.Sum(o=>o.RealizedNetCents),
                terminalFeesCents=end.Owners.Sum(o=>o.PaidFeesCents),owners=end.Owners.Select(o=>new {o.Key,o.RealizedNetCents})};
        }
        internal bool HasEconomics=>finance is not null;
        internal int Last=>doc.Cuts.Length-1;
        internal long StepMs=>doc.StepMs;
        internal StrategyRow[] Rows(int index)=>doc.Strategies.Select(s=>
        {
            var row=Row(s,doc.Cuts[index]);
            return finance is null?row:row with {PaperPnl=finance.For(s.Key,index).Label};
        }).ToArray();
        internal bool IsKey(string key)=>doc.Strategies.Any(s=>s.Key==key);
        internal StrategyNotifications Notifications()
        {
            List<StrategyNotifications.Notice> news=[];
            foreach(var cut in doc.Cuts)
            {
                int order=0;
                string stamp=TimeSpan.FromMilliseconds(cut.CutMs).ToString(@"mm\:ss",CultureInfo.InvariantCulture);
                if(cut.HealthEvent is { } e)
                {
                    string kind=e.Event=="fault"?"quoteFault":"quoteRecovery";
                    string message=e.Event=="fault"?QuoteReason(cut.QuoteResult):
                        "Quote input recovered on a verified native Ready receipt.";
                    Add(kind,e.Id,null,$"{stamp} TEST · {message}");
                }
                foreach(var cycle in cut.Cycles)
                {
                    if(cycle.Native is not { Outcome:"accepted",Type:"fill",Fill:{ } fill }) continue;
                    string owner=doc.Strategies.Single(s=>s.Key==cycle.Owner).Name;
                    string report=FormattableString.Invariant($"{stamp} TEST · {owner}: simulated {fill.Side} fill, {fill.Units} @ {fill.Price:F2}.");
                    Add("paperFill",fill.Id,cycle.Owner,report);
                }
                void Add(string kind,string id,string? owner,string body)=>
                    news.Add(new($"{doc.RunId}:{kind}:{id}",cut.Index,order++,kind,id,owner,body));
            }
            return new(news);
        }
        internal string Tone(int index,StrategyRow row)
        {
            var cut=doc.Cuts[index];
            if(cut.ActiveFault is not null) return "fault";
            return row.Status.StartsWith("Blocked",StringComparison.Ordinal)?"veto":"normal";
        }

        internal NativeWindow[] Windows(int index,string playback,string? selected)
        {
            var cut=doc.Cuts[index];
            static string Time(long milliseconds)=>TimeSpan.FromMilliseconds(milliseconds).ToString(@"mm\:ss",CultureInfo.InvariantCulture);
            string elapsed=$"{Time(cut.CutMs)} / {Time(doc.Cuts[^1].CutMs)}";
            string progress=$"{playback} · TEST · {elapsed}";
            string recovery=cut.HealthEvent is { Event:"recovery" }
                ? "\nQuote input recovered on a verified native Ready receipt." : "";
            string economicsScope=finance is null?"Paper P&L is unavailable.":StrategyEconomicsProjection.Scope;
            var roster=new NativeWindow("strategies","EGM | Strategies | TEST",880,460,
                $"SYNTHETIC TEST · Strategies\n{progress}{recovery}\n{Scope}\nSelect a row for its separate Detail. {economicsScope}",
                MenuLabel:"Strategies");
            if(selected is null) return [roster];
            var s=doc.Strategies.Single(x=>x.Key==selected);
            var r=Row(s,cut);
            var cycle=cut.Cycles.Single(c=>c.Owner==selected);
            string brief=$"Offline synthetic paper\nSYNTHETIC PAPER TEST · {r.Name} · {progress}\nWhat happened? {r.Status}\nWhy? {r.StatusReason}";
            string age=r.BlockedForMs is long ms
                ? FormattableString.Invariant($"\nQuote interruption age: {ms/1000m:0.##} fixture seconds.")
                : "";
            string stages=string.Join('\n',r.Nodes.Select(n=>$"{n.Label}: {DisplayNode(n)}"));
            string working=r.WorkingOrderId is null?"none":$"{r.WorkingOrderId} ({r.WorkingLeaves} units remaining)";
            string native=cycle.Native is { } a ? $"Native {a.Type} · {a.Outcome} · {a.Id}":
                "No native order action at this cut.";
            if(cycle.Native?.Fill is { } fill && cycle.FillOrigin is { } origin)
                native+=FormattableString.Invariant($"\nSimulated {r.Symbol} fill {fill.Id} · {fill.Side} {fill.Units} @ {fill.Price:F2} · order {fill.OrderId} · submitted by {origin.ActionId} at cut {origin.Cut} ({r.Name})");
            string economicsDetail=finance is null?$"Paper P&L: {r.PaperPnl}":finance.Detail(s.Key,index);
            string body=$"{brief}{age}\n\nSelected run: {doc.RunId}\nSelected strategy: {r.Name} ({r.Symbol})\n" +
                $"Cycle: {cycle.Id}\n{ClockScope}\n\n{stages}\n\n{native}\n" +
                $"Held units: {r.HeldUnits}\nWorking order: {working}\n{economicsDetail}\nNo Jev probabilities in this fixture.";
            RecordedNativeRule? rule=cycle.Native?.UnitCap is { } cap
                ? new("Native unit cap",cap.Passed?"Pass":"Block","Exact native check",cap.Passed?100:0)
                : null;
            var detail=new NativeWindow("detail","EGM | Strategy Detail | TEST",750,490,body,MenuLabel:"Strategy Detail",
                RecordedNativeRule:rule){ StreamDetail=new(brief,body) };
            return [roster,detail];
        }
    }

    internal static string DisplayNode(NodeView n)=>n.Observed?n.State switch
    {
        "noTrade"=>"No trade","manage"=>"Manage","ready"=>"Ready","blocked"=>"Blocked","candidate"=>"Candidate",
        "passed"=>"Passed","accepted"=>"Accepted",_=>"Observed"
    }:"Not reached";
}

internal sealed class StrategyPlayback(int last,long stepMs)
{
    private readonly long dwell=checked(Stopwatch.Frequency*stepMs/1000);
    private long next;
    internal int Index { get;private set; }
    internal string Status { get;private set; }="Playing";
    internal void Restart(long now){Index=0;Status="Playing";next=checked(now+dwell);}
    internal bool Tick(long now)
    {
        if(Status!="Playing" || now<next) return false;
        Index++;
        if(Index==last) Status="Complete";
        next=checked(now+dwell);return true;
    }
    internal bool Pause()
    {
        if(Status!="Playing") return false;
        Status="Paused";return true;
    }
    internal bool Resume(long now)
    {
        if(Status!="Paused") return false;
        Status="Playing";next=checked(now+dwell);return true;
    }
}
