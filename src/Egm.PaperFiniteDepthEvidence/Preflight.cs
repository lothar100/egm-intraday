using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;

namespace Egm.PaperFiniteDepthEvidence;

internal static partial class FiniteDepth
{
    private const string Domain="egm-synthetic-conserved-depth-v1";
    private const string Venue="VENUE-DEMO", Instrument="DEMO", NativeSource="synthetic-conserved-depth";
    private const int NativeAge=250, Cap=6;
    private static readonly JsonSerializerOptions Json=new(QuoteReplayReader.Json){MaxDepth=9};
    private static readonly JsonDocumentOptions Wire=new(){AllowDuplicateProperties=false,MaxDepth=9};
    private sealed record Scope(string Venue,string Instrument,string NativeSource);
    private sealed record RawPlan(int SchemaVersion,string Domain,string Run,string Venue,string Instrument,string NativeSource,
        string QuoteSha256,string DepthSha256,int FixtureEntryCapUnits,int MaxNativeQuoteAgeMs,JsonElement[] Actions);
    private sealed record RawDepth(int SchemaVersion,string Domain,string Run,string Source,Scope Scope,
        string QuoteSha256,RawRow[] Rows);
    private sealed record RawRow(int PhysicalLine,string RawQuoteLfSha256,long Sequence,string NativeReceivedAtUtc,JsonElement Observation);
    private sealed record Offer(int Generation,string ObservationId,int AskCents,int Units,DateTimeOffset SourceAt,DateTimeOffset ReceivedAt);
    private sealed record Control(PaperAction Action,int? Limit,DateTimeOffset? Deadline);
    private sealed record PreparedCut(QuoteAudit Audit,string? Discard,Offer? Activate,bool Pending,bool Ignore,Control? Command);
    private sealed record Prepared(string Run,string QuoteSha,string DepthSha,string PlanSha,string[] Quotes,PreparedCut[] Rows);

    private static InvalidDataException Refuse()=>new("Invalid sealed synthetic depth evidence.");
    private static void Need(bool ok){if(!ok)throw Refuse();}
    private static bool Tag(string? value)=>value is {Length:>0 and <=24} &&
        value.All(c=>char.IsAsciiLetterOrDigit(c)||c=='-'||c=='_');
    private static string S(JsonElement obj,string key)=>obj.GetProperty(key).GetString()??throw Refuse();

    private static string Ascii(byte[] raw)
    {
        Need(raw.Length>0 && raw.All(c=>c is >=32 and <=126 || c==10) && raw[^1]==10);
        return Encoding.ASCII.GetString(raw);
    }

    private static void Keys(JsonElement item,params string[] keys)
    {
        Need(item.ValueKind==JsonValueKind.Object);
        var names=item.EnumerateObject().Select(p=>p.Name).ToArray();
        Need(names.Length==keys.Length && names.ToHashSet(StringComparer.Ordinal).SetEquals(keys));
    }

    private static int Int(JsonElement obj,string key,int low,int high)
    {
        var el=obj.GetProperty(key);
        Need(el.ValueKind==JsonValueKind.Number);
        if(!el.TryGetInt32(out int n) || n<low || n>high ||
            el.GetRawText()!=n.ToString(CultureInfo.InvariantCulture))throw Refuse();
        return n;
    }

    private static DateTimeOffset Clock(string s)
    {
        if(s.Length!=28 || !DateTimeOffset.TryParseExact(s,"yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'",
            CultureInfo.InvariantCulture,DateTimeStyles.AssumeUniversal|DateTimeStyles.AdjustToUniversal,out var time))
            throw Refuse();
        return time;
    }

    private static T Decode<T>(byte[] raw) where T:class
    {
        var text=Ascii(raw);
        Need(text[..^1].IndexOf('\n')<0);
        return JsonSerializer.Deserialize<T>(raw,Json)??throw Refuse();
    }

    private static int Cents(decimal p)
    {
        Need(p is >=-10000m and <=10000m);
        decimal n=p*100;
        Need(decimal.Truncate(n)==n);
        return checked((int)n);
    }

