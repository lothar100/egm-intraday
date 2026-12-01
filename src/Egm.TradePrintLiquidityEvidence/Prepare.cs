using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.TradePrintLiquidityEvidence;

internal static partial class Study
{
    private const string Domain="egm-synthetic-trade-print-liquidity-v1", ContractId="trade-print-contract-v1";
    private const string Origin="2034-04-14T15:00:00.0000000Z";
    private const string ContractPin="286143d031d0bb8073c2f86d48819b1500d11a00eef4e80bae5699f6977bd1d9";
    private const string Refusal="Invalid sealed synthetic trade-print liquidity evidence.";
    private const int CutCount=10, Age=250, Cap=4, InitialPrincipal=1000, MinimumPrints=2, MinimumLots=5;
    private const long WindowTicks=10_000_000;
    private static readonly long Start=Utc(Origin);
    private static readonly Scope Identity=new("VENUE-PRINT-DEMO","SYNTH-RECENT-PRINTS","synthetic-print-study-quotes",
        "synthetic-original-print-stream","synthetic-print-coverage-observer","print-case-v1","fictionalCents");
    private static readonly JsonSerializerOptions Json=new(QuoteReplayReader.Json) {MaxDepth=12};
    private static readonly JsonDocumentOptions Wire=new() {MaxDepth=12,AllowDuplicateProperties=false};
    private static readonly Regex Money=new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z",RegexOptions.CultureInvariant);
    private static readonly Dictionary<string,Enrollment> Enrolled=new(StringComparer.Ordinal)
    {
        ["timely-quantity-correction"]=new("a0e416dd1207382aa9ce9a62aba87e92e0f39c3443fc9fb740a9aef0fc714a0c","prints/timely-quantity","coverage/full","actions/correction"),
        ["equal-quantity-correction"]=new("7ea27ebc6dbe90e27c583ae3080c9a6ee681e8a2b0ec6c9325cfd8fd0569ea12","prints/equal-quantity","coverage/full","actions/correction"),
        ["equal-bust-alternate"]=new("07064c7b7c835b18908a165ed7f7be819970148c10cd0936633f0a0ba9f5e6ae","prints/equal-bust","coverage/full","actions/correction"),
        ["count-below"]=new("ed74d1a591fa029f553e86fd7a6338ac3bda0c7eb90e555611c2d084c85e2419","prints/count-below","coverage/full","actions/basic"),
        ["known-quiet"]=new("37e31c99adb7e50091247de3c779386d295c9da9e7d5b2cddcdf32ebc5a3092d","prints/known-quiet","coverage/full","actions/basic"),
        ["incomplete-coverage"]=new("dc4911539b355b789201b506e0cd2b078536b4b7783fe5c9a3d92dc6d51ee680","prints/stable","coverage/partial","actions/basic"),
        ["equal-coverage"]=new("e75777d16ec763d1b242290026b508fc2de8257ee4bef4913b95340b343fad39","prints/stable","coverage/equal","actions/coverage-retry"),
    };

    private sealed record Scope(string Venue,string Instrument,string QuoteSource,string PrintSource,string CoverageSource,string TapeEpoch,string Currency);
    private sealed record Enrollment(string Pin,string PrintRole,string CoverageRole,string ActionRole);
    private sealed record Plan(int SchemaVersion,string Domain,Scope Scope,string ContractId,string Profile,int FirstCut,int LastCut,JsonElement[] Roles);
    private sealed record Payload(string TradeId,int Revision,string Observation,long OriginalEventOffsetTicks,
        long VersionSourceOffsetTicks,int Quantity,int? PriceCents);
    private sealed record Print(int SchemaVersion,string Domain,Scope Scope,int PhysicalOrdinal,long ObservedReceiptOffsetTicks,Payload Payload);
    private sealed record Known(Payload Payload,long FirstObservedReceiptTicks,int FirstPhysicalOrdinal);
    private sealed record Coverage(int SchemaVersion,string Domain,Scope Scope,int PhysicalOrdinal,string ReceiptId,long FromSourceEventOpenTicks,
        long ThroughSourceEventInclusiveTicks,long SourcePublishedOffsetTicks,long ObservedReceiptOffsetTicks,string CoverageKind);
    private sealed record Frontier(int SchemaVersion,string Domain,Scope Scope,int PhysicalCut,long DecisionReceiptOffsetTicks,
        string RawQuoteLfSha256,JsonElement? Action);
    private abstract record Action(string Kind);
    private sealed record Entry(string Kind,string IntentId,string NativeId,string OrderId,string Side,int Quantity):Action(Kind);
    private sealed record LinkedFill(string Kind,string OriginIntentId,string NativeId,string OrderId,int Quantity):Action(Kind);
    private sealed record Quote(QuoteAudit Audit,int Cut,long Event,long Receipt,int BidCents,int AskCents,string Pin);
    private sealed record Cut(Quote Quote,Action? Action);
    private sealed record Input(string[] RawQuotes,string QuotePin,Cut[] Cuts,Known[] Versions,Coverage[] Certificates);

