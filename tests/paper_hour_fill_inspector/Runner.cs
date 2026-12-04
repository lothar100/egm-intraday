using System.Diagnostics;
using System.Globalization;
using System.Reflection;
using System.Runtime.Loader;
using System.Text.Json;
using System.Text.Json.Nodes;

if(args.Length!=4) throw new ArgumentException("exact base/candidate Preview plus original triple/four lines");
CultureInfo.CurrentCulture=CultureInfo.CurrentUICulture=CultureInfo.GetCultureInfo("fr-FR");
var baseRun=new Session(args[0],File.ReadAllBytes(args[3]),authored:true);
var win=new Session(args[1],File.ReadAllBytes(args[3]),authored:true);
var offline=new Session(args[1],File.ReadAllBytes(args[2]),authored:false);
var second=new Session(args[1],File.ReadAllBytes(args[3]),authored:true,peer:win);
string[] keys=["paper:test","stock:aapl","stock:msft","crypto:btc-usd","crypto:eth-usd"];
var early=new Dictionary<int,object>();
var proofs=new List<object>();
var refused=new List<string>();
var passed=new List<string>();
int selectedWholePlans=0;
const string inspector="\n\nInspecting recorded fill ";
int comparisons=0,marks=0,tickets=0;

static void Need(bool ok,string why) { if(!ok) throw new InvalidDataException(why); }
string Text(object plan,string name)=>Session.Value<string>(Session.Detail(plan),name);
string Id(object request)=>Session.Value<string>(Session.Value<object>(request,"Key"),"ActionId");
bool Clearing(object request)=>Session.Value<bool>(request,"Clear");
object Request(object plan)=>Session.Request(plan) ?? throw new InvalidDataException("Missing actual chart request.");
void Blank(object plan,string why)
{
    Need(!Text(plan,"TechnicalBody").Contains(inspector,StringComparison.Ordinal) &&
         !Text(plan,"Summary").Contains(inspector,StringComparison.Ordinal),why);
}
void Note(string kind,object plan)
{
    baseRun.At(win.Index);
    var expected=baseRun.View();
    var reported=win.Node(plan);
    var unselected=baseRun.Node(expected);
    var detail=reported["initialWindows"]!.AsArray().Single(x=>x!["role"]!.GetValue<string>()=="detail")!;
    string body=detail["body"]!.GetValue<string>();
    int start=body.IndexOf(inspector,StringComparison.Ordinal);
    Need(start>=0 && start==body.LastIndexOf(inspector,StringComparison.Ordinal),"one selected Detail suffix");
    detail["body"]=body[..start];
    Need(reported.ToJsonString()==unselected.ToJsonString(),"active inspection changes no other plan field");
    selectedWholePlans++;
    var d=Session.Detail(plan);
    proofs.Add(new {kind,cut=win.Index,symbol=win.Symbol,status=win.Status,summary=Session.Value<string>(d,"Summary"),
                    body=Session.Value<string>(d,"TechnicalBody")});
}
void Refuse(object req,string what)
{
    object? active=win.Active; int cursor=win.Index;
    Need(!win.Apply(req) && ReferenceEquals(active,win.Active) && win.Index==cursor,"refused without mutation: "+what);
    refused.Add(what);
}

