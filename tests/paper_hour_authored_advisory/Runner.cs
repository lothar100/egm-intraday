using System.Collections;
using System.Diagnostics;
using System.Globalization;
using System.Reflection;
using System.Runtime.Loader;
using System.Text.Json;
using System.Text.Json.Nodes;

if(args.Length!=4) throw new ArgumentException("baseline and candidate Preview DLLs, exact triple and fourth-bearing fixture");
CultureInfo.CurrentCulture=CultureInfo.CurrentUICulture=CultureInfo.GetCultureInfo("fr-FR");
var baseline=new Preview(args[0],File.ReadAllBytes(args[2]),false);
var candidate=new Preview(args[1],File.ReadAllBytes(args[3]),true);
string[] keys=["paper:test","stock:aapl","stock:msft","crypto:btc-usd","crypto:eth-usd"];
const string oldLine="Authored forecast, not live Jev or the cause of a paper decision.";
const string newLine="Authored TEST outcome distribution (fictional).";
long step=5*Stopwatch.Frequency;
int comparisons=0,forecasts=0,decodeCalls=0,withheldWithoutFallback=0,eligibleIndependentVectors=0,rendererMarkAppearances=0;
int[] withheld=[54,61,71,108,124,192,209];
int[] eligible=[29,38,47];
JsonDocument Parse(string body) { decodeCalls++; return JsonDocument.Parse(body); }

static void Need(bool ok,string check) { if(!ok) throw new InvalidDataException(check); }
string Slot(string text,string mark)
{
    int start=text.IndexOf(mark,StringComparison.Ordinal);
    Need(start>=0 && start==text.LastIndexOf(mark,StringComparison.Ordinal),"exact forecast line only");
    int end=text.IndexOf('\n',start);
    return text[..start]+"<forecast section>"+(end<0?"":text[end..]);
}
byte[] Comparable(Preview preview,object plan,string section)
{
    var node=preview.Node(plan);
    var detail=node["initialWindows"]!.AsArray().Single(x=>x!["role"]!.GetValue<string>()=="detail")!.AsObject();
    detail["body"]=Slot(detail["body"]!.GetValue<string>(),section);
    detail.Remove("recordedForecast");
    var chart=node["initialWindows"]!.AsArray().Single(x=>x!["role"]!.GetValue<string>()=="explorer")!.AsObject();
    string body=chart["body"]!.GetValue<string>();
    const string fillLine="\nRecorded simulated fills";
    int i=body.IndexOf(fillLine,StringComparison.Ordinal);
    if(i>=0)
    {
        Need(section==newLine && body.AsSpan(i+1).IndexOf('\n')==-1 &&
             i==body.LastIndexOf(fillLine,StringComparison.Ordinal),"only authorized chart legend suffix");
        chart["body"]=body[..i];
    }
    (chart["recordedQuotes"] as JsonObject)?.Remove("archiveMarkers");
    return JsonSerializer.SerializeToUtf8Bytes(node,preview.Options);
}
Array? RenderMarks(object plan)
{
    var plot=Preview.Get(Preview.Window(plan,"explorer"),"RecordedQuotes");
    return plot is null ? null : (Array?)Preview.Get(plot,"ArchiveMarkers");
}
int[] MarkIndices(object plan)=>(RenderMarks(plan)?.Cast<object>() ?? Enumerable.Empty<object>())
    .SelectMany(m=>Preview.Value<int[]>(m,"ActionIndices")).ToArray();
