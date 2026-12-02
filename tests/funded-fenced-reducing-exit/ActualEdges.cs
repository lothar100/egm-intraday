using System.Reflection;
using System.Text.Json;

// Only a test witness can admit a coherently repinned, non-enrolled plan
// for semantic preflight. The anonymous callback is not a command option.
const BindingFlags scope = BindingFlags.Static | BindingFlags.NonPublic;
if (args.Length < 2) return 11;
var assembly = Assembly.LoadFrom(Path.GetFullPath(args[1]));
var shared = assembly.GetType("Egm.LimitBasisSizingEvidence.Study+FundedPrincipal", throwOnError: true)!;
if (args[0] == "membership-boundary")
{
    var method = shared.GetMethod("TestReductionMembershipBoundary", scope);
    if (method is null || method.IsPublic || args.Length != 6) return 11;
    Console.WriteLine((string)method.Invoke(null, args[2..].Select(x => (object)long.Parse(x,
        System.Globalization.CultureInfo.InvariantCulture)).ToArray())!);
    return 0;
}

if (args.Length != 48 || args[0] is not ("measured" or "semantic-rebound")) return 11;
var evaluator = shared.GetMethod("EvaluateReducingText", scope);
if (evaluator is null || evaluator.IsPublic) return 11;
var calls = new List<(string Kind, string? Participant, int Cut, string? Action)>();
Action<string, string?, int, string?> trace = (kind, participant, cut, action) => calls.Add((kind, participant, cut, action));
object[] Edges() => calls.Select(e => (object)new {kind = e.Kind, participant = e.Participant, cut = e.Cut, action = e.Action}).ToArray();
try
{
    var answer = (string)evaluator.Invoke(null, [args[2..], args[0]=="measured", trace])!;
    Console.WriteLine(JsonSerializer.Serialize(new {edges = Edges(), report = answer}));
    return 0;
}
catch (TargetInvocationException e) when (e.InnerException is InvalidDataException or IOException or ArgumentException
    or InvalidOperationException or JsonException or KeyNotFoundException or OverflowException or NotSupportedException
    or FormatException or System.Security.SecurityException)
{
    Console.WriteLine(JsonSerializer.Serialize(new {edges = Edges(), report = (string?)null}));
    return 2;
}