    private static InvalidDataException Bad()=>new(Refusal);
    private static void Need(bool ok){if(!ok)throw Bad();}
    private static bool Tag(string? v)=>v is {Length:>=1 and <=52} && v.All(c=>char.IsAsciiLetterOrDigit(c) || c=='-');
    private static long Utc(string? v)
    {
        if(v is not {Length:28} || !DateTimeOffset.TryParseExact(v,"yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'",CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal|DateTimeStyles.AdjustToUniversal,out var t))throw Bad();
        return t.UtcTicks;
    }
    private static int Cents(decimal d)
    {
        decimal value=d*100;
        Need(value is >0 and <=100_000 && decimal.Truncate(value)==value);
        return checked((int)value);
    }
    private static string[] Lines(byte[] raw,int min,int max,int lineMax)
    {
        Need(raw.Length>1 && raw[^1]==10 && raw.All(c=>c is 10 or (>=32 and <=126)));
        var rows=Encoding.ASCII.GetString(raw)[..^1].Split('\n');
        Need(rows.Length>=min && rows.Length<=max && rows.All(x=>x.Length>0 && x.Length<=lineMax));
        return rows;
    }
    private static T Parse<T>(string row) where T:class=>JsonSerializer.Deserialize<T>(row,Json)??throw Bad();
    private static T Parse<T>(JsonElement row) where T:class=>row.Deserialize<T>(Json)??throw Bad();

    private static Known[] ReadPrints(string[] lines)
    {
        var logical=new Dictionary<(string Id,int Revision),Known>();
        var head=new Dictionary<string,Known>(StringComparer.Ordinal);
        long previousReceipt=0;
        for(int i=0;i<lines.Length;++i)
        {
            var p=Parse<Print>(lines[i]); var x=p.Payload;
            Need(p is {SchemaVersion:1,Domain:Domain+"/print-observation"} && p.Scope==Identity && p.PhysicalOrdinal==i+1 &&
                p.ObservedReceiptOffsetTicks>previousReceipt && p.ObservedReceiptOffsetTicks<=20_000_000 &&
                x.OriginalEventOffsetTicks>0 && x.OriginalEventOffsetTicks<=x.VersionSourceOffsetTicks &&
                x.VersionSourceOffsetTicks<=p.ObservedReceiptOffsetTicks && Tag(x.TradeId) && x.Revision is >=1 and <=16);
            previousReceipt=p.ObservedReceiptOffsetTicks;
            var key=(x.TradeId,x.Revision);
            if(logical.TryGetValue(key,out var prior))
            {
                // An exact logical retransport doesn't replace its first stored receipt or any view of it.
                Need(prior.Payload==x);
                continue;
            }
            bool positive=x.Quantity is >=1 and <=1000 && x.PriceCents is >=1 and <=100_000;
            if(head.TryGetValue(x.TradeId,out var old))
                Need(old.Payload.Observation!="bust" && x.Revision==old.Payload.Revision+1 &&
                    x.OriginalEventOffsetTicks==old.Payload.OriginalEventOffsetTicks &&
                    x.VersionSourceOffsetTicks>old.Payload.VersionSourceOffsetTicks &&
                    (x.Observation=="correct" && positive || x.Observation=="bust" && x.Quantity==0 && x.PriceCents is null));
            else Need(x.Observation=="new" && x.Revision==1 && positive);
            var item=new Known(x,p.ObservedReceiptOffsetTicks,p.PhysicalOrdinal);
            logical.Add(key,item);head[x.TradeId]=item;
        }
        return logical.Values.ToArray();
    }