void EqualViews(int cut,string status,string key)
{
    Need(baseline.Select(key) && candidate.Select(key),"selection");
    var a=baseline.View(cut,status);
    var b=candidate.View(cut,status);
    Need(Comparable(baseline,a,oldLine).AsSpan().SequenceEqual(Comparable(candidate,b,newLine)),"whole plan parity outside forecast");
    var at=Preview.Detail(a); var bt=Preview.Detail(b);
    foreach(string name in new[]{"Summary","TechnicalBody"})
        Need(Slot(Preview.Value<string>(at,name),oldLine)==Slot(Preview.Value<string>(bt,name),newLine),"Detail continuity");
    Need(baseline.Latest()==candidate.Latest(),"native fill recency parity");
    var marks=RenderMarks(b);
    string body=Preview.Value<string>(Preview.Window(b,"explorer"),"Body");
    Need(RenderMarks(a) is null,"unadorned baseline");
    if (key=="paper:test")
    {
        Need(body.Contains("\nRecorded simulated fills",StringComparison.Ordinal),"actual rendered TEST legend");
        rendererMarkAppearances+=marks?.Length ?? 0;
    }
    else Need(marks is null && !body.Contains("\nRecorded simulated fills",StringComparison.Ordinal),"no companion marker payload");
    if (Preview.Forecast(b) is { } f && Preview.Value<Array>(f,"Rows").Length>0) forecasts++;
    if (withheld.Contains(cut) || eligible.Contains(cut))
    {
        int[] Ppm(object plan)=>Preview.Value<Array>(Preview.Forecast(plan)!,"Rows").Cast<object>()
            .Select(row=>Preview.Value<int>(row,"ProbabilityPpm")).ToArray();
        var legacy=Ppm(a);
        var authored=Ppm(b);
        Need(legacy.Length==3,"legacy was independently authored at this controlled cut");
        if (withheld.Contains(cut))
        {
            Need(authored.Length==0,"withheld must not borrow the legacy authored vector");
            withheldWithoutFallback++;
        }
        else
        {
            Need(authored.Length==3 && !authored.SequenceEqual(legacy),"new eligible vector is not legacy fallback");
            eligibleIndependentVectors++;
        }
    }
    comparisons++;
}
void Clock(string method,long? stamp=null,bool? expected=null)
{
    Need(Equals(baseline.Clock(method,stamp),expected)&&Equals(candidate.Clock(method,stamp),expected),"clock "+method);
}
byte[] State(int cut,string status)=>candidate.Json(Preview.Forecast(candidate.View(cut,status)));
Clock("Restart",0);
for(int cut=0;cut<=720;cut++)
{
    if(cut!=0) Clock("Tick",cut*step,true);
    foreach(string key in keys) EqualViews(cut,cut==720?"Complete":"Playing",key);
}
var terminal=candidate.View(720,"Complete");
Need(Preview.Forecast(terminal) is null && candidate.Latest()==645,"terminal no forecast with native history still intact");
Clock("Restart",800*step);
Need(Preview.Forecast(candidate.View(0,"Playing")) is null && candidate.Latest()<0,"no restart lookahead");
for(int i=1;i<=29;i++) Clock("Tick",(800+i)*step,true);
var playing=State(29,"Playing");
Clock("Pause",expected:true);
Clock("Tick",900*step,false);
Need(candidate.Select("stock:aapl") && State(29,"Paused").AsSpan().SequenceEqual(playing),"pause and browsing retain exact authored result");
var detail=Preview.Window(candidate.View(29,"Paused"),"detail");
Need(Preview.Value<int>(Preview.Get(detail,"RecordedNativeRule")!,"Percent")==100,"hard 100 kept separate");
Need(Preview.Value<Array>(Preview.Forecast(candidate.View(29,"Paused"))!,"Rows").Cast<object>()
        .Select(x=>Preview.Value<string>(x,"BarText")).SequenceEqual(["50%","50%","0%"]),"genuine zero is a bar");
Clock("Resume",901*step,true);
Clock("Tick",902*step-1,false);
Clock("Tick",902*step,true);
Need(Preview.Forecast(candidate.View(30,"Playing")) is null,"next cut does not borrow vector");

for(int i=31;i<=61;i++) Clock("Tick",(872+i)*step,true);
Need(candidate.Select("paper:test") && MarkIndices(candidate.View(61,"Playing")).SequenceEqual([4,6]),"actual render payload contains two native fills");
Clock("Pause",expected:true);
Clock("Tick",1000*step,false);
var pausedPlan=candidate.View(61,"Paused");
var pausedMarks=candidate.Json(RenderMarks(pausedPlan));
candidate.RefuseDecorated(pausedPlan);
Need(candidate.Select("stock:msft") && RenderMarks(candidate.View(61,"Paused")) is null,"paused switch clears TEST marks on companion");
Need(candidate.Select("paper:test") && pausedMarks.AsSpan().SequenceEqual(candidate.Json(RenderMarks(candidate.View(61,"Paused")))),
     "switching back at unchanged cut restores only genuine marks");
