using System.Globalization;
using System.Reflection;
using System.Runtime.Loader;
using System.Security.Cryptography;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using Egm.ChartObservations;
using O = Egm.ChartObservations.ObservedPriceSeries;

if (args is not [string staged, string role]) return 2;
var RenderCases = new Dictionary<string,(string Cohort,int At)>
{
    ["waiting"]=("a",99),["one"]=("a",100),["v1gap"]=("a",700),["v1three"]=("a",900),
    ["v2gap"]=("v2",600),["unsupported"]=("wide",100),["expired"]=("v2",1300),["ended"]=("v2",1500),["flat"]=("flat",100)
};
var scopes = new Dictionary<string,O.Scope>
{
    ["a"]=new("v1","BTC-USD","alpha"),["b"]=new("v1","BTC-USD","alpha"),
    ["v2"]=new("v2","BTC-USD","beta"),["reset"]=new("v1","BTC-USD","gamma"),
    ["ring"]=new("v2","BTC-USD","ring"),["flat"]=new("v2","BTC-USD","flat"),
    ["wide"]=new("v1","BTC-USD","bad")
};
var opts = new JsonSerializerOptions
{
    PropertyNamingPolicy=JsonNamingPolicy.CamelCase,Encoder=JavaScriptEncoder.UnsafeRelaxedJsonEscaping
};

byte[] Bytes(string n, int cap)
{
    using var s=new FileStream(Path.Combine(staged,n), FileMode.Open, FileAccess.Read);
    if (s.Length<=0 || s.Length>cap) throw new InvalidDataException("testReadBounds");
    var b=new byte[(int)s.Length];
    s.ReadExactly(b);
    if(s.ReadByte()!=-1)throw new InvalidDataException("testReadNotEof");
    return b;
}
string Sha(byte[] b)=>Convert.ToHexStringLower(SHA256.HashData(b));
string Pin(string n)=>Encoding.ASCII.GetString(Bytes(n+".pin",65)).TrimEnd('\n');
O Load(string n)=>O.Capture(Bytes(n+".wire",O.MaxBytes),scopes[n],Pin(n));
string Wire<T>(T v)=>JsonSerializer.Serialize(v,opts);
byte[] W(JsonNode n)=>Encoding.UTF8.GetBytes(n.ToJsonString(opts)+"\n");
void Need(bool ok,string why){if(!ok)throw new Exception(why);}
string Refuse(Action a)
{
    try{a();}
    catch(InvalidDataException e){return e.Message;}
    throw new Exception("unsupported sample was accepted");
}
int Int(string s)=>int.Parse(s,CultureInfo.InvariantCulture);
string Str(int? n)=>n?.ToString(CultureInfo.InvariantCulture)??"-";

