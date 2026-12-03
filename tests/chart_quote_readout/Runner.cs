using System.Diagnostics;
using System.Globalization;
using System.Reflection;
using System.Runtime.Loader;
using System.Security.Cryptography;
using System.Text.Json;

CultureInfo.CurrentCulture = CultureInfo.CurrentUICulture = CultureInfo.GetCultureInfo("fr-FR");
Check(CultureInfo.CurrentCulture.NumberFormat.NumberDecimalSeparator == ",", "culture control");

const string hourPin = "0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0";
const string explorerPin = "0fee5574cadc7be8ad3d64e7c0d6b35c531332fd9bcefbfd3fb58c1cc14b006f";
var hour = ReadPinned(args[2], hourPin);
var tracks = ReadPinned(args[3], explorerPin);
var baseline = new Projection(args[0], args[2], args[3], hour, tracks);
var candidate = new Projection(args[1], args[2], args[3], hour, tracks);
string[] keys = ["no-explorer", "paper:test", "stock:aapl", "stock:msft", "crypto:btc-usd", "crypto:eth-usd"];
long dwell = Stopwatch.Frequency * 5L;
List<Case> rows = [];

void Playback(string action, long? timestamp = null, bool? expected = null)
{
    object? a = baseline.Playback(action, timestamp);
    object? b = candidate.Playback(action, timestamp);
    Check(Equals(a, expected) && Equals(b, expected), $"clock transition {action}");
}

void Compare(string key, string state, int cut)
{
    var test = key == "no-explorer";
    var (a, aWindow) = baseline.View(test ? null : key);
    var (b, bWindow) = candidate.View(test ? null : key);
    string label = $"{key}/{state}/{cut}";
    Check(Value<int>(Value<object>(a, "Cursor"), "Revision")==cut &&
          Value<string>(baseline.Clock, "Status")==state &&
          Value<string>(candidate.Clock, "Status")==state, "cursor " + label);
    Check(Value<int>(baseline.Clock, "Index")==cut &&
          Value<int>(candidate.Clock, "Index")==cut, "clock index " + label);
    string ordinary = Value<string>(aWindow, "Body");
    string actual = Value<string>(bWindow, "Body");
    Check(actual.StartsWith(ordinary+"\n", StringComparison.Ordinal), "old chart copy " + label);
    string readout = actual[(ordinary.Length+1)..];
    Check(!readout.Contains('\n'), "exactly one new chart row " + label);
    bWindow.GetType().GetProperty("Body")!.SetValue(bWindow, ordinary);
    Check(baseline.Json(a).AsSpan().SequenceEqual(candidate.Json(b)), "window plan/geometry parity " + label);
    Check(baseline.StreamDetail(a).AsSpan().SequenceEqual(candidate.StreamDetail(b)), "detail parity " + label);
    Check(baseline.LatestFill()==candidate.LatestFill(), "native-fill recency parity " + label);
    rows.Add(new(key, state, cut, readout));
}

Playback("Restart", 0);
for (int n=0; n<=720; n++)
{
    if (n>0) Playback("Tick", n*dwell, true);
    foreach (var key in keys) Compare(key, n==720 ? "Complete" : "Playing", n);
}
Playback("Tick", 721*dwell, false);
Compare("crypto:eth-usd", "Complete", 720);
Playback("Restart", 800*dwell);
Compare("stock:aapl", "Playing", 0);
Playback("Tick", 801*dwell, true);
Playback("Tick", 802*dwell, true);
Playback("Tick", 803*dwell, true);
Playback("Pause", expected:true);
Playback("Tick", 900*dwell, false);
Compare("paper:test", "Paused", 3);
Compare("stock:aapl", "Paused", 3);
Compare("paper:test", "Paused", 3);
Playback("Resume", 900*dwell, true);
Playback("Tick", 901*dwell-1, false);
Compare("paper:test", "Playing", 3);
Playback("Tick", 901*dwell, true);
Compare("paper:test", "Playing", 4);
Console.WriteLine(JsonSerializer.Serialize(new { admission = baseline.Admission, rows }));

static void Check(bool ok, string stage)
{
    if (!ok) throw new InvalidDataException("Chart readout witness: " + stage);
}

static byte[] ReadPinned(string path, string pin)
{
    byte[] bytes = File.ReadAllBytes(path);
    Check(Convert.ToHexStringLower(SHA256.HashData(bytes)) == pin, "exact native receipt pin");
    return bytes;
}

static T Value<T>(object owner, string name) =>
    (T)owner.GetType().GetProperty(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)!
        .GetValue(owner)!;

sealed record Case(string Key, string State, int Cut, string Readout);