Clock("Restart",1200*step);
Need(RenderMarks(candidate.View(0,"Playing")) is null && candidate.Latest()<0,"restart cannot display any future fill");
Need(rendererMarkAppearances==660,"all actual renderer payload appearances");
var future=candidate.Case(61); var valid=candidate.Case(38);
var noCapture=Preview.Clone(future); Preview.Put(noCapture,"Capture",null);
var replacedFuture=candidate.Alter(future,"{invalid"+new string('x',2010),306001);
var nativeFuture=candidate.Visible(future,Parse);
Need(decodeCalls==0 &&
    candidate.Json(nativeFuture).AsSpan().SequenceEqual(candidate.Json(candidate.Visible(noCapture,Parse))) &&
    candidate.Json(nativeFuture).AsSpan().SequenceEqual(candidate.Json(candidate.Visible(replacedFuture,Parse))) &&
    decodeCalls==0 && Preview.Get(nativeFuture,"ObserverReceivedTick") is null &&
    Preview.Value<string>(nativeFuture,"AbstainReason")=="notObservedAtAsOf", "three invisible cases, no inner decode or future metadata");
var inclusive=candidate.Visible(candidate.Alter(future,"{still malformed",306000),Parse);
Need(decodeCalls==0 && Preview.Value<string>(inclusive,"AbstainReason")=="lateReceipt" &&
     Preview.Value<long>(inclusive,"ObserverReceivedTick")==306000,"visible exact display time but late, not decoded");
string raw=Preview.Value<string>(Preview.Get(valid,"Capture")!,"RawPayload");
var mutated=new (string Name,string Body,string? Reason,int ExpectedDecodes)[]
{
    ("snapshot-only identity",raw.Replace(Preview.Value<string>(valid,"SnapshotSha256"),new string('0',64),StringComparison.Ordinal),"identityMismatch",1),
    ("exponent",raw.Replace("680000","6.8e5",StringComparison.Ordinal),"invalidDistribution",1),
    ("decimal",raw.Replace("680000","680000.0",StringComparison.Ordinal),"invalidDistribution",1),
    ("negative zero",raw.Replace("680000","-0",StringComparison.Ordinal),"invalidDistribution",1),
    ("out of range",raw.Replace("680000","1000001",StringComparison.Ordinal),"invalidDistribution",1),
    ("sum",raw.Replace("680000","679999",StringComparison.Ordinal),"invalidDistribution",1),
    ("duplicate",raw.Replace("\"targetFirst\":680000","\"targetFirst\":680000,\"targetFirst\":680000",StringComparison.Ordinal),"invalidDistribution",1),
    ("extra option",raw.Replace("\"timeout\":110000","\"timeout\":110000,\"extra\":0",StringComparison.Ordinal),"invalidDistribution",1),
    ("confidence is not wire data",raw.Insert(1,"\"confidence\":52,"),"invalidPayload",1),
    ("1024-byte body",raw.PadRight(1024),null,1),
    ("1025-byte body",raw.PadRight(1025),"invalidPayload",0),
    ("1024 UTF-8 bytes",raw.Insert(1,"\"extra\":\"é\" ,").PadRight(1023),"invalidPayload",1),
    ("1025 UTF-8 bytes",raw.Insert(1,"\"extra\":\"é\" ,").PadRight(1024),"invalidPayload",0)
};
foreach(var v in mutated)
{
    int before=decodeCalls;
    var result=candidate.Visible(candidate.Alter(valid,v.Body,190499),Parse);
    Need(Equals(Preview.Get(result,"AbstainReason"),v.Reason) && decodeCalls-before==v.ExpectedDecodes,v.Name);
    Need(Preview.Value<Array>(result,"Rows").Length==(v.Reason is null?3:0),"no invalid rows "+v.Name);
}
Console.WriteLine(JsonSerializer.Serialize(new { comparisons,forecasts,coreVariants=mutated.Select(x=>x.Name).ToArray(),
    withheldWithoutFallback,eligibleIndependentVectors,invisibleVariants=3,invisibleBodyDecodes=0,exactAsOfVisibleLate=true,pauseSymbolInvariant=true,restartNoLookahead=true,
    withinCutNeverBorrowsEarlier=true,authorityParity=true,rendererMarkAppearances,actualPayloadPauseSwitchBack=true,
    restartClearsFutureMarks=true,rejectsRevalidateDecoratedPlot=true,backend="same ordinary authored implementation and injected test-only inner parse counter" }));

