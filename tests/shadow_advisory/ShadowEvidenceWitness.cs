using System.Collections;
using System.Diagnostics;
using System.Reflection;
using System.Text.Json;
using Microsoft.Win32.SafeHandles;
const BindingFlags I=BindingFlags.Instance|BindingFlags.NonPublic|BindingFlags.Public;
const BindingFlags S=BindingFlags.Static|BindingFlags.NonPublic|BindingFlags.Public;
static object? Get(object o,string p)=>o.GetType().GetProperty(p,I)!.GetValue(o);
static object? Call(object o,string p,params object?[] args)=>o.GetType().GetMethod(p,I)!.Invoke(o,args);
static void Need(bool ok,string why){if(!ok)throw new InvalidDataException(why);}
static object Item(JsonElement v)=>v.ValueKind==JsonValueKind.Number?v.GetInt32():v.GetString()!;
var json=new JsonSerializerOptions{PropertyNamingPolicy=JsonNamingPolicy.CamelCase};
string Encode(object? o)=>JsonSerializer.Serialize(o,o?.GetType()??typeof(object),json);
var a=Assembly.LoadFrom(args[0]);const string Prefix="Egm.Omarchy.Preview.";
const string Run="d5b71ddd10f71fbfca862035d9c7de73bb35027f0cb8be0791596168cdee8cf3", Epoch="incremental-fixture-epoch";
if (args is [_, "shape"])
{
    var types=a.GetTypes().Where(t=>t.Name.StartsWith("Shadow",StringComparison.Ordinal)).Select(t=>t.Name).Order().ToArray();
    Console.WriteLine(JsonSerializer.Serialize(types));
    return 0;
}
Need(args is [_,_,_,_,_],"Expected exact runner roles.");
int fd0=int.Parse(args[1],System.Globalization.CultureInfo.InvariantCulture),fd1=int.Parse(args[2],System.Globalization.CultureInfo.InvariantCulture),cfd=int.Parse(args[3],System.Globalization.CultureInfo.InvariantCulture);
Need(fd0>2 && fd1>2 && cfd>2 && fd0!=fd1 && fd0!=cfd && fd1!=cfd,"Independent owned test/engine inputs.");
using var commands=new StreamReader(new FileStream(new SafeFileHandle((nint)cfd,true),FileAccess.Read),new System.Text.UTF8Encoding(false,true));
var rtype=a.GetType(Prefix+"NativeReattachFeed",true)!;
using var reader=(IDisposable)rtype.GetConstructors(I).Single().Invoke([Run,Epoch,fd0,fd1,null]);
var rules=a.GetType(Prefix+"SameRunPaperPresentation",true)!.GetMethod("ReadCurrentStream",S)!.Invoke(null,[args[4]])!;
var box=a.GetType(Prefix+"ShadowAdvisoryMailbox",true)!.GetConstructors(I).Single().Invoke([reader,rules]);
var makeBinding=a.GetType(Prefix+"ShadowBinding",true)!.GetConstructors(I).Single(c=>c.GetParameters().Length==12);
var presenter=a.GetType("NativePresentation",true)!.GetMethod("Build",S)!;
var ruleBuild=rules.GetType().GetMethods(I).Single(m=>m.Name=="Build"&&m.GetParameters() is [{ParameterType.Name:"NativeFeedUpdate"}]);
var tickets=new Dictionary<string,object>(StringComparer.Ordinal);
long lastVersion=-1;int count=0;
object Latest()=>Get(reader,"Latest")!;
object Detail(object plan)=>((IEnumerable)Get(plan,"InitialWindows")!).Cast<object>().Single(w=>(string)Get(w,"Role")! == "detail");
string? End(object n)=>(string?)Get(n,"EndReason");
long Version(object n)=>(long)Get(n,"Version")!;
object Projection(object n)=>Get(n,"Projection")!;
object Cursor(object n)=>Get(Projection(n),"Cursor")!;
int? Revision(object n)=>(int?)Get(Cursor(n),"Revision");
string NativeStatus(object n)=>(string)Get(Cursor(n),"Status")!;
void Wait(Func<object,bool> ready)
{
    var start=Stopwatch.StartNew();
    while(start.ElapsedMilliseconds<4000)
    {
        if(ready(Latest()))return;
        Thread.Sleep(1);
    }
    var state=Latest();
    throw new InvalidDataException($"Timed out waiting for actual native read: {Version(state)}, {Revision(state)}, {NativeStatus(state)}, {End(state)}.");
}

