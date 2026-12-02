using System.Text.Json;
using Egm.Replay;

internal static partial class PortfolioAuthority
{
    private sealed record PauseProof(int Cut,string Receiver,string Result,int NativeIndex)
    {
        internal object[] Wire=>[Cut,Receiver,Result,NativeIndex];
    }
    private sealed record Journal(int Index,PaperAction Action,string Outcome,string? Reason,int? Original,
        string QuoteResult,Frontier Quote)
    {
        internal object?[] Wire=>[Index,Action.Type,Action.Id,Action.OrderId,Action.Side,Action.Units,Action.Operator,
            Outcome,Reason,Original,QuoteResult,..Quote.Wire];
    }
    private sealed record FillProof(int Index,string Id,string Order,string Side,int Units,int Cents,string QuoteResult,Frontier Quote)
    {
        internal object[] Wire=>[Index,Id,Order,Side,Units,Cents,QuoteResult,..Quote.Wire];
    }
    private sealed record Book(BookSpec Spec,Frontier Frontier,PauseProof Pause,NativePaperBook Native,
        Journal[] Actions,FillProof[] Fills)
    {
        internal int Reserved=>Native.Orders.Where(o=>o.Side=="buy").Sum(o=>o.Outstanding);
        internal object Wire=>new
        {
            key=Spec.Key,instrument=Spec.Instrument,venue=Venue,bookOwner=Spec.Owner,nativeCap=Spec.Cap,
            frontier=Frontier.Wire,pausedAt=Pause.Wire,entryControl=Native.Control.ToString().ToLowerInvariant(),
            nativeIndex=Actions.Length,position=Native.Position,workingBuyReserved=Reserved,workingOrder=Native.WorkingId,
            fillCount=Native.FillCount,orders=Native.Orders.Select(OrderWire),actions=Actions.Select(a=>a.Wire),fills=Fills.Select(f=>f.Wire)
        };
    }
    private sealed record PortfolioHead(int Generation,Cohort Cohort,string? Prior,Book[] Books)
    {
        internal object Wire=>new
        {
            schemaVersion=1,kind=Kind,enrollmentSha256=EnrollmentPin,scope=Scope,generation=Generation,
            cohort=Cohort.Wire,predecessorSha256=Prior,sharedAdmission="unavailable",availableCashCents=(int?)null,
            operatingAuthority=false,books=Books.Select(b=>new object[]{b.Spec.Key,H(PortfolioAuthority.Wire(b.Wire)),b.Wire})
        };
    }
    private static object[] OrderWire(PaperOrder o)=>[o.OrderId,o.Side,o.Original,o.Filled,o.Canceled,o.Outstanding,o.Lifecycle,o.CancelPending];
    private static PaperAction Action(int line,string type,string id,string order,string? side,int? units)
    {
        Need(id.Length<=24 && order.Length<=24 && id.All(c=>char.IsAsciiLetterOrDigit(c)) && order.All(c=>char.IsAsciiLetterOrDigit(c)));
        Need(type switch
        {
            "submit"=>side=="buy" && units is >0 and <=16,
            "fill"=>side is null && units is >0 and <=16,
            "requestCancel" or "confirmCancel"=>side is null && units is null,
            _=>false
        },"actionScope");
        return new PaperAction(line,type,id,order,side,units);
    }

