// Test-only event observer at the actual sealed callback entry. The same
// native method and file captures are used by the public CLI.
using System.Reflection;
using System.Runtime.Loader;
using System.Text.Json;

if (args.Length != 5)
    return 2;
string entry = Path.GetFullPath(args[0]);
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string candidate = Path.Combine(Path.GetDirectoryName(entry)!, name.Name + ".dll");
    return File.Exists(candidate) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(candidate) : null;
};
var method = AssemblyLoadContext.Default.LoadFromAssemblyPath(entry)
    .GetType("Egm.Replay.SyntheticAdvisoryBudget", throwOnError: true)!
    .GetMethod("Write", BindingFlags.NonPublic | BindingFlags.Static)!;
using var projected = new MemoryStream();
List<string[]> calls = [];
Action<string, string> spy = (id, digest) => calls.Add([id, digest]);
Exception? error = null;
try { method.Invoke(null, [args[1], args[2], args[3], args[4], projected, spy]); }
catch (TargetInvocationException problem) { error = problem.InnerException ?? problem; }
Console.WriteLine(JsonSerializer.Serialize(new { calls, reportBytes = projected.Length, refused = error is not null,
    errorType = error?.GetType().Name }));
return 0;