    private static Coverage[] ReadCoverage(string[] lines,Known[] known)
    {
        var row=lines.Select(Parse<Coverage>).ToArray();
        var ids=new HashSet<string>(StringComparer.Ordinal);
        long prior=0;
        for(int i=0;i<row.Length;++i)
        {
            var c=row[i];
            Need(c is {SchemaVersion:1,Domain:Domain+"/coverage-observation",CoverageKind:"completeOriginalPrintEventMembership"} &&
                c.Scope==Identity && c.PhysicalOrdinal==i+1 && Tag(c.ReceiptId) && ids.Add(c.ReceiptId) &&
                c.FromSourceEventOpenTicks>=0 && c.FromSourceEventOpenTicks<c.ThroughSourceEventInclusiveTicks &&
                c.ThroughSourceEventInclusiveTicks<=c.SourcePublishedOffsetTicks &&
                c.SourcePublishedOffsetTicks<=c.ObservedReceiptOffsetTicks &&
                c.ObservedReceiptOffsetTicks>prior && c.ObservedReceiptOffsetTicks<=20_000_000);
            prior=c.ObservedReceiptOffsetTicks;
            // A retained authored witness asserts the original membership in its span, not future revisions.
            Need(known.Where(k=>k.Payload.Revision==1 && c.FromSourceEventOpenTicks<k.Payload.OriginalEventOffsetTicks &&
                k.Payload.OriginalEventOffsetTicks<=c.ThroughSourceEventInclusiveTicks).All(k=>k.FirstObservedReceiptTicks<=c.ObservedReceiptOffsetTicks));
        }
        return row;
    }

