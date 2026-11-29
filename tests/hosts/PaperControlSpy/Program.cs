// Test-only observation of the actual, nonhistorical in-memory control call.
using System.Reflection;
using System.Runtime.Loader;

if (args.Length != 8) return 2;
string entry = Path.GetFullPath(args[0]);
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string candidate = Path.Combine(Path.GetDirectoryName(entry)!, name.Name + ".dll");
    return File.Exists(candidate) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(candidate) : null;
};
var method = AssemblyLoadContext.Default.LoadFromAssemblyPath(entry)
    .GetType("Egm.Replay.SyntheticCommandEvidenceReview", throwOnError: true)!
    .GetMethod("WriteNativeCaptured", BindingFlags.NonPublic | BindingFlags.Static)!;
var inputs = Array.ConvertAll(args[1..], File.ReadAllBytes);
Action<string> observed = name => { Console.Error.WriteLine("native-control:" + name); Console.Error.Flush(); };
try
{
    method.Invoke(null, [inputs[0], inputs[1], inputs[2], inputs[3], inputs[4], inputs[5], inputs[6],
        Console.OpenStandardOutput(), observed]);
    return 0;
}
catch (TargetInvocationException)
{
    Console.Error.WriteLine("fixture-refused");
    return 1;
}