sealed class Preview
{
    private const BindingFlags I=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
    private const BindingFlags S=BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic;
    private readonly Type type;
    private readonly object hour,symbols,clock;
    internal JsonSerializerOptions Options { get; }
    internal Preview(string dll,byte[] bytes,bool authored)
    {
        var l=new PreviewLoad(dll); var assembly=l.LoadFromAssemblyPath(dll);
        var codec=l.LoadFromAssemblyName(new AssemblyName("Egm.Snapshot")).GetType("Egm.Snapshot.SnapshotCodec",true)!;
        Options=(JsonSerializerOptions)codec.GetProperty("Json")!.GetValue(null)!;
        type=assembly.GetType("Egm.Omarchy.Preview.PaperHourMode",true)!;
        clock=Make(assembly.GetType("Egm.Omarchy.Preview.HourPlayback",true)!);
        using var input=new MemoryStream(bytes,false);
        var captured=type.GetMethod(authored?"CaptureAuthoredAdvisory":"CaptureExplorerStrategyResults",S)!.Invoke(null,[input])!;
        hour=captured.GetType().GetField("Item1")!.GetValue(captured)!;
        symbols=captured.GetType().GetField("Item2")!.GetValue(captured)!;
    }
    internal void RefuseDecorated(object decorated)
    {
        var activity=Value<object>(hour,"fillOverlay");
        var current=Get(activity,"Current");
        try { Call(activity,"Show",decorated,symbols,false); }
        catch(TargetInvocationException e) when(e.InnerException is InvalidDataException &&
             ReferenceEquals(current,Get(activity,"Current"))) { return; }
        throw new InvalidDataException("an already decorated frame must refuse without changing the installed activity");
    }
    internal bool Select(string key)=>(bool)Call(symbols,"Select",key,false)!;
    internal int Latest()=>(int)Call(hour,"LatestNativeFill",clock)!;
    internal object? Clock(string method,long? ticks)=>ticks is long n?Call(clock,method,n):Call(clock,method);
    internal object View(int cut,string status)
    {
        var plan=Call(hour,"View",clock,symbols)!;
        if(Value<int>(clock,"Index")!=cut || Value<string>(clock,"Status")!=status ||
           Value<int>(Value<object>(plan,"Cursor"),"Revision")!=cut)
            throw new InvalidDataException("wrong actual cut");
        return plan;
    }
    internal object Case(int cut)=>((IDictionary)Value<object>(hour,"authoredAdvisories"))[cut]!;
    internal object Alter(object item,string body,long receipt)
    {
        var c=Clone(item);
        Put(c,"Capture",Make(Value<object>(item,"Capture").GetType(),receipt,body));
        return c;
    }
    internal object Visible(object item,Func<string,JsonDocument> parser)=>
        type.GetMethod("VisibleAdvisory",S)!.Invoke(null,[item,Value<object>(hour,"report").GetType().GetProperty("QuoteSha256",I)!
                .GetValue(Value<object>(hour,"report")),parser])!;
    internal static object Clone(object item)=>typeof(object).GetMethod("MemberwiseClone",I)!.Invoke(item,[])!;
    internal static void Put(object item,string name,object? value)=>item.GetType().GetProperty(name,I)!.SetValue(item,value);
    internal static object? Get(object item,string name)=>item.GetType().GetProperty(name,I)?.GetValue(item) ??
        item.GetType().GetField(name,I)?.GetValue(item);
    internal static T Value<T>(object item,string name)=>(T)Get(item,name)!;
    internal static object Window(object plan,string role)=>Value<object[]>(plan,"InitialWindows").Single(x=>Value<string>(x,"Role")==role);
    internal static object Detail(object plan)=>Value<object>(Window(plan,"detail"),"StreamDetail");
    internal static object? Forecast(object plan)=>Get(Window(plan,"detail"),"RecordedForecast");
    internal JsonNode Node(object data)=>JsonSerializer.SerializeToNode(data,data.GetType(),Options)!;
    internal byte[] Json(object? data)=>data is null? "null"u8.ToArray():JsonSerializer.SerializeToUtf8Bytes(data,data.GetType(),Options);
    private static object Make(Type t,params object[] args)=>Activator.CreateInstance(t,I,null,args,null)!;
    private static object? Call(object o,string n,params object[] args)=>o.GetType().GetMethod(n,I)!.Invoke(o,args);
}

sealed class PreviewLoad(string dll) : AssemblyLoadContext
{
    private readonly AssemblyDependencyResolver resolver = new(dll);
    protected override Assembly? Load(AssemblyName name) =>
        resolver.ResolveAssemblyToPath(name) is { } path ? LoadFromAssemblyPath(path) : null;
}

