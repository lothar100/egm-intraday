using System.Runtime.InteropServices;
using System.Text;
using Egm.Replay;
using static Egm.Replay.HydrationWire;

return HydrationAuthority.Run(args);

internal static partial class HydrationAuthority
{
    private const string ControlEnrollment = "e1523aea4a9c77009ebc95293699fc095423f023c117335cecced27680a4e28a";
    private sealed record Role(string Name, int Bytes, string Pin);
    private sealed record GateCase(string Market, Role Quotes, Role Actions, int Count);
    private sealed record QuoteCut(QuoteAudit Audit, string RawPin);
    private sealed record Pulse(int Index, PaperAction Action, QuoteAudit Audit, string Outcome, string? Reason,
        int? Original, PaperFill? Fill, PaperOrder? Order, PaperOrder? Working, int Position);
    private static readonly Role[] Roles =
    [
        new("prefix-quotes.jsonl",1549,"293405e1dcccf6d12dc8cd13c2dc53d5374afefd670ca0de7b43192c14dc21bd"),
        new("prefix-actions.json",366,"d402c3b7882e99a1e8edb66c0cfcef59361eed79f91697c490ceba00d45fe840"),
        new("suffix-quotes.jsonl",667,"bebb8b037db42bbb6ac9f0c75ec153c839bcc9bc4a84f6d301026e4df5badebd"),
        new("suffix-actions.json",272,"9497222f78ea775ea47cc3440e5c8f6cf2876e4ac38b32727f441f635a42a531"),
        new("conflict-only.json",211,"371c5118ffc2dea26f992bba66f329344845549fd0624faaab98f787ba97ae1b")
    ];
    private static readonly Role SnapshotOffer = new("snapshot-offer.json",199,"a5011150662b1365d2076bc4f9d27d8db8996ac425276aedcf00306140478027");
    private static readonly GateCase[] Controls =
    [
        new("updateOffer",new("updateOffer.jsonl",221,"9fd30b6588abd425fa6e20d0083615ef02516a8581e83e01c0ded53ddb335500"),
            new("first-update-offer.json",199,"40bd8142a1abec86404e11184e08e530dcfa5478c7c915e867c35a3331a20206"),1),
        new("staleSnapshotOffer",new("staleSnapshotOffer.jsonl",445,"e67052cf217dddf57d220b8f52ec89a996e563b2d2725d377b1fb8cc2b8384a4"),SnapshotOffer,2),
        new("readySnapshotOffer",new("readySnapshotOffer.jsonl",445,"2beee021248be528ee499414abc727b85b745b9383b5f7681724510808a609b7"),SnapshotOffer,2)
    ];

