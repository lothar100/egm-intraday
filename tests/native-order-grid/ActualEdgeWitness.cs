using System.Collections;
using System.Reflection;
using System.Text.Json;

const BindingFlags statics = BindingFlags.NonPublic | BindingFlags.Static;
const BindingFlags members = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
var module = Assembly.LoadFrom(args[0]);
foreach (var name in new[] { "Egm.Replay.dll", "Egm.Snapshot.dll" })
    _ = Assembly.LoadFrom(Path.Combine(Path.GetDirectoryName(args[0])!, name));
var study = module.GetType("Egm.NativeOrderGridEvidence.Study", true)!;
// Product exposes no public replay-bypass surface, and no independent oracle is linked.
if (module.GetExportedTypes().Length != 0 || study.GetMethods(BindingFlags.Public | BindingFlags.Static |
    BindingFlags.DeclaredOnly).Length != 0 || study.GetMethod("Probe", statics) is not null)
    return 3;
var edges = new List<string>();
Action<string, string> witness = (role, id) => edges.Add(role + ":" + id);
try
{
    if (args[1] is "frontier-ready" or "frontier-invalid")
    {
        var source = File.ReadAllLines(args[2]);
        try
        {
            var all = (IList)study.GetMethod("ReadQuotes", statics)!.Invoke(null, [source])!;
            if (args[1] != "frontier-ready") return 5;
            var row = all[5]!;
            object Field(string k) => row.GetType().GetProperty(k, members)!.GetValue(row)!;
            var audit = Field("Audit");
            var state = audit.GetType().GetProperty("Result", members)!.GetValue(audit);
            if (state?.ToString() != "Ready") return 6;
            Console.WriteLine("ready " + Field("EventTick") + " " + Field("ReceiptTick"));
            return 0;
        }
        catch (TargetInvocationException e) when (args[1] == "frontier-invalid" && e.InnerException is InvalidDataException)
        {
            Console.WriteLine("invalid physical frontier");
            return 0;
        }
    }
    if (args[1] == "detached")
    {
        int cut = args[2] switch { "2" => 2, "3" => 3, "4" => 4, "7" => 7, _ => throw new ArgumentException() };
        var prepared = study.GetMethod("Prepare", statics)!.Invoke(null, [args[3..]])!;
        var type = study.GetNestedType("Book", BindingFlags.NonPublic)!;
        object Prop(object o, string key) => o.GetType().GetProperty(key, members)!.GetValue(o)!;
        object At(int n) => ((IList)Prop(prepared, "Cuts"))[n - 1]!;
        object Observe(int n) => Prop(At(n), "Observation");
        object Quote(int n) => Prop(At(n), "Quote");
        var scope = study.GetField("Identity", statics)!.GetValue(null)!;
        var book = Activator.CreateInstance(type, members, null, [scope, witness], null)!;
        var submit = type.GetMethod("Submit", members)!;
        object? edge;
        int prior = 0;
        if (cut < 7)
            edge = submit.Invoke(book, [cut, Quote(cut), Observe(cut)]);
        else
        {
            _ = submit.Invoke(book, [5, Quote(5), Observe(5)]);
            _ = type.GetMethod("FollowAction", members)!.Invoke(book, [6, Quote(6), Observe(6)]);
            prior = edges.Count;
            // Invoke the unchanged native primitive in the detached fresh book. The
            // synthetic measured entry point never takes this path or exposes it.
            var native = Assembly.LoadFrom(Path.Combine(Path.GetDirectoryName(args[0])!, "Egm.Replay.dll"));
            var actionType = native.GetType("Egm.Replay.PaperAction", true)!;
            var offer = Observe(cut);
            var order = Prop(Prop(offer, "OrderVersion"), "Id");
            var action = Activator.CreateInstance(actionType, members, null,
                [(long)cut, "fill", Prop(offer, "NativeId"), order, null, Prop(offer, "Units")], null)!;
            var accepted = Prop(book, "Accepted");
            edge = type.GetMethod("Apply", members)!.Invoke(book,
                [cut, Quote(cut), action, Prop(accepted, "AcceptingReceipt")]);
        }
        var quotes = Prop(prepared, "QuoteLines");
        var result = type.GetMethod("Finish", members)!.Invoke(book,
            [quotes, Prop(Prop(prepared, "Plan"), "QuotesSha256"), ((IList)quotes).Count]);
        if (edges.Count != prior + 1) return 4;
        Console.WriteLine(JsonSerializer.Serialize(new { cut, prior, edge, result, ask = Prop(Quote(cut), "Ask"),
            wire = Prop(book, "NativeWire"), edges }, new JsonSerializerOptions(JsonSerializerDefaults.Web)));
        return 0;
    }
    _ = study.GetMethod("Run", statics)!.Invoke(null, [args[2..], witness]);
    if (args[1] != "admit") return 2;
}
catch (TargetInvocationException e) when (args[1] == "refuse" && edges.Count == 0 &&
    e.InnerException is InvalidDataException or IOException or JsonException or InvalidOperationException or KeyNotFoundException)
{
    Console.WriteLine("refused 0");
    return 0;
}
Console.WriteLine(JsonSerializer.Serialize(edges));
return 0;
