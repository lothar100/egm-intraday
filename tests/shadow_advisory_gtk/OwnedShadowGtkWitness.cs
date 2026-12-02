using System.Diagnostics;
using System.Reflection;
using System.Collections;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.Win32.SafeHandles;

const BindingFlags I=BindingFlags.Instance|BindingFlags.NonPublic|BindingFlags.Public;
const BindingFlags S=BindingFlags.Static|BindingFlags.NonPublic|BindingFlags.Public;
const string Prefix="Egm.Omarchy.Preview.";
const string RunId="d5b71ddd10f71fbfca862035d9c7de73bb35027f0cb8be0791596168cdee8cf3";
const string Epoch="incremental-fixture-epoch";
static object? Get(object o,string p)=>o.GetType().GetProperty(p,I)!.GetValue(o);
static object? Call(object o,string p,params object?[] args)=>o.GetType().GetMethod(p,I)!.Invoke(o,args);
static void Need(bool v,string why){if(!v)throw new InvalidDataException(why);}
static string Hash(byte[] b)=>Convert.ToHexStringLower(SHA256.HashData(b));
var json=new JsonSerializerOptions { PropertyNamingPolicy=JsonNamingPolicy.CamelCase };
string Encode(object value)=>JsonSerializer.Serialize(value,value.GetType(),json);
Need(args.Length is 2 or 5 && Path.IsPathFullyQualified(args[0]),"Use one admitted fixture role.");
var assembly=Assembly.LoadFrom(args[0]);
var desktop=assembly.GetType("GtkDesktop",true)!;
if(args is [_, "shape"])
{
    var types=assembly.GetTypes().Select(x=>x.Name).Where(x=>x.StartsWith("Shadow",StringComparison.Ordinal)||
        x=="NativeShadowDetailSession").Order().ToArray();
    var methods=desktop.GetMethods(S).Where(m=>m.Name is "Run" or "RunShadowDetail" or "PaintCurrentAdvisories")
        .OrderBy(m=>m.ToString(),StringComparer.Ordinal).Select(m=>new
        {
            abi=m.ToString(),
            il=Hash(m.GetMethodBody()?.GetILAsByteArray()??[])
        }).ToArray();
    Console.WriteLine(Encode(new { types,methods }));
    return 0;
}
Need(args.Length==5,"Expected the executable, three local read roles and the actual report.");
int Fd(string v)=>int.Parse(v,NumberStyles.None,CultureInfo.InvariantCulture);
int fd0=Fd(args[1]),fd1=Fd(args[2]),ctrl=Fd(args[3]);
int gtk=Fd(Environment.GetEnvironmentVariable("EGM_GTK_ABI_CONTROL_FD")??"");
Need(new[]{fd0,fd1,ctrl,gtk}.Distinct().Count()==4 && new[]{fd0,fd1,ctrl,gtk}.All(x=>x>2),
    "Expected four distinct privately owned read roles.");
using var events=new StreamReader(new FileStream(new SafeFileHandle((nint)ctrl,true),FileAccess.Read),new UTF8Encoding(false,true));
var ownerType=assembly.GetType(Prefix+"NativeReattachFeed",true)!;
using var owner=(IDisposable)ownerType.GetConstructors(I).Single().Invoke([RunId,Epoch,fd0,fd1,null]);
var sameRun=assembly.GetType(Prefix+"SameRunPaperPresentation",true)!;
var rules=sameRun.GetMethod("ReadCurrentStream",S)!.Invoke(null,[args[4]])!;
var session=assembly.GetType(Prefix+"NativeShadowDetailSession",true)!.GetConstructors(I).Single().Invoke([owner,rules]);
var box=Get(session,"Mailbox")!;
var ruleMaker=rules.GetType().GetMethods(I).Single(x=>x.Name=="Build" && x.GetParameters() is [{ParameterType.Name:"NativeFeedUpdate"}]);
var baseMaker=assembly.GetType("NativePresentation",true)!.GetMethod("Build",S)!;
var bindingMaker=assembly.GetType(Prefix+"ShadowBinding",true)!.GetConstructors(I).Single(x=>x.GetParameters().Length==12);
object Detail(object p)=>((IEnumerable)Get(p,"InitialWindows")!).Cast<object>().Single(x=>(string)Get(x,"Role")! == "detail");
object Latest()=>Get(owner,"Latest")!;
object Projection(object native)=>Get(native,"Projection")!;
object Cursor(object native)=>Get(Projection(native),"Cursor")!;
long Version(object native)=>(long)Get(native,"Version")!;
int? Rev(object native)=>(int?)Get(Cursor(native),"Revision");
string? End(object native)=>(string?)Get(native,"EndReason");
Exception? workerError=null;

