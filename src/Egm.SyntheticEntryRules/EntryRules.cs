namespace Egm.SyntheticEntryRules;

internal sealed record MarketKey(string Venue,string Instrument,string QuoteSource,string Epoch,string Currency);
internal sealed record OwnerKey(string Account,string Book,string Owner,string Source);
internal sealed record EvidenceClock(MarketKey Market,long Event,long Receiver,long UtcOrigin)
{
    internal long EventUtc => checked(UtcOrigin+Event);
    internal long ReceiverUtc => checked(UtcOrigin+Receiver);
}
internal static class ClosedRules
{
    internal static void Need(bool ok) { if(!ok)throw new InvalidDataException("Invalid typed synthetic entry evidence."); }
    internal static bool Id(string? s)=>s is {Length:>=1 and <=64} && s.All(c=>char.IsAsciiLetterOrDigit(c) || c=='-');
    internal static void Match(MarketKey key,EvidenceClock clock)
    {
        Need(clock.Market==key && clock.Event>0 && clock.Event<=clock.Receiver && clock.UtcOrigin>=0);
    }
}

internal sealed record MembershipFact(MarketKey Market, OwnerKey Owner, string ReceiptId, string Revision, string State,
    long Start,long End,long Published,long Received,string? Supersedes);
internal sealed class MembershipTape
{
    private readonly MembershipFact[] rows;
    private readonly MarketKey market;
    private MembershipTape(MarketKey market,MembershipFact[] rows){this.market=market;this.rows=rows;}
    internal static MembershipTape Bind(MarketKey market,OwnerKey owner,IEnumerable<MembershipFact> facts)
    {
        var entries=facts.ToArray();
        ClosedRules.Need(entries.Length is >=1 and <=16);
        var receipts=new HashSet<string>(StringComparer.Ordinal);
        var revisions=new HashSet<string>(StringComparer.Ordinal);
        for(int i=0;i<entries.Length;++i)
        {
            var e=entries[i];
            ClosedRules.Need(e.Market==market && e.Owner==owner && e.State is "approved" or "retired" &&
                ClosedRules.Id(e.ReceiptId) && ClosedRules.Id(e.Revision) && receipts.Add(e.ReceiptId) && revisions.Add(e.Revision) &&
                e.Start>=0 && e.End>e.Start && e.Published>0 && e.Published<=e.Received);
            if(i==0) ClosedRules.Need(e.Start==0 && e.State=="approved" && e.Supersedes is null);
            else
            {
                var prior=entries[i-1];
                ClosedRules.Need(e.Supersedes==prior.Revision && prior.End<=e.Start && prior.Received<e.Received);
            }
        }
        return new(market,entries);
    }
    internal MembershipFact? At(EvidenceClock clock)
    {
        ClosedRules.Match(market,clock);
        return rows.SingleOrDefault(e=>e.Received<clock.Receiver && e.Start<=clock.Event && clock.Event<e.End);
    }
}

