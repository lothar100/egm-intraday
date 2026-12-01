using static System.TimeSpan;

namespace Egm.CivilSessionEvidence;

internal static partial class Study
{
    private sealed record Candidate(int Fold,int OffsetMinutes,string SegmentId,string Utc);
    private sealed record Endpoint(string Local,string Status,Candidate[] Candidates,string? SelectedUtc);
    private sealed record Bounds(long Open,long Cutoff,long End);
    private sealed record Window(Endpoint Open,Endpoint EntryCutoff,Endpoint SessionEnd,Bounds? Bounds);

    private static long Offset(int minutes)=>checked(minutes*TicksPerMinute);
    private static Endpoint NormalizeOne(OffsetInterval[] intervals,Stamp stamp)
    {
        long local=Local(stamp.Local);
        // Each independent finite rule is a true half-open UTC interval. Invert the
        // proposed local value separately under each applicable offset, not once on the host.
        var possible=intervals.Select(s=>(Rule:s,Value:checked(local-Offset(s.OffsetMinutes))))
            .Where(x=>x.Rule.From<=x.Value && x.Value<x.Rule.Until).OrderBy(x=>x.Value).ToArray();
        Need(possible.Select(x=>x.Value).Distinct().Count()==possible.Length);
        var aware=possible.Select((x,fold)=>new Candidate(fold,x.Rule.OffsetMinutes,x.Rule.SegmentId,UtcText(x.Value))).ToArray();
        if(aware.Length==0)
        {
            bool gap=false;
            for(int i=1;i<intervals.Length;++i)
            {
                var before=intervals[i-1]; var after=intervals[i];
                long from=checked(before.Until+Offset(before.OffsetMinutes));
                long until=checked(after.From+Offset(after.OffsetMinutes));
                if(before.Until==after.From && before.OffsetMinutes<after.OffsetMinutes && from<=local && local<until)
                    gap=true;
            }
            return new(stamp.Local,gap?"provenCivilClockGap":"outsidePinnedCoverage",aware,null);
        }
        if(aware.Length>1 && stamp.Fold is null && stamp.OffsetMinutes is null)
            return new(stamp.Local,"foldOrOffsetRequired",aware,null);
        var chosen=aware.Where(x=>(stamp.Fold is null || x.Fold==stamp.Fold) &&
            (stamp.OffsetMinutes is null || x.OffsetMinutes==stamp.OffsetMinutes)).ToArray();
        if(chosen.Length!=1)return new(stamp.Local,"offsetFoldDisagreement",aware,null);
        return new(stamp.Local,"resolved",aware,chosen[0].Utc);
    }

    private static Window Normalize(OffsetInterval[] intervals,Calendar c)
    {
        var open=NormalizeOne(intervals,c.Open);
        var cutoff=NormalizeOne(intervals,c.EntryCutoff);
        var end=NormalizeOne(intervals,c.SessionEnd);
        Bounds? bounds=open.SelectedUtc is string a && cutoff.SelectedUtc is string b && end.SelectedUtc is string d
            ?new(Utc(a),Utc(b),Utc(d)):null;
        return new(open,cutoff,end,bounds);
    }
}
