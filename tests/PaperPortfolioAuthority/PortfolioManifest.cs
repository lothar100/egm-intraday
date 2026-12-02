using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;

internal static partial class PortfolioAuthority
{
    private const string EnrollmentPin="6123080fef48b9e0ff0b1dfcdec6b1c3ea46d14e886a60a5eded0ca233c4d5c9";
    private const string Portfolio="synthetic-paired-paper-v1", Account="fixture-paired-account", Owner="paper-owner-paired";
    private const string Source="synthetic-pair", Venue="TAPE-X", Epoch="paired-authority-v1";
    private const string Kind="syntheticPairedPaperPortfolioState";
    private const string DateFormat="yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'";
    private const int MaxState=4096, Age=250;
    private static readonly string[] Scope=[Portfolio,Account,Owner,Source,Venue,Epoch];
    private static readonly BookSpec[] Specs=[new("A","SYN-ALPHA","owner-a",4),new("B","SYN-BETA","owner-b",6)];
    private static readonly string[] Names=["portfolio-contract.json","paired-cohort.jsonl","A-old-quotes.jsonl",
        "B-old-quotes.jsonl","A-fresh-quotes.jsonl","B-fresh-quotes.jsonl","A-old-actions.json",
        "A-fresh-actions.json","B-old-actions.json","B-fresh-actions.json"];
    private static readonly UTF8Encoding Utf8=new(false,true);

    private sealed record BookSpec(string Key,string Instrument,string Owner,int Cap);
    private sealed record Role(string Name,int Size,string Pin);
    private sealed record Frontier(string Phase,int Line,long Seq,string EventUtc,string ReceivedUtc,string RawPin)
    {
        internal DateTimeOffset Event=>FromUtc(EventUtc);
        internal DateTimeOffset Received=>FromUtc(ReceivedUtc);
        internal object[] Wire=>[Phase,Line,Seq,EventUtc,ReceivedUtc,RawPin];
    }
    private sealed record Cohort(int Cut,string ReceiverUtc,string Pin,Frontier[] Own)
    {
        internal object[] Wire=>[Cut,ReceiverUtc,Pin];
    }
    private sealed record Enrolled(Role[] Roles,Cohort[] Cohorts)
    {
        internal Role Get(string name)=>Roles.Single(x=>x.Name==name);
        internal Frontier Find(BookSpec spec,string phase,int line)
        {
            int slot=Slot(spec);
            return Cohorts.Select(r=>r.Own[slot]).Single(v=>v.Phase==phase && v.Line==line);
        }
    }
    private sealed record QuoteCut(QuoteAudit Actual,Frontier Meta);
    private sealed record Offered(int Index,PaperAction Action);
    private sealed record BookIngress(QuoteCut[] Quotes,Offered[] Actions);

    private sealed class Refusal(string stage) : IOException
    {
        internal string Stage { get; }=stage;
    }
    private static void Need(bool value,string stage="closedScope")
    {
        if(!value)throw new Refusal(stage);
    }
    private static int Slot(BookSpec spec)=>spec==Specs[0]?0:1;
    private static bool Closed(Exception e)=>e is IOException or InvalidDataException or ArgumentException or
        InvalidOperationException or JsonException or FormatException or OverflowException or UnauthorizedAccessException or KeyNotFoundException;