    private static Book ReadBook(JsonElement obj,Enrolled e,BookSpec spec,int cut)
    {
        Keys(obj,"key","instrument","venue","bookOwner","nativeCap","frontier","pausedAt","entryControl",
            "nativeIndex","position","workingBuyReserved","workingOrder","fillCount","orders","actions","fills");
        JsonElement G(string n)=>obj.GetProperty(n);
        Need(Text(G("key"))==spec.Key && Text(G("instrument"))==spec.Instrument && Text(G("venue"))==Venue &&
            Text(G("bookOwner"))==spec.Owner && Int(G("nativeCap"))==spec.Cap,"closedBookScope");
        var observed=ReadFrontier(Arr(G("frontier"),6));
        var trusted=e.Cohorts[cut-1].Own[Slot(spec)];
        Need(observed.Phase==trusted.Phase && observed.Line==trusted.Line && observed.ReceivedUtc==trusted.ReceivedUtc,"crossCohort");
        Need(observed.EventUtc==trusted.EventUtc && observed.Seq==trusted.Seq,"clocksOrCut");
        Need(observed.RawPin==trusted.RawPin,"causalOwnReceipt");
        var p=Arr(G("pausedAt"),4);
        var pause=new PauseProof(Int(p[0]),Text(p[1]),Text(p[2]),Int(p[3]));
        Need(pause.Cut==4 && pause.Receiver==e.Cohorts[3].ReceiverUtc && pause.Result=="workingOrderUnchanged" &&
            pause.NativeIndex==(spec.Key=="A"?3:4) && Text(G("entryControl"))=="paused","pausedPerBook");
        int nativeIndex=Int(G("nativeIndex"));
        Need(nativeIndex==pause.NativeIndex+(spec.Key=="B" && cut==5?1:0),"history");
        var actions=Arr(G("actions"),nativeIndex).Select((v,i)=>
        {
            var a=Arr(v,17);
            int index=Int(a[0]);
            var q=ReadFrontier(a[11..]);
            var action=Action(q.Line,Text(a[1]),Text(a[2]),Text(a[3]),OptionalText(a[4]),OptionalInt(a[5]));
            string status=Text(a[7]),qr=Text(a[10]);
            var reason=OptionalText(a[8]);int? original=OptionalInt(a[9]);
            Need(index==i+1 && Bool(a[6])==action.Operator && (status is "accepted" or "rejected") &&
                qr=="ready" && original is null && q==e.Find(spec,q.Phase,q.Line) && q.Received<=observed.Received,"history");
            Need(status=="accepted"?reason is null:action.Type=="submit" && reason=="potentialUnitCap" &&
                action.Units>spec.Cap,"history");
            return new Journal(index,action,status,reason,original,qr,q);
        }).ToArray();
        Need(actions.Select(a=>a.Quote.Received).SequenceEqual(actions.Select(a=>a.Quote.Received).Order()) &&
            actions.Select(a=>(a.Action.Operator,a.Action.Id)).Distinct().Count()==actions.Length,"history");
        var fills=Arr(G("fills"),1).Select(v=>
        {
            var f=Arr(v,13);
            var a=new FillProof(Int(f[0]),Text(f[1]),Text(f[2]),Text(f[3]),Int(f[4]),Int(f[5]),Text(f[6]),ReadFrontier(f[7..]));
            Need(a.Units>0 && a.Cents>0 && a.Side=="buy" && a.Quote==e.Find(spec,a.Quote.Phase,a.Quote.Line),"history");
            return a;
        }).ToArray();
        Need(fills.Length==Int(G("fillCount")),"history");
        var q=Arr(Arr(G("orders"),1)[0],8);
        var order=new PaperOrder(Text(q[0]),Text(q[1]),Int(q[2]),Int(q[3]),Int(q[4]),Int(q[5]),Text(q[6]),Bool(q[7]));
        int position=Int(G("position")), reserve=Int(G("workingBuyReserved"));
        string? working=OptionalText(G("workingOrder"));
        CheckNativeBook(spec,cut,order,actions,fills,position,reserve,working);
        var state=new NativePaperBook(PaperEntryControl.Paused,position,working,fills.Length,[order],
            actions.Select(a=>(a.Action,a.Index)).ToArray());
        return new Book(spec,observed,pause,state,actions,fills);
    }