if (role=="typed")
{
    string[] cohorts=["a","b","v2","reset","ring","flat"];
    var all=cohorts.ToDictionary(n=>n,Load);
    var original=all["a"];var variant=all["b"];
    int equal=0;
    for(int tick=0;tick<1500;tick++)
    {
        Need(Wire(original.Project(tick))==Wire(variant.Project(tick)),"futureProjection");
        equal++;
    }
    Need(Wire(original.Project(1500))!=Wire(variant.Project(1500)),"validSuffixMustDiffer");
    int rows=0, geometry=0;
    foreach(var line in Encoding.UTF8.GetString(Bytes("view-oracle.tsv",8000)).Split('\n',StringSplitOptions.RemoveEmptyEntries).Skip(1))
    {
        var t=line.Split('\t');var v=all[t[0]].Project(Int(t[1]));
        var expected=t[5] switch { "-" => "", "4-63-except-31,62" =>
            string.Join(',',Enumerable.Range(4,60).Where(x=>x is not (31 or 62))), _ => t[5] };
        Need(string.Join(',',v.Points.Select(p=>p.Slot))==expected &&
            v.Status==t[2] && Str(v.FirstSlot)==t[3] && Str(v.LastSlot)==t[4] &&
            (v.Selected?.Price?.Bid??"-")==t[6] && (v.Selected?.Price?.Ask??"-")==t[7] &&
            (v.Selected?.Price?.UnverifiedTimestamp??"-")==t[8],"literalOutcome:"+line);
        rows++;
    }
    decimal Rational(string n)
    {
        var parts=n.Split('/');
        decimal Read(string s)=>decimal.Parse(s,CultureInfo.InvariantCulture);
        return parts.Length==1?Read(n):Read(parts[0])/Read(parts[1]);
    }
    bool Close(decimal actual,string expected)=>Math.Abs(actual-Rational(expected))<.00000000000000000000000001m;
    foreach(var line in Encoding.UTF8.GetString(Bytes("geometry-oracle.tsv",4000)).Split('\n',StringSplitOptions.RemoveEmptyEntries).Skip(1))
    {
        var t=line.Split('\t');var point=all[t[0]].Project(Int(t[1])).Points.Single(q=>q.Slot==Int(t[2]));
        Need(Close(point.X,t[3])&&Close(point.BidY,t[4])&&Close(point.AskY,t[5]),"literalGeometry:"+line);
        geometry++;
    }
    var epoch=new O.Selected(original);
    Need(epoch.Project(original.Identity,100).Selected is not null,"oldScopeSelection");
    Need(Refuse(()=>epoch.Attach(all["v2"]))=="foreignAttachment","attachmentVersion");
    Need(Refuse(()=>epoch.Attach(variant))=="foreignAttachment","attachmentReplay");
    epoch.Attach(all["reset"]);
    Need(Refuse(()=>epoch.Attach(original))=="foreignAttachment","priorEpochCannotReturn");
    Need(Refuse(()=>epoch.Project(original.Identity,100))=="foreignAsOfScope","epochClearsOld");
    var waiting=epoch.Project(all["reset"].Identity,499);
    Need(waiting.Status=="waiting" && waiting.Selected is null && waiting.Points.Count==0,"newScopeDoesNotImportOld");
    Need(epoch.Project(all["reset"].Identity,500).Selected?.Slot==1,"freshEpochScope");
    Need(Refuse(()=>Load("wide"))=="unrepresentableObservationPrice","noRoundedProviderPrice");
    var bytes=Bytes("a.wire",O.MaxBytes);
    Need(Refuse(()=>O.Capture(bytes,original.Identity,new string('0',64)))=="unboundNormalizedBytes","outerPin");
    Need(Refuse(()=>O.Capture(bytes,all["reset"].Identity,Pin("a")))=="foreignOrInvalidNormalizedScope","independentEpochCheck");
    var negatives=new Dictionary<string,Action<JsonNode>>
    {
        ["foreignPair"]=n=>n["symbol"]="ETH-USD",
        ["foreignVersion"]=n=>n["version"]="v2",
        ["mixedBasis"]=n=>n["priceBasis"]="v2PartnerExchangeBeforeFees",
        ["liveClaim"]=n=>n["profile"]="liveProvider",
        ["unexpectedAuthority"]=n=>n["orderReady"]=true,
        ["foreignTime"]=n=>n["sourceEventAtUtc"]="unknown",
        ["tiedClock"]=n=>n["attempts"]![1]!["elapsedMs"]=100,
        ["regressiveClock"]=n=>n["attempts"]![1]!["elapsedMs"]=99,
        ["duplicateOrdinal"]=n=>n["attempts"]![1]!["slot"]=1,
        ["skipOrdinal"]=n=>n["attempts"]![1]!["slot"]=3,
        ["badDigest"]=n=>n["attempts"]![0]!["price"]!["inspectionSha256"]="wrong",
        ["oldReceiptOnMissing"]=n=>n["attempts"]![2]!["rawSha256"]=new string('a',64),
        ["booleanClock"]=n=>n["attempts"]![0]!["elapsedMs"]=true,
        ["atTerminal"]=n=>n["attempts"]![4]!["elapsedMs"]=2200,
        ["zero"]=n=>n["attempts"]![0]!["price"]!["bid"]="0",
        ["crossed"]=n=>n["attempts"]![0]!["price"]!["bid"]="150",
        ["decimalExponent"]=n=>n["attempts"]![0]!["price"]!["bid"]="1e2",
        ["malformedTail"]=n=>n["attempts"]![4]!.AsObject().Remove("price")
    };
    int refused=0;
    foreach(var (name,mutate) in negatives)
    {
        var n=JsonNode.Parse(bytes)!;mutate(n);var x=W(n);
        Need(!x.AsSpan().SequenceEqual(bytes),"ineffective:"+name);
        _=Refuse(()=>O.Capture(x,original.Identity,Sha(x)));refused++;
    }
    var v2=JsonNode.Parse(Bytes("v2.wire",O.MaxBytes))!;
    v2["attempts"]![0]!["price"]!["unverifiedTimestamp"]="2026-01-01T00:00:00Z";
    var unverified=W(v2);
    Need(Refuse(()=>O.Capture(unverified,all["v2"].Identity,Sha(unverified)))=="invalidObservationProvenance","noV2Clock");
    byte[] Extra(string s)=>Encoding.UTF8.GetBytes(s);
    foreach(var bad in new[]{bytes[..^1],Extra(" "+Encoding.UTF8.GetString(bytes)),
        Extra(Encoding.UTF8.GetString(bytes).Replace("\"schemaVersion\":1", "\"schemaVersion\":1,\"schemaVersion\":1")),
        new byte[O.MaxBytes+1],[0x7b,0xc0,0xaf,0x7d,0x0a]})
    { _=Refuse(()=>O.Capture(bad,original.Identity,Sha(bad)));refused++; }
    Console.WriteLine(Wire(new { localOnly=true, fictional=true, observedModelRows=rows,
        literalGeometry=geometry, equalPrefixes=equal, internallyRefused=refused+1,
        incorrectlyRounded=0, epochResetCleared=true, nativeEngineCalls=0 }));
    return 0;
}