baseRun.Restart(); win.Restart(); offline.Restart();
Need(!offline.HasInspector && win.HasInspector,"exact authored-only gate");
Need(offline.Select(keys[0]),"legacy select");
offline.At(61);
Need(Session.Request(offline.View()) is null,"legacy Chart has no inspection request even at visible native hit");
Blank(offline.View(),"legacy no inspection");
for(int c=0;c<=720;c++)
{
    baseRun.At(c);win.At(c);
    foreach(string k in keys)
    {
        Need(baseRun.Select(k)&&win.Select(k),"real catalog");
        var a=baseRun.View();var b=win.View();
        Need(baseRun.Json(a).AsSpan().SequenceEqual(win.Json(b)) &&
             baseRun.Json(Session.Detail(a)).AsSpan().SequenceEqual(win.Json(Session.Detail(b))),"byte-exact full unactivated plans and Detail");
        Need(baseRun.Recent==win.Recent,"native recency parity");
        var count=Session.MarkerActions(b).Length;
        var req=Session.Request(b);
        Need((req is not null)==(k==keys[0] && count>0),"only current visible TEST fill gets a ticket");
        if(req is not null)
        {
            Need(!Clearing(req) && Session.Value<int>(Session.Value<object>(req,"Key"),"NativeActionIndex")==
                 Session.MarkerActions(b)[^1],"exact latest visible mark and no automatic inspection");
            if(c is 47 or 61 or 108 or 124 or 645) early[c]=req;
            tickets++;
        }
        marks+=count;
        comparisons++;
    }
}
Need(comparisons==3605 && marks==660 && early.Count==5,"five complete cut sequences");
baseRun.Restart();Need(baseRun.Select(keys[0]),"prior TEST for activated parity");
win.Restart();Need(win.Select(keys[0]),"TEST for active history");
win.At(46);
Need(Session.Request(win.View()) is null,"before first fill no click");
Refuse(early[47],"future prior-run frame");
win.At(47);
var first=Request(win.View());
Need(Id(first)=="F01" && win.Apply(first),"latest visible fill on real TEST chart");
var f01Inspection=win.View();
Need(Clearing(Request(f01Inspection)) && Id(Request(f01Inspection))=="F01","typed clear only while active");
Note("F01",f01Inspection);
Refuse(first,"old inspect after same-cut refresh");
var f01Clear=Request(f01Inspection);
Need(win.Apply(f01Clear),"genuine matching typed clear");
var clearedFirst=win.View();
Blank(clearedFirst,"clear removes detail");
Refuse(f01Clear,"replayed clear after already clear");
passed.Add("same-cut clear");
win.At(61);
var initial61=win.View();
var f02=Request(initial61);
Need(Id(f02)=="F02" && Session.MarkerActions(initial61).SequenceEqual([4,6]),"latest-of-two real marker keys");
Refuse(win.Rekey(f02,first),"older visible F01 instead of the displayed latest F02");
Refuse(win.Rekey(f02,early[645]),"future F11 key on current handle");
Refuse(win.ChangeKey(f02,"Owner","range"),"wrong owner on current handle");
Refuse(win.ChangeKey(f02,"OwnerRunId",new string('0',64)),"wrong owner run on current handle");
second.Restart();second.At(61);
Refuse(Request(second.View()),"foreign same-cut session handle");
Need(win.Apply(f02),"current F02 inspection");
Refuse(f02,"cannot replace the active inspection before refresh");
var pending=win.View();
Note("F02Pending",pending);
var staleClear=Request(pending);
Refuse(win.Rekey(staleClear,first),"typed clear must name exact active F02 key");
win.Pause();
var beforeReopen=win.View();var closedTicket=Request(beforeReopen);
var afterReopen=win.View();var openTicket=Request(afterReopen);
Need(!ReferenceEquals(Session.Get(closedTicket,"Handle"),Session.Get(openTicket,"Handle")) &&
     Id(openTicket)=="F02" && Clearing(openTicket) &&
     Text(beforeReopen,"TechnicalBody")==Text(afterReopen,"TechnicalBody"),"fresh same-paused-cut reopen preserves only valid selected history");
Refuse(closedTicket,"closed Chart handle after same-cut reopened projection");
Refuse(staleClear,"superseded exact clear handle");
passed.Add("reopen rotated ticket");
win.Resume();win.At(71);
Need(Id(Request(win.View()))=="F02","forward update must retain the exact inspected fill");
Note("F02Confirmed",win.View());
win.At(89);
Note("F02DifferentLiveOrder",win.View());
win.At(100);
Note("F02EarlierHistory",win.View());
win.At(120);
var expiring=Request(win.View());
Need(Clearing(expiring) && Id(expiring)=="F02","age-out exclusive upper edge");
win.At(121);
var expired=win.View();
Blank(expired,"expired exact fill clears rather than retargets");
Need(!Clearing(Request(expired)) && Id(Request(expired))=="F03","new choice is not an automatic inspection");
Refuse(expiring,"expired fill clear ticket");
passed.Add("age-out never retargets");
win.Restart();win.At(61);
Need(win.Apply(Request(win.View())),"second F02 inspect");
win.Pause();
var beforeSwitch=Request(win.View());
Need(win.Select("stock:aapl"),"companion view");
var companion=win.View();
Need(Session.Request(companion) is null,"companion has no ticket");
Blank(companion,"companion clears inspection immediately on same cut");
Refuse(beforeSwitch,"old TEST operation after companion switch");
Need(win.Select(keys[0]),"switch back");
Blank(win.View(),"switch back cannot import the old selection");
passed.Add("companion switch/back");
win.Resume();win.At(175);
var stale=win.View();
Need(Id(Request(stale))=="F04" && win.Apply(Request(stale)),"earlier valid fill on current stale quote");
var staleResult=win.View();
Note("F04OnStaleCut",staleResult);
var savedOnStale=Request(staleResult);
win.Restart();
var restart=win.View();
Need(win.Index==0 && Session.Request(restart) is null && win.Recent<0,"restart clears future access");
Blank(restart,"restart clears selected fill");
Refuse(savedOnStale,"restart invalidates previous ticket");
passed.Add("stale quote and restart");
Console.WriteLine(JsonSerializer.Serialize(new { comparisons,marks,tickets,selectedWholePlans,proofs,refused,passed }));

