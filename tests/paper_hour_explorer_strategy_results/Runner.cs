using System.Diagnostics;
using System.Globalization;
using System.Reflection;
using System.Runtime.Loader;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

if(args.Length!=7) throw new ArgumentException("base and candidate Preview; hour, owners, explorer, triple, receipt file");
CultureInfo.CurrentCulture=CultureInfo.CurrentUICulture=CultureInfo.GetCultureInfo("fr-FR");
const string timelineMarker="\n\nRecorded TEST decision\n";
const string scope="\nPaper results are for TEST only; chart selection does not change the strategy.";
string[] keys=["paper:test","stock:aapl","stock:msft","crypto:btc-usd","crypto:eth-usd"];
var hour=File.ReadAllBytes(args[2]);
var paired=hour.Concat(File.ReadAllBytes(args[3])).ToArray();
var triple=File.ReadAllBytes(args[5]);
var baseline=new Projection(args[0],paired,hour,args[4],null);
var candidate=new Projection(args[1],paired,hour,args[4],triple);
using var receipt=new StreamWriter(new FileStream(args[6],FileMode.CreateNew),new UTF8Encoding(false)) { NewLine="\n" };

static void Need(bool ok,string what)
{
    if(!ok) throw new InvalidDataException("combined witness: "+what);
}
string Chart(object plan)=>Projection.Value<string>(Projection.Window(plan,"explorer"),"Body");
string Paper(object plan)=>Projection.Value<string>(Projection.Window(plan,"paper"),"Body");
string DecisionSuffix(object plan)
{
    var detail=Projection.Window(plan,"detail");
    var body=Projection.Value<string>(detail,"Body");
    var marker=body.IndexOf(timelineMarker,StringComparison.Ordinal);
    Need(marker>=0 && body.LastIndexOf(timelineMarker,StringComparison.Ordinal)==marker,"exactly one decision suffix");
    return body[marker..];
}
void NormalizeIntendedDetail(object oldPlan,object newPlan)
{
    var a=Projection.Window(oldPlan,"detail");
    var b=Projection.Window(newPlan,"detail");
    var oldStream=Projection.Value<object>(a,"StreamDetail");
    var newStream=Projection.Value<object>(b,"StreamDetail");
    var suffix=DecisionSuffix(newPlan);
    var oldBody=Projection.Value<string>(a,"Body");
    Need(Projection.Value<string>(b,"Body")==oldBody+suffix,"Detail body changed only by its exact suffix");
    foreach(string prop in new[]{"Summary","TechnicalBody"})
    {
        var original=Projection.Value<string>(oldStream,prop);
        Need(Projection.Value<string>(newStream,prop)==original+suffix,"streamed Detail prefix "+prop);
        Projection.Set(newStream,prop,original);
    }
    Projection.Set(b,"Body",oldBody);
}
long step=5*Stopwatch.Frequency;
void Clock(string method,long? stamp=null,bool? value=null)
{
    Need(Equals(baseline.Clock(method,stamp),value) && Equals(candidate.Clock(method,stamp),value),"clock "+method);
}

Need(candidate.Selected=="paper:test","default TEST");
Need(!candidate.Select("PAPER:TEST") && candidate.Selected=="paper:test","exact key case");
Clock("Restart",0);
int rows=0;
for(int cut=0;cut<=720;cut++)
{
    if(cut!=0) Clock("Tick",cut*step,true);
    string status=cut==720?"Complete":"Playing";
    var unscoped=baseline.View(cut,status,explorer:false);
    byte[] ordinary=baseline.NonChart(unscoped);
    byte[] detail=baseline.Detail(unscoped);
    Need(baseline.LatestFill()==candidate.LatestFill(),"native fill recency parity");
    foreach(string key in keys)
    {
        Need(baseline.Select(key) && candidate.Select(key),"catalog selection "+key);
        var a=baseline.View(cut,status);
        var b=candidate.View(cut,status);
        var plot=Projection.Property(Projection.Window(b,"explorer"),"RecordedQuotes");
        Need(Chart(a)==Chart(b),"exact Explorer copy "+key);
        Need(Paper(a)==Paper(unscoped) && Paper(b)==Paper(unscoped)+scope,"constant TEST-only Paper "+key);
        var bWindow=Projection.Window(b,"paper");
        var row=new {cut,status,key,chart=Chart(b),paper=Paper(b),plot};
        Projection.Set(bWindow,"Body",Paper(unscoped));
        NormalizeIntendedDetail(a,b);
        Need(ordinary.AsSpan().SequenceEqual(baseline.NonChart(a)) &&
             ordinary.AsSpan().SequenceEqual(candidate.NonChart(b)) &&
             detail.AsSpan().SequenceEqual(candidate.Detail(b)), "unchanged non-Chart state "+key);
        Need(baseline.Json(a).AsSpan().SequenceEqual(candidate.Json(b)), "whole baseline projection "+key);
        receipt.WriteLine(candidate.Text(row));
        rows++;
    }
}
Clock("Tick",721*step,false);
Need(candidate.Selected=="crypto:eth-usd" && candidate.LatestFill()==645,"terminal current native recency");
Clock("Restart",800*step);
Need(candidate.LatestFill()<0 && candidate.Selected=="crypto:eth-usd","restart hides future native fills, keeps selection");
var firstCombined=candidate.View(0,"Playing");
var initialPaper=Paper(firstCombined);
var initialDecision=DecisionSuffix(firstCombined);
Need(initialDecision.Contains("Admission: No attempt",StringComparison.Ordinal) &&
     !initialDecision.Contains("Evidence:",StringComparison.Ordinal),"restart cannot reveal a future decision");
