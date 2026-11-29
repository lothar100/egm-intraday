// Private offline test observer at actual fixture callback entry.
using System.Reflection;
using System.Runtime.Loader;

if (args.Length != 5) return 2;
string entry = Path.GetFullPath(args[0]);
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string candidate = Path.Combine(Path.GetDirectoryName(entry)!, name.Name + ".dll");
    return File.Exists(candidate) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(candidate) : null;
};
var method = AssemblyLoadContext.Default.LoadFromAssemblyPath(entry)
    .GetType("Egm.Replay.SyntheticSharedBudget", throwOnError: true)!
    .GetMethod("WriteCaptured", BindingFlags.NonPublic | BindingFlags.Static)!;
var input = Array.ConvertAll(args[1..], File.ReadAllBytes);
Action<int, string, string> observed = (arm, id, op) =>
{
    Console.Error.WriteLine($"actual-start:{arm}:{id}:{op}");
    Console.Error.Flush();
};
try
{
    method.Invoke(null, [input[0], input[1], input[2], input[3], Console.OpenStandardOutput(), observed]);
    return 0;
}
catch (TargetInvocationException)
{
    Console.Error.WriteLine("fixture-refused");
    return 1;
}