sealed class Session
{
    private const BindingFlags I=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
    private const BindingFlags S=BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic;
    private readonly object hour,symbols,clock;
    private readonly JsonSerializerOptions options;
    private readonly Assembly assembly;
    private long ticks;
    private static long Dwell=>Stopwatch.Frequency*5L;
    internal Session(string dll,byte[] exact,bool authored,Session? peer=null)
    {
        if(peer is not null)
        {
            // A distinct live session in the same runtime type universe, so
            // rejection has to come from the production frame identity gate.
            assembly=peer.assembly;
            options=peer.options;
        }
        else
        {
            var context=new LoadPreview(dll);
            assembly=context.LoadFromAssemblyPath(dll);
            options=(JsonSerializerOptions)context.LoadFromAssemblyName(new AssemblyName("Egm.Snapshot"))
                .GetType("Egm.Snapshot.SnapshotCodec",true)!.GetProperty("Json")!.GetValue(null)!;
        }
        var mode=assembly.GetType("Egm.Omarchy.Preview.PaperHourMode",true)!;
        clock=Make(assembly.GetType("Egm.Omarchy.Preview.HourPlayback",true)!);
        using var input=new MemoryStream(exact,false);
        var got=mode.GetMethod(authored?"CaptureAuthoredAdvisory":"CaptureExplorerStrategyResults",S)!.Invoke(null,[input])!;
        hour=got.GetType().GetField("Item1")!.GetValue(got)!;
        symbols=got.GetType().GetField("Item2")!.GetValue(got)!;
    }
    internal bool Select(string k)=>(bool)Call(symbols,"Select",k,false)!;
    internal bool HasInspector=>Value<bool>(hour,"HasFillInspector");
    internal int Index=>Value<int>(clock,"Index");
    internal string Status=>Value<string>(clock,"Status");
    internal string Symbol=>Value<string>(symbols,"Selected");
    internal int Recent=>(int)Call(hour,"LatestNativeFill",clock)!;
    internal object? Active
    {
        get { var overlay=Get(hour,"fillOverlay");return overlay is null?null:Get(overlay,"Current"); }
    }
    internal bool Apply(object req)=>(bool)Call(hour,"ApplyFillInspection",req)!;
    internal object Rekey(object req,object source)
    {
        var copy=Clone(req);Put(copy,"Key",Get(source,"Key"));return copy;
    }
    internal object ChangeKey(object req,string prop,object val)
    {
        var copy=Clone(req);var key=Clone(Value<object>(req,"Key"));
        Put(key,prop,val);Put(copy,"Key",key);return copy;
    }
    internal void Restart()=>Call(clock,"Restart",ticks);
    internal void At(int n)
    {
        if(Index>n) throw new InvalidDataException("test must explicitly restart before rewind");
        while(Index<n)
        {
            ticks+=Dwell;
            if(!((bool)Call(clock,"Tick",ticks)!)) throw new InvalidDataException("expected actual clock tick");
        }
    }
    internal void Pause()
    {
        if(!((bool)Call(clock,"Pause")!)) throw new InvalidDataException("expected pause");
    }
    internal void Resume()
    {
        if(!((bool)Call(clock,"Resume",ticks)!)) throw new InvalidDataException("expected resume");
    }
    internal object View()
    {
        var result=Call(hour,"View",clock,symbols)!;
        if(Value<int>(Value<object>(result,"Cursor"),"Revision")!=Index)
            throw new InvalidDataException("actual view not current cut");
        return result;
    }
    internal JsonNode Node(object item)=>JsonSerializer.SerializeToNode(item,item.GetType(),options)!;
    internal byte[] Json(object item)=>JsonSerializer.SerializeToUtf8Bytes(item,item.GetType(),options);
    internal static object? Request(object plan)=>Get(Window(plan,"explorer"),"FillInspection");
    internal static object Detail(object plan)=>Value<object>(Window(plan,"detail"),"StreamDetail");
    internal static int[] MarkerActions(object plan)
    {
        var plot=Get(Window(plan,"explorer"),"RecordedQuotes");
        var marks=plot is null ? null : (Array?)Get(plot,"ArchiveMarkers");
        return marks is null ? [] : marks.Cast<object>().SelectMany(x=>Value<int[]>(x,"ActionIndices")).ToArray();
    }
    private static object Window(object p,string name)=>Value<object[]>(p,"InitialWindows").Single(x=>Value<string>(x,"Role")==name);
    internal static object? Get(object item,string name)=>item.GetType().GetProperty(name,I)?.GetValue(item) ??
        item.GetType().GetField(name,I)?.GetValue(item);
    internal static T Value<T>(object item,string name)=>(T)Get(item,name)!;
    private static void Put(object item,string name,object? value)=>item.GetType().GetProperty(name,I)!.SetValue(item,value);
    private static object Clone(object item)=>typeof(object).GetMethod("MemberwiseClone",I)!.Invoke(item,[])!;
    private static object Make(Type t,params object[] args)=>Activator.CreateInstance(t,I,null,args,null)!;
    private static object? Call(object o,string n,params object[] a)=>o.GetType().GetMethod(n,I)!.Invoke(o,a);
}
sealed class LoadPreview(string dll) : AssemblyLoadContext
{
    private readonly AssemblyDependencyResolver resolver=new(dll);
    protected override Assembly? Load(AssemblyName a)=>
        resolver.ResolveAssemblyToPath(a) is { } p ? LoadFromAssemblyPath(p) : null;
}

