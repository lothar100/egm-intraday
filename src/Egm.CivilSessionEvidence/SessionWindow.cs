using Egm.SyntheticEntryRules;

namespace Egm.CivilSessionEvidence;

internal static partial class Study
{
    private sealed record Candidate(int Fold,int OffsetMinutes,string SegmentId,string Utc);
    private sealed record Endpoint(string Local,string Status,Candidate[] Candidates,string? SelectedUtc);
    private sealed record Bounds(long Open,long Cutoff,long End);
    private sealed record Window(Endpoint Open,Endpoint EntryCutoff,Endpoint SessionEnd,Bounds? Bounds,
        CivilRules Rules,ResolvedCivilWindow Resolved);
    private static MarketKey CivilMarket=>new(Identity.Venue,Identity.Instrument,Identity.QuoteSource,ContractId,Identity.Currency);

    private static Window Normalize(OffsetInterval[] intervals,Calendar c)
    {
        // Prepared calendar/offset roles have already been checked against the exact typed fixture scope.
        var rules=CivilRules.Bind(CivilMarket,Identity.OffsetSource,intervals.Select(s=>
            new CivilOffset(CivilMarket,Identity.OffsetSource,s.SegmentId,s.From,s.Until,s.OffsetMinutes)));
        CivilStamp StampFor(Stamp value)=>new(Local(value.Local),value.Fold,value.OffsetMinutes);
        var result=rules.Normalize(StampFor(c.Open),StampFor(c.EntryCutoff),StampFor(c.SessionEnd));
        Endpoint OldShape(Stamp stamp,CivilEndpoint outcome)=>new(stamp.Local,outcome.Status,outcome.Candidates.Select(x=>
            new Candidate(x.Fold,x.OffsetMinutes,x.SegmentId,UtcText(x.Utc))).ToArray(),
            outcome.SelectedUtc is long utc?UtcText(utc):null);
        return new(OldShape(c.Open,result.Open),OldShape(c.EntryCutoff,result.Cutoff),OldShape(c.SessionEnd,result.End),
            result.Bounds is { } b?new(b.Open,b.Cutoff,b.End):null,rules,result);
    }
}