    private sealed class SeenLedger() : PaperLedger(TextWriter.Null)
    {
        internal List<Pulse> Rows { get; } = [];
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position) =>
            Rows.Add(new Pulse(index,action,audit,outcome,reason,originalIndex,fill,order,workingOrder,position));
    }

    // Lock lifetime covers both read/compare and native staged continuation,
    // through replacement and directory sync; same existing isolated ABI.
    private sealed class StateStore : IDisposable
    {
        private readonly FencedPaperStore store;
        internal StateStore(string path,bool seed=false,bool readOnly=false)
        {
            Canonical(path);
            Need(Path.GetFileName(path)=="hydration-book");
            store=new FencedPaperStore(path,seed,readOnly);
        }
        internal byte[] ReadCommitted(string expected)
        {
            Need(PinnedSyntheticInput.IsPin(expected));
            byte[] raw=store.Read();
            Need(PinnedSyntheticInput.Hash(raw)==expected);
            return raw;
        }
        internal void CommitInitial(byte[] image)
        {
            store.Commit(image,seed:true);
            store.VerifyLock();
        }
        internal byte[] ReadCurrentForRestartInspection()=>store.Read();
        internal void CommitIfExpected(string expected,byte[] image,Action? admit=null)
        {
            _=ReadCommitted(expected);
            admit?.Invoke();
            store.Commit(image);
            store.VerifyLock();
        }
        public void Dispose()=>store.Dispose();
    }

    private static void Canonical(string path)
    {
        Need(Path.IsPathFullyQualified(path) && path.Length is >1 and <=4096 &&
            path==Path.GetFullPath(path) && !path.EndsWith('/') &&
            path.Split('/').Skip(1).All(x=>x is not ("" or "." or "..")));
    }

    private static byte[] Read(string root,Role role)
    {
        byte[] raw=PinnedSyntheticInput.Read(Path.Combine(root,role.Name),role.Bytes,role.Pin,"hydration role");
        Need(raw.Length==role.Bytes);
        return raw;
    }

    private static void RequireMain(string root)
    {
        Canonical(root);
        _=Read(root,new("enrollment.json",868,HydrationWire.Run));
    }

    internal static int Run(string[] args)
    {
        if(args.Length>0 && args[0]=="recovery-status")return RunRecoveryStatus(args);
        if(args.Length>0 && args[0]=="hydrate-restart-attempt")return RunRestartAttempt(args);
        if(args.Length>0 && args[0]=="inspect-restart-outcome")return RunRestartOutcome(args);
        try
        {
            if(args is ["initial" or "stop-after-commit",var root,var store])
            {
                WriteInitial(root,store,args[0]=="stop-after-commit");
                return 0;
            }
            if(args is ["inspect",var at,var wantedRun,var expected])
            {
                Need(wantedRun==HydrationWire.Run);
                using var repo=new StateStore(at,readOnly:true);
                byte[] raw=repo.ReadCommitted(expected);
                // Inspect only either independently expected complete fixture generation.
                Head verified;
                try{verified=Decode(raw,1);}
                catch(InvalidDataException){verified=Decode(raw,2);}
                Emit(new{kind="historicalNativePaperState",current=false,state=Describe(verified.Native),index=verified.Actions.Length,
                    headSha256=expected,historicalApply=0,fills=verified.Fills.Select(f=>f.Wire)});
                return 0;
            }
            if(args is ["resume" or "conflict",var inputs,var statePath,var run,var pin])
            {
                Need(run==HydrationWire.Run && PinnedSyntheticInput.IsPin(pin));
                return Continue(inputs,statePath,pin, args[0]=="conflict");
            }
            if(args is ["gate",var controls,var comparePath,var controlRun,var controlPin,var name])
            {
                Need(controlRun==HydrationWire.Run && PinnedSyntheticInput.IsPin(controlPin));
                Gate(controls,comparePath,controlPin,name);
                return 0;
            }
            if(args is ["closed-codec-negatives",var faultRoot])
            {
                CheckClosedFaults(faultRoot);
                return 0;
            }
            Console.Error.WriteLine("Closed synthetic hydration fixture operation not recognized.");
            return 2;
        }
        catch(Exception e) when(e is IOException or InvalidDataException or ArgumentException or InvalidOperationException or
            KeyNotFoundException or System.Text.Json.JsonException or OverflowException or FormatException or UnauthorizedAccessException)
        {
            Console.Error.WriteLine("Synthetic paper hydration declined; no verified current authority.");
            return 1;
        }
    }

    private static (QuoteCut[] Rows, Plan Plan) Capture(byte[] q, byte[] p, string feed, int n, int count, bool pause,
        StoredQuote? before)
    {
        var bytes=QuoteRows(q,n);
        var plan=DecodePlan(p,feed,before is null?1:6,count,n,pause);
        var quotes=new QuoteReplayReader(Age).Read(bytes.Select(x=>x.Raw)).ToArray();
        Need(quotes.Length==n);
        var result=quotes.Select((a,i)=>
        {
            Need(a.Line==i+1 && a.Quote.Source==Source && a.Quote.Instrument==Instrument);
            if(before is not null)Need(a.Quote.EventAtUtc>before.Event && a.Quote.ReceivedAtUtc>before.Received);
            return new QuoteCut(a,bytes[i].Pin);
        }).ToArray();
        return (result,plan);
    }

    private static StoredQuote Frontier(string feed,QuoteCut q) =>
        new(feed,checked((int)q.Audit.Line),q.Audit.Quote.Sequence,FormatClock(q.Audit.Quote.EventAtUtc),
            FormatClock(q.Audit.Quote.ReceivedAtUtc),q.RawPin);

    private static int Cents(decimal price)
    {
        decimal ticks=price*100m;
        Need(ticks>0m && ticks==decimal.Truncate(ticks) && ticks<=int.MaxValue);
        return (int)ticks;
    }

    private static object Describe(NativePaperBook b) => new
    {
        held=b.Position,reserved=b.Orders.Where(o=>o.Side=="buy").Sum(o=>o.Outstanding),
        workingOrder=b.WorkingId, cancelPending=b.Orders.Any(o=>o.OrderId==b.WorkingId && o.CancelPending),
        b.FillCount,entryControl=b.Control.ToString().ToLowerInvariant(),orders=b.Orders,
        seen=b.Seen.Select(x=>new{x.Index,x.Action.Id,x.Action.Operator})
    };

    private static object[] Observation(QuoteCut[] q)=>q.Select(x=>(object)new object[]
        {x.Audit.Line,x.Audit.Quote.Sequence,Token(x.Audit.Result),x.RawPin}).ToArray();

    private static string Token(QuoteResult r)=>System.Text.Json.JsonNamingPolicy.CamelCase.ConvertName(r.ToString());

    private static object[] QuoteStatePulses(SeenLedger ledger) => ledger.Rows.Select(p=>(object)new object?[]
    {
        p.Index,p.Action.Id,p.Outcome,p.Reason,p.Original,p.Position,
        p.Working is { Side:"buy" } b ? b.Outstanding : 0,p.Working?.OrderId,p.Working?.CancelPending??false
    }).ToArray();

    private static void Emit<T>(T result)
    {
        var output=Console.OpenStandardOutput();
        output.Write(Wire(result));
        output.Flush();
    }

    private static void Diagnostic(string kind,object value)
    {
        var pipe=Console.OpenStandardError();
        pipe.Write(Wire(new{kind,value}));
        pipe.Flush();
    }

    private static void Advance(PaperOrderProcessor native,SeenLedger ledger,QuoteCut q,Offered v,string feed,
        List<StoredAction> actions,List<StoredFill> fills)
    {
        Need(v.Action.Line==q.Audit.Line && v.Index==actions.Count+1);
        int before=ledger.Rows.Count;
        EvaluatedPaperAction truth=native.Apply(v.Action,v.Index,q.Audit);
        Need(ledger.Rows.Count==before+1);
        Pulse p=ledger.Rows[^1];
        Need(p.Index==truth.Index && p.Action==truth.Action && p.Audit==truth.Audit && p.Outcome==truth.Outcome &&
            p.Reason==truth.Reason && p.Position==truth.HeldAfter && (p.Fill is not null)==truth.Filled);
        actions.Add(new StoredAction(p.Index,feed,p.Action,p.Outcome,p.Reason,p.Original));
        if(p.Fill is { } f)
        {
            Need(p.Outcome=="accepted" && p.Audit.EntryDataReady && p.Action.Type=="fill");
            fills.Add(new StoredFill(p.Index,f.Id,f.OrderId,f.Side,f.Units,Cents(f.Price),feed,checked((int)p.Audit.Line),
                p.Audit.Quote.Sequence,q.RawPin));
        }
    }

    private static void VerifyCapture(Head state)
    {
        byte[] bytes=Encode(state);
        var proof=Decode(bytes,state.Generation);
        Need(proof.Native.Control==state.Native.Control && proof.Native.Position==state.Native.Position &&
            proof.Native.WorkingId==state.Native.WorkingId && proof.Native.FillCount==state.Native.FillCount &&
            proof.Native.Orders.SequenceEqual(state.Native.Orders) && proof.Native.Seen.SequenceEqual(state.Native.Seen));
    }

    private static void WriteInitial(string input,string stage,bool witness)
    {
        RequireMain(input);
        var (quotes,plan)=Capture(Read(input,Roles[0]),Read(input,Roles[1]),Prefix,7,5,true,null);
        // The store is not created/repaired by this fixture. Claim the dedicated
        // new private directory before touching any simulated native state.
        using var state=new StateStore(stage,seed:true);
        var ledger=new SeenLedger();
        var native=new PaperOrderProcessor(ledger,Cap);
        var actions=new List<StoredAction>(5);
        var fills=new List<StoredFill>(2);
        Pause? pause=null;
        foreach(QuoteCut q in quotes)
        foreach(var offered in plan.Actions.Where(x=>x.Action.Line==q.Audit.Line))
        {
            Advance(native,ledger,q,offered,plan.Feed,actions,fills);
            if(plan.PauseAfter is { } stop && stop.Index==offered.Index && stop.Line==offered.Action.Line)
            {
                var before=native.ReadControlState();
                var disposition=native.ApplyEntryControl(PaperEntryControl.Paused);
                var after=native.ReadControlState();
                Need(before is {EntryControl:PaperEntryControl.Open,WorkingOrder.CancelPending:true} &&
                    after.EntryControl==PaperEntryControl.Paused && after.HeldUnits==before.HeldUnits &&
                    after.WorkingOrder==before.WorkingOrder);
                pause=new Pause(offered.Index,plan.Feed,stop.Line,disposition);
            }
        }
        Need(quotes[^1].Audit.EntryDataReady);
        var newHead=new Head(1,First,null,Frontier(Prefix,quotes[^1]),
            pause??throw new InvalidDataException("Pause was not observed."),native.CaptureHydrationFixture(),actions.ToArray(),fills.ToArray());
        VerifyCapture(newHead);
        byte[] bytes=Encode(newHead);
        state.CommitInitial(bytes);
        string pin=PinnedSyntheticInput.Hash(bytes);
        if(witness)
        {
            Diagnostic("committedBeforeAck",new{headSha256=pin,nativeApply=ledger.Rows.Count});
            // Test-only self-stop. The independent owned supervisor observes,
            // kills and reaps this PID. Resuming is never a success path.
            _=Raise(19);
            throw new InvalidDataException("This stop witness cannot acknowledge.");
        }
        Emit(new{kind="paperHydrationInitialFixture",headSha256=pin,nativeApply=ledger.Rows.Count,
            gates=Observation(quotes),native=QuoteStatePulses(ledger),state=Describe(newHead.Native)});
    }

    private static (Head Prior,NativePaperBook AtLoad,PaperOrderProcessor Processor,SeenLedger Ledger) Restore(StateStore state,string pin)
    {
        Head prior=Decode(state.ReadCommitted(pin),1);
        var ledger=new SeenLedger();
        var processor=PaperOrderProcessor.RestoreHydrationFixture(ledger,Cap,prior.Native);
        NativePaperBook atLoad=processor.CaptureHydrationFixture();
        Need(ledger.Rows.Count==0 && atLoad.Orders.SequenceEqual(prior.Native.Orders) &&
            atLoad.Seen.SequenceEqual(prior.Native.Seen) && atLoad.Control==prior.Native.Control &&
            atLoad.Position==prior.Native.Position && atLoad.FillCount==prior.Native.FillCount && atLoad.WorkingId==prior.Native.WorkingId);
        return (prior,atLoad,processor,ledger);
    }

    private static int Continue(string input,string stage,string pin,bool conflict,RestartAttempt? attempt=null)
    {
        RequireMain(input);
        // Capture only new ingress. Nothing opens, rebuilds, or interprets
        // the original incoming files from the old process.
        byte[] qBytes=Read(input,Roles[2]);
        byte[] aBytes=Read(input,Roles[conflict?4:3]);
        Need(!Path.Exists(Path.Combine(input,Roles[0].Name)) && !Path.Exists(Path.Combine(input,Roles[1].Name)));
        using var state=new StateStore(stage,readOnly:conflict);
        var (old,atLoad,processor,ledger)=Restore(state,pin);
        int history=ledger.Rows.Count;
        var (quotes,plan)=Capture(qBytes,aBytes,Suffix,3,conflict?1:3,false,old.Frontier);
        var actions=old.Actions.ToList();
        var fills=old.Fills.ToList();
        if(conflict)
        {
            var v=plan.Actions.Single();
            var q=quotes.Single(x=>x.Audit.Line==v.Action.Line);
            try
            {
                Need(q.Audit.EntryDataReady);
                Advance(processor,ledger,q,v,plan.Feed,actions,fills);
            }
            catch(InvalidDataException) when(ledger.Rows.Count==1 && ledger.Rows[0] is { Outcome:"conflict" })
            {
                var now=processor.CaptureHydrationFixture();
                Need(now.Position==atLoad.Position && now.FillCount==atLoad.FillCount && now.WorkingId==atLoad.WorkingId &&
                    now.Orders.SequenceEqual(atLoad.Orders) && now.Seen.SequenceEqual(atLoad.Seen));
                _=state.ReadCommitted(pin);
                Diagnostic("nativeConflict",new{historicalApply=history,nativeApply=ledger.Rows.Count,native=QuoteStatePulses(ledger),
                    actualFills=now.FillCount,headSha256=pin});
                return 1;
            }
            throw new InvalidDataException("No native conflict was observed.");
        }

        foreach(var q in quotes)
        foreach(var offered in plan.Actions.Where(v=>v.Action.Line==q.Audit.Line))
        {
            Need(q.Audit.EntryDataReady);
            Advance(processor,ledger,q,offered,plan.Feed,actions,fills);
        }
        var newHead=new Head(2,Second,pin,Frontier(Suffix,quotes[^1]),old.PausedFrom,processor.CaptureHydrationFixture(),
            actions.ToArray(),fills.ToArray());
        VerifyCapture(newHead);
        byte[] raw=Encode(newHead);
        if(attempt is not null)
            return CompleteRestartAttempt(attempt,state,pin,raw,history,ledger,quotes);
        state.CommitIfExpected(pin,raw);
        Emit(new{kind="paperHydrationResumedFixture",historicalApply=history, historicalAtLoad=Describe(atLoad),
            originalFills=old.Fills.Select(f=>f.Wire), continuedNativeApply=ledger.Rows.Count, headSha256=PinnedSyntheticInput.Hash(raw),gates=Observation(quotes),
            native=QuoteStatePulses(ledger),state=Describe(newHead.Native),operationalPermission=false});
        return 0;
    }

    private static void Gate(string input,string stage,string pin,string market)
    {
        Canonical(input);
        _=Read(input,new("gate-comparison-enrollment.json",805,ControlEnrollment));
        var role=Controls.Single(c=>c.Market==market);
        byte[] qBytes=Read(input,role.Quotes);
        byte[] aBytes=Read(input,role.Actions);
        using var store=new StateStore(stage,readOnly:true);
        var (old,atLoad,processor,ledger)=Restore(store,pin);
        var (quotes,plan)=Capture(qBytes,aBytes,Suffix,role.Count,1,false,old.Frontier);
        var action=plan.Actions.Single();
        var q=quotes.Single(x=>x.Audit.Line==action.Action.Line);
        var actions=old.Actions.ToList();
        var fills=old.Fills.ToList();
        if(q.Audit.EntryDataReady)Advance(processor,ledger,q,action,plan.Feed,actions,fills);
        var next=processor.CaptureHydrationFixture();
        Need(next.Position==atLoad.Position && next.WorkingId==atLoad.WorkingId && next.FillCount==atLoad.FillCount &&
            next.Orders.SequenceEqual(atLoad.Orders) && next.Seen.SequenceEqual(atLoad.Seen));
        _=store.ReadCommitted(pin);
        Emit(new{kind="paperHydrationQuoteControl",market,nativeApply=ledger.Rows.Count,
            actualGate=Token(q.Audit.Result),native=QuoteStatePulses(ledger),unchangedHeadSha256=pin});
    }

    [DllImport("libc",EntryPoint="raise")]
    private static extern int Raise(int signal);
}