    private static Quote[] ReadQuotes(string[] rows)
    {
        for(int i=0;i<rows.Length;++i)
        {
            using var doc=JsonDocument.Parse(rows[i],Wire); var x=doc.RootElement;
            _=Utc(x.GetProperty("eventAtUtc").GetString()); _=Utc(x.GetProperty("receivedAtUtc").GetString());
            Need(x.GetProperty("kind").GetString()==(i==0?"snapshot":"update") && x.GetProperty("marketStatus").GetString()=="open" &&
                Money.IsMatch(x.GetProperty("bid").GetRawText()) && Money.IsMatch(x.GetProperty("ask").GetRawText()));
        }
        return new QuoteReplayReader(Age).Read(rows).Select((a,i)=>
        {
            var q=a.Quote;
            int bid=Cents(q.Bid),ask=Cents(q.Ask);
            long ev=q.EventAtUtc.UtcTicks-Start,rx=q.ReceivedAtUtc.UtcTicks-Start;
            Need(a.Line==i+1 && q.Sequence==i+1 && q.Source==Identity.QuoteSource && q.Instrument==Identity.Instrument &&
                q.MarketStatus==MarketStatus.Open && a.EntryDataReady && a.Result==QuoteResult.Ready && bid<ask &&
                ev>WindowTicks && ev<=rx && rx==11_000_000+i*1_000_000L);
            return new Quote(a,i+1,ev,rx,bid,ask,PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(rows[i]+"\n")));
        }).ToArray();
    }

    private static Input Prepare(string[] args,bool requireEnrolled)
    {
        Need(args.Length==12 && Enumerable.Range(0,6).All(i=>PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths=Enumerable.Range(0,6).Select(i=>args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count()==6 && paths.All(p=>Path.IsPathFullyQualified(p) &&
            Path.GetFullPath(p)==p && !p.Contains("//",StringComparison.Ordinal)));
        if(requireEnrolled)Need(Enrolled.Values.Any(e=>e.Pin==args[11]));
        byte[] Read(int i,int max,string role)=>PinnedSyntheticInput.Read(paths[i],max,args[2*i+1],role);
        var p=Parse<Plan>(Lines(Read(5,1600,"plan"),1,1,1600)[0]);
        Need(p is {SchemaVersion:1,Domain:Domain+"/plan",ContractId:ContractId,FirstCut:1,LastCut:CutCount} &&
            p.Scope==Identity && p.Roles.Length==5 && args[1]==ContractPin);
        if(!Enrolled.TryGetValue(p.Profile,out var role))throw Bad();
        Need(!requireEnrolled || role.Pin==args[11]);
        string[] roles=["contract","quotes",role.PrintRole,role.CoverageRole,role.ActionRole];
        int[] limits=[2100,6000,6000,5000,11000];
        var bytes=new byte[5][];
        for(int i=0;i<5;++i)
        {
            var el=p.Roles[i];
            Need(el.EnumerateObject().Select(p=>p.Name).SequenceEqual(new[]{"role","bytes","sha256"},StringComparer.Ordinal) &&
                el.GetProperty("role").GetString()==roles[i] && el.GetProperty("sha256").GetString()==args[2*i+1]);
            int len=el.GetProperty("bytes").GetInt32();Need(len>0 && len<=limits[i]);
            bytes[i]=Read(i,limits[i],roles[i]);Need(bytes[i].Length==len);
        }
        _=Lines(bytes[0],1,1,2100);
        string[] quotes=Lines(bytes[1],CutCount,CutCount,512);
        var ready=ReadQuotes(quotes);Need(ready.Length==CutCount);
        var prints=ReadPrints(Lines(bytes[2],3,12,1024));
        var proofs=ReadCoverage(Lines(bytes[3],3,8,1024),prints);
        var physical=Lines(bytes[4],CutCount,CutCount,1420);
        var cuts=new Cut[CutCount];
        var native=new HashSet<string>(StringComparer.Ordinal);
        var orders=new HashSet<string>(StringComparer.Ordinal);
        var fills=new HashSet<string>(StringComparer.Ordinal);
        var origins=new Dictionary<string,(Entry Offer,Quote At)>(StringComparer.Ordinal);
        for(int i=0;i<physical.Length;++i)
        {
            var b=Parse<Frontier>(physical[i]);var q=ready[i];
            Need(b is {SchemaVersion:1,Domain:Domain+"/native-frontier"} && b.Scope==Identity &&
                b.PhysicalCut==i+1 && b.DecisionReceiptOffsetTicks==q.Receipt && b.RawQuoteLfSha256==q.Pin);
            Action? action=null;
            if(b.Action is JsonElement data)
            {
                switch(data.GetProperty("kind").GetString())
                {
                    case "entry":
                        var e=Parse<Entry>(data);
                        Need(e is {Side:"buy",Quantity:1} && Tag(e.IntentId) && Tag(e.OrderId) && Tag(e.NativeId) &&
                            native.Add(e.NativeId) && orders.Add(e.OrderId) && origins.TryAdd(e.IntentId,(e,q)));
                        action=e;
                        break;
                    case "linkedFill":
                        var f=Parse<LinkedFill>(data);
                        Need(Tag(f.NativeId) && native.Add(f.NativeId) && origins.ContainsKey(f.OriginIntentId));
                        var original=origins[f.OriginIntentId];
                        Need(original.Offer.OrderId==f.OrderId && original.Offer.Quantity==f.Quantity &&
                            original.At.Cut<q.Cut && original.At.Receipt<q.Event && original.At.Receipt<q.Receipt && fills.Add(f.OrderId));
                        action=f;
                        break;
                    default:throw Bad();
                }
            }
            cuts[i]=new(q,action);
        }
        Need(cuts[0].Action is null && cuts[^1].Action is null);
        return new(quotes,args[3],cuts,prints,proofs);
    }
}