internal sealed record CivilOffset(MarketKey Market,string Source,string SegmentId,long From,long Until,int Minutes);
internal sealed record CivilStamp(long UnspecifiedLocalTicks,int? Fold,int? OffsetMinutes);
internal sealed record CivilCandidate(int Fold,int OffsetMinutes,string SegmentId,long Utc);
internal sealed record CivilEndpoint(string Status,CivilCandidate[] Candidates,long? SelectedUtc);
internal sealed record CivilBounds(long Open,long Cutoff,long End);
internal sealed record ResolvedCivilWindow(CivilEndpoint Open,CivilEndpoint Cutoff,CivilEndpoint End,CivilBounds? Bounds);
internal sealed class CivilRules
{
    private readonly MarketKey market;
    private readonly CivilOffset[] offsets;
    private CivilRules(MarketKey market,CivilOffset[] offsets){this.market=market;this.offsets=offsets;}
    internal static CivilRules Bind(MarketKey market,string offsetSource,IEnumerable<CivilOffset> windows)
    {
        var rows=windows.ToArray();
        ClosedRules.Need(rows.Length is >=1 and <=2);
        var ids=new HashSet<string>(StringComparer.Ordinal);
        for(int i=0;i<rows.Length;++i)
        {
            var x=rows[i];
            ClosedRules.Need(x.Market==market && x.Source==offsetSource && ClosedRules.Id(x.SegmentId) && ids.Add(x.SegmentId) &&
                x.From>0 && x.From<x.Until && x.Minutes is >=-840 and <=840 && (i==0 || rows[i-1].Until==x.From));
        }
        return new(market,rows);
    }
    private static long Offset(int minutes)=>checked(minutes*TimeSpan.TicksPerMinute);
    private CivilEndpoint Resolve(CivilStamp s)
    {
        ClosedRules.Need(s.UnspecifiedLocalTicks>0 && s.Fold is null or 0 or 1 &&
            (s.OffsetMinutes is null || s.OffsetMinutes is >=-840 and <=840));
        long local=s.UnspecifiedLocalTicks;
        var possible=offsets.Select(x=>(Rule:x,Utc:checked(local-Offset(x.Minutes))))
            .Where(x=>x.Rule.From<=x.Utc && x.Utc<x.Rule.Until).OrderBy(x=>x.Utc).ToArray();
        ClosedRules.Need(possible.Select(x=>x.Utc).Distinct().Count()==possible.Length);
        var choices=possible.Select((x,i)=>new CivilCandidate(i,x.Rule.Minutes,x.Rule.SegmentId,x.Utc)).ToArray();
        if(choices.Length==0)
        {
            bool gap=false;
            for(int i=1;i<offsets.Length;++i)
            {
                var before=offsets[i-1];var after=offsets[i];
                long from=checked(before.Until+Offset(before.Minutes)),until=checked(after.From+Offset(after.Minutes));
                if(before.Until==after.From && before.Minutes<after.Minutes && from<=local && local<until)gap=true;
            }
            return new(gap?"provenCivilClockGap":"outsidePinnedCoverage",choices,null);
        }
        if(choices.Length>1 && s.Fold is null && s.OffsetMinutes is null)return new("foldOrOffsetRequired",choices,null);
        var match=choices.Where(x=>(s.Fold is null || x.Fold==s.Fold) &&
            (s.OffsetMinutes is null || x.OffsetMinutes==s.OffsetMinutes)).ToArray();
        return match.Length==1?new("resolved",choices,match[0].Utc):new("offsetFoldDisagreement",choices,null);
    }
    internal ResolvedCivilWindow Normalize(CivilStamp open,CivilStamp cutoff,CivilStamp end)
    {
        var a=Resolve(open);var b=Resolve(cutoff);var c=Resolve(end);
        CivilBounds? result=a.SelectedUtc is long x && b.SelectedUtc is long y && c.SelectedUtc is long z?new(x,y,z):null;
        ClosedRules.Need(result is null || result.Open<result.Cutoff && result.Cutoff<result.End);
        return new(a,b,c,result);
    }
    internal string Admit(ResolvedCivilWindow window,long? observerReceipt,EvidenceClock at)
    {
        ClosedRules.Match(market,at);
        if(observerReceipt is not long r || r>=at.Receiver)return "calendarNotObserved";
        if(window.Bounds is not { } b)return "calendarUnresolved";
        if(at.EventUtc<b.Open || at.EventUtc>=b.Cutoff)return "sourceOutsideSession";
        if(at.ReceiverUtc<b.Open || at.ReceiverUtc>=b.Cutoff)return "receiptOutsideSession";
        return "admitted";
    }
}

internal sealed record TradePayload(string TradeId,int Revision,string Observation,long Event,long Published,int Quantity,int? PriceCents);
internal sealed record PrintObservation(MarketKey Market,string Source,int Ordinal,long Received,TradePayload Payload);
internal sealed record KnownTrade(TradePayload Payload,int FirstOrdinal,long FirstReceipt);
internal sealed record CoverageFact(MarketKey Market,string Source,int Ordinal,string Id,long FromOpen,long ThroughInclusive,
    long Published,long Received,string Kind);
