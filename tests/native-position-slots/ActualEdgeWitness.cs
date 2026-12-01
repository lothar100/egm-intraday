using System.Collections;
using System.Reflection;
using System.Text.Json;

const BindingFlags statics = BindingFlags.NonPublic | BindingFlags.Static;
const BindingFlags members = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
var module = Assembly.LoadFrom(args[0]);
foreach (var name in new[] { "Egm.Replay.dll", "Egm.Snapshot.dll" })
    _ = Assembly.LoadFrom(Path.Combine(Path.GetDirectoryName(args[0])!, name));
var study = module.GetType("Egm.NativePositionSlotsEvidence.Study", true)!;
// Product exposes no public replay-bypass surface, and no independent oracle is linked.
if (module.GetExportedTypes().Length != 0 || study.GetMethods(BindingFlags.Public | BindingFlags.Static |
    BindingFlags.DeclaredOnly).Length != 0 || study.GetMethod("Probe", statics) is not null)
    return 3;
var edges = new List<string>();
Action<string, string> witness = (role, id) => edges.Add(role + ":" + id);
try
{
    if (args[1] == "probe")
    {
        // The positive disposable study only exists here, not as a product route.
        var prepared = study.GetMethod("Prepare", statics)!.Invoke(null, [args[2..]])!;
        object Property(object o, string key) => o.GetType().GetProperty(key, members)!.GetValue(o)!;
        object Item(object o, int index) => ((IList)o)[index]!;
        var cut = Item(Property(prepared, "Cuts"), 4);
        var quote = Item(Property(cut, "Quotes"), 2);
        var archived = Item(Property(prepared, "QuoteLines"), 2);
        var proposal = Property(cut, "Observation");
        var type = study.GetNestedType("Book", BindingFlags.NonPublic)!;
        var book = Activator.CreateInstance(type, members, null, [Property(proposal, "Scope"), witness], null)!;
        int index = (int)Property(cut, "Index");
        var id = type.GetMethod("Submit", members)!.Invoke(book, [index, quote, proposal]);
        var end = type.GetMethod("Finish", members)!.Invoke(book,
            [archived, Property(Property(prepared, "Plan"), "QuoteCSha256"), ((IList)archived).Count]);
        if (edges.Count != 1) return 4;
        Console.WriteLine(JsonSerializer.Serialize(new { cut = index, ask = Property(quote, "Ask"), id, end,
            wire = Property(book, "NativeWire"), edges }, new JsonSerializerOptions(JsonSerializerDefaults.Web)));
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
