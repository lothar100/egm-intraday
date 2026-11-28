using System.Reflection;
using System.Runtime.Loader;

// Private standard-input/output test helper. Its output is an internal proposal, not a client
// receipt. It is invoked only behind the process harness; it does not publish or apply state.
try
{
    if (!OperatingSystem.IsLinux() || args.Length != 6)
        throw new InvalidDataException("Expected the isolated Linux command-loss host.");
    using var stdin = Console.OpenStandardInput();
    byte[] bounded = new byte[4097];
    int length = stdin.ReadAtLeast(bounded, bounded.Length, throwOnEndOfStream: false);
    if (length > 4096)
        throw new InvalidDataException("Invalid joint state size.");
    // The caller stages the exact pinned Replay package in a private directory. No lookup by name.
    var replay = AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.GetFullPath(args[0]));
    var policy = replay.GetType("Egm.Replay.SyntheticCommandEvidenceReview", throwOnError: true)!;
    var method = policy.GetMethod("PlanLossLab", BindingFlags.Static | BindingFlags.NonPublic, null,
        [typeof(string), typeof(string), typeof(string), typeof(string), typeof(string), typeof(byte[])], null);
    if (method?.ReturnType != typeof(byte[]) ||
        method.Invoke(null, [args[1], args[2], args[3], args[4], args[5], bounded[..length]]) is not byte[] plan)
        throw new InvalidDataException("Native exact lab planning method unavailable.");
    Console.OpenStandardOutput().Write(plan);
    return 0;
}
catch (Exception error) when (error is IOException or UnauthorizedAccessException or ArgumentException or
    InvalidDataException or TargetInvocationException or TypeLoadException or BadImageFormatException)
{
    Console.Error.WriteLine("Fictional command-loss evaluator refused the exact test evidence.");
    return 1;
}