while(commands.ReadLine() is { } line)
{
    Need(++count<=30 && line.Length<=2048,"Closed owned test input capacity.");
    using var doc=JsonDocument.Parse(line,new JsonDocumentOptions { AllowDuplicateProperties=false,MaxDepth=6 });
    var ev=doc.RootElement;string edge=ev.GetProperty("edge").GetString()!;long tick=ev.GetProperty("tick").GetInt64();
    string? ticketHash=null;
    switch(edge)
    {
        case "open-initial": Call(box,"OpenInitial",tick);break;
        case "owner-r1": case "owner-r2": case "owner-r3": case "owner-r4":
            int rev=edge[^1]-'0';
            Wait(n=>End(n)==null && Version(n)>lastVersion && Revision(n)==rev && NativeStatus(n)=="validatedSnapshot");
            Call(box,"ObserveNative",tick);break;
        case "owner-repeat-r1":
            Wait(n=>End(n)==null && Version(n)>lastVersion && Revision(n)==1 && NativeStatus(n)=="staleLastKnown");
            Call(box,"ObserveNative",tick);break;
        case "owner-eof":
            Wait(n=>End(n)=="endOfStream" && Version(n)>lastVersion);
            Call(box,"ObserveNative",tick);break;
        case "arm-replacement":Need((bool)Call(box,"ArmReplacement",tick)!,"Real owned replacement did not arm.");break;
        case "view-detach":Call(box,"DetachView",tick);break;
        case "clock":Call(box,"ObserveClock",tick);break;
        case "issue":
            string id=ev.GetProperty("token").GetString()!;
            var ticket=Call(box,"Issue",id,tick,ev.GetProperty("deadline").GetInt64())
                ?? throw new InvalidDataException("Actual mailbox did not issue an expected private ticket.");
            Need(tickets.TryAdd(id,ticket),"Unexpected duplicate test ticket.");
            ticketHash=(string)Get(ticket,"Sha256")!;
            break;
        case "offer":
            string lookup=ev.GetProperty("token").GetString()!;
            tickets.TryGetValue(lookup,out var grant);
            object[] columns=ev.GetProperty("claim").EnumerateArray().Select(Item).ToArray();
            Need(columns.Length==12,"Closed incoming binding shape for this harness.");
            columns[10]=(long)(int)columns[10];columns[11]=(long)(int)columns[11];
            var claimed=makeBinding.Invoke(columns);
            // Test transport is only the byte carrier. It is not the receipt parser.
            byte[] body=ev.GetProperty("raw").GetBytesFromBase64();
            Call(box,"Offer",grant,claimed,tick,body);
            break;
        default: throw new InvalidDataException("Unknown bounded fixture edge.");
    }
    var n=Latest();lastVersion=Version(n);
    var view=Call(box,"Read")!;
    var delivered=Get(view,"Native")!;
    var native=presenter.Invoke(null,[Projection(n),End(n)])!;
    var detail=Get(view,"Detail")!;
    var baseDetail=Detail(native);
    var baselineRule=Get(Detail(ruleBuild.Invoke(rules,[n])!),"RecordedNativeRule");
    var overlayRule=Get(detail,"RecordedNativeRule");
    string rawPlan=Encode(native);
    Need(Encode(delivered)==rawPlan ,"Exact native plan changed.");
    Need(Get(detail,"Role") as string=="detail" && Encode(Get(detail,"Body"))==Encode(Get(baseDetail,"Body")) &&
        Encode(overlayRule)==Encode(baselineRule) && Get(detail,"RecordedForecast")==null &&
        !(bool)Get(delivered,"ControlsAvailable")!,"Advice changed native rules, body, forecast field or controls.");
    var focused=Get(detail,"StreamDetail")!;
    Console.WriteLine(JsonSerializer.Serialize(new
    {
        ticketHash,status=Get(view,"Status"), rows=Get(view,"Rows"),
        receipts=Get(view,"ReceiptConsumptions"),decodes=Get(view,"InnerDecodes"),time=Get(view,"AuthoredObserverTick"),
        actual=Projection(n), version=Version(n), endReason=End(n), native=native, rule=baselineRule,
        summary=Get(focused,"Summary"), technical=Get(focused,"TechnicalBody"),
    },json));
    Console.Out.Flush();
}
return 0;
