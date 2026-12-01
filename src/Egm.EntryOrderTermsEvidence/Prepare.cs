using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.EntryOrderTermsEvidence;

internal static partial class Study
{
    private const string Domain="egm-synthetic-entry-order-terms-v1", ContractId="term-handoff-c1", Version="grid-terms-c1";
    private const string Refusal="Invalid sealed synthetic entry order-terms handoff evidence.";
    private const string Origin="2035-06-11T12:00:00.0000000Z";
    private const string UtcFormat="yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'", LocalFormat="yyyy-MM-dd'T'HH:mm:ss.fffffff";
    private const int Count=10, Age=250, MaxPotential=18, InitialCash=2500, MinCount=2, MinLots=5;
    private const long Lookback=1_000_000, LastReceipt=11_000_000, MembershipHorizon=20_000_000;
    private static readonly long OriginTicks=Utc(Origin);
    private static readonly MarketIdentity Market=new("SYNTH-TERM-HANDOFF","VENUE-TERM-HANDOFF","synthetic-term-quotes","entry-order-terms-v1","fictionalCents");
    private static readonly OwnerIdentity Owner=new("fixture-term-account","term-paper-book","synthetic-term-owner","synthetic-term-roster");
    private static readonly Sources Source=new("synthetic-term-offsets","synthetic-term-calendar","synthetic-term-prints","synthetic-term-print-coverage");
    private static readonly JsonSerializerOptions Wire=new(QuoteReplayReader.Json)
    {
        MaxDepth=12, PropertyNameCaseInsensitive=false, UnmappedMemberHandling=JsonUnmappedMemberHandling.Disallow,
        AllowDuplicateProperties=false, RespectRequiredConstructorParameters=true, RespectNullableAnnotations=true
    };
    private static readonly JsonDocumentOptions Document=new(){MaxDepth=12,AllowDuplicateProperties=false};
    private static readonly Regex Price=new(@"\A(?:0|[1-9][0-9]{0,3})\.[0-9]{2}\z",RegexOptions.CultureInvariant);
    private static readonly Dictionary<string,Enrollment> Pins=new(StringComparer.Ordinal)
    {
        ["no-overlap"]=new("ea29a6060818bc69a88d4c294df4d67189fd2570efd515adfdf4efef623fe83a","calendar","membership","prints/high","coverage/short"),
        ["overlap-high"]=new("fdc654b883fe77e5e8d60ad830880912f92863e8abc767f60da4ff00968f4c22","calendar","membership","prints/high","coverage/covered"),
        ["overlap-low"]=new("18162fc8ad390877e58bfd9bbf51398b1f050117a2c67de23b5f842bab9d3f0f","calendar","membership","prints/low","coverage/covered"),
        ["veto-membership"]=new("e59983fee8a8663dd5c2d692045ea7763e32b85da37f01c4827b947fadc12072","calendar","membership/c4-retired","prints/high","coverage/covered"),
        ["veto-civil"]=new("f709eb39498d79d40215cfc7de843263cb0428120625af204e4352c5364bb4eb","calendar/c4-receipt-cutoff","membership","prints/high","coverage/covered"),
        ["veto-print"]=new("f3d95e0c7930effa8994cd2d06802fbb778bc250497d63d47a4a7144a41b18fd","calendar","membership","prints/c4-low-volume","coverage/covered"),
    };
    private sealed record MarketIdentity(string Instrument,string Venue,string QuoteSource,string MarketEpoch,string Currency);
    private sealed record OwnerIdentity(string Account,string Book,[property:JsonPropertyName("owner")] string Identity,string MembershipSource);
    private sealed record Sources(string Offsets,string Calendar,string Prints,string Coverage);
    private sealed record Grid(int PriceTickCents,int QuantityStep,int MinOrderValueCents,int NativePotentialCapUnits,int FixedOpeningOrderCashCeilingCents,int Multiplier);
    private sealed record PrintRules(long OriginalLookbackTicks,int MinDistinctPrints,int MinLots);
    private sealed record Contract(int SchemaVersion,string Domain,MarketIdentity Market,OwnerIdentity Owner,Sources Sources,string ContractId,
        string ContractVersion,string OriginAtUtc,int PhysicalCuts,int MaxQuoteAgeMs,int OpeningHeld,string? OpeningWorkingOrder,
        int FictionalOpeningPrincipalCents,Grid OrderGrid,PrintRules PrintRules,bool SyntheticOnly,bool ExecutionAuthority);
    private sealed record Enrollment(string Pin,string Calendar,string Member,string Prints,string Coverage);
    private sealed record PlanRole(string Role,int Bytes,string Sha256);
    private sealed record Plan(int SchemaVersion,string Domain,MarketIdentity Market,string Profile,OwnerIdentity Owner,string ContractId,
        string ContractVersion,int FirstCut,int LastCut,PlanRole[] Roles);
    private sealed record OffsetRole(int SchemaVersion,string Domain,MarketIdentity Market,string EvidenceSource,
        string CoverageId,string SyntheticZone,OffsetWire[] Segments);
    private sealed record OffsetWire(string Id,string UtcFromInclusive,string UtcUntilExclusive,int OffsetMinutes);
    private sealed record Stamp(string Local,int? Fold,int? OffsetMinutes);
    private sealed record CalendarRole(int SchemaVersion,string Domain,MarketIdentity Market,string EvidenceSource,string CalendarId,
        string CoverageId,string SyntheticZone,string ReceiptId,long SourcePublishedOffsetTicks,long ObservedReceiptOffsetTicks,
        Stamp Open,Stamp EntryCutoff,Stamp SessionEnd);
    private sealed record MemberRole(int SchemaVersion,string Domain,MarketIdentity Market,OwnerIdentity Owner,int PhysicalOrdinal,
        string RevisionId,string ReceiptId,string State,long EffectiveFromEventTicks,long EffectiveUntilEventTicksExclusive,
        long SourcePublishedOffsetTicks,long ObservedReceiptOffsetTicks,string? SupersedesRevisionId);
    private sealed record TradeRole(int SchemaVersion,string Domain,MarketIdentity Market,string EvidenceSource,int PhysicalOrdinal,
        long ObservedReceiptOffsetTicks,TradeWire Payload);
    private sealed record TradeWire(string TradeId,int Revision,string Observation,long OriginalEventOffsetTicks,
        long VersionSourceOffsetTicks,int Quantity,int? PriceCents);
    private sealed record CoverageRole(int SchemaVersion,string Domain,MarketIdentity Market,string EvidenceSource,int PhysicalOrdinal,string ReceiptId,
        long FromSourceEventOpenTicks,long ThroughSourceEventInclusiveTicks,long SourcePublishedOffsetTicks,long ObservedReceiptOffsetTicks,string CoverageKind);
    private sealed record RawFrontier(int SchemaVersion,string Domain,MarketIdentity Market,int PhysicalCut,long DecisionReceiptOffsetTicks,
        string RawQuoteLfSha256,JsonElement? Action,bool Terminal);
    private sealed record OrderVersion(string OrderId,int Generation);
    private abstract record Intent(string Kind);
    private sealed record Proposal(string Kind,OwnerIdentity Owner,string ContractId,string ContractVersion,string IntentId,
        string NativeId,OrderVersion OrderVersion,string Side,int Units,int ImmutableLimitCents):Intent(Kind);
    private sealed record Offer(string Kind,OwnerIdentity Owner,string ContractId,string ContractVersion,string OriginIntentId,string NativeId,
        OrderVersion OrderVersion,string Side,int Units,int QuotePhysicalLine,string RawQuoteLfSha256):Intent(Kind);
    private sealed record Replay(string Kind,int OriginalPhysicalCut,Proposal Original):Intent(Kind);
    private sealed record Quote(int Cut,QuoteAudit Audit,EvidenceClock Clock,int Bid,int Ask,string Pin);
    private sealed record Cut(Quote Quote,Intent? Intent);
    private sealed record Input(Cut[] Cuts,string[] Quotes,string QuotePin,MembershipTape Membership,CivilRules Civil,
        CalendarRole Calendar,ResolvedCivilWindow Window,TradeTape Trade,SyntheticBuyGrid Grid);
    private static InvalidDataException Bad()=>new(Refusal);
    private static void Need([System.Diagnostics.CodeAnalysis.DoesNotReturnIf(false)] bool ok){if(!ok)throw Bad();}
    private static MarketKey Key(MarketIdentity m)=>new(m.Venue,m.Instrument,m.QuoteSource,m.MarketEpoch,m.Currency);
    private static OwnerKey ToOwner(OwnerIdentity o)=>new(o.Account,o.Book,o.Identity,o.MembershipSource);
    private static bool Id(string? s)=>ClosedRules.Id(s);
    private static long Utc(string? s)
    {
        if(s is not {Length:28} || !DateTimeOffset.TryParseExact(s,UtcFormat,CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal,out var d))throw Bad();
        return d.UtcTicks;
    }
    private static CivilStamp Decode(Stamp stamp)
    {
        string text=stamp.Local;
        if(text.Length!=27 || !text.StartsWith("2035-06-11T",StringComparison.Ordinal) ||
            !DateTime.TryParseExact(text,LocalFormat,CultureInfo.InvariantCulture,DateTimeStyles.None,out var d) ||
            d.Kind!=DateTimeKind.Unspecified)throw Bad();
        return new(d.Ticks,stamp.Fold,stamp.OffsetMinutes);
    }
    private static int Cents(decimal p)
    {
        decimal c=p*100;
        Need(c is >0 and <=100_000 && decimal.Truncate(c)==c);
        return checked((int)c);
    }
    private static T From<T>(string line) where T:class=>JsonSerializer.Deserialize<T>(line,Wire)??throw Bad();
    private static T From<T>(JsonElement v) where T:class=>v.Deserialize<T>(Wire)??throw Bad();
    private static string[] Lines(byte[] raw,int min,int max,int lineSize)
    {
        Need(raw.Length>1 && raw[^1]==10 && raw.All(c=>c is (>=32 and <=126) or 10));
        var lines=Encoding.ASCII.GetString(raw)[..^1].Split('\n');
        Need(lines.Length>=min && lines.Length<=max && lines.All(s=>s.Length>0 && s.Length<=lineSize));
        return lines;
    }
    private static Quote[] ReadQuotes(string[] rows)
    {
        for(int i=0;i<rows.Length;++i)
        {
            using var d=JsonDocument.Parse(rows[i],Document);
            var q=d.RootElement;
            Need(q.EnumerateObject().Select(p=>p.Name).SequenceEqual(new[]{"schemaVersion","source","instrument","sequence","kind",
                "eventAtUtc","receivedAtUtc","bid","ask","marketStatus"},StringComparer.Ordinal) &&
                q.GetProperty("schemaVersion").GetInt32()==1 && q.GetProperty("kind").GetString()==(i==0?"snapshot":"update") &&
                q.GetProperty("marketStatus").GetString()==(i==Count-1?"closed":"open") &&
                Price.IsMatch(q.GetProperty("bid").GetRawText()) && Price.IsMatch(q.GetProperty("ask").GetRawText()));
            _=Utc(q.GetProperty("eventAtUtc").GetString());_=Utc(q.GetProperty("receivedAtUtc").GetString());
        }
        return new QuoteReplayReader(Age).Read(rows).Select((a,i)=>
        {
            var q=a.Quote;int bid=Cents(q.Bid),ask=Cents(q.Ask);
            long e=q.EventAtUtc.UtcTicks-OriginTicks,r=q.ReceivedAtUtc.UtcTicks-OriginTicks;
            bool end=i==Count-1;
            Need(a.Line==i+1 && a.EntryDataReady!=end &&
                a.Result==(end?QuoteResult.MarketClosed:QuoteResult.Ready) && q.Sequence==i+1 &&
                q.Instrument==Market.Instrument && q.Source==Market.QuoteSource && bid<ask && r==(i+1)*1_100_000L &&
                e>Lookback && e<=r && r-e<=Age*TimeSpan.TicksPerMillisecond);
            return new Quote(i+1,a,new(Key(Market),e,r,OriginTicks),bid,ask,
                PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(rows[i]+"\n")));
        }).ToArray();
    }
    private static SyntheticBuyGrid Policy(string row)
    {
        var p=From<Contract>(row);
        Need(p is {SchemaVersion:1,Domain:Domain+"/contract",ContractId:ContractId,ContractVersion:Version,OriginAtUtc:Origin,
            PhysicalCuts:Count,MaxQuoteAgeMs:Age,OpeningHeld:0,OpeningWorkingOrder:null,FictionalOpeningPrincipalCents:InitialCash,
            SyntheticOnly:true,ExecutionAuthority:false} && p.Market==Market && p.Owner==Owner && p.Sources==Source &&
            p.PrintRules==new PrintRules(Lookback,MinCount,MinLots) &&
            p.OrderGrid==new Grid(5,3,945,MaxPotential,InitialCash,1));
        var t=p.OrderGrid;
        return new(t.PriceTickCents,t.QuantityStep,t.MinOrderValueCents,t.NativePotentialCapUnits,t.FixedOpeningOrderCashCeilingCents,t.Multiplier);
    }
    private static Input Prepare(string[] args,bool requireEnrollment)
    {
        Need(args.Length==18 && Enumerable.Range(0,9).All(i=>PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths=Enumerable.Range(0,9).Select(i=>args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count()==9 && paths.All(x=>Path.IsPathFullyQualified(x) &&
            Path.GetFullPath(x)==x && !x.Contains("//",StringComparison.Ordinal)));
        if(requireEnrollment)Need(Pins.Values.Any(x=>x.Pin==args[17]));
        byte[] Read(int i,int max,string role)=>PinnedSyntheticInput.Read(paths[i],max,args[2*i+1],role);
        var plan=From<Plan>(Lines(Read(8,2100,"plan"),1,1,2100)[0]);
        Need(plan is {SchemaVersion:1,Domain:Domain+"/plan",ContractId:ContractId,ContractVersion:Version,FirstCut:1,LastCut:Count} &&
            plan.Market==Market && plan.Owner==Owner && plan.Roles.Length==8);
        if(!Pins.TryGetValue(plan.Profile,out var enrollment) || requireEnrollment && enrollment.Pin!=args[17])throw Bad();
        string[] roles=["contract","quotes","offsets",enrollment.Calendar,enrollment.Member,enrollment.Prints,enrollment.Coverage,"frontiers"];
        int[] max=[2100,3000,2100,2100,3000,6500,4000,9500];
        var raw=new byte[8][];
        for(int i=0;i<8;++i)
        {
            var role=plan.Roles[i];
            Need(role is not null && role.Role==roles[i] && role.Sha256==args[2*i+1] && role.Bytes>0 && role.Bytes<=max[i]);
            raw[i]=Read(i,max[i],roles[i]);Need(raw[i].Length==role.Bytes);
        }
        var grid=Policy(Lines(raw[0],1,1,2100)[0]);
        var market=Key(Market);
        var offsets=From<OffsetRole>(Lines(raw[2],1,1,2100)[0]);
        Need(offsets is {SchemaVersion:1,Domain:Domain+"/offset-coverage",CoverageId:"TERM-SIM-Q2",SyntheticZone:"Term-Synthetic-Civil"} &&
            offsets.Market==Market && offsets.EvidenceSource==Source.Offsets && offsets.Segments.Length==1 && offsets.Segments[0] is not null);
        var civil=CivilRules.Bind(market,Source.Offsets,offsets.Segments.Select(s=>
            new CivilOffset(market,offsets.EvidenceSource,s.Id,Utc(s.UtcFromInclusive),Utc(s.UtcUntilExclusive),s.OffsetMinutes)));
        var cal=From<CalendarRole>(Lines(raw[3],1,1,2100)[0]);
        Need(cal is {SchemaVersion:1,Domain:Domain+"/calendar-observation",CalendarId:"TERM-SIM-WINDOW"} &&
            cal.Market==Market && cal.EvidenceSource==Source.Calendar && cal.CoverageId==offsets.CoverageId &&
            cal.SyntheticZone==offsets.SyntheticZone && Id(cal.ReceiptId) && cal.SourcePublishedOffsetTicks>0 &&
            cal.SourcePublishedOffsetTicks<=cal.ObservedReceiptOffsetTicks && cal.ObservedReceiptOffsetTicks<=LastReceipt);
        var window=civil.Normalize(Decode(cal.Open),Decode(cal.EntryCutoff),Decode(cal.SessionEnd));
        var members=Lines(raw[4],1,3,1000).Select((line,i)=>
        {
            var m=From<MemberRole>(line);
            Need(m is {SchemaVersion:1,Domain:Domain+"/membership-observation"} && m.PhysicalOrdinal==i+1 &&
                m.Market==Market && m.Owner==Owner && m.ObservedReceiptOffsetTicks<=LastReceipt &&
                m.EffectiveUntilEventTicksExclusive<=MembershipHorizon);
            return new MembershipFact(market,ToOwner(m.Owner),m.ReceiptId,m.RevisionId,m.State,
                m.EffectiveFromEventTicks,m.EffectiveUntilEventTicksExclusive,m.SourcePublishedOffsetTicks,
                m.ObservedReceiptOffsetTicks,m.SupersedesRevisionId);
        });
        var membership=MembershipTape.Bind(market,ToOwner(Owner),members);
        var prints=Lines(raw[5],10,10,1000).Select(line=>
        {
            var v=From<TradeRole>(line);var t=v.Payload;
            Need(v is {SchemaVersion:1,Domain:Domain+"/print-observation"} && v.Market==Market && v.EvidenceSource==Source.Prints);
            return new PrintObservation(market,v.EvidenceSource,v.PhysicalOrdinal,v.ObservedReceiptOffsetTicks,
                new(t.TradeId,t.Revision,t.Observation,t.OriginalEventOffsetTicks,t.VersionSourceOffsetTicks,t.Quantity,t.PriceCents));
        }).ToArray();
        var coverage=Lines(raw[6],5,5,1000).Select(line=>
        {
            var v=From<CoverageRole>(line);
            Need(v is {SchemaVersion:1,Domain:Domain+"/print-coverage"} && v.Market==Market && v.EvidenceSource==Source.Coverage);
            return new CoverageFact(market,v.EvidenceSource,v.PhysicalOrdinal,v.ReceiptId,v.FromSourceEventOpenTicks,
                v.ThroughSourceEventInclusiveTicks,v.SourcePublishedOffsetTicks,v.ObservedReceiptOffsetTicks,v.CoverageKind);
        }).ToArray();
        var trade=TradeTape.Bind(market,Source.Prints,Source.Coverage,prints,coverage,LastReceipt);
        var lines=Lines(raw[1],Count,Count,500);
        var quotes=ReadQuotes(lines);Need(quotes.Length==Count);
        var actions=Lines(raw[7],Count,Count,1800);
        var cuts=new Cut[Count];
        var history=new Dictionary<string,(Proposal Proposal,int Cut)>(StringComparer.Ordinal);
        var nativeIds=new HashSet<string>(StringComparer.Ordinal);
        var orders=new HashSet<string>(StringComparer.Ordinal);
        for(int i=0;i<Count;++i)
        {
            var cut=From<RawFrontier>(actions[i]);var q=quotes[i];
            Need(cut is {SchemaVersion:1,Domain:Domain+"/native-frontier"} && cut.Market==Market &&
                cut.PhysicalCut==q.Cut && cut.DecisionReceiptOffsetTicks==q.Clock.Receiver && cut.RawQuoteLfSha256==q.Pin &&
                cut.Terminal==(q.Cut==Count) && (!cut.Terminal || cut.Action is null));
            Intent? next=null;
            if(cut.Action is JsonElement a)
            {
                Need(q.Audit.EntryDataReady);
                switch(a.GetProperty("kind").GetString())
                {
                    case "buyProposal":
                        var pp=From<Proposal>(a);
                        CheckProposal(pp);
                        Need(nativeIds.Add(pp.NativeId) && orders.Add(pp.OrderVersion.OrderId) && history.TryAdd(pp.IntentId,(pp,q.Cut)));
                        next=pp; break;
                    case "linkedFullFillOffer":
                        var f=From<Offer>(a);
                        Need(f.Owner==Owner && f.ContractId==ContractId && f.ContractVersion==Version && f.Side=="buy" &&
                            Id(f.OriginIntentId) && Id(f.NativeId) && nativeIds.Add(f.NativeId) &&
                            f.QuotePhysicalLine==q.Cut && f.RawQuoteLfSha256==q.Pin);
                        if(!history.TryGetValue(f.OriginIntentId,out var was))throw Bad();
                        Need(was.Cut<q.Cut && was.Proposal.OrderVersion==f.OrderVersion && was.Proposal.Units==f.Units);
                        next=f;break;
                    case "exactDeniedReplay":
                        var retry=From<Replay>(a);
                        CheckProposal(retry.Original);
                        Need(history.TryGetValue(retry.Original.IntentId,out var known) && known.Cut==retry.OriginalPhysicalCut &&
                            known.Cut<q.Cut && known.Proposal==retry.Original);
                        next=retry;break;
                    default:throw Bad();
                }
            }
            cuts[i]=new(q,next);
        }
        Need(cuts[0].Intent is null && cuts[^1].Intent is null);
        return new(cuts,lines,args[3],membership,civil,cal,window,trade,grid);
    }

    private static void CheckProposal(Proposal p)=>Need(p.Kind=="buyProposal" && p.Owner==Owner && p.ContractId==ContractId &&
        p.ContractVersion==Version && p.Side=="buy" && Id(p.IntentId) && Id(p.NativeId) &&
        p.OrderVersion is {Generation:1} && Id(p.OrderVersion.OrderId) &&
        p.Units is >=1 and <=MaxPotential && p.ImmutableLimitCents is >=1 and <=InitialCash);
}
