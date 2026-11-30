using System.Globalization;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed class StrategyEconomicsProjection
{
    internal const string EvidenceSha="4830908371a0f781c7167cb2d1b7c8a205ee0cd715ad7d5ae4dcf3d02b2a3b3a";
    internal const string Scope="Fixture quote units, not USD or account balances. Net P&L includes a synthetic fee of 0.01 per filled unit on each side; no hypothetical exit fee.";
    internal sealed record BoundCut(int Index,long CutMs,string QuoteSha256,string QuoteResult,(string Key,int Held)[] Holds);
    internal sealed record Mark(string QuoteSha256,long BidCents,DateTimeOffset ReceivedAtUtc,long AgeMs);
    internal sealed record LotMatch(string EntryFillId,string ExitFillId,int Units,long NetRealizedCents);
    internal sealed record Fact(string Key,int HeldUnits,long NetCashMovementCents,long OpenBasisCents,long PaidFeesCents,
        long RealizedNetCents,long? UnrealizedCents,long? TotalCents,LotMatch[] ClosedLots)
    {
        internal string Label => $"P&L {Amount(TotalCents)} · realized {Amount(RealizedNetCents)} · unrealized {Amount(UnrealizedCents)} (synthetic quote units)";
    }
    internal sealed record Cut(int Index,long CutMs,string QuoteSha256,string QuoteResult,Mark? Mark,Fact[] Owners);
    private sealed record FeePolicy(int AmountPerFilledUnitCents,string AppliesTo,bool HypotheticalExitFee);
    private sealed record Document(int SchemaVersion,string Kind,bool SyntheticOnly,bool NativeTerminal,string RunId,string QuoteSha256,
        string PlanSha256,string TimelineSha256,string Instrument,FeePolicy FeePolicy,string Currency,int CentsPerUnit,string Allocation,Cut[] Cuts);

    private readonly Document document;
    private StrategyEconomicsProjection(Document d) => document=d;

    internal static StrategyEconomicsProjection Open(string path,string run,string quote,string plan,DateTimeOffset origin,BoundCut[] expected)
    {
        var raw=OmarchyPalette.ReadStableRegular(path,1<<17);
        Need(SnapshotCodec.Hash(raw)==EvidenceSha);
        var doc=JsonSerializer.Deserialize<Document>(raw,SnapshotCodec.Json) ?? throw new InvalidDataException();
        Need(doc is {SchemaVersion:1, Kind:"sealedSyntheticStrategyEconomics", SyntheticOnly:true, NativeTerminal:true,
            TimelineSha256:StrategyTimelineProjection.EvidenceSha, Instrument:"TEST", Currency:"syntheticQuoteUnits",
            CentsPerUnit:100, Allocation:"chronologicalFifo",
            FeePolicy:{AmountPerFilledUnitCents:1,AppliesTo:"acceptedBuyAndSellFills",HypotheticalExitFee:false}} &&
            doc.RunId==run && doc.QuoteSha256==quote && doc.PlanSha256==plan && doc.Cuts.Length==expected.Length);
        foreach(var (actual,bound) in doc.Cuts.Zip(expected))
        {
            Need(actual.Index==bound.Index && actual.CutMs==bound.CutMs && actual.QuoteSha256==bound.QuoteSha256 &&
                actual.QuoteResult==bound.QuoteResult && actual.Owners.Length==bound.Holds.Length &&
                (actual.Mark is not null)==(actual.QuoteResult=="ready"));
            if(actual.Mark is { } mark)
                Need(mark.QuoteSha256==bound.QuoteSha256 && mark.BidCents>0 && mark.AgeMs is >=0 and <=250 &&
                    mark.ReceivedAtUtc==origin.AddMilliseconds(bound.CutMs));
            foreach(var (fact,held) in actual.Owners.Zip(bound.Holds))
            {
                Need(fact.Key==held.Key && fact.HeldUnits==held.Held && fact.OpenBasisCents>=0 && fact.PaidFeesCents>=0);
                checked
                {
                    Need(fact.NetCashMovementCents+fact.OpenBasisCents==fact.RealizedNetCents);
                    long? u=held.Held==0?0L:actual.Mark is { } m?held.Held*m.BidCents-fact.OpenBasisCents:null;
                    Need(fact.UnrealizedCents==u && fact.TotalCents==fact.RealizedNetCents+u);
                }
            }
        }
        return new(doc);
    }

    internal Cut At(int index)=>document.Cuts[index];
    internal Fact For(string key,int index)=>At(index).Owners.Single(f=>f.Key==key);
    internal string Detail(string key,int index)
    {
        var fact=For(key,index);
        var mark=At(index).Mark;
        string quote=mark is null ? (fact.HeldUnits==0?"No Ready bid at this cut; flat, no mark needed.":"No Ready bid at this cut; open value unavailable.") :
            FormattableString.Invariant($"Native Ready bid {mark.BidCents/100m:F2} at this cut ({mark.AgeMs} ms quote age).");
        return $"{fact.Label}\n{Scope}\nBooked open basis: {Magnitude(fact.OpenBasisCents)} · paid fixture fees: {Magnitude(fact.PaidFeesCents)}\n{quote}";
    }

    private static string Amount(long? cents) => cents is long n
        ? (n/100m).ToString("+0.00;-0.00;0.00",CultureInfo.InvariantCulture) : "unavailable";
    private static string Magnitude(long cents) => (cents/100m).ToString("F2",CultureInfo.InvariantCulture);

    private static void Need(bool yes)
    {
        if(!yes) throw new InvalidDataException("Expected the same-cut verified synthetic economics.");
    }
}
