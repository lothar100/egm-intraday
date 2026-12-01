using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.FlowNeutralEntryStopEvidence;

internal static partial class Study
{
    private const string Domain="egm-synthetic-flow-neutral-native-stop-v1", Version="drawdown-cents-v1";
    private const string Origin="2035-08-14T12:00:00.0000000Z", UtcFormat="yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'";
    private const string Observer="synthetic-local-settlement-observer";
    private const string Error="Invalid sealed synthetic flow-neutral native entry-stop evidence.";
    private const int Count=12, Age=250, MaxUnits=6, Opening=10000;
    private static readonly long OriginTicks=Utc(Origin);
    private static readonly MarketKey Market=new("SYNTH-FLOW-NEUTRAL","VENUE-FLOW-NEUTRAL","synthetic-drawdown-quotes","drawdown-stop-v1","fictionalCents");
    private static readonly OwnerKey Owner=new("fixture-drawdown-account","drawdown-paper-book","synthetic-risk-owner");
    private static readonly JsonSerializerOptions Wire=new(QuoteReplayReader.Json)
    {
        MaxDepth=13, PropertyNameCaseInsensitive=false, AllowDuplicateProperties=false,
        UnmappedMemberHandling=JsonUnmappedMemberHandling.Disallow, RespectRequiredConstructorParameters=true, RespectNullableAnnotations=true
    };
    private static readonly JsonDocumentOptions Doc=new(){MaxDepth=13,AllowDuplicateProperties=false};
    private static readonly Regex Major=new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,8})?\z",RegexOptions.CultureInvariant);
    private static readonly Regex Integer=new(@"\A[1-9][0-9]{0,5}\z",RegexOptions.CultureInvariant);
    private static readonly Dictionary<string,Enrollment> Profiles=new(StringComparer.Ordinal)
    {
        ["settled-equality"]=new("c3a2c4aa315c2e4decd101af523cc5843de0f0bf13ea919ed9878ffca962d779",21,"flows/settled","actions/full"),
        ["no-flow-equality"]=new("d566fdccb383a3bf8dac135d5d2840050c8477027508e839e7b0ff705058f85a",21,"flows/explicit-none","actions/full"),
        ["settled-one-below"]=new("5ce09576b62ee68c02fcc354cc205f0bb7f2fc454b13a4dc30d385de86d913af",22,"flows/settled","actions/short-after-entry"),
    };

    private sealed record MarketKey(string Instrument,string Venue,string QuoteSource,string Epoch,string Currency);
    private sealed record OwnerKey(string Account,string Book,string Owner);
    private sealed record Enrollment(string Pin,int Threshold,string Flows,string Actions);
    private sealed record PlanRole(string Role,int Bytes,string Sha256);
    private sealed record Plan(int SchemaVersion,string Domain,MarketKey Market,OwnerKey Owner,string ContractVersion,
        string Profile,int FirstPhysicalCut,int LastPhysicalCut,JsonElement ThresholdCents,PlanRole[] Roles);
    private sealed record Contract(int SchemaVersion,string Domain,MarketKey Market,OwnerKey Owner,string ContractVersion,
        string OriginAtUtc,string FlowEvidenceSource,int PhysicalCuts,JsonElement MaxQuoteAgeMs,int MaxPotentialUnits,
        JsonElement OpeningFictionalCashCents,int OpeningHeld,string? OpeningWorkingOrder,int PricingMultiplier,string MoneyUnit,
        string BookedTradingCashBasis,string HeldMarkBasis,string DrawdownBasis,string CutPriority,string FlowBasis,string DrainBasis,
        string ReportBasis,bool SyntheticOnly,bool FinancialOrDeploymentAuthority);
    private sealed record FlowRoster(int SchemaVersion,string Domain,MarketKey Market,OwnerKey Owner,string Source,string QuoteSha256,
        string Coverage,bool ExternalSourceClaimed,FlowWire[] Observations);
    private sealed record FlowWire(int Ordinal,string ObservationId,string FlowId,string Direction,string State,JsonElement AmountCents,
        int PhysicalCut,int NativeQuoteSequence,string NativeQuoteLfSha256,string SourceEventAtUtc,string ObservedReceiptAtUtc,string? MatchingPendingObservationId);
    private sealed record CutWire(int SchemaVersion,string Domain,MarketKey Market,OwnerKey Owner,int PhysicalCut,int NativeQuoteSequence,
        string NativeQuoteLfSha256,bool Terminal,ActionWire[] Actions);
    private sealed record ActionWire(string Kind,string NativeActionId,string OrderId,int OrderGeneration,string? Side,int? Units,
        string? OriginatingSubmitNativeId,int PhysicalCut,int NativeQuoteSequence,string NativeQuoteLfSha256,int PhysicalActionOrdinal);
    private sealed record Quote(int Cut,QuoteAudit Native,long Event,long Receipt,int Bid,int Ask,string Sha256);
    private sealed record Flow(FlowWire Wire,int Amount,long Source,long Receipt,int Delta);
    private sealed record Cut(Quote Quote,Flow? Flow,ActionWire[] Actions);
    private sealed record Prepared(string Profile,int Threshold,string QuoteSha256,string[] QuoteLines,Cut[] Cuts);

    private static InvalidDataException Bad()=>new(Error);
    private static void Need([System.Diagnostics.CodeAnalysis.DoesNotReturnIf(false)] bool check){if(!check)throw Bad();}
    private static bool Id(string? id)=>id is {Length:>=1 and <=64} && id.All(c=>char.IsAsciiLetterOrDigit(c)||c=='-');
    private static string Pin(string s)=>PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(s));
    private static long Utc(string? s)
    {
        if(s is not {Length:28} || !DateTimeOffset.TryParseExact(s,UtcFormat,CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal|DateTimeStyles.AdjustToUniversal,out var d))throw Bad();
        return d.UtcTicks;
    }
    private static int Cents(decimal p)
    {
        decimal q=checked(p*100m);
        Need(q is >=1 and <=100000 && decimal.Truncate(q)==q);
        return checked((int)q);
    }
    private static int ReadMajor(JsonElement v)
    {
        Need(v.ValueKind==JsonValueKind.Number && Major.IsMatch(v.GetRawText()) && v.TryGetDecimal(out _));
        return Cents(v.GetDecimal());
    }
    private static int ReadCents(JsonElement v)
    {
        Need(v.ValueKind==JsonValueKind.Number && Integer.IsMatch(v.GetRawText()) && v.TryGetInt32(out _));
        return v.GetInt32();
    }
    private static T From<T>(string s) where T:class=>JsonSerializer.Deserialize<T>(s,Wire)??throw Bad();
    private static string[] Lines(byte[] raw,int count,int limit)
    {
        Need(raw.Length>1 && raw[^1]==10 && raw.All(c=>c is (>=32 and <=126) or 10));
        var lines=Encoding.ASCII.GetString(raw)[..^1].Split('\n');
        Need(lines.Length==count && lines.All(x=>x.Length>0&&x.Length<=limit));
        return lines;
    }
    private static bool Bound(string type,int schema,string domain,MarketKey market,OwnerKey owner)=>
        schema==1 && domain==Domain+"/"+type && market==Market && owner==Owner;

    private static Quote[] ObserveRawQuotes(string[] lines)
    {
        var parsed=new (long Event,long Receipt,int Bid,int Ask)[Count];
        long oldReceipt=0,oldSource=0;
        for(int i=0;i<lines.Length;i++)
        {
            using var d=JsonDocument.Parse(lines[i],Doc);
            var r=d.RootElement;
            Need(r.EnumerateObject().Select(x=>x.Name).SequenceEqual(new[]{"schemaVersion","source","instrument","sequence","kind",
                "eventAtUtc","receivedAtUtc","bid","ask","marketStatus"},StringComparer.Ordinal) &&
                r.GetProperty("schemaVersion").GetInt32()==1 && r.GetProperty("source").GetString()==Market.QuoteSource &&
                r.GetProperty("instrument").GetString()==Market.Instrument && r.GetProperty("sequence").GetInt32()==i+1 &&
                r.GetProperty("kind").GetString()==(i==0?"snapshot":"update") &&
                r.GetProperty("marketStatus").GetString()==(i==Count-1?"closed":"open"));
            long e=Utc(r.GetProperty("eventAtUtc").GetString())-OriginTicks, t=Utc(r.GetProperty("receivedAtUtc").GetString())-OriginTicks;
            int bid=ReadMajor(r.GetProperty("bid")),ask=ReadMajor(r.GetProperty("ask"));
            Need(e>oldSource && t>oldReceipt && e<=t && t<=20_000_000 && bid<ask);
            oldReceipt=t;oldSource=e;parsed[i]=(e,t,bid,ask);
        }
        var answer=new QuoteReplayReader(Age).Read(lines).Select((a,i)=>
        {
            var q=a.Quote;
            var p=parsed[i];bool terminal=i==Count-1;
            Need(a.Line==i+1 && q.Sequence==i+1 && q.Source==Market.QuoteSource && q.Instrument==Market.Instrument &&
                q.EventAtUtc.UtcTicks-OriginTicks==p.Event && q.ReceivedAtUtc.UtcTicks-OriginTicks==p.Receipt &&
                Cents(q.Bid)==p.Bid && Cents(q.Ask)==p.Ask &&
                (terminal?a.Result==QuoteResult.MarketClosed:
                    a.Result==(p.Receipt-p.Event>Age*TimeSpan.TicksPerMillisecond?QuoteResult.StaleQuote:QuoteResult.Ready)) &&
                a.EntryDataReady==(a.Result==QuoteResult.Ready));
            return new Quote(i+1,a,p.Event,p.Receipt,p.Bid,p.Ask,Pin(lines[i]+"\n"));
        }).ToArray();
        Need(answer.Length==Count);
        return answer;
    }

    private static Flow?[] PrepareFlows(byte[] raw,string quotePin,Quote[] quotes)
    {
        var roster=From<FlowRoster>(Lines(raw,1,5400)[0]);
        Need(Bound("flow-observation-roster",roster.SchemaVersion,roster.Domain,roster.Market,roster.Owner) && roster.Source==Observer &&
            roster.QuoteSha256==quotePin && roster.Coverage=="completeDeclaredFiniteRoster" && !roster.ExternalSourceClaimed &&
            roster.Observations.Length<=24);
        var all=new Flow?[Count];
        var pending=new Dictionary<string,Flow>(StringComparer.Ordinal);
        var closed=new HashSet<string>(StringComparer.Ordinal);
        var identities=new HashSet<string>(StringComparer.Ordinal);
        long observed=0,source=0;
        int lastCut=0;
        for(int i=0;i<roster.Observations.Length;i++)
        {
            var o=roster.Observations[i];
            Need(o is not null && o.Ordinal==i+1 && o.PhysicalCut>lastCut && o.PhysicalCut<Count && Id(o.FlowId) &&
                Id(o.ObservationId) && identities.Add(o.ObservationId) && o.Direction is "withdrawal" or "contribution");
            var q=quotes[o.PhysicalCut-1];
            long e=Utc(o.SourceEventAtUtc)-OriginTicks,r=Utc(o.ObservedReceiptAtUtc)-OriginTicks;
            int amount=ReadCents(o.AmountCents);
            Need(o.NativeQuoteSequence==q.Cut && o.NativeQuoteLfSha256==q.Sha256 && e>source && r>observed &&
                e<=r && r<q.Receipt && amount<=100000);
            int delta=0;
            if(o.State=="settled")
            {
                if(!pending.TryGetValue(o.FlowId,out var prior))throw Bad();
                Need(prior.Wire.ObservationId==o.MatchingPendingObservationId && prior.Wire.Direction==o.Direction &&
                    prior.Amount==amount && prior.Source<e && prior.Receipt<r && prior.Wire.PhysicalCut<o.PhysicalCut && closed.Add(o.FlowId));
                delta=o.Direction=="withdrawal"?-amount:amount;
            }
            else Need(o.State=="pending" && o.MatchingPendingObservationId is null);
            var prepared=new Flow(o,amount,e,r,delta);
            if(o.State=="pending")Need(pending.TryAdd(o.FlowId,prepared));
            all[q.Cut-1]=prepared;observed=r;source=e;lastCut=q.Cut;
        }
        return all;
    }

    private static Prepared Prepare(string[] args,bool enforcePlan)
    {
        Need(args.Length==10 && Enumerable.Range(0,5).All(i=>PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths=Enumerable.Range(0,5).Select(i=>args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count()==5 && paths.All(p=>Path.IsPathFullyQualified(p) &&
            Path.GetFullPath(p)==p && !p.Contains("//",StringComparison.Ordinal)));
        if(enforcePlan)Need(Profiles.Values.Any(v=>v.Pin==args[9]));
        byte[] Read(int i,int max,string role)=>PinnedSyntheticInput.Read(paths[i],max,args[2*i+1],role);
        var plan=From<Plan>(Lines(Read(4,1500,"plan"),1,1500)[0]);
        Need(Bound("plan",plan.SchemaVersion,plan.Domain,plan.Market,plan.Owner) && plan.ContractVersion==Version &&
            plan.FirstPhysicalCut==1 && plan.LastPhysicalCut==Count && plan.Roles.Length==4);
        if(!Profiles.TryGetValue(plan.Profile,out var p) || enforcePlan && p.Pin!=args[9])throw Bad();
        int threshold=ReadCents(plan.ThresholdCents);
        Need(threshold==p.Threshold);
        string[] order=["contract","quotes",p.Flows,p.Actions];
        int[] limit=[1800,5100,5400,12500];var raws=new byte[4][];
        for(int i=0;i<4;i++)
        {
            var r=plan.Roles[i];
            Need(r is not null && r.Role==order[i] && r.Sha256==args[2*i+1] && r.Bytes>0 && r.Bytes<=limit[i]);
            raws[i]=Read(i,limit[i],order[i]);Need(raws[i].Length==r.Bytes);
        }
        var contract=From<Contract>(Lines(raws[0],1,1800)[0]);
        // Check version and fixed quote age before even building the read-only quote evaluator.
        Need(Bound("contract",contract.SchemaVersion,contract.Domain,contract.Market,contract.Owner) && contract is
            {ContractVersion:Version, OriginAtUtc:Origin,FlowEvidenceSource:Observer,PhysicalCuts:Count,MaxPotentialUnits:MaxUnits,
            OpeningHeld:0,OpeningWorkingOrder:null,PricingMultiplier:1,MoneyUnit:"fictionalIntegralCents",
            BookedTradingCashBasis:"acceptedNativeFillsGrossExcludesFeesAndFlows",HeldMarkBasis:"currentNativeReadyBidOrUnavailable",
            DrawdownBasis:"observedKnownHighLessCurrentFlowNeutralLevel",
            CutPriority:"typedSyntheticFlowObservationThenBeforeActionsMarkThenOptionalNativeDrainThenActionThenAfterFillMark",
            FlowBasis:"onlyLaterScopedSettledWitnessChangesSignedNetFlow",DrainBasis:"atMostOneAtKnownDropGreaterThanOrEqualToProfileThresholdNoReopen",
            ReportBasis:"finiteObservedCutCoverageNotContinuous",SyntheticOnly:true,FinancialOrDeploymentAuthority:false} &&
            ReadCents(contract.MaxQuoteAgeMs)==Age && ReadCents(contract.OpeningFictionalCashCents)==Opening);
        var rawQuotes=Lines(raws[1],Count,650);
        var quotes=ObserveRawQuotes(rawQuotes);
        var flows=PrepareFlows(raws[2],args[3],quotes);
        var input=Lines(raws[3],Count,2200);
        var result=new Cut[Count];
        var candidates=new Dictionary<string,(ActionWire Wire,Quote Quote)>(StringComparer.Ordinal);
        var ids=new HashSet<string>(StringComparer.Ordinal);
        int sequence=0;
        for(int i=0;i<Count;i++)
        {
            var r=From<CutWire>(input[i]);var q=quotes[i];
            Need(Bound("native-cut",r.SchemaVersion,r.Domain,r.Market,r.Owner) && r.PhysicalCut==q.Cut &&
                r.NativeQuoteSequence==q.Cut && r.NativeQuoteLfSha256==q.Sha256 &&
                r.Terminal==(i==Count-1) && r.Terminal==(q.Native.Result==QuoteResult.MarketClosed) &&
                r.Actions.Length<=4 && (r.Actions.Length==0 || !r.Terminal && q.Native.EntryDataReady));
            foreach(var a in r.Actions)
            {
                Need(a is not null && a.PhysicalActionOrdinal==++sequence && sequence<=20 && a.PhysicalCut==q.Cut &&
                    a.NativeQuoteSequence==q.Cut && a.NativeQuoteLfSha256==q.Sha256 && a.OrderGeneration==1 &&
                    Id(a.NativeActionId) && ids.Add(a.NativeActionId) && Id(a.OrderId));
                if(a.Kind=="submit")
                {
                    Need(a.Side is "buy" or "sell" && a.Units is >=1 and <=MaxUnits && a.OriginatingSubmitNativeId is null &&
                        candidates.TryAdd(a.OrderId,(a,q)));
                }
                else
                {
                    if(!candidates.TryGetValue(a.OrderId,out var original))throw Bad();
                    Need(a.Side is null && original.Wire.NativeActionId==a.OriginatingSubmitNativeId &&
                        original.Wire.OrderGeneration==a.OrderGeneration && original.Quote.Cut<q.Cut &&
                        original.Quote.Receipt<q.Event && original.Quote.Receipt<q.Receipt);
                    Need(a.Kind=="fill" && a.Units is >=1 and <=MaxUnits ||
                        a.Kind is "requestCancel" or "confirmCancel" && a.Units is null);
                }
            }
            result[i]=new(q,flows[i],r.Actions);
        }
        // No actual native book, order routine, or observer is constructed before this point.
        return new(plan.Profile,threshold,args[3],rawQuotes,result);
    }
}
