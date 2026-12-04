using System.Reflection;
using System.Runtime.InteropServices;
using System.Text.Json;
using Egm.Omarchy.Preview;

if (!OperatingSystem.IsWindows()) throw new Exception("This witness never starts GTK.");
void Need(bool accepted, string label)
{
    if (!accepted) throw new Exception(label);
}

var assembly = Assembly.LoadFrom(args[0]);
var type = assembly.GetType("Egm.Omarchy.Preview.GtkDarkAppearance", true)!;
var callbacks = type.GetMethods(BindingFlags.NonPublic | BindingFlags.Static)
    .Single(m => m.Name == "Prepare" && m.GetParameters().Length == 5);
var traces = new Dictionary<string,string[]>();
void Flow(string key, bool dark, bool supported, bool exported, bool initialized, bool readback,
    string? failureText, params string[] expected)
{
    var trace = new List<string>();
    object[] input = [dark, (Func<bool>)(() => Step("layout",supported)),
        (Func<bool>)(() => Step("exports",exported)), (Func<bool>)(() => Step("init",initialized)),
        (Func<bool>)(() => Step("request-verify-cleanup",readback))];
    bool Step(string name,bool value) { trace.Add(name); return value; }

    var failure = (string?)callbacks.Invoke(null,input); // exact ordinary Windows candidate
    if (failure is null)
    {
        trace.Add("sample theme"); trace.Add("create first window");
    }
    Need(trace.SequenceEqual(expected), key+":"+string.Join(",",trace));
    Need(failure == failureText, key+" has the exact startup disposition");
    traces.Add(key,[.. trace]);
}
Flow("system unchanged",false,false,true,true,false,null,"exports","init","sample theme","create first window");
Flow("system missing exports",false,false,false,true,true,
    "Required GTK 3 native exports unavailable; no display initialized.","exports");
Flow("system init fails",false,false,true,false,true,
    "GTK 3 runtime or local display could not be initialized; no visual acceptance claimed.","exports","init");
Flow("incompatible layout",true,false,true,true,true,
    "App Dark preference requires a supported Linux x64 GTK 3 runtime.","layout");
Flow("missing export",true,true,false,true,true,
    "Required GTK 3 native exports unavailable; no display initialized.","layout","exports");
Flow("failed initialize",true,true,true,false,true,
    "GTK 3 runtime or local display could not be initialized; no visual acceptance claimed.","layout","exports","init");
Flow("failed readback",true,true,true,true,false,
    "GTK App Dark preference could not be verified; no window opened.","layout","exports","init","request-verify-cleanup");
Flow("readback verified",true,true,true,true,true,null,
    "layout","exports","init","request-verify-cleanup","sample theme","create first window");

Need(Marshal.SizeOf<GtkDarkAppearance.ValueStorage>() == 24, "opaque storage size");
string[] ordered = ["settings","resolve","init","setTrue","setProperty","resetFalse","getProperty","getBoolean","unset"];
void Bridge(string name, bool expected, string[] events, int verify = 1, string? failAt = null)
{
    var mock = new Fake(verify,failAt);
    bool threw = false;
    bool result = false;
    try { result = GtkDarkAppearance.Request(mock); } // real linked lifecycle; no native bridge
    catch (ArgumentException e) when (e.Message == "injected") { threw = true; }
    Need(threw == (failAt is "setTrue" or "setProperty" or "resetFalse" or "getProperty" or "getBoolean"),
        "exception preserved: "+name);
    Need(result == expected && mock.Trace.SequenceEqual(events), name+":"+string.Join(",",mock.Trace));
    traces.Add(name,[.. mock.Trace]);
}
Bridge("accepted property",true,ordered);
Bridge("property readback false",false,ordered,0);
Bridge("getter did not populate",false,ordered,-1);
Bridge("null borrowed screen",false,["settings"],failAt:"settings");
Bridge("wrong GType",false,["settings","resolve"],failAt:"resolve");
Bridge("init zero",false,["settings","resolve","init"],failAt:"init");
for (int i=3;i<=7;i++)
    Bridge("cleanup after "+ordered[i],false,[.. ordered.Take(i+1),"unset"],failAt:ordered[i]);