internal sealed record PrintLiquidity(long Lower,long Upper,int? Count,int? Lots,CoverageFact? Coverage,KnownTrade[]? Versions);
internal sealed class TradeTape
{
    private readonly MarketKey market;
    private readonly KnownTrade[] versions;
    private readonly CoverageFact[] certificates;
    private TradeTape(MarketKey market,KnownTrade[] versions,CoverageFact[] certificates)
    {this.market=market;this.versions=versions;this.certificates=certificates;}
    internal static TradeTape Bind(MarketKey market,string printSource,string coverageSource,PrintObservation[] physical,
        CoverageFact[] certificates,long maxReceipt)
    {
        ClosedRules.Need(printSource!=coverageSource && physical.Length is >=1 and <=16 && certificates.Length is >=1 and <=16);
        // Reject every foreign observation in this tape before constructing any market-bound selector.
        ClosedRules.Need(physical.All(x=>x.Market==market && x.Source==printSource) &&
            certificates.All(c=>c.Market==market && c.Source==coverageSource));
        var logical=new Dictionary<(string Id,int Revision),KnownTrade>();
        var head=new Dictionary<string,KnownTrade>(StringComparer.Ordinal);
        long last=0;
        for(int i=0;i<physical.Length;++i)
        {
            var row=physical[i];var x=row.Payload;
            ClosedRules.Need(row.Ordinal==i+1 && row.Received>last && row.Received<=maxReceipt && x.Event>0 &&
                x.Event<=x.Published && x.Published<=row.Received && ClosedRules.Id(x.TradeId) && x.Revision is >=1 and <=16);
            last=row.Received;
            var key=(x.TradeId,x.Revision);
            if(logical.TryGetValue(key,out var duplicate))
            {
                ClosedRules.Need(duplicate.Payload==x);
                continue;
            }
            bool positive=x.Quantity is >=1 and <=1000 && x.PriceCents is >=1 and <=100_000;
            if(head.TryGetValue(x.TradeId,out var old))
                ClosedRules.Need(old.Payload.Observation!="bust" && x.Revision==old.Payload.Revision+1 &&
                    x.Event==old.Payload.Event && x.Published>old.Payload.Published &&
                    (x.Observation=="correct" && positive || x.Observation=="bust" && x.Quantity==0 && x.PriceCents is null));
            else ClosedRules.Need(x.Observation=="new" && x.Revision==1 && positive);
            var item=new KnownTrade(x,row.Ordinal,row.Received);
            logical.Add(key,item);head[x.TradeId]=item;
        }
        var ids=new HashSet<string>(StringComparer.Ordinal);
        last=0;
        for(int i=0;i<certificates.Length;++i)
        {
            var c=certificates[i];
            ClosedRules.Need(c.Ordinal==i+1 && ClosedRules.Id(c.Id) && ids.Add(c.Id) &&
                c.Kind=="completeOriginalPrintEventMembership" && c.FromOpen>=0 && c.FromOpen<c.ThroughInclusive &&
                c.ThroughInclusive<=c.Published && c.Published<=c.Received && c.Received>last && c.Received<=maxReceipt);
            last=c.Received;
            ClosedRules.Need(logical.Values.Where(v=>v.Payload.Revision==1 && c.FromOpen<v.Payload.Event &&
                v.Payload.Event<=c.ThroughInclusive).All(v=>v.FirstReceipt<=c.Received));
        }
        return new(market,logical.Values.ToArray(),certificates.ToArray());
    }
    internal PrintLiquidity Observe(EvidenceClock at,long window)
    {
        ClosedRules.Match(market,at);ClosedRules.Need(window>0 && at.Event>window);
        long lower=checked(at.Event-window);
        var proof=certificates.LastOrDefault(c=>c.Received<at.Receiver && c.FromOpen<=lower && c.ThroughInclusive>=at.Event);
        if(proof is null)return new(lower,at.Event,null,null,null,null);
        var active=versions.Where(x=>x.FirstReceipt<at.Receiver && lower<x.Payload.Event && x.Payload.Event<=at.Event)
            .GroupBy(x=>x.Payload.TradeId,StringComparer.Ordinal).Select(g=>g.OrderByDescending(x=>x.Payload.Revision).First())
            .Where(x=>x.Payload.Observation!="bust").OrderBy(x=>x.Payload.Event).ThenBy(x=>x.Payload.TradeId,StringComparer.Ordinal).ToArray();
        return new(lower,at.Event,active.Length,active.Sum(x=>x.Payload.Quantity),proof,active);
    }
    internal static string Eligibility(int? count,int? lots,int minCount,int minLots)
    {
        if(count is null || lots is null)return "coverageUnavailable";
        if(count<minCount && lots<minLots)return "insufficientCountAndVolume";
        if(count<minCount)return "insufficientCount";
        if(lots<minLots)return "insufficientVolume";
        return "eligible";
    }
}
