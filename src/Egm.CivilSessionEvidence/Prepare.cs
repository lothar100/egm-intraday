using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.CivilSessionEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-civil-session-v1";
    private const string ContractId = "civil-contract-v1";
    private const string ContractPin = "9755a1e17b3ded2cb93778acf95ad3aa3e294a8fe36c8c554d97d5103bf352a9";
    private const string Refusal = "Invalid sealed synthetic civil-session evidence.";
    private const string UtcFormat = "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'";
    private const string LocalFormat = "yyyy-MM-dd'T'HH:mm:ss.fffffff";
    private const int Age = 250, Cap = 4, InitialPrincipal = 1000;
    private static readonly Scope Identity = new("case-civil-session","VENUE-CIVIL-DEMO","SYNTH-CIVIL","synthetic-civil-quotes",
        "synthetic-civil-calendar","synthetic-civil-offset-witness","Demo-Civil-V1","fictionalCents");
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions Wire = new() { MaxDepth = 12, AllowDuplicateProperties = false };
    private static readonly Regex Price = new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z", RegexOptions.CultureInvariant);
    private static readonly Dictionary<string,string> Enrolled = new(StringComparer.Ordinal)
    {
        ["fall-first"]="5478bc9519cb8155b112b35bf75318ce3f6b5025c77ebd4bb004ed6da4671a32",
        ["fall-second"]="7dbf7909c78f70dd995631e2e8f70a4fb5b7159991e073f09bbcd9b997c2faab",
        ["fall-ambiguous"]="c8e20ab941920bb84c9af56013d6434b7de8c911ed2a673f21b84d9e5554e987",
        ["fall-conflict"]="134c3ce67bf79cff5e9258c7bf8584bf87a9e84a41f6ce0fed18db0002011910",
        ["fall-unobserved"]="253790a73344725d111c3849584f03012a03743059ecce919f0a12b1880e59fc",
        ["spring-unique"]="e75bdfd5fe9956c145922c2bd0dc8f5da3573723dbe0e91f76e4fb49d2f8eebf",
        ["spring-proven-gap"]="51125d28cb5394c0ce7ef30b57aee03aee617d6183ac341bdf5260676e996a8f",
        ["spring-outside-coverage"]="5640319323e61f2e587d2cf4deb8091ba13e28a68e0ff8ddd4e2fd4b22415375",
    };

    private sealed record Scope(string Account,string Venue,string Instrument,string QuoteSource,string CalendarSource,
        string OffsetSource,string Zone,string Currency);
    private sealed record Plan(int SchemaVersion,string Domain,string Profile,Scope Scope,string ContractId,
        int PhysicalFirstCut,int PhysicalLastCut,JsonElement[] Roles);
    private sealed record Segment(string Id,string UtcFromInclusive,string UtcUntilExclusive,int OffsetMinutes);
    private sealed record Coverage(int SchemaVersion,string Domain,Scope Scope,string CoverageId,Segment[] Segments);
    private sealed record Stamp(string Local,int? Fold,int? OffsetMinutes);
    private sealed record Calendar(int SchemaVersion,string Domain,Scope Scope,string ScheduleId,string? ReceiptId,
        string SourcePublishedAtUtc,string? ObserverReceiptUtc,string LocalCivilDate,string OffsetCoverageId,string Authorization,
        Stamp Open,Stamp EntryCutoff,Stamp SessionEnd);
    private sealed record Frontier(int SchemaVersion,string Domain,Scope Scope,int PhysicalCut,string DecisionReceiptUtc,
        string ExpectedQuoteRawLfSha256,JsonElement? Offer);
    private abstract record Action(string Kind);
    private sealed record Entry(string Kind,string IntentId,string NativeId,string OrderId,string Side,int Units):Action(Kind);
    private sealed record LinkedFill(string Kind,string OriginIntentId,string NativeId,string OrderId,int Units):Action(Kind);
    private sealed record OffsetInterval(string SegmentId,long From,long Until,int OffsetMinutes);
    private sealed record Quote(QuoteAudit Audit,int Cut,long Event,long Receipt,int BidCents,int AskCents,string Pin);
    private sealed record Cut(Quote Quote,Action? Action);
    private sealed record Input(string[] RawQuotes,string QuotePin,Cut[] Cuts,Calendar Calendar,long? CalendarReceipt,Window Window);

    private static InvalidDataException Bad()=>new(Refusal);
    private static void Need(bool ok) { if(!ok)throw Bad(); }
    private static bool Tag(string? s)=>s is {Length:>=1 and <=64} && s.All(c=>char.IsAsciiLetterOrDigit(c) || c=='-');
    private static long Utc(string? s)
    {
        if(s is not {Length:28} || !DateTimeOffset.TryParseExact(s,UtcFormat,CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal,out var dt)) throw Bad();
        return dt.UtcTicks;
    }
    private static string UtcText(long value)=>new DateTime(value,DateTimeKind.Utc).ToString(UtcFormat,CultureInfo.InvariantCulture);
    private static long Local(string? s)
    {
        if(s is not {Length:27} || !DateTime.TryParseExact(s,LocalFormat,CultureInfo.InvariantCulture,DateTimeStyles.None,out var dt) ||
            dt.Kind!=DateTimeKind.Unspecified)throw Bad();
        return dt.Ticks;
    }
    private static int Cents(decimal d)
    {
        decimal c=d*100;
        Need(c is >0 and <=100_000 && decimal.Truncate(c)==c);
        return checked((int)c);
    }
    private static string[] Lines(byte[] data,int count,int maxLine)
    {
        Need(data.Length>1 && data[^1]==10 && data.All(b=>b is 10 or (>=32 and <=126)));
        var rows=Encoding.ASCII.GetString(data)[..^1].Split('\n');
        Need(rows.Length==count && rows.All(r=>r.Length>0 && r.Length<=maxLine));
        return rows;
    }
    private static T Parse<T>(string s) where T:class=>JsonSerializer.Deserialize<T>(s,Json)??throw Bad();
    private static T Parse<T>(JsonElement s) where T:class=>s.Deserialize<T>(Json)??throw Bad();

    private static OffsetInterval[] ReadIntervals(Coverage input,string cover)
    {
        Need(input is {SchemaVersion:1,Domain:Domain+"/offset-coverage"} && input.Scope==Identity &&
            input.CoverageId==cover && input.Segments.Length is >=1 and <=2);
        var output=new OffsetInterval[input.Segments.Length];
        var names=new HashSet<string>(StringComparer.Ordinal);
        for(int i=0;i<output.Length;++i)
        {
            var s=input.Segments[i];
            long start=Utc(s.UtcFromInclusive),end=Utc(s.UtcUntilExclusive);
            Need(Tag(s.Id) && names.Add(s.Id) && end>start && s.OffsetMinutes is >=-840 and <=840 &&
                (i==0 || output[i-1].Until==start));
            output[i]=new(s.Id,start,end,s.OffsetMinutes);
        }
        return output;
    }

    private static Quote[] ReadQuotes(string[] rows,string date)
    {
        foreach(var (raw,index) in rows.Select((l,i)=>(l,i)))
        {
            using var doc=JsonDocument.Parse(raw,Wire);
            var e=doc.RootElement;
            foreach(string clock in new[]{"eventAtUtc","receivedAtUtc"})
            {
                string s=e.GetProperty(clock).GetString()??throw Bad(); _=Utc(s);
                Need(s.StartsWith(date+"T",StringComparison.Ordinal));
            }
            Need(e.GetProperty("kind").GetString()==(index==0?"snapshot":"update") &&
                e.GetProperty("marketStatus").GetString()=="open" &&
                Price.IsMatch(e.GetProperty("bid").GetRawText()) && Price.IsMatch(e.GetProperty("ask").GetRawText()));
        }
        long last=0;
        return new QuoteReplayReader(Age).Read(rows).Select((audit,i)=>
        {
            var q=audit.Quote; int bid=Cents(q.Bid),ask=Cents(q.Ask);
            Need(audit.Line==i+1 && q.Sequence==i+1 && q.Source==Identity.QuoteSource && q.Instrument==Identity.Instrument &&
                q.MarketStatus==MarketStatus.Open && audit.EntryDataReady && audit.Result==QuoteResult.Ready && bid<ask &&
                q.ReceivedAtUtc.UtcTicks>last);
            last=q.ReceivedAtUtc.UtcTicks;
            return new Quote(audit,i+1,q.EventAtUtc.UtcTicks,last,bid,ask,
                PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(rows[i]+"\n")));
        }).ToArray();
    }

    private static Input Prepare(string[] args,bool requireEnrolled)
    {
        Need(args.Length==12 && Enumerable.Range(0,6).All(i=>PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths=Enumerable.Range(0,6).Select(i=>args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count()==6 && paths.All(p=>Path.IsPathFullyQualified(p) &&
            Path.GetFullPath(p)==p && !p.Contains("//",StringComparison.Ordinal)));
        if(requireEnrolled)Need(Enrolled.ContainsValue(args[11]));
        byte[] Read(int i,int max,string type)=>PinnedSyntheticInput.Read(paths[i],max,args[2*i+1],type);
        var p=Parse<Plan>(Lines(Read(5,1600,"plan"),1,1600)[0]);
        Need(p is {SchemaVersion:1,Domain:Domain+"/plan",ContractId:ContractId,PhysicalFirstCut:1} && p.Scope==Identity &&
            Enrolled.ContainsKey(p.Profile) && (!requireEnrolled || Enrolled[p.Profile]==args[11]) &&
            args[1]==ContractPin && p.Roles.Length==5);
        bool isFall=p.Profile.StartsWith("fall-",StringComparison.Ordinal);
        int count=isFall?12:6;
        string date=isFall?"2034-11-05":"2034-03-12", family=isFall?"fall":"spring";
        string cover=p.Profile=="spring-outside-coverage"?"spring-bounded":family;
        Need(p.PhysicalLastCut==count);
        string[] expected=["contract","offsets/"+cover,"calendar/"+p.Profile,"quotes/"+family,"actions/"+family];
        int[] limits=[1600,1600,1600,6000,12000];
        var captured=new byte[5][];
        for(int i=0;i<5;++i)
        {
            var e=p.Roles[i];
            Need(e.EnumerateObject().Select(x=>x.Name).SequenceEqual(new[]{"role","bytes","sha256"},StringComparer.Ordinal) &&
                e.GetProperty("role").GetString()==expected[i] && e.GetProperty("sha256").GetString()==args[2*i+1]);
            int size=e.GetProperty("bytes").GetInt32();
            Need(size>0 && size<=limits[i]);
            captured[i]=Read(i,limits[i],expected[i]); Need(captured[i].Length==size);
        }
        _=Lines(captured[0],1,1600);
        var intervals=ReadIntervals(Parse<Coverage>(Lines(captured[1],1,1600)[0]),cover);
        var c=Parse<Calendar>(Lines(captured[2],1,1600)[0]);
        Need(c is {SchemaVersion:1,Domain:Domain+"/calendar-observation",Authorization:"syntheticFirstEntryWindowOnly"} &&
            c.Scope==Identity && c.OffsetCoverageId==cover && c.LocalCivilDate==date && Tag(c.ScheduleId) &&
            (c.ReceiptId is null)==(c.ObserverReceiptUtc is null) && (c.ReceiptId is null || Tag(c.ReceiptId)));
        long published=Utc(c.SourcePublishedAtUtc);
        long? receipt=c.ObserverReceiptUtc is null?null:Utc(c.ObserverReceiptUtc);
        Need(receipt is null || published<=receipt);
        foreach(var s in new[]{c.Open,c.EntryCutoff,c.SessionEnd})
        {
            Need(s.Local.StartsWith(date+"T",StringComparison.Ordinal) && s.Fold is null or 0 or 1 &&
                (s.OffsetMinutes is null || s.OffsetMinutes is >=-840 and <=840)); _=Local(s.Local);
        }
        var window=Normalize(intervals,c);
        Need(window.Bounds is null || (window.Bounds.Open<window.Bounds.Cutoff && window.Bounds.Cutoff<window.Bounds.End));

        string[] rawQuotes=Lines(captured[3],count,512);
        var quotes=ReadQuotes(rawQuotes,date);
        var rows=Lines(captured[4],count,1280);
        Need(quotes.Length==count);
        var result=new Cut[count];
        var seen=new HashSet<string>(StringComparer.Ordinal);
        var orderIds=new HashSet<string>(StringComparer.Ordinal);
        var consumedFills=new HashSet<string>(StringComparer.Ordinal);
        var proposed=new Dictionary<string,(Entry Entry,Quote Quote)>(StringComparer.Ordinal);
        for(int i=0;i<count;++i)
        {
            var q=quotes[i]; var row=Parse<Frontier>(rows[i]);
            Need(row is {SchemaVersion:1,Domain:Domain+"/native-frontier"} && row.Scope==Identity &&
                row.PhysicalCut==i+1 && Utc(row.DecisionReceiptUtc)==q.Receipt && row.ExpectedQuoteRawLfSha256==q.Pin);
            Action? op=null;
            if(row.Offer is JsonElement e)
            {
                switch(e.GetProperty("kind").GetString())
                {
                    case "entry":
                        var offer=Parse<Entry>(e);
                        Need(offer is {Side:"buy",Units:1} && Tag(offer.IntentId) && Tag(offer.NativeId) && Tag(offer.OrderId) &&
                            seen.Add(offer.NativeId) && orderIds.Add(offer.OrderId) && proposed.TryAdd(offer.IntentId,(offer,q)));
                        op=offer;
                        break;
                    case "linkedFill":
                        var linked=Parse<LinkedFill>(e);
                        Need(Tag(linked.NativeId) && seen.Add(linked.NativeId) && proposed.TryGetValue(linked.OriginIntentId,out _));
                        var earlier=proposed[linked.OriginIntentId];
                        Need(earlier.Quote.Cut<q.Cut && q.Event>earlier.Quote.Receipt && q.Receipt>earlier.Quote.Receipt &&
                            earlier.Entry.OrderId==linked.OrderId && earlier.Entry.Units==linked.Units &&
                            consumedFills.Add(linked.OrderId));
                        op=linked;
                        break;
                    default: throw Bad();
                }
            }
            result[i]=new(q,op);
        }
        Need(result[0].Action is null && result[^1].Action is null);
        return new(rawQuotes,args[7],result,c,receipt,window);
    }
}
