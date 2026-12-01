using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.CommonEntryEvidence;

internal static partial class Study
{
    private const string Domain="egm-synthetic-common-entry-frontier-v1", Protocol="common-entry-frontier-1";
    private const string ContractPin="4e73d3d3edc6768c21d5b18ed6af847cfa7f174d4fe89e14fb98835d4fdf2605", Origin="2034-11-05T05:29:59.0000000Z";
    private const string Error="Invalid sealed synthetic common-entry frontier evidence.";
    private const string UtcFormat="yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'", LocalFormat="yyyy-MM-dd'T'HH:mm:ss.fffffff";
    private const int Count=11, Age=250, MaxPosition=4, StartPrincipal=1000, MinCount=2, MinLots=5;
    private const long Lookback=10_000_000;
    private static readonly long UtcOrigin=Utc(Origin);
    private static readonly MarketIdentity Market=new("SYNTH-COMMON-ENTRY","VENUE-COMMON-DEMO","synthetic-common-quotes","common-frontier-v1","fictionalCents");
    private static readonly Owner OwnerIdentity=new("fixture-common-account","common-paper-book","synthetic-common-owner","synthetic-common-roster");
    private static readonly Sources Source=new("synthetic-common-calendar","synthetic-common-offsets","synthetic-common-trades","synthetic-common-trade-coverage");
    private static readonly JsonSerializerOptions Json=new(QuoteReplayReader.Json) {MaxDepth=12};
    private static readonly JsonDocumentOptions Wire=new() {MaxDepth=12,AllowDuplicateProperties=false};
    private static readonly Regex Price=new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z",RegexOptions.CultureInvariant);
    private static readonly Dictionary<string,Enrollment> EnrollmentPins=new(StringComparer.Ordinal)
    {
        ["no-overlap"]=new("f633205d1ea492e6931feec684fb9b495b370883804d85858819bd56904c3283","membership/late","prints/high"),
        ["overlap-high-suffix"]=new("e52c9759b3516b9e5fb3f74e636a68abd6405424d76f6fad681416807e6a755d","membership/overlap","prints/high"),
        ["overlap-low-suffix"]=new("a1ef6eb51aefa5561733c3014013dedf4d8bb3e36ecf9ad5a57338f6d82036b8","membership/overlap","prints/low"),
    };

    private sealed record MarketIdentity(string Instrument,string Venue,string QuoteSource,string MarketEpoch,string Currency);
    private sealed record Owner(string Account,string Book,string OwnerName,string MembershipSource);
    private sealed record Sources(string Calendar,string Offsets,string Prints,string Coverage);
    private sealed record Enrollment(string Pin,string Member,string Prints);
    private sealed record Plan(int SchemaVersion,string Domain,string Profile,MarketIdentity Market,string ContractId,
        int FirstPhysicalCut,int LastPhysicalCut,JsonElement[] Roles);
    private sealed record OffsetRole(int SchemaVersion,string Domain,MarketIdentity Market,string EvidenceSource,
        string CoverageId,string SyntheticZone,OffsetWire[] Segments);
    private sealed record OffsetWire(string Id,string UtcFromInclusive,string UtcUntilExclusive,int OffsetMinutes);
    private sealed record Stamp(string Local,int? Fold,int? OffsetMinutes);
    private sealed record CalendarRole(int SchemaVersion,string Domain,MarketIdentity Market,string EvidenceSource,string CalendarId,
        string CoverageId,string SyntheticZone,string ReceiptId,long SourcePublishedOffsetTicks,long ObservedReceiptOffsetTicks,
        Stamp Open,Stamp EntryCutoff,Stamp SessionEnd);
    private sealed record MemberRole(int SchemaVersion,string Domain,MarketIdentity Market,JsonElement Owner,int PhysicalOrdinal,
        string RevisionId,string ReceiptId,string State,long EffectiveFromEventTicks,long EffectiveUntilEventTicksExclusive,
        long SourcePublishedOffsetTicks,long ObservedReceiptOffsetTicks,string? SupersedesRevisionId);
    private sealed record TradeRole(int SchemaVersion,string Domain,MarketIdentity Market,string EvidenceSource,int PhysicalOrdinal,
        long ObservedReceiptOffsetTicks,TradeWire Payload);
    private sealed record TradeWire(string TradeId,int Revision,string Observation,long OriginalEventOffsetTicks,
        long VersionSourceOffsetTicks,int Quantity,int? PriceCents);
    private sealed record CoverageRole(int SchemaVersion,string Domain,MarketIdentity Market,string EvidenceSource,int PhysicalOrdinal,string ReceiptId,
        long FromSourceEventOpenTicks,long ThroughSourceEventInclusiveTicks,long SourcePublishedOffsetTicks,long ObservedReceiptOffsetTicks,string CoverageKind);
    private sealed record RawFrontier(int SchemaVersion,string Domain,MarketIdentity Market,int PhysicalCut,long DecisionReceiptOffsetTicks,
        string RawQuoteLfSha256,JsonElement? Action);
    private abstract record Action(string Kind);
    private sealed record Entry(string Kind,string IntentId,string NativeId,string OrderId,string Side,int Quantity):Action(Kind);
    private sealed record LinkedFill(string Kind,string OriginIntentId,string NativeId,string OrderId,int Quantity):Action(Kind);
    private sealed record Quote(int Cut,QuoteAudit Audit,EvidenceClock Clock,int Bid,int Ask,string Pin);
    private sealed record Cut(Quote Quote,Action? Action);
    private sealed record Input(Cut[] Cuts,string[] Quotes,string QuotePin,MembershipTape Membership,CivilRules Civil,
        CalendarRole Calendar,ResolvedCivilWindow Window,TradeTape Trade);