Clock("Pause",value:true);
Clock("Tick",901*step,false);
Need(candidate.LatestFill()<0,"pause no clock lookahead");
candidate.Search("BTC/USD");
Need(candidate.ResultKeys.SequenceEqual(["crypto:btc-usd"]) && candidate.Selected=="crypto:eth-usd","search filters, no selection change");
Need(!candidate.Select("stock:aapl") && !candidate.Recent(false),"filtered key and future Recent refused");
Need(candidate.Select("crypto:btc-usd"),"select searched pair");
var pausedView=candidate.View(0,"Paused");
var chartAtPause=Chart(pausedView);
Need(initialDecision==DecisionSuffix(pausedView),"paused chart switch cannot affect current timeline");
Need(chartAtPause.Contains("BTC-USD",StringComparison.Ordinal),"actual chart synchronizes key");
Need(candidate.FavoriteButton=="Add favorite (this session)" && candidate.ChangeCount==0,"nonpersistent default");
candidate.Favorite();
Need(candidate.FavoriteButton=="Remove favorite (this session)" && candidate.ChangeCount==0,"session add");
candidate.Filter();
candidate.Search("");
Need(candidate.ResultKeys.SequenceEqual(["crypto:btc-usd"]),"favorites filter");
Need(Paper(candidate.View(0,"Paused"))==initialPaper.Replace("Playing","Paused",StringComparison.Ordinal),"pause chart changes do not change Paper");
Clock("Resume",901*step,true);
Clock("Tick",902*step-1,false);
for(int i=1;i<=47;i++) Clock("Tick",(901+i)*step,true);
Need(candidate.LatestFill()==47 && !candidate.Recent(false) && candidate.Recent(true) && candidate.Selected=="paper:test",
    "accepted fill enables only TEST as Recent");
var afterFill=candidate.View(47,"Playing");
Need(Paper(afterFill)==Paper(baseline.View(47,"Playing",explorer:false))+scope,"Recent uses same cursor and book");
Need(DecisionSuffix(afterFill).Contains("Evidence: Momentum Watch | action F01 | order B01",StringComparison.Ordinal) &&
     DecisionSuffix(afterFill).Contains("Accepted simulated buy 2 at",StringComparison.Ordinal),"resumed current fill decision");
Clock("Restart",1000*step);
Need(DecisionSuffix(candidate.View(0,"Playing"))==initialDecision,"second restart removes recorded fill context");
Need(candidate.LatestFill()<0 && candidate.ResultKeys.SequenceEqual(["crypto:btc-usd"]) && candidate.ChangeCount==0,
    "restart resets time but not session preferences");
Need(candidate.Select("crypto:btc-usd"),"session favorite still selectable");
candidate.Favorite();
Need(candidate.ResultKeys.Length==0 && candidate.ChangeCount==0 && candidate.FavoriteButton=="Add favorite (this session)",
    "removal remains session-only");
var fresh=new Projection(args[1],paired,hour,args[4],triple);
fresh.Filter();
Need(fresh.Selected=="paper:test" && fresh.ResultKeys.Length==0 && fresh.ChangeCount==0,"fresh session has no saved favorites");
Console.WriteLine(JsonSerializer.Serialize(new { rows, baseline=baseline.Admission,candidate=candidate.Admission,
    controls=new[]{"allSameCut","terminal","restart","pause","caseSensitiveKey","search","filter","favoriteAdd",
        "noEarlyRecent","onlyTestRecent","resume","favoriteSurvivesPlaybackRestart","favoriteRemove","freshEmpty","pausedDecisionSameCut","recentCutDecision","noDecisionLookahead"} }));

sealed class Projection
{
    private const BindingFlags I=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
    private const BindingFlags S=BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic;
    private readonly JsonSerializerOptions options;
    private readonly object session,symbols,clock;
    internal string Admission { get; }