    private static Prepared Prepare(string[] args)
    {
        Need(args.Length==6 && PinnedSyntheticInput.IsPin(args[1]) &&
            PinnedSyntheticInput.IsPin(args[3]) && PinnedSyntheticInput.IsPin(args[5]));
        var qbytes=PinnedSyntheticInput.Read(args[0],64<<10,args[1],"depth quotes");
        var dbytes=PinnedSyntheticInput.Read(args[2],16<<10,args[3],"depth sidecar");
        var pbytes=PinnedSyntheticInput.Read(args[4],8<<10,args[5],"depth plan");
        var lines=Ascii(qbytes)[..^1].Split('\n');
        Need(lines.Length is >=2 and <=32 && lines.All(s=>s.Length is >=1 and <=1024));
        for(int i=0;i<lines.Length;i++)
        {
            using var literal=JsonDocument.Parse(lines[i],Wire);
            var r=literal.RootElement;
            _=Clock(S(r,"eventAtUtc"));_=Clock(S(r,"receivedAtUtc"));
        }
        var audits=new QuoteReplayReader(NativeAge).Read(lines).ToArray();
        Need(audits.Length==lines.Length && audits.All(a=>
            a.Quote.Source==NativeSource && a.Quote.Instrument==Instrument &&
            Math.Abs(Cents(a.Quote.Bid))<=1000000 && Math.Abs(Cents(a.Quote.Ask))<=1000000));
        var plan=Decode<RawPlan>(pbytes);
        var depth=Decode<RawDepth>(dbytes);
        Need(plan is {SchemaVersion:1,Domain:Domain+"/plan",Venue:Venue,Instrument:Instrument,NativeSource:NativeSource,
            FixtureEntryCapUnits:Cap,MaxNativeQuoteAgeMs:NativeAge,Actions.Length:<=8} && Tag(plan.Run) &&
            plan.QuoteSha256==args[1] && plan.DepthSha256==args[3] &&
            depth is {SchemaVersion:1,Domain:Domain+"/depth",Source:"authored-depth",
                Scope:{Venue:Venue,Instrument:Instrument,NativeSource:NativeSource}} &&
            depth.Run==plan.Run && depth.QuoteSha256==args[1] && depth.Rows.Length==lines.Length);
        var controls=PrepareControls(plan.Actions,audits);
        var rows=new PreparedCut[lines.Length];var offers=new List<Offer>();
        var ids=new HashSet<string>(StringComparer.Ordinal);
        Offer? active=null,pending=null;
        for(int i=0;i<rows.Length;i++)
        {
            var a=audits[i];var raw=depth.Rows[i]??throw Refuse();
            Need(raw.PhysicalLine==i+1 && raw.Sequence==a.Quote.Sequence &&
                raw.RawQuoteLfSha256==PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(lines[i]+"\n")) &&
                Clock(raw.NativeReceivedAtUtc)==a.Quote.ReceivedAtUtc);
            var obs=raw.Observation;string kind=S(obs,"kind");
            // Structural admission checks even the final role and does not
            // depend on what the native processor would do at earlier cuts.
            Offer? item=null;
            if(kind=="issue")
            {
                Keys(obs,"kind","generation","observationId","askCents","displayUnits","sourceAtUtc","receivedAtUtc");
                int gen=Int(obs,"generation",1,32);
                var id=S(obs,"observationId");int price=Int(obs,"askCents",1,1000000);
                var source=Clock(S(obs,"sourceAtUtc"));var received=Clock(S(obs,"receivedAtUtc"));
                Need(a.EntryDataReady && gen==offers.Count+1 && Tag(id) && ids.Add(id) &&
                    price==Cents(a.Quote.Ask) && source<=received && (offers.Count==0 || received>=offers[^1].ReceivedAt));
                item=new(gen,id,price,Int(obs,"displayUnits",0,16),source,received);
                offers.Add(item);
            }
            else if(kind=="reference")
            {
                Keys(obs,"kind","generation","observationId","displayUnits");
                int gen=Int(obs,"generation",1,32);Need(gen<=offers.Count);
                item=offers[gen-1];
                Need(S(obs,"observationId")==item.ObservationId && Int(obs,"displayUnits",0,16)==item.Units);
            }
            else
            {
                Need(kind=="noObservation");Keys(obs,"kind");
            }
            bool ignored=a.Result is QuoteResult.Duplicate or QuoteResult.OutOfOrder;
            if(ignored)
            {
                Need(kind!="issue" && controls[i] is null);
                rows[i]=new(a,null,null,pending is not null,true,null);
                continue;
            }
            string? discard=null;Offer? activate=null;
            if(!a.EntryDataReady)
            {
                if(active is not null)discard=a.Result==QuoteResult.SequenceGap?"nativeSequenceGap":"nativeQuoteInvalidated";
                active=pending=null;
            }
            else
            {
                int price=Cents(a.Quote.Ask);
                if(active is not null && active.AskCents!=price){discard="priceChanged";active=null;}
                if(pending is not null && pending.AskCents!=price)pending=null;
                if(kind=="issue")
                {
                    Need(pending is null);
                    if(item!.ReceivedAt<=a.Quote.ReceivedAtUtc)activate=item;
                    else pending=item;
                }
                else if(kind=="reference" && pending is not null && ReferenceEquals(pending,item) &&
                    pending.ReceivedAt<=a.Quote.ReceivedAtUtc)
                {
                    activate=pending;pending=null;
                }
                if(activate is not null)
                {
                    if(active is not null)discard="replaced";
                    active=activate;
                }
            }
            rows[i]=new(a,discard,activate,pending is not null,false,controls[i]);
        }
        return new(plan.Run,args[1],args[3],args[5],lines,rows);
    }

    private static Control?[] PrepareControls(JsonElement[] plans,QuoteAudit[] audits)
    {
        var result=new Control?[audits.Length];int previous=0;
        var ids=new HashSet<string>(StringComparer.Ordinal);
        var orders=new HashSet<string>(StringComparer.Ordinal);
        foreach(var p in plans)
        {
            string type=S(p,"type"),id=S(p,"id"),orderId=S(p,"orderId");
            int line=Int(p,"line",1,audits.Length);
            Need(line>previous && Tag(id) && Tag(orderId) && ids.Add(id));
            if(type=="submit")
            {
                Keys(p,"line","type","id","orderId","side","units","limitCents","deadlineAtUtc");
                int units=Int(p,"units",1,Cap),limit=Int(p,"limitCents",1,1000000);
                var deadline=Clock(S(p,"deadlineAtUtc"));
                Need(S(p,"side")=="buy" && orders.Add(orderId) && deadline>=audits[line-1].Quote.ReceivedAtUtc);
                result[line-1]=new(new(line,type,id,orderId,"buy",units),limit,deadline);
            }
            else
            {
                Keys(p,"line","type","id","orderId");
                Need(type is "requestCancel" or "confirmCancel" && orders.Contains(orderId));
                result[line-1]=new(new(line,type,id,orderId,null,null),null,null);
            }
            previous=line;
        }
        return result;
    }
}
