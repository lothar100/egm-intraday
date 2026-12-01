using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.OrderTifEvidence;

internal static partial class Study
{
    private const string Domain="egm-synthetic-native-order-tif-v1", Protocol="order-tif-1";
    private const string Origin="2035-09-08T12:00:00.0000000Z", UtcFormat="yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'";
    private const string Clock="exactOwnNativeQuoteReceiverOffsetTicks";
    private const string Error="Invalid sealed synthetic paper order time-in-force evidence.";
    private const int Count=10, Age=250, Capacity=6, Ceiling=800;
    private const long ScopeEnd=14_000_000;
    private static readonly long OriginTicks=Time(Origin);
    private static readonly MarketKey Market=new("SYNTH-ORDER-TIF","VENUE-ORDER-TIF","synthetic-order-tif-quotes","order-tif-v1","fictionalCents");
    private static readonly OwnerKey Owner=new("fixture-order-tif-account","order-tif-paper-book","fixture-order-tif-owner");
    private static readonly JsonSerializerOptions Wire=new(QuoteReplayReader.Json)
    {
        MaxDepth=13, PropertyNameCaseInsensitive=false, AllowDuplicateProperties=false,
        UnmappedMemberHandling=JsonUnmappedMemberHandling.Disallow, RespectRequiredConstructorParameters=true, RespectNullableAnnotations=true
    };
    private static readonly JsonDocumentOptions Doc=new(){MaxDepth=13,AllowDuplicateProperties=false};
    private static readonly Regex Major=new(@"\A(?:0|[1-9][0-9]{0,3})\.[0-9]{2}\z",RegexOptions.CultureInvariant);
    private static readonly Dictionary<string,Enrollment> Profiles=new(StringComparer.Ordinal)
    {
        ["expiry-receiver-equal"]=new("c3aa114812c6d9b495007693ed49f812a56b142f6e9c8e36e575a9856887f618","policy/expiry-receiver-equal"),
        ["expiry-stale-receiver-equal"]=new("edd6edcca7cb2693dfc040a4294e249c6c30742cceb26f721924bd384bd7ec82","policy/expiry-stale-receiver-equal"),
        ["expiry-not-observed"]=new("64c2052fbcb16e7a664a256cb9e51206e17dd259abf2e35c1cf0708562cf1e8f","policy/expiry-not-observed"),
    };

    private sealed record MarketKey(string Instrument,string Venue,string QuoteSource,string MarketEpoch,string Currency);
    private sealed record OwnerKey(string Account,string Book,string Owner);
    private sealed record Enrollment(string Pin,string Policy);
    private sealed record PlanRole(string Role,int Bytes,string Sha256);
    private sealed record Plan(int SchemaVersion,string Domain,MarketKey Market,OwnerKey Owner,
        string Profile,string ProtocolVersion,int FirstPhysicalCut,int LastPhysicalCut,PlanRole[] Roles);
    private sealed record Contract(int SchemaVersion,string Domain,MarketKey Market,OwnerKey Owner,string ProtocolVersion,
        string OriginAtUtc,int PhysicalQuoteCount,string ClockBasis,int QuoteAgeMs,long LocalOpenExclusiveLimitTicks,
        int MaxPotentialUnits,int OpeningHeld,string? OpeningWorking,int NominalFixtureCeilingCents,int PriceMultiplier,
        string ApprovedTimeInForce,string ExpiryRule,string BlockedQuotePolicy,bool ExternalAuthority,bool SyntheticOnly,
        string GlobalEntryControlRequired,string MissingProofPolicy);
    private sealed record OrderKey(string Family,int Generation,string OrderId);
    private sealed record Term(OrderKey Order,string IntentId,string SubmitNativeId,string Side,int Quantity,int LimitCents,
        int AcceptedQuotePhysicalCut,string AcceptedQuoteLfSha256,long RequiredActualAcceptingReceiptTicks,
        long DeadlineReceiverOffsetTicks,string ExpiryCancelNativeId);
    private sealed record Policy(int SchemaVersion,string Domain,MarketKey Market,OwnerKey Owner,string Profile,string ProtocolVersion,
        string QuoteSha256,string ClockBasis,int NominalFixtureCeilingCents,long LocalOpenExclusiveLimitTicks,Term[] Orders);
    private sealed record CutWire(int SchemaVersion,string Domain,MarketKey Market,OwnerKey Owner,int PhysicalCut,int NativeQuoteSequence,
        string NativeQuoteLfSha256,long EventOffsetTicks,long ReceiverOffsetTicks,bool Terminal,ActionWire[] OrdinaryActions);
    private sealed record ActionWire(string Kind,string ActionId,OrderKey Order,int? Units,string? Side,string? LinkedAcceptedSubmitId,
        string? LinkedCancelRequestIdentity,int PhysicalActionOrdinal,int PhysicalCut,int NativeQuoteSequence,string NativeQuoteLfSha256,
        long QuoteEventTicks,long QuoteReceiverTicks);
    private sealed record Quote(int Cut,QuoteAudit Native,long Event,long Receiver,int Bid,int Ask,string Sha256);
    private sealed record Cut(Quote Quote,ActionWire[] OrdinaryActions);
    private sealed record Prepared(string Profile,Dictionary<OrderKey,Term> Terms,string QuotePin,string[] QuoteLines,Cut[] Cuts);

