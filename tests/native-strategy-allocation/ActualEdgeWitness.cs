using System.Collections;
using System.Reflection;
using System.Text.Json;

const BindingFlags statics = BindingFlags.NonPublic | BindingFlags.Static;
const BindingFlags members = BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
var module = Assembly.LoadFrom(args[0]);
foreach (var name in new[] { "Egm.Replay.dll", "Egm.Snapshot.dll" })
    _ = Assembly.LoadFrom(Path.Combine(Path.GetDirectoryName(args[0])!, name));
var study = module.GetType("Egm.NativeStrategyAllocationEvidence.Study", true)!;
if (module.GetExportedTypes().Length != 0 || study.GetMethods(BindingFlags.Public | BindingFlags.Static |
    BindingFlags.DeclaredOnly).Length != 0 || study.GetMethod("Probe", statics) is not null)
    return 3;
var edges = new List<string>();
Action<string, string> witness = (role, id) => edges.Add(role + ":" + id);
try
{
    if (args[1] == "disposable")
    {
        int role = args[2] == "A" ? 0 : args[2] == "B" ? 1 : throw new ArgumentException();
        int proposalLine = int.Parse(args[3], System.Globalization.CultureInfo.InvariantCulture);
        int[] prior = args[4].Length == 0 ? [] : args[4].Split(',')
            .Select(x => int.Parse(x, System.Globalization.CultureInfo.InvariantCulture)).ToArray();
        if (prior.Length > 12 || prior.Any(x => x <= 0 || x >= proposalLine) || !prior.SequenceEqual(prior.Distinct().Order()))
            return 4;
        var prepared = study.GetMethod("Prepare", statics)!.Invoke(null, [args[5..]])!;
        object Property(object o, string key) => o.GetType().GetProperty(key, members)!.GetValue(o)!;
        object Item(object o, int index) => ((IList)o)[index]!;
        object GetCut(int physical) => Item(Property(prepared, "Cuts"), physical - 1);
        object GetQuote(object cut) => Item(Property(cut, "Quotes"), role);
        var proposed = GetCut(proposalLine);
        var proposal = Property(proposed, "Observation");
        var quote = GetQuote(proposed);
        var scope = Property(proposal, "Scope");
        if ((string)Property(scope, "Role") != args[2]) return 5;
        var type = study.GetNestedType("Book", BindingFlags.NonPublic)!;
        var book = Activator.CreateInstance(type, members, null, [scope, Property(prepared, "WitnessRows"), witness], null)!;
        var execute = type.GetMethod("Execute", members)!;
        // Replay accepted captured fixture calls on a detached native instance; no
        // opening held/working totals are supplied by the test or caller.
        foreach (var ordinal in prior)
        {
            var read = GetCut(ordinal);
            var op = Property(read, "Observation");
            _ = execute.Invoke(book, [ordinal, GetQuote(read), op]);
        }
        int held = (int)Property(book, "Held");
        if (edges.Count != prior.Length) return 6;
        var edge = execute.Invoke(book, [proposalLine, quote, proposal]);
        var archived = Item(Property(prepared, "QuoteLines"), role);
        var end = type.GetMethod("Finish", members)!.Invoke(book, [archived,
            Property(Property(prepared, "Plan"), role == 0 ? "QuotesASha256" : "QuotesBSha256"), ((IList)archived).Count]);
        if (edges.Count != prior.Length + 1) return 7;
        Console.WriteLine(JsonSerializer.Serialize(new { cut = proposalLine, ask = Property(quote, "Ask"), heldBefore = held,
            owner = Property(proposal, "Owner"), edge, end, wire = Property(book, "NativeWire"), edges },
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