if(!RenderCases.TryGetValue(role,out var spec))return 2;
O.View view;
try{view=Load(spec.Cohort).Project(spec.At);}
catch(InvalidDataException) { Console.Error.WriteLine("Fixture observation refused before renderer."); return 4; }
string renderer=Path.Combine(staged,"renderer");
string app=Path.Combine(renderer,"Egm.Omarchy.Preview.dll");
string snap=Path.Combine(renderer,"Egm.Snapshot.dll");
Need(Sha(File.ReadAllBytes(app))=="c98c8125efb5b41656d507dbbab2ef36311798e7f0cb5b350547649e4507d7d9" &&
    Sha(File.ReadAllBytes(snap))=="aeb10bed9b9405f3e3a0b3290184c2342270743e444efd9acfdf3199d88e8711","heldRendererIdentity");
var snapshot=AssemblyLoadContext.Default.LoadFromAssemblyPath(snap);
var preview=AssemblyLoadContext.Default.LoadFromAssemblyPath(app);
// In this test process only, bind the renderer's calls explicitly to the
// metered Cairo forwarding witness. The image surface and all operations
// remain from the pinned physical Cairo. GTK/ordinary runtime are unchanged.
var cairoWitnessPath = Path.GetFullPath(Path.Combine(staged,"..","..","abi","witness.so"));
var cairoWitness = System.Runtime.InteropServices.NativeLibrary.Load(cairoWitnessPath);
System.Runtime.InteropServices.NativeLibrary.SetDllImportResolver(preview,
    (library,_,_)=>library=="libcairo.so.2" ? cairoWitness : 0);
Type T(string name)=>preview.GetType(name,true)!;
const string Prefix="Egm.Omarchy.Preview.";
object Build(Type t,params object?[] p)
{
    var ctor=t.GetConstructors(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic)
        .Single(c=>c.GetParameters().Length==p.Length && c.GetParameters().All(arg=>arg.ParameterType!=t));
    return ctor.Invoke(p);
}
Array ArrayOf(Type t,IEnumerable<object> objects)
{
    var arr=objects.ToArray();Array results=Array.CreateInstance(t,arr.Length);
    for(int i=0;i<arr.Length;i++)results.SetValue(arr[i],i);
    return results;
}
var ptype=T(Prefix+"RecordedQuotePoint");
var stype=T(Prefix+"RecordedQuoteSegment");
object? neutral=null;
if (view.Points.Count!=0)
{
    var singletons=ArrayOf(stype,view.Points.Select(p=>Build(stype,ArrayOf(ptype,[
        Build(ptype,0,0L,O.PriceValue(p.Price.Bid),O.PriceValue(p.Price.Ask),p.X,p.BidY,p.AskY)]))));
    // Test-only, geometry-only adapter: no valid execution/receipt metadata,
    // point line/sequence deliberately neutral, no special renderer overlays,
    // and never serialized or given to the ordinary namespace of any file mode.
    neutral=Build(T(Prefix+"RecordedQuotePlot"),"fixtureObservationGeometry","","","","",0,
        "fixture scheduled local elapsed","fictional bid/ask","solid","hollow",0,0,view.Bottom,view.Top,0,
        Array.CreateInstance(snapshot.GetType("Egm.Snapshot.RecordedQuoteRow",true)!,0),singletons,null,null);
}
string basis=view.Scope.Version=="v1"?"v1 price basis (fixture market-maker)":"v2 price basis (fixture partner exchange)";
string status=view.Status switch
{
    "waiting"=>"Waiting for the fixture's first scheduled observation.",
    "missing"=>"The latest fixture attempt had no observation; older points are historical.",
    "expired"=>"The last scheduled observation is outside the fixture display age; older points are historical.",
    "ended"=>"Fixture ended; points are historical.",
    _=>"Observed in the fixture at the scheduled local tick only."
};
string selection = view.Selected?.Price is { } selectedPrice
    ? $"Selected fixture bid {selectedPrice.Bid} / ask {selectedPrice.Ask}"+
        (selectedPrice.UnverifiedTimestamp is { } ts?$"\nUnverified source timestamp (fixture): {ts}":"\nSource timestamp absent in this fixture shape.")
    : "No selected fixture observation.";
string text="FICTIONAL · Robinhood Crypto response shape · BTC-USD\n"+
    FormattableString.Invariant($"Fixture scheduled local elapsed: {view.AsOfMs} ms, not source clock. {basis}\n")+
    $"{status}\n{selection}\nSymbols, prices and time are synthetic. No live data or paper authority.";
var ntype=T("NativeWindow");
object nwindow=Build(ntype,"fixtureObservationChart","EGM | Fixture observations only",360,240,text,
    false,"Fixture observations",null,neutral,null,null);
var runner=T("GtkDesktop").GetMethod("Run",BindingFlags.Static|BindingFlags.NonPublic,
    null,[ntype.MakeArrayType()],null)!;
return (int)runner.Invoke(null,[ArrayOf(ntype,[nwindow])])!;
