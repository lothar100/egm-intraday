using System.Reflection;
using System.Text.Json;

// Purpose-built test witness. Neither this executable nor allow-unenrolled
// is a product route. Keep actual closed preflight and runtime boundary counts.
const BindingFlags scope = BindingFlags.Static | BindingFlags.NonPublic;
if (args.Length != 44 || args[0] is not ("measured" or "semantic-rebound")) return 11;
var assembly = Assembly.LoadFrom(Path.GetFullPath(args[1]));
var shared = assembly.GetType("Egm.LimitBasisSizingEvidence.Study+FundedPrincipal", throwOnError: true)!;
var method = shared.GetMethod("EvaluateAmendmentText", scope)!;
if (method.IsPublic) return 11;
var trace = new List<(string Kind, string? Participant, int Cut, string? Action)>();
Action<string, string?, int, string?> actual = (kind, participant, cut, action) => trace.Add((kind, participant, cut, action));
object[] Edges() => trace.Select(e => (object)new {kind = e.Kind, participant = e.Participant, cut = e.Cut, action = e.Action}).ToArray();
try
{
    var result = (string)method.Invoke(null, [args[2..], args[0] == "measured", actual])!;
    Console.WriteLine(JsonSerializer.Serialize(new {edges = Edges(), report = result}));
    return 0;
}
catch (TargetInvocationException e) when (e.InnerException is InvalidDataException or IOException or ArgumentException
    or InvalidOperationException or JsonException or KeyNotFoundException or OverflowException or NotSupportedException
    or FormatException or System.Security.SecurityException)
{
    Console.WriteLine(JsonSerializer.Serialize(new {edges = Edges(), report = (string?)null}));
    return 2;
}