    private static byte[] Wire<T>(T obj)=>[..JsonSerializer.SerializeToUtf8Bytes(obj,QuoteReplayReader.Json),(byte)'\n'];
    private static string H(ReadOnlySpan<byte> raw)=>PinnedSyntheticInput.Hash(raw);
    private static string Utc(DateTimeOffset v)=>v.UtcDateTime.ToString(DateFormat,CultureInfo.InvariantCulture);
    private static DateTimeOffset FromUtc(string t)
    {
        Need(DateTimeOffset.TryParseExact(t,DateFormat,CultureInfo.InvariantCulture,DateTimeStyles.AssumeUniversal,out var v) && Utc(v)==t,"clocksOrCut");
        return v;
    }
    private static void PathCheck(string path)
    {
        Need(path.Length is >1 and <=4096 && Path.IsPathFullyQualified(path) && path==Path.GetFullPath(path) &&
             path.Split('/').Skip(1).All(x=>x is not ("" or "." or "..")),"path");
    }
    private static JsonDocument Doc(byte[] raw,int bound=MaxState)
    {
        Need(raw.Length is >=2 && raw.Length<=bound && raw[^1]==(byte)'\n' &&
            Array.IndexOf(raw,(byte)'\n')==raw.Length-1 && raw.All(b=>b==(byte)'\n' || b is >=32 and <=126),"canonical");
        return JsonDocument.Parse(raw,new JsonDocumentOptions{MaxDepth=10,AllowDuplicateProperties=false});
    }
    private static JsonElement[] Seq(JsonElement e,int lower,int upper)
    {
        Need(e.ValueKind==JsonValueKind.Array && e.GetArrayLength()>=lower && e.GetArrayLength()<=upper);
        return e.EnumerateArray().ToArray();
    }
    private static JsonElement[] Arr(JsonElement e,int size)=>Seq(e,size,size);
    private static void Keys(JsonElement e,params string[] keys)=>Need(e.ValueKind==JsonValueKind.Object &&
        e.EnumerateObject().Select(p=>p.Name).SequenceEqual(keys),"closedKeys");
    private static long Long(JsonElement e)
    {
        Need(e.ValueKind==JsonValueKind.Number && e.GetRawText().All(char.IsAsciiDigit),"canonical");
        return e.GetInt64();
    }
    private static int Int(JsonElement e)=>checked((int)Long(e));
    private static int? OptionalInt(JsonElement e)=>e.ValueKind==JsonValueKind.Null?null:Int(e);
    private static string Text(JsonElement e)
    {
        Need(e.ValueKind==JsonValueKind.String);
        string s=e.GetString()!;
        Need(s.Length is >=1 and <=96 && s.All(c=>c is >= ' ' and <= '~'),"canonical");
        return s;
    }
    private static string? OptionalText(JsonElement e)=>e.ValueKind==JsonValueKind.Null?null:Text(e);
    private static string Pin(JsonElement e)
    {
        string s=Text(e);
        Need(PinnedSyntheticInput.IsPin(s),"pin");
        return s;
    }
    private static bool Bool(JsonElement e)=>e.GetBoolean();
    private static byte[] Capture(string root,Role role)
    {
        var b=PinnedSyntheticInput.Read(Path.Combine(root,role.Name),role.Size,role.Pin,"paired portfolio role");
        Need(b.Length==role.Size);
        return b;
    }
    private static (string Line,string Pin)[] Lines(byte[] b,int count)
    {
        Need(b.Length is >0 and <=MaxState && b[^1]==(byte)'\n' && b.All(c=>c==(byte)'\n' || c is >=32 and <=126),"physical");
        var decoded=Utf8.GetString(b).Split('\n');
        Need(decoded.Length==count+1 && decoded[^1]=="" && decoded.Take(count).All(s=>s.Length is >0 and <=600),"physical");
        return decoded.Take(count).Select(l=>(l,H(Utf8.GetBytes(l+"\n")))).ToArray();
    }
    private static Frontier ReadFrontier(JsonElement[] f)
    {
        Need(f.Length==6);
        var v=new Frontier(Text(f[0]),Int(f[1]),Long(f[2]),Text(f[3]),Text(f[4]),Pin(f[5]));
        Need(v.Phase is "old" or "fresh" && v.Line is >=1 and <=4 && v.Seq>0 &&
            v.Event<=v.Received && v.Received-v.Event<=TimeSpan.FromMilliseconds(Age),"clocksOrCut");
        return v;
    }