    private static InvalidDataException Bad()=>new(Error);
    private static void Need(bool ok){if(!ok)throw Bad();}
    private static bool Id(string? s)=>ClosedRules.Id(s);
    private static MarketKey Key(MarketIdentity m)=>new(m.Venue,m.Instrument,m.QuoteSource,m.MarketEpoch,m.Currency);
    private static OwnerKey OwnerTyped(Owner owner)=>new(owner.Account,owner.Book,owner.OwnerName,owner.MembershipSource);
    private static long Utc(string? s)
    {
        if(s is not {Length:28} || !DateTimeOffset.TryParseExact(s,UtcFormat,CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal,out var d))throw Bad();
        return d.UtcTicks;
    }
    private static CivilStamp Decode(Stamp stamp)
    {
        string text=stamp.Local;
        if(text.Length!=27 || !text.StartsWith("2034-11-05T",StringComparison.Ordinal) ||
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
    private static T From<T>(string line) where T:class=>JsonSerializer.Deserialize<T>(line,Json)??throw Bad();
    private static T From<T>(JsonElement v) where T:class=>v.Deserialize<T>(Json)??throw Bad();
    private static string[] Lines(byte[] raw,int min,int max,int lineSize)
    {
        Need(raw.Length>1 && raw[^1]==10 && raw.All(c=>c is (>=32 and <=126) or 10));
        var lines=Encoding.ASCII.GetString(raw)[..^1].Split('\n');
        Need(lines.Length>=min && lines.Length<=max && lines.All(s=>s.Length>0 && s.Length<=lineSize));
        return lines;
    }
    private static Owner DecodeOwner(JsonElement o)
    {
        Need(o.EnumerateObject().Select(p=>p.Name).SequenceEqual(new[]{"account","book","owner","membershipSource"},StringComparer.Ordinal));
        return new(o.GetProperty("account").GetString()??throw Bad(),o.GetProperty("book").GetString()??throw Bad(),
            o.GetProperty("owner").GetString()??throw Bad(),o.GetProperty("membershipSource").GetString()??throw Bad());
    }

    private static Quote[] ReadQuotes(string[] rows)
    {
        for(int i=0;i<rows.Length;++i)
        {
            using var doc=JsonDocument.Parse(rows[i],Wire);var r=doc.RootElement;
            _=Utc(r.GetProperty("eventAtUtc").GetString());_=Utc(r.GetProperty("receivedAtUtc").GetString());
            Need(r.GetProperty("kind").GetString()==(i==0?"snapshot":"update") &&
                r.GetProperty("marketStatus").GetString()=="open" &&
                Price.IsMatch(r.GetProperty("bid").GetRawText()) && Price.IsMatch(r.GetProperty("ask").GetRawText()));
        }
        return new QuoteReplayReader(Age).Read(rows).Select((a,i)=>
        {
            var q=a.Quote;int ask=Cents(q.Ask),bid=Cents(q.Bid);
            long receiver=q.ReceivedAtUtc.UtcTicks-UtcOrigin,e=q.EventAtUtc.UtcTicks-UtcOrigin;
            Need(a.Line==i+1 && a.EntryDataReady && a.Result==QuoteResult.Ready && q.Sequence==i+1 &&
                q.MarketStatus==MarketStatus.Open && q.Instrument==Market.Instrument && q.Source==Market.QuoteSource &&
                bid<ask && receiver==11_000_000+i*1_000_000L && e>Lookback && e<=receiver);
            var clock=new EvidenceClock(Key(Market),e,receiver,UtcOrigin);
            return new Quote(i+1,a,clock,bid,ask,PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(rows[i]+"\n")));
        }).ToArray();
    }

    private static Input Prepare(string[] args,bool requireEnrollment)
    {
        Need(args.Length==18 && Enumerable.Range(0,9).All(i=>PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths=Enumerable.Range(0,9).Select(i=>args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count()==9 && paths.All(x=>Path.IsPathFullyQualified(x) &&
            Path.GetFullPath(x)==x && !x.Contains("//",StringComparison.Ordinal)));
        if(requireEnrollment)Need(EnrollmentPins.Values.Any(x=>x.Pin==args[17]));
        byte[] Capture(int i,int max,string role)=>PinnedSyntheticInput.Read(paths[i],max,args[2*i+1],role);
        var p=From<Plan>(Lines(Capture(8,2100,"plan"),1,1,2100)[0]);
        Need(p is {SchemaVersion:1,Domain:Domain+"/plan",ContractId:Protocol,FirstPhysicalCut:1,LastPhysicalCut:Count} &&
            p.Market==Market && p.Roles.Length==8 && args[1]==ContractPin);
        if(!EnrollmentPins.TryGetValue(p.Profile,out var enroll))throw Bad();
        Need(!requireEnrollment || enroll.Pin==args[17]);
        string[] role=["contract","quotes","offsets","calendar",enroll.Member,enroll.Prints,"coverage","frontiers"];
        int[] max=[2100,6000,2100,2100,5000,5000,8500,11500];
        var data=new byte[8][];
        for(int i=0;i<8;++i)
        {
            var x=p.Roles[i];
            Need(x.EnumerateObject().Select(f=>f.Name).SequenceEqual(new[]{"role","bytes","sha256"},StringComparer.Ordinal) &&
                x.GetProperty("role").GetString()==role[i] && x.GetProperty("sha256").GetString()==args[2*i+1]);
            int bytes=x.GetProperty("bytes").GetInt32();Need(bytes>0 && bytes<=max[i]);
            data[i]=Capture(i,max[i],role[i]);Need(data[i].Length==bytes);
        }
        _=Lines(data[0],1,1,max[0]);
        var market=Key(Market);
        var scope=From<OffsetRole>(Lines(data[2],1,1,max[2])[0]);
        Need(scope is {SchemaVersion:1,Domain:Domain+"/offset-coverage",CoverageId:"COMMON-FOLD",SyntheticZone:"Common-Fictional-Civil"} &&
            scope.Market==Market && scope.EvidenceSource==Source.Offsets);
        var rules=CivilRules.Bind(market,Source.Offsets,scope.Segments.Select(s=>
            new CivilOffset(Key(scope.Market),scope.EvidenceSource,s.Id,Utc(s.UtcFromInclusive),Utc(s.UtcUntilExclusive),s.OffsetMinutes)));
        var cal=From<CalendarRole>(Lines(data[3],1,1,max[3])[0]);
        Need(cal is {SchemaVersion:1,Domain:Domain+"/calendar-observation",CalendarId:"COMMON-ENTRY-WINDOW"} &&
            cal.Market==Market && cal.EvidenceSource==Source.Calendar && cal.CoverageId==scope.CoverageId &&
            cal.SyntheticZone==scope.SyntheticZone && Id(cal.ReceiptId) && cal.SourcePublishedOffsetTicks>0 &&
            cal.SourcePublishedOffsetTicks<=cal.ObservedReceiptOffsetTicks && cal.ObservedReceiptOffsetTicks<=21_000_000);
        var window=rules.Normalize(Decode(cal.Open),Decode(cal.EntryCutoff),Decode(cal.SessionEnd));
        var members=Lines(data[4],2,2,1400).Select((line,i)=>
        {
            var m=From<MemberRole>(line);var who=DecodeOwner(m.Owner);
            Need(m is {SchemaVersion:1,Domain:Domain+"/membership-observation"} && m.PhysicalOrdinal==i+1 &&
                m.Market==Market && who==OwnerIdentity && m.ObservedReceiptOffsetTicks<=21_000_000 &&
                m.EffectiveUntilEventTicksExclusive<=30_000_000);
            return new MembershipFact(Key(m.Market),OwnerTyped(who),m.ReceiptId,m.RevisionId,m.State,
                m.EffectiveFromEventTicks,m.EffectiveUntilEventTicksExclusive,m.SourcePublishedOffsetTicks,
                m.ObservedReceiptOffsetTicks,m.SupersedesRevisionId);
        });
        var membership=MembershipTape.Bind(market,OwnerTyped(OwnerIdentity),members);
        var printed=Lines(data[5],3,3,1200).Select(line=>
        {
            var v=From<TradeRole>(line);var t=v.Payload;
            Need(v is {SchemaVersion:1,Domain:Domain+"/print-observation"} && v.Market==Market && v.EvidenceSource==Source.Prints);
            return new PrintObservation(Key(v.Market),v.EvidenceSource,v.PhysicalOrdinal,v.ObservedReceiptOffsetTicks,
                new(t.TradeId,t.Revision,t.Observation,t.OriginalEventOffsetTicks,t.VersionSourceOffsetTicks,t.Quantity,t.PriceCents));
        }).ToArray();
        var covers=Lines(data[6],9,9,1200).Select(line=>
        {
            var v=From<CoverageRole>(line);
            Need(v is {SchemaVersion:1,Domain:Domain+"/print-coverage"} && v.Market==Market && v.EvidenceSource==Source.Coverage);
            return new CoverageFact(Key(v.Market),v.EvidenceSource,v.PhysicalOrdinal,v.ReceiptId,v.FromSourceEventOpenTicks,
                v.ThroughSourceEventInclusiveTicks,v.SourcePublishedOffsetTicks,v.ObservedReceiptOffsetTicks,v.CoverageKind);
        }).ToArray();
        var tape=TradeTape.Bind(market,Source.Prints,Source.Coverage,printed,covers,21_000_000);
        var rawQuotes=Lines(data[1],Count,Count,520);
        var q0=ReadQuotes(rawQuotes);Need(q0.Length==Count);
        var cuts=new Cut[Count];
        var st=Lines(data[7],Count,Count,1500);
        var attempted=new Dictionary<string,(Entry Entry,Quote Quote)>(StringComparer.Ordinal);
        var claimed=new HashSet<string>(StringComparer.Ordinal);
        var orders=new HashSet<string>(StringComparer.Ordinal);
        var fills=new HashSet<string>(StringComparer.Ordinal);
        for(int i=0;i<Count;++i)
        {
            var line=From<RawFrontier>(st[i]);var q=q0[i];
            Need(line is {SchemaVersion:1,Domain:Domain+"/native-frontier"} && line.Market==Market &&
                line.PhysicalCut==q.Cut && line.DecisionReceiptOffsetTicks==q.Clock.Receiver && line.RawQuoteLfSha256==q.Pin);
            Action? action=null;
            if(line.Action is JsonElement raw)
            {
                switch(raw.GetProperty("kind").GetString())
                {
                    case "entry":
                        var e=From<Entry>(raw);
                        Need(e is {Side:"buy",Quantity:1} && Id(e.IntentId) && Id(e.NativeId) && Id(e.OrderId) &&
                            claimed.Add(e.NativeId) && orders.Add(e.OrderId) && attempted.TryAdd(e.IntentId,(e,q)));
                        action=e;break;
                    case "linkedFill":
                        var fill=From<LinkedFill>(raw);
                        Need(Id(fill.NativeId) && claimed.Add(fill.NativeId) && attempted.ContainsKey(fill.OriginIntentId));
                        var was=attempted[fill.OriginIntentId];
                        Need(was.Entry.OrderId==fill.OrderId && was.Entry.Quantity==fill.Quantity && fills.Add(fill.OrderId) &&
                            was.Quote.Cut<q.Cut && was.Quote.Clock.Receiver<q.Clock.Event && was.Quote.Clock.Receiver<q.Clock.Receiver);
                        action=fill;break;
                    default:throw Bad();
                }
            }
            cuts[i]=new(q,action);
        }
        Need(cuts[0].Action is null && cuts[^1].Action is null);
        return new(cuts,rawQuotes,args[3],membership,rules,cal,window,tape);
    }
}