    internal Projection(string dll,byte[] pair,byte[] hour,string trackPath,byte[]? triple)
    {
        var c=new PreviewLoad(dll);
        var a=c.LoadFromAssemblyPath(dll);
        var codec=c.LoadFromAssemblyName(new AssemblyName("Egm.Snapshot")).GetType("Egm.Snapshot.SnapshotCodec",true)!;
        options=(JsonSerializerOptions)codec.GetProperty("Json")!.GetValue(null)!;
        var mode=a.GetType("Egm.Omarchy.Preview.PaperHourMode",true)!;
        var chart=a.GetType("Egm.Omarchy.Preview.SymbolExplorer",true)!;
        clock=Make(a.GetType("Egm.Omarchy.Preview.HourPlayback",true)!);
        if(triple is not null)
        {
            using var source=new MemoryStream(triple,false);
            var captured=mode.GetMethod("CaptureExplorerStrategyResults",S)!.Invoke(null,[source])!;
            session=captured.GetType().GetField("Item1")!.GetValue(captured)!;
            symbols=captured.GetType().GetField("Item2")!.GetValue(captured)!;
            Admission="production-triple-intake";
            return;
        }
        var capture=chart.GetMethod("Capture",S)!;
        using var two=new MemoryStream(pair,false);
        session=mode.GetMethod("CaptureStrategyResults",S)!.Invoke(null,[two])!;
        using var d=JsonDocument.Parse(hour);
        var origin=d.RootElement.GetProperty("originUtc").GetDateTimeOffset();
        if(OperatingSystem.IsWindows())
        {
            try
            {
                capture.Invoke(null,[trackPath,origin,null]);
                throw new InvalidDataException("Windows legacy file admission changed");
            }
            catch(TargetInvocationException e) when(e.InnerException is IOException) {}
            byte[] tracks=File.ReadAllBytes(trackPath);
            if(Convert.ToHexStringLower(SHA256.HashData(tracks))!="0fee5574cadc7be8ad3d64e7c0d6b35c531332fd9bcefbfd3fb58c1cc14b006f")
                throw new InvalidDataException("exact chart baseline pin");
            var typed=JsonSerializer.Deserialize(tracks,chart.GetNestedType("Document",BindingFlags.NonPublic)!,options)!;
            var prefs=Make(chart.GetNestedType("Preference",BindingFlags.NonPublic)!,1,Array.Empty<string>(),false);
            symbols=Make(chart,Property(typed,"Tracks")!,prefs);
            Admission="base-production-pair,test-only-legacy-Explorer-hydration";
        }
        else
        {
            symbols=capture.Invoke(null,[trackPath,origin,null])!;
            Admission="base-production-pair-and-legacy-file-Explorer";
        }
    }

    internal object View(int cut,string status,bool explorer=true)
    {
        var plan=Call(session,"View",clock,explorer?symbols:null)!;
        if(Value<int>(clock,"Index")!=cut || Value<string>(clock,"Status")!=status ||
            Value<int>(Value<object>(plan,"Cursor"),"Revision")!=cut)
            throw new InvalidDataException("wrong shared cut");
        return plan;
    }

    internal int LatestFill()=>(int)Call(session,"LatestNativeFill",clock)!;
    internal bool Recent(bool test)=>LatestFill()>=0 && (bool)Call(symbols,"Select",test?"paper:test":"stock:aapl",true)!;
    internal string Selected=>Value<string>(symbols,"Selected");
    internal bool Select(string key)=>(bool)Call(symbols,"Select",key,false)!;
    internal void Search(string needle)=>Call(symbols,"Search",needle);
    internal void Filter()=>Call(symbols,"FilterFavorites");
    internal void Favorite()=>Call(symbols,"ToggleFavorite");
    internal int ChangeCount=>Value<Array>(symbols,"Changes").Length;
    internal string FavoriteButton=>Value<string>(symbols,"FavoriteButton");
    internal string[] ResultKeys=>((Array)Call(symbols,"Results")!).Cast<object>().Select(x=>Value<string>(x,"Key")).ToArray();

    internal byte[] NonChart(object plan) => JsonSerializer.SerializeToUtf8Bytes(new {
        cursor=Property(plan,"Cursor"),
        windows=Windows(plan).Where(w=>Value<string>(w,"Role")!="explorer").ToArray()
    },options);

    internal byte[] Detail(object plan)=>Json(WindowProperty(plan,"detail","StreamDetail")!);
    internal byte[] Json(object x)=>JsonSerializer.SerializeToUtf8Bytes(x,x.GetType(),options);
    internal string Text(object x)=>JsonSerializer.Serialize(x,x.GetType(),options);
    internal object? Clock(string method,long? ticks)=>ticks is long n ? Call(clock,method,n) : Call(clock,method);
    internal static object? Property(object x,string key)=>x.GetType().GetProperty(key,I)!.GetValue(x);
    internal static T Value<T>(object x,string key)=>(T)Property(x,key)!;
    internal static void Set(object x,string key,object value)=>x.GetType().GetProperty(key,I)!.SetValue(x,value);
    internal static object Window(object plan,string role)=>Windows(plan).Single(w=>Value<string>(w,"Role")==role);
    private static object? WindowProperty(object plan,string role,string key)=>Property(Window(plan,role),key);
    private static object[] Windows(object plan)=>Value<object[]>(plan,"InitialWindows");
    private static object Make(Type type,params object[] args)=>Activator.CreateInstance(type,I,null,args,null)!;
    private static object? Call(object obj,string name,params object?[] args)=>obj.GetType().GetMethod(name,I)!.Invoke(obj,args);
}

sealed class PreviewLoad(string dll) : AssemblyLoadContext
{
    private readonly AssemblyDependencyResolver resolver=new(dll);
    protected override Assembly? Load(AssemblyName name)=>
        resolver.ResolveAssemblyToPath(name) is { } path ? LoadFromAssemblyPath(path) : null;
}