    private static InvalidDataException Bad()=>new(Error);
    private static void Need([System.Diagnostics.CodeAnalysis.DoesNotReturnIf(false)] bool check){if(!check)throw Bad();}
    private static bool Id(string? s)=>s is {Length:>=1 and <=64} && s.All(c=>char.IsAsciiLetterOrDigit(c)||c=='-');
    private static bool Scoped(string type,int schema,string domain,MarketKey market,OwnerKey owner)=>
        schema==1 && domain==Domain+"/"+type && market==Market && owner==Owner;
    private static string Pin(string s)=>PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(s));
    private static long Time(string? s)
    {
        if(s is not {Length:28} || !DateTimeOffset.TryParseExact(s,UtcFormat,CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal|DateTimeStyles.AdjustToUniversal,out var time))throw Bad();
        return time.UtcTicks;
    }
    private static int Cents(decimal p)
    {
        decimal cents=checked(p*100m);
        Need(cents is >=1 and <=100_000 && decimal.Truncate(cents)==cents);
        return checked((int)cents);
    }
    private static int ReadPrice(JsonElement v)
    {
        Need(v.ValueKind==JsonValueKind.Number && Major.IsMatch(v.GetRawText()) && v.TryGetDecimal(out _));
        return Cents(v.GetDecimal());
    }
    private static T Read<T>(string raw) where T:class=>JsonSerializer.Deserialize<T>(raw,Wire)??throw Bad();
    private static string[] Lines(byte[] raw,int count,int maxLine)
    {
        Need(raw.Length>1 && raw[^1]==10 && raw.All(c=>c is (>=32 and <=126) or 10));
        var lines=Encoding.ASCII.GetString(raw)[..^1].Split('\n');
        Need(lines.Length==count && lines.All(l=>l.Length>0 && l.Length<=maxLine));
        return lines;
    }

    private static Quote[] Quotes(string[] lines)
    {
        long lastEvent=0,lastReceiver=0;
        var evidence=new (long E,long R,int Bid,int Ask)[Count];
        for(int i=0;i<lines.Length;i++)
        {
            using var doc=JsonDocument.Parse(lines[i],Doc);
            var r=doc.RootElement;
            Need(r.EnumerateObject().Select(x=>x.Name).SequenceEqual(new[]{"schemaVersion","source","instrument","sequence","kind",
                "eventAtUtc","receivedAtUtc","bid","ask","marketStatus"},StringComparer.Ordinal) &&
                r.GetProperty("schemaVersion").GetInt32()==1 && r.GetProperty("source").GetString()==Market.QuoteSource &&
                r.GetProperty("instrument").GetString()==Market.Instrument && r.GetProperty("sequence").GetInt32()==i+1 &&
                r.GetProperty("kind").GetString()==(i==0?"snapshot":"update") &&
                r.GetProperty("marketStatus").GetString()==(i==Count-1?"closed":"open"));
            long e=Time(r.GetProperty("eventAtUtc").GetString())-OriginTicks, rx=Time(r.GetProperty("receivedAtUtc").GetString())-OriginTicks;
            int bid=ReadPrice(r.GetProperty("bid")),ask=ReadPrice(r.GetProperty("ask"));
            Need(e>lastEvent && rx>lastReceiver && e<=rx && rx<ScopeEnd && bid<ask);
            evidence[i]=(lastEvent=e,lastReceiver=rx,bid,ask);
        }
        var result=new QuoteReplayReader(Age).Read(lines).Select((audit,i)=>
        {
            var q=audit.Quote;var e=evidence[i];
            var expected=i==Count-1?QuoteResult.MarketClosed:e.R-e.E>Age*TimeSpan.TicksPerMillisecond?QuoteResult.StaleQuote:QuoteResult.Ready;
            Need(audit.Line==i+1 && q.Sequence==i+1 && q.Source==Market.QuoteSource && q.Instrument==Market.Instrument &&
                audit.Result==expected && audit.EntryDataReady==(expected==QuoteResult.Ready) &&
                q.EventAtUtc.UtcTicks-OriginTicks==e.E && q.ReceivedAtUtc.UtcTicks-OriginTicks==e.R &&
                Cents(q.Bid)==e.Bid && Cents(q.Ask)==e.Ask);
            return new Quote(i+1,audit,e.E,e.R,e.Bid,e.Ask,Pin(lines[i]+"\n"));
        }).ToArray();
        Need(result.Length==Count);
        return result;
    }

    private static Prepared Prepare(string[] args,bool requireEnrolled)
    {
        Need(args.Length==10 && Enumerable.Range(0,5).All(i=>PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths=Enumerable.Range(0,5).Select(i=>args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count()==5 && paths.All(p=>Path.IsPathFullyQualified(p) &&
            Path.GetFullPath(p)==p && !p.Contains("//",StringComparison.Ordinal)));
        if(requireEnrolled)Need(Profiles.Values.Any(x=>x.Pin==args[9]));
        byte[] Capture(int i,int max,string role)=>PinnedSyntheticInput.Read(paths[i],max,args[2*i+1],role);
        var plan=Read<Plan>(Lines(Capture(4,1700,"plan"),1,1700)[0]);
        Need(Scoped("plan",plan.SchemaVersion,plan.Domain,plan.Market,plan.Owner) && plan.ProtocolVersion==Protocol &&
            plan.FirstPhysicalCut==1 && plan.LastPhysicalCut==Count && plan.Roles.Length==4);
        if(!Profiles.TryGetValue(plan.Profile,out var registered) || requireEnrolled && args[9]!=registered.Pin)throw Bad();
        string[] names=["contract","quotes","frontiers",registered.Policy];
        int[] cap=[2000,4200,12200,2500];var raw=new byte[4][];
        for(int i=0;i<4;i++)
        {
            var r=plan.Roles[i];
            Need(r is not null && r.Role==names[i] && r.Bytes>0 && r.Bytes<=cap[i] && r.Sha256==args[2*i+1]);
            raw[i]=Capture(i,cap[i],r.Role);Need(raw[i].Length==r.Bytes);
        }
        var config=Read<Contract>(Lines(raw[0],1,2000)[0]);
        Need(Scoped("contract",config.SchemaVersion,config.Domain,config.Market,config.Owner) && config is
            {ProtocolVersion:Protocol,OriginAtUtc:Origin,PhysicalQuoteCount:Count,ClockBasis:Clock,QuoteAgeMs:Age,LocalOpenExclusiveLimitTicks:ScopeEnd,
            MaxPotentialUnits:Capacity,OpeningHeld:0,OpeningWorking:null,NominalFixtureCeilingCents:Ceiling,PriceMultiplier:1,
            ApprovedTimeInForce:"syntheticAbsoluteReceiverDeadlineOnly",
            ExpiryRule:"firstSameScopePhysicalReceiverAtOrAfterDeadlineWithExactAcceptedWorkingOrder",
            BlockedQuotePolicy:"staleStillAuthoritativeOwnReceiverForCancelOnlyNeverPriceAction",ExternalAuthority:false,
            SyntheticOnly:true,GlobalEntryControlRequired:"open",
            MissingProofPolicy:"withholdAndDoNotInferFillCancelOrExpiryFromSourceOnlyEvidence"});
        var qraw=Lines(raw[1],Count,600);
        var q=Quotes(qraw);
        var policy=Read<Policy>(Lines(raw[3],1,2500)[0]);
        Need(Scoped("policy",policy.SchemaVersion,policy.Domain,policy.Market,policy.Owner) && policy.ProtocolVersion==Protocol &&
            plan.Profile==policy.Profile && policy.QuoteSha256==args[3] && policy.ClockBasis==Clock &&
            policy.NominalFixtureCeilingCents==Ceiling && policy.LocalOpenExclusiveLimitTicks==ScopeEnd && policy.Orders.Length==2);
        var versions=new Dictionary<OrderKey,Term>();var ids=new HashSet<string>(StringComparer.Ordinal);
        var nativeOrders=new HashSet<string>(StringComparer.Ordinal);var intentIds=new HashSet<string>(StringComparer.Ordinal);
        for(int i=0;i<policy.Orders.Length;i++)
        {
            var t=policy.Orders[i];
            Need(t is not null && t.Order is { } key && key.Generation==i+1 && Id(key.Family) && Id(key.OrderId) &&
                nativeOrders.Add(key.OrderId) && Id(t.IntentId) && intentIds.Add(t.IntentId) && Id(t.SubmitNativeId) &&
                Id(t.ExpiryCancelNativeId) && ids.Add(t.ExpiryCancelNativeId) && t.Side=="buy" && t.Quantity is >=1 and <=Capacity &&
                t.LimitCents is >=1 and <=Ceiling && checked(t.LimitCents*t.Quantity)<=Ceiling &&
                t.AcceptedQuotePhysicalCut>0 && t.AcceptedQuotePhysicalCut<Count);
            var anchor=q[t.AcceptedQuotePhysicalCut-1];
            Need(anchor.Native.EntryDataReady && anchor.Sha256==t.AcceptedQuoteLfSha256 && anchor.Receiver==t.RequiredActualAcceptingReceiptTicks &&
                t.DeadlineReceiverOffsetTicks>anchor.Receiver && t.DeadlineReceiverOffsetTicks<ScopeEnd &&
                (i==0 || t.Order.Family==policy.Orders[0].Order.Family && t.AcceptedQuotePhysicalCut>policy.Orders[0].AcceptedQuotePhysicalCut) &&
                versions.TryAdd(t.Order,t));
        }
        var front=Lines(raw[2],Count,2100);
        var result=new Cut[Count];var submits=new HashSet<OrderKey>();int ordinal=0;
        for(int i=0;i<Count;i++)
        {
            var a=Read<CutWire>(front[i]);var quote=q[i];
            Need(Scoped("native-cut",a.SchemaVersion,a.Domain,a.Market,a.Owner) && a.PhysicalCut==quote.Cut &&
                a.NativeQuoteSequence==quote.Cut && a.NativeQuoteLfSha256==quote.Sha256 && a.EventOffsetTicks==quote.Event &&
                a.ReceiverOffsetTicks==quote.Receiver && a.Terminal==(i==Count-1) && a.Terminal==(quote.Native.Result==QuoteResult.MarketClosed) &&
                a.OrdinaryActions.Length<=1 && (a.OrdinaryActions.Length==0 || quote.Native.EntryDataReady&&!a.Terminal));
            foreach(var command in a.OrdinaryActions)
            {
                Need(command is not null && command.Order is not null && command.PhysicalActionOrdinal==++ordinal && ordinal<=16 &&
                    command.PhysicalCut==quote.Cut && command.NativeQuoteSequence==quote.Cut && command.NativeQuoteLfSha256==quote.Sha256 &&
                    command.QuoteEventTicks==quote.Event && command.QuoteReceiverTicks==quote.Receiver &&
                    Id(command.ActionId) && ids.Add(command.ActionId));
                if(!versions.TryGetValue(command.Order,out var terms))throw Bad();
                if(command.Kind=="operatorSubmit")
                {
                    Need(terms.SubmitNativeId==command.ActionId && terms.Side==command.Side && terms.Quantity==command.Units &&
                        terms.AcceptedQuotePhysicalCut==quote.Cut && command.LinkedAcceptedSubmitId is null &&
                        command.LinkedCancelRequestIdentity is null && submits.Add(command.Order));
                }
                else
                {
                    Need(submits.Contains(command.Order) && command.LinkedAcceptedSubmitId==terms.SubmitNativeId &&
                        terms.AcceptedQuotePhysicalCut<quote.Cut && quote.Event>terms.RequiredActualAcceptingReceiptTicks &&
                        quote.Receiver>terms.RequiredActualAcceptingReceiptTicks && command.Side is null);
                    Need(command.Kind=="executionFillNotice" && command.Units is >=1 && command.Units<=terms.Quantity &&
                        command.LinkedCancelRequestIdentity is null ||
                        command.Kind=="executionCancelConfirmNotice" && command.Units is null &&
                        command.LinkedCancelRequestIdentity==terms.ExpiryCancelNativeId);
                }
            }
            result[i]=new(quote,a.OrdinaryActions);
        }
        Need(submits.Count==versions.Count);
        // A structural refusal above cannot construct or execute a native order processor.
        return new(plan.Profile,versions,args[3],qraw,result);
    }
}