    private static void CheckNativeBook(BookSpec spec,int cut,PaperOrder order,Journal[] actions,FillProof[] fills,
        int position,int reserve,string? working)
    {
        var rejected=actions.Where(a=>a.Outcome=="rejected").ToArray();
        var accepted=actions.Where(a=>a.Outcome=="accepted").ToArray();
        var submit=accepted.Single(a=>a.Action.Type=="submit");
        var fill=accepted.Single(a=>a.Action.Type=="fill");
        var f=fills.Single();
        Need(rejected.Length==1 && rejected[0].Index<submit.Index && fill.Index>submit.Index &&
            submit.Action.OrderId==order.OrderId && submit.Action.Side==order.Side && submit.Action.Units==order.Original &&
            (f.Index,f.Id,f.Order,f.Units,f.QuoteResult,f.Quote)==(fill.Index,fill.Action.Id,fill.Action.OrderId,
                fill.Action.Units.GetValueOrDefault(),fill.QuoteResult,fill.Quote) && f.Order==order.OrderId && f.Side==order.Side,"history");
        Need(order.Side=="buy" && order.Original>0 && order.Filled==position && position==f.Units &&
            order.Original==(long)order.Filled+order.Canceled+order.Outstanding &&
            reserve==order.Outstanding && (long)position+reserve<=spec.Cap &&
            working==(reserve>0?order.OrderId:null),"bookState");
        var requests=accepted.Where(a=>a.Action.Type=="requestCancel").ToArray();
        var confirms=accepted.Where(a=>a.Action.Type=="confirmCancel").ToArray();
        var expectedRequests=spec.Key=="B"?1:0;
        var expectedConfirms=spec.Key=="B" && cut==5?1:0;
        Need(requests.Length==expectedRequests && confirms.Length==expectedConfirms &&
            requests.All(a=>a.Action.OrderId==order.OrderId && a.Index>fill.Index && a.Quote.Phase=="old") &&
            confirms.All(a=>a.Action.OrderId==order.OrderId && a.Index>requests.Single().Index && a.Quote.Phase=="fresh"),"history");
        Need(spec.Key=="A"?order is {Canceled:0,Outstanding:0,CancelPending:false,Lifecycle:"filled"}:
             cut==4?order is {Canceled:0,Outstanding:>0,CancelPending:true,Lifecycle:"partial"}:
             order is {Canceled:>0,Outstanding:0,CancelPending:false,Lifecycle:"canceled"},"bookState");
    }

    private static PortfolioHead ReadHead(byte[] raw,string expected,string? prior,Enrolled e,Stats stats)
    {
        MatchRaw(raw,expected,stats);
        using var d=Doc(raw);
        var root=d.RootElement;
        Keys(root,"schemaVersion","kind","enrollmentSha256","scope","generation","cohort","predecessorSha256",
            "sharedAdmission","availableCashCents","operatingAuthority","books");
        JsonElement G(string n)=>root.GetProperty(n);
        Need(Int(G("schemaVersion"))==1 && Text(G("kind"))==Kind && Pin(G("enrollmentSha256"))==EnrollmentPin &&
            Arr(G("scope"),Scope.Length).Select(Text).SequenceEqual(Scope),"closedScope");
        Need(Text(G("sharedAdmission"))=="unavailable" && !Bool(G("operatingAuthority")),"unavailableRequired");
        Need(G("availableCashCents").ValueKind==JsonValueKind.Null,"cashUnknownIsNull");
        var c=Arr(G("cohort"),3);
        int cut=Int(c[0]),generation=Int(G("generation"));
        Need(cut is 4 or 5 && generation==cut-3,"clocksOrCut");
        var cohort=e.Cohorts[cut-1];
        Need(Text(c[1])==cohort.ReceiverUtc && Pin(c[2])==cohort.Pin,"clocksOrCut");
        var observedPrior=OptionalText(G("predecessorSha256"));
        Need(observedPrior==prior && (cut==4?prior is null:prior is not null && PinnedSyntheticInput.IsPin(prior) &&
            prior!=expected),"expectedPredecessor");
        var members=G("books");
        Need(members.ValueKind==JsonValueKind.Array && members.GetArrayLength()==2,"roster");
        var values=Arr(members,2).Select(x=>Arr(x,3)).ToArray();
        Need(values.Select(x=>Text(x[0])).SequenceEqual(Specs.Select(s=>s.Key)),"closedRoster");
        var books=values.Select((vals,i)=>
        {
            Need(Pin(vals[1])==H(Wire(vals[2])),"nestedPin");
            return ReadBook(vals[2],e,Specs[i],cut);
        }).ToArray();
        var complete=new PortfolioHead(generation,cohort,observedPrior,books);
        Need(raw.AsSpan().SequenceEqual(Wire(complete.Wire)),"canonical");
        ++stats.ValidatedPairs;
        return complete;
    }

    private static void MatchRaw(byte[] raw,string expected,Stats stats)
    {
        Need(raw.Length is >=2 and <=MaxState && PinnedSyntheticInput.IsPin(expected) && H(raw)==expected,"expectedHead");
        ++stats.MatchedOuter;
    }

    private static Book DecodeStandalone(byte[] raw,string expected,Enrolled e,BookSpec spec,int cut,Stats stats)
    {
        MatchRaw(raw,expected,stats);
        using var doc=Doc(raw);
        var b=ReadBook(doc.RootElement,e,spec,cut);
        Need(raw.AsSpan().SequenceEqual(Wire(b.Wire)),"canonical");
        return b;
    }
}
