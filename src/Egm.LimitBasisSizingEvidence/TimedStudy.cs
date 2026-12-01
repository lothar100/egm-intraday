using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.PrivateSizing;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static partial class Timed
    {
        private sealed record Accepted(MarketIdentity Market,OwnerIdentity Owner,string IntentId,OrderVersion Order,string ActualSubmitId,
            int Units,int ImmutableLimitCents,int ActualCut,long ActualEvent,long ActualReceiver,string RawQuoteLfSha256,
            string DeadlineEvidenceId,long DeadlineReceiver,string ScopedExpiryRequest);
        private sealed record Position(int Held,PaperOrder? Working,Accepted? WorkingTerms,int ProjectedReserveCents,
            int ObservedFillPrincipalCents,int ProjectedPrincipalCents);
        private sealed record Calculation(string State,BoundCell[]? Bounds=null,string[]? Binders=null,string? Rounded=null,
            int? ProspectiveWhole=null,int? ConfiguredCap=null,int? ProspectiveChargeCents=null,int? ProjectedPrincipalCents=null);
        private sealed record ActionReceipt(int SchemaVersion,string Kind,int Index,long Line,QuoteResult QuoteResult,string Type,string Id,
            string OrderId,string? Side,int? Units,string Outcome,string? Reason,int? OriginalIndex,PaperFill? Fill,PaperOrder? Order,int Position);
        private sealed record Complete(int SchemaVersion,string Kind,int Index,string QuoteSha256,int MaxQuoteAgeMs,int QuoteCount,
            int ActionCount,int FillCount,int Position,string? WorkingOrderId,PaperOrder[] Orders);
        private sealed record Edge(string Kind,int Index,int Cut,string Id,string Type,string OrderId,string? Side,int? Units,string Outcome,
            string? Reason,bool NativeCapEvaluated,PaperFill? Fill,PaperOrder? RawOrder,Position Before,Position After,string LedgerLine);
        private sealed record Decision(string Kind,string IntentId,string Disposition,Calculation? Calculation=null,Gates? Gates=null,
            Accepted? AcceptedTerms=null,Edge? Native=null,string? LinkedActualRequest=null,int? OriginalCut=null);
        private sealed record Physical(int Cut,QuoteView Quote,Decision? Expiry,Decision? Ordinary,Position After);
        private sealed record Terminal(int Quotes,int Apply,int Fills,int ExpiryRequests,int AcceptedConfirmations,int RejectedNotPending,
            Position Final,string LedgerComplete);
        private sealed record Report(int SchemaVersion,string Domain,string Profile,bool SyntheticOnly,bool ExecutionAuthority,MarketIdentity Market,
            OwnerIdentity Owner,Physical[] Cuts,Terminal Terminal);

        private sealed class Book
        {
            private readonly Prepared data;
            private readonly Action<string,int,string?> observe;
            private readonly StringWriter wire=new(CultureInfo.InvariantCulture);
            private readonly PaperOrderProcessor native;
            private readonly Dictionary<string,PaperOrder> history=new(StringComparer.Ordinal);
            private readonly Dictionary<string,Accepted> accepted=new(StringComparer.Ordinal);
            private readonly Dictionary<string,Edge> actualRequests=new(StringComparer.Ordinal);
            private readonly Dictionary<string,(int Cut,Proposal Input,string Disposition)> consumed=new(StringComparer.Ordinal);
            private int cursor,applies,fills,paid,confirmed,notPending;
            private bool complete;

            internal Book(Prepared data,Action<string,int,string?> observe)
            {
                this.data=data;this.observe=observe;
                observe("construct",0,null);
                native=new(new PaperLedger(wire),Cap);
                Need(State()==new Position(0,null,null,0,0,Opening));
            }

            internal Position State()
            {
                var s=native.ReadControlState();
                Need(s.EntryControl==PaperEntryControl.Open&&s.HeldUnits>=0&&s.HeldUnits<=Cap&&paid>=0&&paid<=Opening);
                var w=s.WorkingOrder;Accepted? t=null;int reserve=0;
                if(w is not null)
                {
                    Need(accepted.TryGetValue(w.OrderId,out t)&&t.Market==Market&&t.Owner==Owner&&t.Order.OrderId==w.OrderId&&
                        t.Units==w.Original&&w.Side=="buy"&&w.Outstanding>0&&checked(w.Outstanding+w.Filled+w.Canceled)==w.Original&&
                        history.TryGetValue(w.OrderId,out var last)&&last==w);
                    reserve=checked(w.Outstanding*t.ImmutableLimitCents);
                    Need(checked(s.HeldUnits+w.Outstanding)<=Cap&&reserve<=Opening-paid);
                }
                return new(s.HeldUnits,w,t,reserve,paid,Opening-paid);
            }

            private string Next()
            {
                var all=wire.ToString();var line=all[cursor..];
                Need(line.Length>1&&line[^1]=='\n'&&line.IndexOf('\n')==line.Length-1);cursor=all.Length;
                return line;
            }
            private static T Decode<T>(string text)where T:class=>JsonSerializer.Deserialize<T>(text,ResultJson)??throw Bad();

            private Edge Apply(Quote q,PaperAction action,Candidate? newOrder,string? rejected)
            {
                Need(!complete&&q.Cut==q.Audit.Line&&q.Clock.Market==MarketScope&&q.Audit.Quote.Source==Market.QuoteSource&&
                    q.Audit.Quote.Instrument==Market.Instrument);
                var before=State();
                int index=checked(applies+1);
                history.TryGetValue(action.OrderId,out var original);
                var actingType=action.Type;
                observe(actingType,q.Cut,action.Id);
                var actual=native.Apply(action,index,q.Audit);
                var line=Next();var row=Decode<ActionReceipt>(line);
                Need(row is {SchemaVersion:1,Kind:"action",OriginalIndex:null}&&row.Index==index&&row.Line==q.Cut&&row.QuoteResult==q.Audit.Result&&
                    row.Type==action.Type&&row.Id==action.Id&&row.OrderId==action.OrderId&&row.Side==action.Side&&row.Units==action.Units&&
                    row.Outcome==actual.Outcome&&row.Reason==actual.Reason&&actual.Action==action&&actual.Index==index&&actual.Audit==q.Audit);
                if(rejected is not null)
                {
                    Need(actual.Outcome=="rejected"&&actual.Reason==rejected&&actual.UnitCap is null&&!actual.Filled&&row.Fill is null&&
                        row.Order==original&&row.Position==before.Held&&actual.HeldAfter==before.Held&&
                        actual.ReservedBuyAfter==(before.Working?.Outstanding??0)&&State()==before);
                    if(rejected=="cancelNotPending")notPending=checked(notPending+1);
                }
                else
                {
                    Need(actual.Outcome=="accepted"&&actual.Reason is null);
                    int expectedHeld=before.Held;
                    PaperOrder expected;
                    switch(action.Type)
                    {
                        case "submit":
                            Need(newOrder is not null&&original is null&&before.Working is null&&q.Audit.EntryDataReady&&
                                actual.UnitCap is not null&&!actual.Filled&&row.Fill is null&&action.Side=="buy"&&action.Units is >0);
                            var p=newOrder.Wire;int size=action.Units.Value;
                            Need(newOrder.At==q&&p.NativeId==action.Id&&p.OrderVersion.OrderId==action.OrderId&&
                                newOrder.Deadline.ExpectedAcceptingReceiverTicks==q.Clock.Receiver);
                            expected=new(action.OrderId,"buy",size,0,0,size,"open",false);
                            accepted.Add(expected.OrderId,new(Market,Owner,p.IntentId,p.OrderVersion,action.Id,size,p.ImmutableLimitCents,
                                q.Cut,q.Clock.Event,q.Clock.Receiver,q.Pin,newOrder.Deadline.DeadlineEvidenceId,
                                newOrder.Deadline.DeadlineReceiverTicks,newOrder.Deadline.ExpiryRequestNativeId));
                            break;
                        case "requestCancel":
                            Need(original is {CancelPending:false}&&original==before.Working&&before.WorkingTerms is not null&&
                                action.Id==before.WorkingTerms.ScopedExpiryRequest&&actual.UnitCap is null&&!actual.Filled&&row.Fill is null);
                            expected=original with{CancelPending=true};
                            break;
                        case "fill":
                            Need(original is not null&&original==before.Working&&before.WorkingTerms is not null&&
                                actual.UnitCap is null&&actual.Filled&&row.Fill is not null&&action.Units is >0);
                            int units=action.Units.Value,remainder=checked(original.Outstanding-units),cents=Cents(row.Fill.Price);
                            Need(remainder>=0&&row.Fill.Id==action.Id&&row.Fill.OrderId==action.OrderId&&row.Fill.Side=="buy"&&
                                row.Fill.Units==units&&cents==q.Ask&&SyntheticBuyGrid.AskPermitted(cents,before.WorkingTerms.ImmutableLimitCents));
                            expected=original with{Filled=checked(original.Filled+units),Outstanding=remainder,
                                Lifecycle=remainder==0?"filled":"partial",CancelPending=remainder!=0&&original.CancelPending};
                            expectedHeld=checked(expectedHeld+units);paid=checked(paid+units*cents);fills=checked(fills+1);
                            break;
                        case "confirmCancel":
                            Need(original is {CancelPending:true}&&original==before.Working&&actual.UnitCap is null&&!actual.Filled&&row.Fill is null&&
                                actualRequests.ContainsKey(action.OrderId));
                            expected=original with{Canceled=original.Outstanding,Outstanding=0,Lifecycle="canceled",CancelPending=false};
                            confirmed=checked(confirmed+1);
                            break;
                        default: throw Bad();
                    }
                    Need(row.Order==expected&&expected.Original==checked(expected.Filled+expected.Canceled+expected.Outstanding)&&
                        row.Position==expectedHeld&&actual.HeldAfter==expectedHeld&&actual.ReservedBuyAfter==expected.Outstanding);
                    history[action.OrderId]=expected;
                }
                applies=index;
                var after=State();
                if(action.Type=="requestCancel")
                    Need(rejected is null&&after.Held==before.Held&&after.ProjectedReserveCents==before.ProjectedReserveCents&&
                        after.Working?.Outstanding==before.Working?.Outstanding&&after.Working is {CancelPending:true});
                return new("actualNativeApply",index,q.Cut,action.Id,action.Type,action.OrderId,action.Side,action.Units,actual.Outcome,
                    actual.Reason,actual.UnitCap is not null,row.Fill,row.Order,before,after,line);
            }

            internal Decision? Expire(Quote q)
            {
                var before=State();var t=before.WorkingTerms;
                if(t is null||q.Clock.Receiver<t.DeadlineReceiver||actualRequests.ContainsKey(t.Order.OrderId))return null;
                Need(before.Working is {CancelPending:false}&&q.Cut>t.ActualCut&&q.Clock.Receiver>t.ActualReceiver&&
                    t.Market==Market&&t.Owner==Owner);
                var call=Apply(q,new PaperAction(q.Cut,"requestCancel",t.ScopedExpiryRequest,t.Order.OrderId,null,null),null,null);
                actualRequests.Add(t.Order.OrderId,call);
                return new("receiverExpiry",t.IntentId,"cancelRequestedUnresolved",AcceptedTerms:t,Native:call,LinkedActualRequest:call.Id);
            }

            private Decision Decide(Quote q,Proposal p)
            {
                Need(consumed.TryAdd(p.IntentId,(q.Cut,p,"pending")));
                var candidate=data.Candidates[p.OrderVersion];
                Need(candidate.Wire==p&&candidate.At==q);
                var state=State();
                var g=ObserveGates(data.Membership,data.Civil,data.Calendar,data.Window,data.Trade,q.Clock);
                Decision Decline(string reason,string calc="notEvaluated")=>new(p.Kind,p.IntentId,reason,
                    new(calc,ConfiguredCap:Cap,ProjectedPrincipalCents:state.ProjectedPrincipalCents),g);
                var eligibility=new[]{g.Membership.State,g.Calendar.State,g.Prints.State};
                if(eligibility.Any(v=>v!="satisfied"))return Decline(eligibility.Contains("rejected")?"entryEligibilityRejected":"entryEligibilityUnavailable");
                var f=candidate.Funds;
                bool Current(AllowWire e)=>e.ReceiptOffsetTicks<q.Clock.Receiver&&e.SourceOffsetTicks>=q.Clock.Receiver-AllowanceAge;
                if(!Current(f.Rows[0])||f.Limit is not int limit)return Decline("authorizationUnavailable");
                if(!f.Rows.Skip(1).All(Current)||f.Risk is null||f.Stop is null||f.Stress is null||f.Notional is null||
                    f.Power is null||f.Participation is null)return Decline("evidenceUnavailable","unavailable");
                if(f.Stop<=0||f.Stop>=q.Ask||f.Stop>=limit)return Decline("invalidStop","invalidStop");
                (string Name,BigInteger N,BigInteger D)[] bounds=[("risk",f.Risk.Value,limit-f.Stop.Value+f.Stress.Value),
                    ("notional",f.Notional.Value,limit),("buyingPower",f.Power.Value,limit),("participation",f.Participation.Value,BigInteger.One)];
                var answer=ExactSizingBounds.Floor(bounds,data.Grid.Step);
                var summary=new Calculation("exact",bounds.Select(v=>new BoundCell(v.Name,StringN(v.N),StringN(v.D))).ToArray(),
                    answer.Binders,StringN(answer.Rounded),ConfiguredCap:Cap,ProjectedPrincipalCents:state.ProjectedPrincipalCents);
                Decision Result(string how,Calculation c,Accepted? terms=null,Edge? nativeRow=null)=>new(p.Kind,p.IntentId,how,c,g,terms,nativeRow);
                if(answer.MinimumIsZero)return Result("knownZero",summary);
                if(answer.Rounded.IsZero)return Result("belowLot",summary);
                if(answer.Rounded>int.MaxValue)return Result("outsideNativeRange",summary);
                if(answer.Rounded>Cap)return Result("nativeUnitCap",summary);
                int qty=(int)answer.Rounded,used=checked(state.Held+(state.Working?.Outstanding??0));
                var g2=data.Grid.Measure(qty,limit,q.Ask,used);
                summary=summary with{ProspectiveWhole=checked(used+qty),ProspectiveChargeCents=checked(state.ProjectedReserveCents+g2.Nominal)};
                string? veto=!g2.ValidLimitTick?"offPriceTick":!g2.ValidQuantityStep?"offQuantityStep":!g2.MinOk?"belowMinimumOrderValue":
                    !g2.NativeCapOk?"nativeUnitCap":!g2.CashCapOk?"openingCeiling":!g2.AskBelowOrAtLimit?"askOverSubmittedLimit":
                    summary.ProspectiveChargeCents>state.ProjectedPrincipalCents?"localPrincipalUnavailable":null;
                if(veto is not null)return Result(veto,summary);
                // The application bounds do not preempt the native slot check. Observe that real rejection.
                var edge=Apply(q,new PaperAction(q.Cut,"submit",p.NativeId,p.OrderVersion.OrderId,p.Side,qty),candidate,
                    state.Working is null?null:"workingOrderExists");
                return Result(edge.Reason??"accepted",summary,edge.Reason is null?accepted[p.OrderVersion.OrderId]:null,edge);
            }

            private Decision Fill(Quote q,FillNotice f)
            {
                var before=State();var t=before.WorkingTerms;
                if(t is null||t.IntentId!=f.OriginIntentId||t.Order!=f.OrderVersion||t.ActualSubmitId!=f.LinkedActualAcceptingSubmitId)
                    return new(f.Kind,f.OriginIntentId,"noAcceptedOpenOrigin");
                Need(q.Audit.EntryDataReady&&q.Clock.Event>t.ActualReceiver&&q.Clock.Receiver>t.ActualReceiver&&
                    before.Working is not null&&f.EligibleWholeUnits<=before.Working.Outstanding);
                if(!SyntheticBuyGrid.AskPermitted(q.Ask,t.ImmutableLimitCents))
                    return new(f.Kind,f.OriginIntentId,"aboveAcceptedLimit",AcceptedTerms:t);
                var edge=Apply(q,new PaperAction(q.Cut,"fill",f.NativeId,t.Order.OrderId,null,f.EligibleWholeUnits),null,null);
                return new(f.Kind,f.OriginIntentId,edge.Outcome,AcceptedTerms:t,Native:edge);
            }

            private Decision Confirm(Quote q,ConfirmNotice n)
            {
                var before=State();var t=before.WorkingTerms;
                if(t is null||t.IntentId!=n.OriginIntentId||t.Order!=n.OrderVersion||t.ActualSubmitId!=n.LinkedActualAcceptingSubmitId)
                    return new(n.Kind,n.OriginIntentId,"noAcceptedOpenOrigin");
                Need(n.ExpectedScopedExpiryRequestId==t.ScopedExpiryRequest&&q.Clock.Receiver>t.ActualReceiver&&before.Working is not null);
                var issued=actualRequests.GetValueOrDefault(t.Order.OrderId);
                if(issued is not null)Need(before.Working.CancelPending&&issued.Id==t.ScopedExpiryRequest&&issued.Cut<q.Cut);
                else Need(!before.Working.CancelPending&&q.Clock.Receiver<t.DeadlineReceiver);
                var edge=Apply(q,new PaperAction(q.Cut,"confirmCancel",n.NativeId,t.Order.OrderId,null,null),null,
                    issued is null?"cancelNotPending":null);
                return new(n.Kind,n.OriginIntentId,edge.Reason??edge.Outcome,AcceptedTerms:t,Native:edge,LinkedActualRequest:issued?.Id);
            }

            internal Decision? Dispatch(Quote q,Intent? action)
            {
                switch(action)
                {
                    case Proposal p:
                        var r=Decide(q,p);consumed[p.IntentId]=(q.Cut,p,r.Disposition);return r;
                    case FillNotice f:return Fill(q,f);
                    case ConfirmNotice n:return Confirm(q,n);
                    case Replay old:
                        Need(consumed.TryGetValue(old.Original.IntentId,out var spent)&&spent.Cut==old.OriginalPhysicalCut&&
                            spent.Input==old.Original&&spent.Disposition!="pending");
                        return new(old.Kind,old.Original.IntentId,"replayed:"+spent.Disposition,OriginalCut:spent.Cut);
                    default:return null;
                }
            }

            internal Terminal Finish()
            {
                Need(!complete&&data.Cuts.Length==Count&&data.Cuts[^1].Quote.Audit.Result==QuoteResult.MarketClosed);
                var state=State();
                native.Complete(new PaperScenario(data.QuotePin,data.Quotes,[]),Age,applies);
                var line=Next();var c=Decode<Complete>(line);
                Need(c is {SchemaVersion:1,Kind:"complete"}&&c.Index==applies+1&&c.QuoteSha256==data.QuotePin&&c.QuoteCount==Count&&
                    c.MaxQuoteAgeMs==Age&&c.ActionCount==applies&&c.FillCount==fills&&c.Position==state.Held&&
                    c.WorkingOrderId==state.Working?.OrderId&&c.Orders.SequenceEqual(history.Values.OrderBy(x=>x.OrderId,StringComparer.Ordinal))&&State()==state);
                complete=true;observe("complete",Count,null);
                return new(c.QuoteCount,applies,fills,actualRequests.Count,confirmed,notPending,state,line);
            }
        }

        private static Report Execute(string[] args,bool enroll,Action<string,int,string?> observer)
        {
            var inputs=Prepare(args,enroll);
            var book=new Book(inputs,observer);
            var cuts=new List<Physical>(Count);
            foreach(var p in inputs.Cuts)
            {
                var q=p.Quote;
                var expiry=book.Expire(q);
                var ordinary=book.Dispatch(q,p.Ordinary);
                cuts.Add(new(q.Cut,new(q.Audit.Result.ToString(),q.Clock.Event,q.Clock.Receiver,q.Bid,q.Ask,q.Pin),
                    expiry,ordinary,book.State()));
            }
            var last=book.Finish();
            Need(last.Apply==cuts.Sum(x=>(x.Expiry?.Native is null?0:1)+(x.Ordinary?.Native is null?0:1)));
            return new(1,Domain+"/result",inputs.Profile,true,false,Market,Owner,cuts.ToArray(),last);
        }

        internal static int Run(string[] args)
        {
            string raw;
            try{raw=JsonSerializer.Serialize(Execute(args,true,static (_,_,_)=>{}),ResultJson);}
            catch(Exception e)when(e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException
                or KeyNotFoundException or OverflowException or NotSupportedException or NullReferenceException or System.Security.SecurityException)
            {Console.Error.Write(Refusal+"\n");return 2;}
            Console.Out.Write(raw+"\n");return 0;
        }
    }
}