var thread=new Thread(ProcessEvents) { IsBackground=true,Name="OpenAI local shadow GTK test driver" };
thread.Start();
int result=(int)desktop.GetMethod("RunShadowDetail",S)!.Invoke(null,[session])!;
Need(thread.Join(TimeSpan.FromSeconds(4)), "Test event owner did not end.");
if(workerError is not null)throw new InvalidDataException("Authored event owner stopped.",workerError);
return result;

void ProcessEvents()
{
    try
    {
        var tickets=new Dictionary<string,object>(StringComparer.Ordinal);
        int count=0;long priorNative=0;
        while(events.ReadLine() is { } line)
        {
            Need(++count<=18 && line.Length<=2048,"Closed event grammar limit.");
            using var doc=JsonDocument.Parse(line,new JsonDocumentOptions{AllowDuplicateProperties=false,MaxDepth=4});
            var e=doc.RootElement;
            string edge=e.GetProperty("edge").GetString()!;
            long tick=e.GetProperty("tick").GetInt64();
            Need(tick is >=0 and <=40,"Expected only authored local ticks.");
            if(edge is "owner-r1" or "owner-r2" or "owner-r3" or "owner-r4" or "owner-eof")
            {
                var stopwatch=Stopwatch.StartNew();
                while(true)
                {
                    var actual=Latest();
                    bool reached=edge=="owner-eof" ? End(actual)=="endOfStream" :
                        End(actual) is null && Rev(actual)==edge[^1]-'0';
                    if(reached && Version(actual)>priorNative)break;
                    Need(stopwatch.ElapsedMilliseconds<3000,"Expected actual native pipe update.");
                    Thread.Sleep(1);
                }
                Call(box,"ObserveNative",tick);
            }
            else if(edge=="clock") Call(box,"ObserveClock",tick);
            else if(edge is "issue-A1" or "issue-A2" or "issue-A3")
            {
                string id=edge[6..];
                object ticket=Call(box,"Issue",id,tick,e.GetProperty("deadline").GetInt64())!;
                Need(ticket is not null && (string)Get(ticket,"Sha256")! == e.GetProperty("digest").GetString(),
                    "Actual issued ticket must match the independent exact literal.");
                tickets.Add(id,ticket!);
            }
            else if(edge is "offer-A1" or "offer-A2" or "offer-A3" or "offer-A1-wrong-owner" or "repeat-A1" or
                "repeat-corrupt-A1" or "offer-stale-A1" or "offer-stale-A3")
            {
                string id=e.GetProperty("ticket").GetString()!;
                Need(id is "A1" or "A2" or "A3","Unexpected authored ticket.");
                var claim=e.GetProperty("scope").EnumerateArray()
                    .Select(x=>x.ValueKind==JsonValueKind.Number?(object)x.GetInt32():x.GetString()!).ToArray();
                Need(claim.Length==12,"Expected exact independently authored scope.");
                byte[] bytes=Convert.FromBase64String(e.GetProperty("body").GetString()!);
                Need(bytes.Length<=256,"This GUI witness does not deliver oversized responses.");
                Call(box,"Offer",tickets[id],bindingMaker.Invoke(claim),tick,bytes);
            }
            else throw new InvalidDataException("Unknown test event.");
            var shown=Call(box,"Read")!;
            var actualNative=Latest();
            var native=Get(shown,"Native")!;
            var expectedNative=baseMaker.Invoke(null,[Projection(actualNative),End(actualNative)])!;
            var baselineRule=Get(Detail(ruleMaker.Invoke(rules,[actualNative])!),"RecordedNativeRule");
            var detail=Get(shown,"Detail")!;
            var baseline=Detail(expectedNative);
            Need((long)Get(shown,"NativeVersion")! == Version(actualNative) &&
                Encode(native)==Encode(expectedNative) && Equals(Get(detail,"RecordedNativeRule"),baselineRule) &&
                Equals(Get(detail,"Body"),Get(baseline,"Body")) &&
                Get(detail,"RecordedForecast") is null && !(bool)Get(native,"ControlsAvailable")!,
                "Shadow view was not identical to independent native rule/order/risk state.");
            priorNative=Version(actualNative);
            var v=Encode(new { edge, revision=Rev(actualNative), nativeVersion=priorNative,
                end=End(actualNative), status=Get(shown,"Status"), receipts=Get(shown,"ReceiptConsumptions"),
                decodes=Get(shown,"InnerDecodes"), localTick=Get(shown,"AuthoredObserverTick"),
                cursor=Cursor(actualNative), state=Get(Projection(actualNative),"State") });
            Console.WriteLine("fixture-event:"+v);Console.Out.Flush();
        }
    }
    catch(Exception e) { workerError=e; Console.Error.WriteLine("Authored shadow GTK test event failed."); }
}
