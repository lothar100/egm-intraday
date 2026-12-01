using System.Collections;
using System.Reflection;
using System.Text.Json;

const BindingFlags statics = BindingFlags.NonPublic | BindingFlags.Static;
const BindingFlags members = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
var module = Assembly.LoadFrom(args[0]);
foreach (var name in new[] { "Egm.Replay.dll", "Egm.Snapshot.dll" })
    _ = Assembly.LoadFrom(Path.Combine(Path.GetDirectoryName(args[0])!, name));
var study = module.GetType("Egm.NativeSameCutEvidence.Study", true)!;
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
        var scopes = (IList)study.GetField("Scopes", statics)!.GetValue(null)!;
        var input = File.ReadAllLines(args[2]);
        try
        {
            var all = (IList)study.GetMethod("ReadQuotes", statics)!.Invoke(null, [input, scopes[1]])!;
            if (args[1] != "frontier-ready") return 5;
            var row = all[3]!;
            object Field(string k) => row.GetType().GetProperty(k, members)!.GetValue(row)!;
            var audit = Field("Audit");
            var result = audit.GetType().GetProperty("Result", members)!.GetValue(audit);
            if (result?.ToString() != "Ready") return 6;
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
        // Actor-independent actual native controls exist solely in this detached executable.
        int cutNumber = args[2] switch { "2" => 2, "3" => 3, _ => throw new ArgumentException() };
        var prepared = study.GetMethod("Prepare", statics)!.Invoke(null, [args[4..]])!;
        object Property(object o, string key) => o.GetType().GetProperty(key, members)!.GetValue(o)!;
        object Item(object o, int index) => ((IList)o)[index]!;
        var cut = Item(Property(prepared, "Cuts"), cutNumber - 1);
        var cohort = Property(cut, "Observation");
        var contender = ((IList)Property(cohort, "Contenders")).Cast<object>()
            .Single(c => (string)Property(c, "IntentId") == args[3]);
        var scope = Property(contender, "Scope");
        var role = (string)Property(scope, "Role");
        int i = role == "A" ? 0 : role == "B" ? 1 : throw new ArgumentException();
        var quote = Item(Property(cut, "Quotes"), i);
        var captured = Item(Property(prepared, "QuoteLines"), i);
        var type = study.GetNestedType("Book", BindingFlags.NonPublic)!;
        var book = Activator.CreateInstance(type, members, null, [scope, witness], null)!;
        int held = (int)Property(book, "Held");
        var edge = type.GetMethod("Submit", members)!.Invoke(book, [cutNumber, quote, contender]);
        var terminal = type.GetMethod("Finish", members)!.Invoke(book, [captured,
            Property(Property(prepared, "Plan"), i == 0 ? "QuoteASha256" : "QuoteBSha256"), ((IList)captured).Count]);
        if (edges.Count != 1) return 4;
        Console.WriteLine(JsonSerializer.Serialize(new { cut = cutNumber, role, heldBefore = held, edge, terminal,
            wire = Property(book, "NativeWire"), quoteAsk = Property(quote, "Ask"), edges },
            new JsonSerializerOptions(JsonSerializerDefaults.Web)));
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