sealed class Projection
{
    private const BindingFlags Instance = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    private const BindingFlags Static = BindingFlags.Static | BindingFlags.NonPublic;
    private readonly Type explorerType;
    private readonly Type hourType;
    private readonly JsonSerializerOptions options;
    private readonly object mode;
    private readonly object explorer;
    internal object Clock { get; }
    internal string Admission { get; }

    internal Projection(string dll, string hourPath, string explorerPath, byte[] pinnedHour, byte[] pinnedTracks)
    {
        var session = new PreviewLoad(dll);
        var assembly = session.LoadFromAssemblyPath(dll);
        var snapshot = session.LoadFromAssemblyName(new AssemblyName("Egm.Snapshot"));
        options = (JsonSerializerOptions)snapshot.GetType("Egm.Snapshot.SnapshotCodec", true)!.GetProperty("Json")!
            .GetValue(null)!;
        explorerType = assembly.GetType("Egm.Omarchy.Preview.SymbolExplorer", true)!;
        hourType = assembly.GetType("Egm.Omarchy.Preview.PaperHourMode", true)!;
        Clock = New(assembly.GetType("Egm.Omarchy.Preview.HourPlayback", true)!);
        using var original = JsonDocument.Parse(pinnedHour);
        var origin = original.RootElement.GetProperty("originUtc").GetDateTimeOffset();
        if (OperatingSystem.IsLinux() && System.Runtime.InteropServices.RuntimeInformation.ProcessArchitecture ==
            System.Runtime.InteropServices.Architecture.X64)
        {
            mode = CallStatic(hourType, "Capture", hourPath);
            explorer = CallStatic(explorerType, "Capture", explorerPath, origin, null);
            Admission = "production-capture";
        }
        else
        {
            // The production admission stays refused on unsupported file APIs.
            RequireCaptureRefused(hourType, hourPath);
            RequireCaptureRefused(explorerType, explorerPath, origin, null);
            // Only the test process hydrates the immutable digest-pinned bytes.
            // PaperHourMode still runs its normal validating constructor.
            mode = New(hourType, Decode(hourType, "HourReport", pinnedHour));
            object document = Decode(explorerType, "Document", pinnedTracks);
            object tracks = document.GetType().GetProperty("Tracks")!.GetValue(document)!;
            object preferences = New(Nested(explorerType, "Preference"), 1, Array.Empty<string>(), false);
            explorer = New(explorerType, tracks, preferences);
            Admission = "test-only-pinned-hydration";
        }
    }

    internal (object Plan, object Chart) View(string? key)
    {
        if (key is not null && !(bool)Call(explorer, "Select", key, false)!)
            throw new InvalidDataException("Could not select exact symbol " + key);
        object plan = Call(mode, "View", Clock, key is null ? null : explorer)!;
        object chart = Windows(plan).Single(w => (string)w.GetType().GetProperty("Role")!.GetValue(w)! == "explorer");
        return (plan, chart);
    }

    internal object? Playback(string method, long? timestamp) =>
        timestamp is long now ? Call(Clock, method, now) : Call(Clock, method);

    internal int LatestFill() => (int)Call(mode, "LatestNativeFill", Clock)!;
    internal byte[] Json(object value) => JsonSerializer.SerializeToUtf8Bytes(value, value.GetType(), options);
    internal byte[] StreamDetail(object plan) => JsonSerializer.SerializeToUtf8Bytes(
        Windows(plan).Select(w => w.GetType().GetProperty("StreamDetail", Instance)!.GetValue(w)).ToArray(), options);

    private static object[] Windows(object plan) => (object[])plan.GetType().GetProperty("InitialWindows")!.GetValue(plan)!;
    private object Decode(Type owner, string name, byte[] bytes) =>
        JsonSerializer.Deserialize(bytes, Nested(owner, name), options)!;
    private static Type Nested(Type owner, string name) => owner.GetNestedType(name, BindingFlags.NonPublic)!;
    private static object New(Type type, params object[] argv) =>
        Activator.CreateInstance(type, Instance, null, argv, null)!;
    private static object? Call(object obj, string name, params object?[] argv) =>
        obj.GetType().GetMethod(name, Instance)!.Invoke(obj, argv);
    private static object CallStatic(Type type, string name, params object?[] argv) =>
        type.GetMethod(name, Static)!.Invoke(null, argv)!;

    private static void RequireCaptureRefused(Type type, params object?[] argv)
    {
        try { CallStatic(type, "Capture", argv); }
        catch (TargetInvocationException e) when (e.InnerException is IOException) { return; }
        throw new InvalidDataException("Unsupported production capture unexpectedly admitted");
    }
}

sealed class PreviewLoad(string dll) : AssemblyLoadContext
{
    private readonly AssemblyDependencyResolver resolver = new(dll);
    protected override Assembly? Load(AssemblyName name) =>
        resolver.ResolveAssemblyToPath(name) is { } path ? LoadFromAssemblyPath(path) : null;
}