    private static Enrolled LoadEnrollment(string root)
    {
        PathCheck(root);
        byte[] raw=PinnedSyntheticInput.Read(Path.Combine(root,"enrollment.json"),MaxState,EnrollmentPin,"paired portfolio enrollment");
        using var doc=Doc(raw);
        var e=doc.RootElement;
        Keys(e,"schemaVersion","kind","portfolio","roles");
        Need(Int(e.GetProperty("schemaVersion"))==1 && Text(e.GetProperty("kind"))=="pairedPaperPortfolioEnrollment" &&
            Text(e.GetProperty("portfolio"))==Portfolio);
        var roles=Arr(e.GetProperty("roles"),Names.Length).Select((v,i)=>
        {
            var a=Arr(v,3);
            var size=Int(a[1]);
            Need(Text(a[0])==Names[i] && size is >=1 and <=MaxState);
            return new Role(Names[i],size,Pin(a[2]));
        }).ToArray();
        using var policy=Doc(Capture(root,roles[0]));
        var p=policy.RootElement;
        Keys(p,"schemaVersion","kind","portfolio","account","owner","source","venue","epoch","maxQuoteAgeMs",
            "stateByteLimit","books","sharedAdmission","operatingAuthority","cohorts");
        Need(Int(p.GetProperty("schemaVersion"))==1 && Text(p.GetProperty("kind"))=="pairedPaperPortfolioRehearsalV1" &&
            Scope.SequenceEqual(new[]{"portfolio","account","owner","source","venue","epoch"}.Select(n=>Text(p.GetProperty(n)))) &&
            Int(p.GetProperty("maxQuoteAgeMs"))==Age && Int(p.GetProperty("stateByteLimit"))==MaxState &&
            Text(p.GetProperty("sharedAdmission"))=="unavailable" && !Bool(p.GetProperty("operatingAuthority")));
        foreach(var (entry,i) in Arr(p.GetProperty("books"),2).Select((row,i)=>(Arr(row,4),i)))
        {
            var book=Specs[i];
            Need(Text(entry[0])==book.Key && Text(entry[1])==book.Instrument && Text(entry[2])==book.Owner &&
                Int(entry[3])==book.Cap);
        }
        var declared=Arr(p.GetProperty("cohorts"),2).Select(Pin).ToArray();
        var cuts=Lines(Capture(root,roles[1]),5).Select((item,i)=>
        {
            using var row=Doc(Utf8.GetBytes(item.Line+"\n"));
            var c=row.RootElement;
            Keys(c,"cut","observedReceiverUtc","own");
            int cut=Int(c.GetProperty("cut"));
            string receiver=Text(c.GetProperty("observedReceiverUtc"));
            Need(cut==i+1);
            var local=Arr(c.GetProperty("own"),2).Select((entry,j)=>
            {
                var values=Arr(entry,7);
                Need(Text(values[0])==Specs[j].Key);
                var f=ReadFrontier(values[1..]);
                Need(f.ReceivedUtc==receiver && f.Phase==(cut<5?"old":"fresh") && f.Line==(cut<5?cut:1),"crossCohort");
                return f;
            }).ToArray();
            return new Cohort(cut,receiver,item.Pin,local);
        }).ToArray();
        Need(cuts[3..].Select(c=>c.Pin).SequenceEqual(declared));
        Need(cuts.SelectMany(c=>c.Own.Select(x=>x.RawPin)).Distinct(StringComparer.Ordinal).Count()==10);
        for(int i=1;i<cuts.Length;i++)for(int j=0;j<2;j++)
        {
            var earlier=cuts[i-1].Own[j];var current=cuts[i].Own[j];
            Need(current.Event>earlier.Event && current.Received>earlier.Received && current.Seq>earlier.Seq,"clocksOrCut");
        }
        return new Enrolled(roles,cuts);
    }

    private static BookIngress Ingress(string root,Enrolled manifest,BookSpec spec,bool fresh,Stats stats)
    {
        string scope=fresh?"fresh":"old";
        int count=fresh?1:4, start=fresh?5:1;
        string Prefix(string name)=>$"{spec.Key}-{scope}-{name}";
        var rawQuotes=Lines(Capture(root,manifest.Get(Prefix("quotes.jsonl"))),count);
        var quotes=new QuoteReplayReader(Age).Read(rawQuotes.Select(l=>l.Line)).ToArray();
        Need(quotes.Length==count);
        var observed=quotes.Select((audit,i)=>
        {
            var quote=audit.Quote;
            var actual=new Frontier(scope,checked((int)audit.Line),quote.Sequence,Utc(quote.EventAtUtc),Utc(quote.ReceivedAtUtc),rawQuotes[i].Pin);
            ++stats.OwnedQuotes;
            Need(audit.EntryDataReady && quote.Source==Source && quote.Instrument==spec.Instrument &&
                actual==manifest.Find(spec,scope,i+1),"causalOwnReceipt");
            return new QuoteCut(audit,actual);
        }).ToArray();
        using var plan=Doc(Capture(root,manifest.Get(Prefix("actions.json"))));
        var p=plan.RootElement;
        Keys(p,"schemaVersion","kind","key","instrument","phase","nativeActions","pauseAtCut");
        Need(Int(p.GetProperty("schemaVersion"))==1 && Text(p.GetProperty("kind"))=="pairedPaperBookActions" &&
            Text(p.GetProperty("key"))==spec.Key && Text(p.GetProperty("instrument"))==spec.Instrument &&
            Text(p.GetProperty("phase"))==scope && OptionalInt(p.GetProperty("pauseAtCut"))==(fresh?null:4));
        int actions=fresh?(spec.Key=="A"?0:1):(spec.Key=="A"?3:4);
        var offers=Arr(p.GetProperty("nativeActions"),actions).Select((row,i)=>
        {
            var r=Arr(row,7);int idx=Int(r[0]);int line=Int(r[1]);
            Need(idx==start+i && line>=1 && line<=count);
            var a=Action(line,Text(r[2]),Text(r[3]),Text(r[4]),OptionalText(r[5]),OptionalInt(r[6]));
            Need(!fresh || (spec.Key=="B" && a.Type=="confirmCancel"));
            return new Offered(idx,a);
        }).ToArray();
        Need(offers.Select(a=>a.Action.Line).SequenceEqual(offers.Select(a=>a.Action.Line).Order()));
        return new BookIngress(observed,offers);
    }
}
