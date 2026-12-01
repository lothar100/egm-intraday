using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

namespace Egm.PortfolioCohortEvidence;

// A finite synthetic coordinator, not an account or routing implementation.
internal static class TwoSymbolAccountCap
{
    private static readonly string[][] Profiles =
    [
        ["ea1dfc72983fa400d2384125c2f91c191d00ddbb97df8ecac309bc17fb0ddfd0", "4b1d2e08e868eedb4f944e26784cacc6e735642660a8eee4fc865eb8e496142b", "f76efd94060d6361c3c6d69daea9a70390ada0c7184753812337563fd06b5bbc", "2d8882b43cc81fae52ce59896064075082456825e9660f608d1c12b6bc11ca1e"],
        ["6915c5e7c47f78cc0ed3faee7a3bbc101f2ddcff1cead83f4e949f1c80a32791", "0c82bd7f9d57f28bd017def7ff2483e9aa7ef836289d8bd3b361b80338a62287", "681f1909174c5cd0c8fea51a129ff7d599cf74b32ff1d321c79a669775b30a1e", "2f27e71a9aa748e873b37069a8fb049c2793e50e5cb0a1e36bd20b01f345493d"]
    ];
    private static readonly int[] Limits = [4096, 16384, 16384, 16384];
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private const int NativeAge = 250, PairAge = 200, LocalCap = 8;

    private sealed record Scope(string Account, string Venue, string Epoch, string Run, string Currency);
    private sealed record RoleContract(string Instrument, string Source, int BasisCents, int Multiplier, string Sha256);
    private sealed record CapArm(string Id, int CapCents);
    private sealed record ActionSpec(string Id, string Kind, string Symbol, int LocalLine, string OrderId,
        int OrderGeneration, int? Units, string? OriginalId, int? OriginalLocalLine);
    private sealed record Schedule(int SchemaVersion, string Kind, Scope Scope, string ASha256, string BSha256,
        string[] Frontier, ActionSpec[] Actions);
    private sealed record Role(string Label, RoleContract Spec, string[] QuoteLines, QuoteAudit[] Audits);
    private sealed record Step(int Frontier, int RoleIndex, QuoteAudit Quote, ActionSpec? Action);
    private sealed record Input(Scope Scope, string Label, string[] Pins, Role[] Roles, Step[] Steps, CapArm[] Arms);
    private sealed record Stamp(string Role, string Instrument, long PhysicalLine, long Sequence, long SourceTicks,
        long ReceiptTicks, string NativeVerdict, decimal BidCents, decimal AskCents);
    private sealed record Book(string Role, string Instrument, int HeldUnits, PaperOrder? Working);
    private sealed record QuoteHead(Stamp? LastObserved, Stamp? Effective, string Disposition);
    private sealed record Valuation(long? CurrentGrossCents, long? CurrentRoomCents, long? ACents, long? BCents,
        long? LastKnownGrossCents, QuoteHead AQuote, QuoteHead BQuote);
    private sealed record Native(string Role, string Instrument, int ApplyIndex, int Frontier, string Id, string Type,
        string OrderId, int Generation, string Outcome, string? Reason, PaperFill? Fill, PaperOrder? ResultingOrder,
        Book Before, Book After);
    private sealed record Decision(ActionSpec Observed, string Disposition, long? ProspectiveGrossCents, int? OriginalFrontier,
        string? OriginalDisposition, Native? Native);
    private sealed record Frame(int Frontier, Stamp Observation, Book ABefore, Book BBefore, Valuation Before, Decision? Decision,
        Book AAfter, Book BAfter, Valuation After);
    private sealed record Original(ActionSpec Spec, int Frontier, string Disposition, Native? Native);
    private sealed record Proof(Scope Scope, string Role, string Instrument, string OrderId, int Generation, Stamp Terminal,
        int ReleasedLeaves, Native AcceptedReceipt);
    private sealed record NativeBookReport(string Role, string Instrument, Book End, int ActualApplyCount, int ActualFillCount,
        string[] LedgerLines, string LedgerSha256);
    private sealed record Result(string Id, int CapCents, Frame[] Frames, Proof AcceptedATerminal,
        NativeBookReport[] NativeBooks, int ActualApplies, int ActualFills);

