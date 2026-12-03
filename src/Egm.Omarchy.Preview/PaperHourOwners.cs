using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed partial class PaperHourMode
{
    private const string OwnerReportSha="4798aae6195cc6ff0074ecbecf9a65eafdbc48a19cba084e79ce0152e7dc3fb2";
    private static readonly string[] OwnerQuoteStates=["ready","sequenceGap","staleQuote","marketHalted"];
    private static readonly string[] OwnerKeys=["momentum","range"];
    private sealed record OwnerIdentity(string Key,string Name);
    private sealed record OwnerAttempt(int Index,long PhysicalLine,int Cut,string Owner,string Id,string OrderId,string Type,
        string Outcome,string? Reason,string[] Stages,string? PriorWorkingOwner,int PriorWorkingLeaves,
        PaperUnitCapEvaluation? NativeCap,Fill? Fill);
    private sealed record OwnerFeePolicy(int AmountPerFilledUnitCents,string AppliesTo,bool HypotheticalExitFee);
    private sealed record OwnershipWire(int SchemaVersion,string Kind,bool SyntheticOnly,bool NativeTerminal,string RunId,
        string LegacyHourSha256,string QuoteSha256,string OwnershipPlanSha256,DateTimeOffset OriginUtc,string Symbol,
        int StepMs,int DurationMs,int AccountWideCapUnits,int SharedWorkingOrderSlots,int NativeActions,int NativeFills,
        OwnerFeePolicy FeePolicy,string Currency,int CentsPerUnit,string Allocation,bool ForecastInfluencedPaper,
        OwnerIdentity[] Owners,string[] QuoteStates,string[] CutFields,string[] WorkingFields,string[] OwnerFields,
        string[] AllocationFields,JsonElement[][] Cuts,OwnerAttempt[] Actions,JsonElement[][] Allocations);
    private sealed record OwnerWork(string Owner,string OrderId,string Side,int Leaves,bool CancelPending);
    private sealed record AllocationAt(int Cut,string Owner,string EntryFillId,string ExitFillId,int Units,long NetRealizedCents);
    private sealed record OwnerFacts(string Key,int HeldUnits,long NetCashMovementCents,long OpenBasisCents,long PaidFeesCents,
        long RealizedNetCents,long? UnrealizedCents,long? TotalCents);
    private sealed record OwnerCut(int Index,long ElapsedMs,string QuoteSha256,string QuoteStatus,long? MarkBidCents,long? MarkedQuoteAgeMs,
        OwnerWork? Working,OwnerFacts[] Owners,OwnerAttempt[] Attempts);
    private sealed record Ownership(string RunId,OwnerCut[] Cuts);

    // Recompute this immutable readback with unit-granular allocation, not
    // another engine, quote fold, native apply, or advisory decision.
    private sealed class OwnerBook
    {
        internal readonly Queue<(string FillId,long UnitCost)> Units=new();
        internal long Cash,Fees,Realized;

        internal void Observe(string key,int cut,Fill f,List<AllocationAt> matches)
        {
            long price=ExactCents(f.Price);
            checked
            {
                Require(f.Units is >0 and <=6);
                Fees+=f.Units;
                if(f.Side=="buy")
                {
                    Cash-=(price+1)*f.Units;
                    for(int u=0;u<f.Units;u++)Units.Enqueue((f.Id,price+1));
                }
                else
                {
                    Require(f.Side=="sell" && Units.Count>=f.Units);
                    Cash+=(price-1)*f.Units;
                    for(int u=0;u<f.Units;u++)
                    {
                        var lot=Units.Dequeue();
                        long net=price-1-lot.UnitCost;
                        Realized+=net;
                        if(matches.LastOrDefault() is { } prior && prior.Cut==cut && prior.Owner==key &&
                           prior.EntryFillId==lot.FillId && prior.ExitFillId==f.Id)
                            matches[^1]=prior with {Units=prior.Units+1,NetRealizedCents=prior.NetRealizedCents+net};
                        else matches.Add(new(cut,key,lot.FillId,f.Id,1,net));
                    }
                }
            }
        }

        internal OwnerFacts Read(string key,long? bid)
        {
            checked
            {
                long basis=Units.Sum(u=>u.UnitCost);
                Require(Cash+basis==Realized);
                long? marked=Units.Count==0?0L:bid*Units.Count-basis;
                return new(key,Units.Count,Cash,basis,Fees,Realized,marked,Realized+marked);
            }
        }
    }

    private static long ExactCents(decimal price)
    {
        decimal n=checked(price*100m);
        Require(n>0 && n==decimal.Truncate(n));
        return checked((long)n);
    }

    private static long? Number(JsonElement x)=>x.ValueKind==JsonValueKind.Null?null:x.GetInt64();

    private Ownership ReadOwners(string path)
    {
        var raw=OmarchyPalette.ReadStableRegular(path,OwnerReportLimit);
        Require(SnapshotCodec.Hash(raw)==OwnerReportSha);
        return DecodeOwners(raw);
    }

    private Ownership DecodeOwners(ReadOnlySpan<byte> raw)
    {
        var w=JsonSerializer.Deserialize<OwnershipWire>(raw,SnapshotCodec.Json) ?? throw new InvalidDataException();
        string expectedRun=SnapshotCodec.Hash(Encoding.ASCII.GetBytes("sealed-hour-owner-v1\n"+ReportSha+"\n"+
            report.QuoteSha256+"\n"+w.OwnershipPlanSha256+"\n"));
        Require(w is {SchemaVersion:1,Kind:"sealedSyntheticPaperHourOwners",SyntheticOnly:true,NativeTerminal:true,
            LegacyHourSha256:ReportSha,Symbol:"TEST",AccountWideCapUnits:6,SharedWorkingOrderSlots:1,
            Currency:"syntheticQuoteUnits",CentsPerUnit:100,Allocation:"chronologicalFifo",ForecastInfluencedPaper:false,
            FeePolicy:{AmountPerFilledUnitCents:1,AppliesTo:"acceptedBuyAndSellFills",HypotheticalExitFee:false}} &&
            w.RunId==expectedRun && w.QuoteSha256==report.QuoteSha256 && w.OriginUtc==origin &&
            w.StepMs==report.StepMs && w.DurationMs==report.DurationMs && w.AccountWideCapUnits==report.Cap &&
            w.NativeActions==report.NativeActions && w.Actions.Length==w.NativeActions && w.NativeFills==report.NativeFills &&
            w.Cuts.Length==report.Cuts.Length && w.Owners.Select(o=>o.Key).SequenceEqual(OwnerKeys) &&
            w.QuoteStates.SequenceEqual(OwnerQuoteStates));
        Require(w.CutFields.SequenceEqual(["index","rawQuoteSha256","quoteStateIndex","markBidCents","markedQuoteAgeMs","working","owners"]) &&
            w.WorkingFields.SequenceEqual(["owner","orderId","side","leaves","cancelPending"]) &&
            w.OwnerFields.SequenceEqual(["heldUnits","netCashMovementCents","openBasisCents","paidFeesCents","realizedNetCents","unrealizedCents","totalCents"]) &&
            w.AllocationFields.SequenceEqual(["cut","owner","entryFillId","exitFillId","units","netRealizedCents"]));
        var books=OwnerKeys.ToDictionary(key=>key,_=>new OwnerBook(),StringComparer.Ordinal);
        var orderOwners=new Dictionary<string,string>(StringComparer.Ordinal);
        var matches=new List<AllocationAt>();
        var verified=new OwnerCut[w.Cuts.Length];
        int j=0,fills=0;
        for(int i=0;i<w.Cuts.Length;i++)
        {
            var old=report.Cuts[i];
            var c=w.Cuts[i];
            Require(c.Length==7 && c[0].GetInt32()==i && c[1].GetString()==old.RawQuoteSha256 &&
                c[2].GetInt32()>=0 && c[2].GetInt32()<w.QuoteStates.Length &&
                w.QuoteStates[c[2].GetInt32()]==old.QuoteStatus && old.Actions.Length<=1);
            long? bid=old.Bid is decimal px?ExactCents(px):null;
            long? age=old.QuoteStatus=="ready"?20L:null;
            Require(Number(c[3])==bid && Number(c[4])==age);
            var prev=i==0?null:report.Cuts[i-1].Working;
            var at=new List<OwnerAttempt>();
            foreach(var a in old.Actions)
            {
                var e=w.Actions[j++];
                Require(books.TryGetValue(e.Owner,out var b) && e.Index==j && e.Index==a.Index && e.Cut==i &&
                    e.PhysicalLine==i+1 && e.Id==a.Id && e.OrderId==a.OrderId && e.Type==a.Type &&
                    e.Outcome==a.Outcome && e.Reason==a.Reason && e.NativeCap==a.Cap && e.Fill==a.Fill);
                Require(e.PriorWorkingOwner==(prev is null?null:orderOwners[prev.OrderId]) &&
                    e.PriorWorkingLeaves==(prev?.Outstanding??0));
                List<string> reached=["quote"];
                if(old.QuoteStatus=="ready")
                {
                    reached.Add("declaredAttempt");
                    if(a.Type=="submit")reached.Add("nativeAdmission");
                }
                else Require(a.Outcome=="rejected" && a.Reason=="quoteNotReady" && a.Cap is null && a.Fill is null);
                if(a.Cap is not null)reached.Add("nativeCap");
                if(a.Outcome=="accepted")reached.Add("nativeOrder");
                if(a.Fill is not null)reached.Add("nativeFill");
                Require(e.Stages.SequenceEqual(reached));
                if(a.Type=="submit")
                {
                    if(a.Side=="sell")Require(a.Units>0 && a.Units<=b!.Units.Count);
                    if(a.Outcome=="accepted")Require(orderOwners.TryAdd(a.OrderId,e.Owner));
                }
                else Require(orderOwners[a.OrderId]==e.Owner && prev?.OrderId==a.OrderId);
                if(a.Fill is { } f) { b!.Observe(e.Owner,i,f,matches);fills++; }
                at.Add(e);
            }
            OwnerWork? open=null;
            if(old.Working is { } working)
            {
                open=new(orderOwners[working.OrderId],working.OrderId,working.Side,working.Outstanding,working.CancelPending);
                var a=c[5].EnumerateArray().ToArray();
                Require(a.Length==5 && a[0].GetString()==open.Owner && a[1].GetString()==open.OrderId &&
                    a[2].GetString()==open.Side && Number(a[3])==open.Leaves && a[4].GetBoolean()==open.CancelPending);
            }
            else Require(c[5].ValueKind==JsonValueKind.Null);
            var states=OwnerKeys.Select(key=>books[key].Read(key,bid)).ToArray();
            var supplied=c[6].EnumerateArray().ToArray();
            Require(supplied.Length==states.Length && states.Sum(x=>x.HeldUnits)==old.Held);
            foreach(var (s,a) in states.Zip(supplied))
                Require(a.EnumerateArray().Select(Number).SequenceEqual(new long?[]{s.HeldUnits,s.NetCashMovementCents,
                    s.OpenBasisCents,s.PaidFeesCents,s.RealizedNetCents,s.UnrealizedCents,s.TotalCents}));
            verified[i]=new(i,old.ElapsedMs,old.RawQuoteSha256,old.QuoteStatus,bid,age,open,states,at.ToArray());
        }
        Require(j==w.NativeActions && fills==w.NativeFills && matches.Count==w.Allocations.Length &&
            verified[^1].Working is null && verified[^1].Owners.All(o=>o.HeldUnits==0));
        foreach(var (m,a) in matches.Zip(w.Allocations))
            Require(a.Length==6 && Number(a[0])==m.Cut && a[1].GetString()==m.Owner && a[2].GetString()==m.EntryFillId &&
                a[3].GetString()==m.ExitFillId && Number(a[4])==m.Units && Number(a[5])==m.NetRealizedCents);
        return new(w.RunId,verified);
    }

    private object DescribeOwners(string path,int? cut)
    {
        var owners=ReadOwners(path);
        if(cut is int i)
        {
            Require(i>=0 && i<owners.Cuts.Length);
            return new {schemaVersion=1,kind="paperHourOwnerCut",syntheticOnly=true,owners.RunId,symbol=report.Symbol,
                quoteUnits="syntheticQuoteUnits",accountWideCapUnits=report.Cap,sharedWorkingOrderSlots=1,cut=owners.Cuts[i]};
        }
        var last=owners.Cuts[^1];
        return new {schemaVersion=1,kind="paperHourOwnersValidated",syntheticOnly=true,owners.RunId,symbol=report.Symbol,
            legacyHourSha256=ReportSha,ownersSha256=OwnerReportSha,quoteUnits="syntheticQuoteUnits",
            durationMs=report.DurationMs,cuts=owners.Cuts.Length,report.NativeActions,report.NativeFills,
            accountWideCapUnits=report.Cap,sharedWorkingOrderSlots=1,actualElapsedPlaybackMeasured=false,
            terminalRealizedCents=last.Owners.Sum(o=>o.RealizedNetCents),terminalFeesCents=last.Owners.Sum(o=>o.PaidFeesCents),
            terminal=last.Owners.Select(t=>new {t.Key,t.RealizedNetCents,t.PaidFeesCents})};
    }
}
