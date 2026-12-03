using System.Diagnostics;
using System.Globalization;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Loader;
using System.Security.Cryptography;
using System.Text.Json;

if (args.Length!=4) throw new InvalidDataException("baseline/candidate/hour/pair required");
CultureInfo.CurrentCulture=CultureInfo.CurrentUICulture=CultureInfo.GetCultureInfo("fr-FR");
Check(CultureInfo.CurrentCulture.NumberFormat.NumberDecimalSeparator==",","culture control");

var hour=File.ReadAllBytes(args[2]);
var pair=File.ReadAllBytes(args[3]);
var plain=new Projection(args[0],args[2],hour,null);
var legacy=new Projection(args[1],args[2],hour,null);
var scored=new Projection(args[1],args[2],hour,pair);
var simulations=new[]{plain,legacy,scored};
const string caption="\n\nRecorded strategy P&L (synthetic quote units, not USD or account balances)\n";
long step=5*Stopwatch.Frequency;
var rows=new List<object>();

void Clock(string method, long? time=null, bool? wanted=null)
{
    foreach (var s in simulations) Check(Equals(s.ClockAction(method,time),wanted),"clock: "+method);
}

void Compare(int index,string status)
{
    var a=plain.View(index,status);
    var u=legacy.View(index,status);
    var s=scored.View(index,status);
    var old=Projection.Paper(a);
    var body=Projection.Value<string>(old,"Body");
    Check(plain.Json(a).AsSpan().SequenceEqual(legacy.Json(u)),"unowned legacy projection");
    var paper=Projection.Paper(s);
    string actual=Projection.Value<string>(paper,"Body");
    Check(actual.StartsWith(body+caption,StringComparison.Ordinal),"Paper prefix");
    paper.GetType().GetProperty("Body")!.SetValue(paper,body);
    Check(plain.Json(a).AsSpan().SequenceEqual(scored.Json(s)),"other window/cursor/geometry parity");
    Check(plain.Detail(a).AsSpan().SequenceEqual(scored.Detail(s)) && plain.Detail(a).AsSpan().SequenceEqual(legacy.Detail(u)),
        "streamed Detail parity");
    Check(plain.LatestFill()==scored.LatestFill() && plain.LatestFill()==legacy.LatestFill(),"native fill recency");
    rows.Add(new {cut=index,status,body=actual});
}

Clock("Restart",0);
for(int i=0;i<=720;i++)
{
    if(i>0) Clock("Tick",i*step,true);
    Compare(i,i==720?"Complete":"Playing");
}
Clock("Tick",721*step,false);
Compare(720,"Complete");
Clock("Restart",800*step);
Compare(0,"Playing");
Clock("Tick",801*step,true);
Clock("Tick",802*step,true);
Clock("Pause",wanted:true);
Clock("Tick",900*step,false);
Compare(2,"Paused");
Compare(2,"Paused");
Clock("Resume",900*step,true);
Clock("Tick",901*step-1,false);
Compare(2,"Playing");
Clock("Tick",901*step,true);
Compare(3,"Playing");
Clock("Restart",1000*step);
Compare(0,"Playing");
Console.WriteLine(JsonSerializer.Serialize(new { plain=plain.Admission, legacy=legacy.Admission, scored=scored.Admission, rows }));

static void Check(bool ok,string stage)
{
    if(!ok) throw new InvalidDataException("scoreboard witness: "+stage);
}

sealed class Projection
{
    private const BindingFlags Instance = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    private const BindingFlags Static = BindingFlags.Static | BindingFlags.NonPublic;
    private readonly JsonSerializerOptions options;
    private readonly object mode, clock;
    internal string Admission { get; }

    internal Projection(string dll,string hourPath,byte[] hour,byte[]? pair)
    {
        var context=new PreviewLoad(dll);
        var assembly=context.LoadFromAssemblyPath(dll);
        var codec=context.LoadFromAssemblyName(new AssemblyName("Egm.Snapshot")).GetType("Egm.Snapshot.SnapshotCodec",true)!;
        options=(JsonSerializerOptions)codec.GetProperty("Json")!.GetValue(null)!;
        var type=assembly.GetType("Egm.Omarchy.Preview.PaperHourMode",true)!;
        clock=Make(assembly.GetType("Egm.Omarchy.Preview.HourPlayback",true)!);
        if(pair is not null)
        {
            using var input=new MemoryStream(pair,writable:false);
            mode=type.GetMethod("CaptureStrategyResults",Static)!.Invoke(null,[input])!;
            Admission="production-pair-capture";
            return;
        }
        if(Convert.ToHexStringLower(SHA256.HashData(hour))!="0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0")
            throw new InvalidDataException("base fixture pin");
        var capture=type.GetMethod("Capture",Static)!;
        if(OperatingSystem.IsLinux() && RuntimeInformation.ProcessArchitecture==Architecture.X64)
        {
            mode=capture.Invoke(null,[hourPath])!;
            Admission="production-file-capture";
        }
        else
        {
            // Only these plain test comparisons hydrate on Windows. The new
            // mode above uses exactly the same capture factory as production.
            try
            {
                capture.Invoke(null,[hourPath]);
                throw new InvalidDataException("legacy file admission changed");
            }
            catch(TargetInvocationException e) when(e.InnerException is IOException) {}
            var report=JsonSerializer.Deserialize(hour,type.GetNestedType("HourReport",BindingFlags.NonPublic)!,options)!;
            mode=Make(type,report);
            Admission="test-only-legacy-pinned-hydration";
        }
    }

    internal object View(int cut,string status)
    {
        var plan=Call(mode,"View",clock,null)!;
        if(Value<int>(clock,"Index")!=cut || Value<string>(clock,"Status")!=status ||
           Value<int>(Value<object>(plan,"Cursor"),"Revision")!=cut)
            throw new InvalidDataException("playback or cursor lineage");
        return plan;
    }

    internal static T Value<T>(object value,string prop) => (T)value.GetType().GetProperty(prop,Instance)!.GetValue(value)!;
    private static object[] Windows(object plan) => Value<object[]>(plan,"InitialWindows");
    internal static object Paper(object plan) => Windows(plan).Single(w=>Value<string>(w,"Role")=="paper");
    internal int LatestFill() => (int)Call(mode,"LatestNativeFill",clock)!;
    internal byte[] Json(object value) => JsonSerializer.SerializeToUtf8Bytes(value,value.GetType(),options);
    internal byte[] Detail(object plan) => JsonSerializer.SerializeToUtf8Bytes(
        Windows(plan).Select(w=>Value<object?>(w,"StreamDetail")).ToArray(),options);
    internal object? ClockAction(string method,long? time) => time is long t ? Call(clock,method,t) : Call(clock,method);
    private static object Make(Type type,params object[] args) => Activator.CreateInstance(type,Instance,null,args,null)!;
    private static object? Call(object obj,string method,params object?[] args) =>
        obj.GetType().GetMethod(method,Instance)!.Invoke(obj,args);
}

sealed class PreviewLoad(string dll) : AssemblyLoadContext
{
    private readonly AssemblyDependencyResolver resolver=new(dll);
    protected override Assembly? Load(AssemblyName name) =>
        resolver.ResolveAssemblyToPath(name) is { } path ? LoadFromAssemblyPath(path) : null;
}