    private sealed record Observed(PaperAction Action, int Index, string Outcome, string? Reason, PaperFill? Fill,
        PaperOrder? Order, PaperOrder? Working, int Position);

    private sealed class CaptureLedger(TextWriter output) : PaperLedger(output)
    {
        public Observed? Last { get; private set; }

        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            base.Action(index,action,audit,outcome,reason,originalIndex,fill,order,workingOrder,position);
            Last = new(action,index,outcome,reason,fill,order,workingOrder,position);
        }
    }

    private sealed class OwnedRole : IDisposable
    {
        private readonly Role input;
        private readonly StringWriter sink = new(CultureInfo.InvariantCulture) { NewLine = "\n" };
        private readonly CaptureLedger ledger;
        private readonly PaperOrderProcessor processor;
        private readonly List<PaperAction> actualActions = [];
        private readonly Dictionary<string,int> opened = new(StringComparer.Ordinal);
        private int actualFills;
        public Stamp? LastObserved { get; private set; }
        public Stamp? Effective { get; private set; }

        public OwnedRole(Role input)
        {
            this.input = input;
            ledger = new(sink);
            processor = new(ledger,LocalCap);
        }

        public void Observe(QuoteAudit quote)
        {
            Require(quote.Quote.Instrument == input.Spec.Instrument && quote.Quote.Source == input.Spec.Source);
            var stamp = new Stamp(input.Label,input.Spec.Instrument,quote.Line,quote.Quote.Sequence,
                quote.Quote.EventAtUtc.UtcTicks,quote.Quote.ReceivedAtUtc.UtcTicks,quote.Result.ToString(),
                ExactCents(quote.Quote.Bid),ExactCents(quote.Quote.Ask));
            LastObserved = stamp;
            if (quote.Result != QuoteResult.Duplicate)
                Effective = stamp;
        }

        public Book Read()
        {
            var state = processor.ReadControlState();
            Require(state.EntryControl == PaperEntryControl.Open && state.HeldUnits >= 0);
            if (state.WorkingOrder is {} w)
                Require(w.Side=="buy" && w.Outstanding>0 && opened.ContainsKey(w.OrderId));
            return new(input.Label,input.Spec.Instrument,state.HeldUnits,state.WorkingOrder);
        }

        public bool HasOriginalAcceptedOrder(ActionSpec x) =>
            opened.TryGetValue(x.OrderId,out int generation) && generation==x.OrderGeneration;

        public QuoteHead At(long frontier)
        {
            var st = Effective;
            var how = st is null ? "originalObservationMissing" :
                st.NativeVerdict != "Ready" ? "nativeQuoteNotReady" :
                frontier - st.SourceTicks > PairAge * TimeSpan.TicksPerMillisecond ||
                frontier - st.ReceiptTicks > PairAge * TimeSpan.TicksPerMillisecond ? "originalScopeQuoteStaleAtFrontier" :
                st.AskCents > input.Spec.BasisCents ? "nativeAskBeyondFrozenBasis" : "currentExactScopeQuote";
            return new(LastObserved,st,how);
        }

        public long Gross(Book b)
        {
            Require(b.Role==input.Label && b.Instrument==input.Spec.Instrument);
            return checked(((long)b.HeldUnits + (b.Working?.Outstanding ?? 0)) * input.Spec.BasisCents * input.Spec.Multiplier);
        }

        public long Proposed(ActionSpec a)
        {
            Require(a.Symbol==input.Label && a.Kind=="submitBuy" && a.Units is >0);
            return checked((long)a.Units!.Value * input.Spec.BasisCents * input.Spec.Multiplier);
        }

        // The sole route to the underlying native paper processors. Only the serial
        // paired controller calls this, after the relevant scoped guards.
        public Native Apply(ActionSpec x, QuoteAudit quote, int frontier)
        {
            Require(x.Symbol==input.Label && x.LocalLine==quote.Line && quote.Quote.Instrument==input.Spec.Instrument);
            var before = Read();
            var action = new PaperAction(x.LocalLine,x.Kind switch
            {
                "submitBuy" => "submit", "fillBuy" => "fill", "requestCancel" => "requestCancel",
                "confirmCancel" => "confirmCancel", _ => throw new InvalidDataException("Not a native operation role.")
            },x.Id,x.OrderId,x.Kind=="submitBuy" ? "buy" : null,x.Units);
            Require(x.Kind=="submitBuy" ? !opened.ContainsKey(x.OrderId) :
                HasOriginalAcceptedOrder(x) && before.Working?.OrderId==x.OrderId);
            var result = processor.Apply(action,actualActions.Count+1,quote);
            var raw = ledger.Last!;
            Require(ReferenceEquals(raw.Action,action) && raw.Index==result.Index && result.Outcome==raw.Outcome &&
                result.Reason==raw.Reason && (raw.Fill is not null)==result.Filled);
            actualActions.Add(action);
            if (x.Kind=="submitBuy" && result.Outcome=="accepted")
                opened.Add(x.OrderId,x.OrderGeneration);
            var after = Read();
            Require(raw.Working==after.Working && raw.Position==after.HeldUnits && result.HeldAfter==after.HeldUnits &&
                result.ReservedBuyAfter==(after.Working?.Outstanding??0));
            if (raw.Fill is {} f)
            {
                Require(f.Id==x.Id && f.OrderId==x.OrderId && f.Side=="buy" && f.Units==x.Units &&
                    f.Price==quote.Quote.Ask && result.Outcome=="accepted");
                ++actualFills;
            }
            return new(input.Label,input.Spec.Instrument,result.Index,frontier,x.Id,action.Type,x.OrderId,
                x.OrderGeneration,result.Outcome,result.Reason,raw.Fill,raw.Order,before,after);
        }

        public NativeBookReport Finish()
        {
            var scenario=new PaperScenario(input.Spec.Sha256,input.QuoteLines,actualActions.ToArray());
            processor.Complete(scenario,NativeAge,actualActions.Count);
            var raw=sink.ToString();
            Require(raw.EndsWith('\n'));
            return new(input.Label,input.Spec.Instrument,Read(),actualActions.Count,actualFills,
                raw[..^1].Split('\n'),PinnedSyntheticInput.Hash(Encoding.UTF8.GetBytes(raw)));
        }

        public void Dispose() => sink.Dispose();
    }

    internal static void Write(string[] args, Stream output)
    {
        var given = Enumerable.Range(0,4).Select(i=>args[2+i*2]).ToArray();
        var expected = Profiles.SingleOrDefault(p=>p.SequenceEqual(given,StringComparer.Ordinal));
        Require(expected is not null);
        var raw = Enumerable.Range(0,4).Select(i=>PinnedSyntheticInput.Read(args[1+i*2],Limits[i],given[i],
            "closed two-symbol fixture role")).ToArray();
        var input = Preflight(raw,expected!);
        var arms = input.Arms.Select(arm=>Run(input,arm)).ToArray();
        var body=JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion=1,kind="twoSymbolNativeSyntheticAccountCap",input.Scope,roleMapping=input.Label,
            inputPins=input.Pins, roles=input.Roles.Select(r=>new { r.Label,r.Spec.Instrument,r.Spec.Source,r.Spec.BasisCents,r.Spec.Multiplier }),
            arms, syntheticOnly=true, tradingAuthority=false, accountCashComputed=false, accountFlatnessVerified=false,
            liveRiskLimit=false, brokerOrderSent=false, valuation="fixedWholeCentsTimesNativeHeldAndWorkingBuyLeaves"
        },Json);
        Require(body.Length<512<<10);
        output.Write(body);
        output.WriteByte(10);
    }

    private static Input Preflight(byte[][] raw,string[] pins)
    {
        for(int i=0;i<4;i++)
            Require(raw[i].Length>0 && raw[i][^1]==10 && PinnedSyntheticInput.Hash(raw[i])==pins[i]);
        using var p=JsonDocument.Parse(raw[0],new JsonDocumentOptions { MaxDepth=12, AllowDuplicateProperties=false });
        var root=p.RootElement;
        var scope=root.GetProperty("scope").Deserialize<Scope>(Json)!;
        var rules=JsonSerializer.Deserialize<Schedule>(raw[3],Json)!;
        var arms=root.GetProperty("exactArms").Deserialize<CapArm[]>(Json)!;
        var specs=new[] { root.GetProperty("quoteA").Deserialize<RoleContract>(Json)!,
            root.GetProperty("quoteB").Deserialize<RoleContract>(Json)! };
        bool mirrored=ReferenceEquals(pins,Profiles[1]);
        Require(root.GetProperty("kind").GetString()=="egmTwoSymbolNativeAccountCapV1" &&
            root.GetProperty("scheduleSha256").GetString()==pins[3] && rules is
                { SchemaVersion:1, Kind:"egmOrderedTwoSymbolNativeAccountActionsV1" } && scope==rules.Scope &&
            rules.ASha256==pins[1] && rules.BSha256==pins[2] &&
            arms.SequenceEqual(new[] { new CapArm("equal",700),new CapArm("oneCentOver",699) }) &&
            root.GetProperty("nativeMaximumQuoteAgeAtReceiptMilliseconds").GetInt32()==NativeAge &&
            root.GetProperty("maximumSourceAgeAtFrontierMillisecondsInclusive").GetInt32()==PairAge &&
            root.GetProperty("maximumOriginalReceiptAgeAtFrontierMillisecondsInclusive").GetInt32()==PairAge &&
            root.GetProperty("perSymbolNativeUnitCap").GetInt32()==LocalCap &&
            specs[0]==new RoleContract(mirrored ? "SYNTH-Z" : "SYNTH-A","synthetic",100,1,pins[1]) &&
            specs[1]==new RoleContract(mirrored ? "SYNTH-G" : "SYNTH-B","synthetic",200,1,pins[2]));
        var roles=new List<Role>();
        for(int i=0;i<2;i++)
        {
            var spec=specs[i];
            var lines=new UTF8Encoding(false,true).GetString(raw[i+1])[..^1].Split('\n');
            var quote=new QuoteReplayReader(NativeAge).Read(lines).ToArray();
            Require(quote.Length==13 && quote.All(q=>q.Quote.Instrument==spec.Instrument && q.Quote.Source==spec.Source &&
                ExactCents(q.Quote.Bid)>0 && ExactCents(q.Quote.Ask)>=ExactCents(q.Quote.Bid)));
            roles.Add(new(i==0?"A":"B",spec,lines,quote));
        }
        Require(rules.Frontier.Length==26 && rules.Actions.Length==16);
        var byCut=rules.Actions.ToDictionary(x=>(x.Symbol,x.LocalLine));
        var steps=new List<Step>();
        int[] seen=[0,0];
        long last=0;
        var events=new Dictionary<string,ActionSpec>(StringComparer.Ordinal);
        var versions=new Dictionary<string,ActionSpec>(StringComparer.Ordinal);
        for(int i=0;i<rules.Frontier.Length;i++)
        {
            string address=rules.Frontier[i];
            Require(address.Length is 2 or 3 && address[0] is 'A' or 'B' &&
                char.IsAsciiDigit(address[1]) && (address.Length!=3 || char.IsAsciiDigit(address[2])));
            int pidx=address[0]=='A'?0:1;
            int line=int.Parse(address.AsSpan(1),NumberStyles.None,CultureInfo.InvariantCulture);
            Require(line==++seen[pidx] && line<=13);
            var q=roles[pidx].Audits[line-1];
            Require(q.Line==line && q.Quote.ReceivedAtUtc.UtcTicks>last);
            last=q.Quote.ReceivedAtUtc.UtcTicks;
            byCut.Remove((roles[pidx].Label,line),out var candidate);
            if (candidate is {} c)
            {
                Require(c.OrderGeneration is >0 and <=8);
                if (c.Kind is "repeatSubmitObservation" or "repeatTerminalObservation")
                {
                    Require(events.TryGetValue(c.Id,out var prior) && prior is not null && c.OriginalId==prior.Id &&
                        c.OriginalLocalLine==prior.LocalLine && prior.LocalLine<c.LocalLine &&
                        c.Symbol==prior.Symbol && c.OrderId==prior.OrderId && c.OrderGeneration==prior.OrderGeneration &&
                        c.Units==prior.Units && (c.Kind=="repeatSubmitObservation"?prior.Kind=="submitBuy":prior.Kind=="confirmCancel"));
                }
                else
                {
                    Require(c.OriginalId is null && c.OriginalLocalLine is null &&
                        events.TryAdd(c.Id,c) && (c.Kind is "submitBuy" or "fillBuy" ? c.Units is >0 and <=4 :
                            c.Kind is "requestCancel" or "confirmCancel" && c.Units is null));
                    if (c.Kind=="submitBuy")
                        Require(versions.TryAdd(c.OrderId,c));
                    else
                        Require(versions.TryGetValue(c.OrderId,out var sent) && sent is not null && sent.Symbol==c.Symbol &&
                            sent.OrderGeneration==c.OrderGeneration && sent.LocalLine<c.LocalLine);
                }
            }
            steps.Add(new(i+1,pidx,q,candidate));
        }
        Require(seen.SequenceEqual(new[] {13,13}) && byCut.Count==0 && events.Count==14);
        return new(scope,mirrored?"nonLexicalDeclaredRoleOrder":"lexicalDeclaredRoleOrder",pins,roles.ToArray(),
            steps.ToArray(),arms);
    }

    private static decimal ExactCents(decimal price)
    {
        decimal cents=checked(price*100m);
        Require(cents>0 && cents<=1000000 && cents==decimal.Truncate(cents));
        return cents;
    }

    private static Result Run(Input input,CapArm arm)
    {
        using var a=new OwnedRole(input.Roles[0]);
        using var b=new OwnedRole(input.Roles[1]);
        var frames=new List<Frame>();
        var originals=new Dictionary<string,Original>(StringComparer.Ordinal);
        long? lastKnown=null;
        Proof? terminal=null;

        Valuation Pair(long now,Book aa,Book bb)
        {
            var x=a.At(now);
            var y=b.At(now);
            if (x.Disposition!="currentExactScopeQuote" || y.Disposition!="currentExactScopeQuote")
                return new(null,null,null,null,lastKnown,x,y);
            long aaCents=a.Gross(aa), bbCents=b.Gross(bb), total=checked(aaCents+bbCents);
            Require(total<=arm.CapCents);
            lastKnown=total;
            return new(total,checked(arm.CapCents-total),aaCents,bbCents,lastKnown,x,y);
        }

        foreach(var step in input.Steps)
        {
            var own=step.RoleIndex==0?a:b;
            own.Observe(step.Quote);
            var stamp=own.LastObserved!;
            var a0=a.Read();
            var b0=b.Read();
            var before=Pair(stamp.ReceiptTicks,a0,b0);
            Decision? decision=null;

            if (step.Action is {} x)
            {
                Native? native=null;
                string tag;
                long? prospect=null;
                int? originalFrontier=null;
                string? originalDisposition=null;

                if (x.Kind is "repeatSubmitObservation" or "repeatTerminalObservation")
                {
                    Require(originals.TryGetValue(x.Id,out var old) && old is not null &&
                        old.Spec.LocalLine==x.OriginalLocalLine && old.Spec.Symbol==x.Symbol &&
                        old.Spec.OrderId==x.OrderId && old.Spec.OrderGeneration==x.OrderGeneration && old.Spec.Units==x.Units);
                    originalFrontier=old!.Frontier;
                    originalDisposition=old.Disposition;
                    if(x.Kind=="repeatTerminalObservation")
                        Require(terminal is not null && old.Native==terminal.AcceptedReceipt);
                    tag=x.Kind=="repeatSubmitObservation"?"originalConsumedProposalRetryNoApply":"originalAcceptedTerminalRetryNoCredit";
                }
                else
                {
                    // Record the first observed ID before evaluating any gate, including withheld outcomes.
                    Require(originals.TryAdd(x.Id,new(x,step.Frontier,"firstObservationConsumed",null)));
                    var current=own.Read();
                    if (x.Kind=="submitBuy")
                    {
                        if(before.CurrentGrossCents is null) tag="withheldPairedValuationUnavailable";
                        else if(current.Working is not null || !step.Quote.EntryDataReady) tag="withheldNativeLocalPreflight";
                        else if(x.Id=="BFreshAfter" && (terminal is null ||
                            stamp.SourceTicks<=terminal.Terminal.ReceiptTicks || stamp.ReceiptTicks<=terminal.Terminal.ReceiptTicks))
                            tag="withheldNoCausallyPriorAcceptedATerminal";
                        else
                        {
                            prospect=checked(before.CurrentGrossCents.Value+own.Proposed(x));
                            if(prospect>arm.CapCents) tag="withheldSharedCap";
                            else
                            {
                                native=own.Apply(x,step.Quote,step.Frontier);
                                if(native.Outcome=="accepted")
                                {
                                    Require(native.Fill is null && native.Before.HeldUnits==native.After.HeldUnits &&
                                        native.After.Working is { Side:"buy" } w && w.OrderId==x.OrderId && w.Outstanding==x.Units);
                                    tag="actualNativeBuyAcceptedUnfilled";
                                }
                                else tag="nativeBuyRejectedNotReserved";
                            }
                        }
                    }
                    else if (!own.HasOriginalAcceptedOrder(x))
                    {
                        // The lower arm's BFINAL callback cannot open a withheld order or invoke native unknownOrder.
                        Require(x.Kind=="fillBuy" && x.Id=="BFinalFill");
                        tag="originBuyWasNeverAcceptedNoNativeCallback";
                    }
                    else if(x.Kind=="fillBuy")
                    {
                        Require(current.Working is { Side:"buy" } w && w.OrderId==x.OrderId &&
                            x.Units<=w.Outstanding && step.Quote.EntryDataReady &&
                            stamp.AskCents<=input.Roles[step.RoleIndex].Spec.BasisCents);
                        native=own.Apply(x,step.Quote,step.Frontier);
                        Require(native.Outcome=="accepted" && native.Fill is not null &&
                            native.After.HeldUnits==native.Before.HeldUnits+x.Units &&
                            (native.After.Working?.Outstanding??0)==current.Working!.Outstanding-x.Units);
                        if(x.Id=="AAddPartial") Require(native.After.Working is { CancelPending:true, Outstanding:1 });
                        tag="actualNativeBuyFillAtAsk";
                    }
                    else if(x.Kind=="requestCancel")
                    {
                        native=own.Apply(x,step.Quote,step.Frontier);
                        Require(native.Outcome=="accepted" && native.Fill is null &&
                            native.Before.Working is { CancelPending:false } w && native.After.Working==(w with {CancelPending=true}) &&
                            native.After.HeldUnits==native.Before.HeldUnits);
                        tag="actualCancelRequestPendingNoRelease";
                    }
                    else
                    {
                        Require(terminal is null && x is { Kind:"confirmCancel", Symbol:"A", Id:"AAddTerminal", OrderId:"AADD",
                            OrderGeneration:2, LocalLine:10 } && current is {HeldUnits:3,
                            Working:{ OrderId:"AADD", Original:2, Filled:1, Outstanding:1, CancelPending:true } });
                        native=own.Apply(x,step.Quote,step.Frontier);
                        Require(native.Outcome=="accepted" && native.Fill is null && native.After.HeldUnits==3 &&
                            native.After.Working is null && native.ResultingOrder is { OrderId:"AADD", Side:"buy", Original:2,
                                Filled:1, Canceled:1, Outstanding:0, CancelPending:false, Lifecycle:"canceled" });
                        terminal=new(input.Scope,x.Symbol,stamp.Instrument,x.OrderId,x.OrderGeneration,stamp,1,native);
                        tag="acceptedNativeTerminalReleasedExactPendingLeaves";
                    }
                    originals[x.Id]=new(x,step.Frontier,tag,native);
                }
                decision=new(x,tag,prospect,originalFrontier,originalDisposition,native);
            }

            var a1=a.Read();
            var b1=b.Read();
            var after=Pair(stamp.ReceiptTicks,a1,b1);
            frames.Add(new(step.Frontier,stamp,a0,b0,before,decision,a1,b1,after));
        }
        Require(terminal is not null && originals.Count==14);
        var end=new[] {a.Finish(),b.Finish()};
        return new(arm.Id,arm.CapCents,frames.ToArray(),terminal!,end,end.Sum(x=>x.ActualApplyCount),end.Sum(x=>x.ActualFillCount));
    }

    private static void Require(bool ok)
    {
        if(!ok) throw new InvalidDataException("Closed two-symbol account rehearsal did not validate.");
    }
}