var paletteType = assembly.GetType("Egm.Omarchy.Preview.OmarchyPalette", true)!;
var parse = paletteType.GetMethod("Parse",BindingFlags.Static|BindingFlags.NonPublic)!;
var staged = type.GetMethod("UseStagedColors",BindingFlags.Static|BindingFlags.NonPublic)!;
var status = type.GetMethod("StyleStatus",BindingFlags.Static|BindingFlags.NonPublic)!;
object Theme(bool dark)
{
    string t = dark ? "mode = \"dark\"\nbackground = \"#101010\"\nforeground = \"#F0F0F0\"\naccent = \"#80B0FF\"\n" :
        "mode = \"light\"\nbackground = \"#F0F0F0\"\nforeground = \"#101010\"\naccent = \"#102040\"\n";
    return parse.Invoke(null,[t]) ?? throw new Exception("Valid staged theme: "+dark);
}
var paletteCases = new List<object>();
foreach (bool? observed in new bool?[] { null,false,true })
{
    string label = observed == true ? "dark" : observed == false ? "light" : "unknown";
    string text = (string)status.Invoke(null,[observed])!;
    Need(text == $"App Dark preference read back as true. Initial GTK window style: {label}. This is not a visual check.",
        "readback and style remain separate");
    foreach (bool? theme in new bool?[] { null,false,true })
    {
        object? supplied = theme is bool d ? Theme(d) : null;
        object? used = staged.Invoke(null,[supplied,observed]);
        bool expected = theme == true && observed == true;
        Need(expected ? ReferenceEquals(used,supplied) : used is null, "staged palette must be informed by GTK style");
        paletteCases.Add(new { theme,observed,reused=used is not null,text });
    }
}
Console.WriteLine(JsonSerializer.Serialize(new { traces,paletteCases,actualCandidateOrchestration=true,
    linkedRealGValueLifecycle=true,nativeGtkInvoked=false }));

sealed class Fake(int verify,string? failAt) : GtkDarkAppearance.ISettings
{
    private int value;
    private bool initialized;
    internal readonly List<string> Trace = [];
    private void Note(string op)
    {
        Trace.Add(op);
        if (op == failAt && op is not ("settings" or "resolve" or "init")) throw new ArgumentException("injected");
    }
    private void Check(bool condition) { if (!condition) throw new Exception("fake GTK contract"); }
    public nint DefaultSettings() { Note("settings"); return failAt=="settings" ? 0 : 17; }
    public nuint ResolveBooleanType() { Note("resolve"); return failAt=="resolve" ? 4u : 20u; }
    public nint Init(ref GtkDarkAppearance.ValueStorage storage,nuint type)
    {
        Check(!initialized&&type==20); Note("init"); initialized=failAt!="init"; return initialized?23:0;
    }
    public void Unset(ref GtkDarkAppearance.ValueStorage storage)
    {
        Check(initialized); Note("unset"); initialized=false;
    }
    public void SetBoolean(ref GtkDarkAppearance.ValueStorage storage,int enabled)
    {
        Check(initialized && enabled is 0 or 1); Note(enabled==1?"setTrue":"resetFalse"); value=enabled;
    }
    public int GetBoolean(ref GtkDarkAppearance.ValueStorage storage) { Check(initialized); Note("getBoolean"); return value; }
    public void SetProperty(nint settings,string property,ref GtkDarkAppearance.ValueStorage storage)
    {
        Check(initialized&&settings==17&&property=="gtk-application-prefer-dark-theme"&&value==1); Note("setProperty");
    }
    public void GetProperty(nint settings,string property,ref GtkDarkAppearance.ValueStorage storage)
    {
        Check(initialized&&settings==17&&property=="gtk-application-prefer-dark-theme"&&value==0);
        Note("getProperty"); if (verify>=0) value=verify;
    }
}

