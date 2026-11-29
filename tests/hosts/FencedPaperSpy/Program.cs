// Separate process, same pinned Release and real cooperative fence. The
// observer is at the production code's nonhistorical Advance(out) boundary.
using System.Reflection;
using System.Runtime.Loader;

if (args.Length < 4)
    return 2;
string entry = Path.GetFullPath(args[0]);
AssemblyLoadContext.Default.Resolving += (_, name) =>
{
    string candidate = Path.Combine(Path.GetDirectoryName(entry)!, name.Name + ".dll");
    return File.Exists(candidate) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(candidate) : null;
};
var method = AssemblyLoadContext.Default.LoadFromAssemblyPath(entry)
    .GetType("Egm.Replay.SyntheticFencedPaper", throwOnError: true)!
    .GetMethod("Execute", BindingFlags.NonPublic | BindingFlags.Static)!;
Action<string> observed = phase =>
{
    Console.Error.WriteLine("hook:" + phase);
    Console.Error.Flush();
    if (args[1] == "pause:" + phase && Console.ReadLine() != "release")
        throw new InvalidOperationException("Missing independent test release");
    if (args[1] == "fail:" + phase)
        throw new InvalidOperationException("Injected test-only step failure");
};
using var receipt = new MemoryStream();
try
{
    method.Invoke(null, [args[2], args[3..], receipt, observed]);
    using var output = Console.OpenStandardOutput();
    output.Write(receipt.ToArray());
    return 0;
}
catch (TargetInvocationException error)
{
    Console.Error.WriteLine("failure:" + (error.InnerException?.Message ?? "unknown fixture failure"));
    return 1;
}
