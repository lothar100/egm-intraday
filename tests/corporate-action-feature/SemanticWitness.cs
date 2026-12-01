using System.Reflection;
// Separate test executable. Invoke the real physical preflight with only the enrollment check off.
// No fallback entry point is exposed by the product. stdout distinguishes completed Prepare from refusal.
if (args.Length != 13) return 11;
try
{
    var path = Path.GetFullPath(args[0]);
    var assembly = Assembly.LoadFrom(path);
    var study = assembly.GetType("Egm.SyntheticCorporateActionEvidence.Study", throwOnError:true)!;
    var preflight = study.GetMethod("Prepare", BindingFlags.NonPublic | BindingFlags.Static)!;
    if (preflight.Invoke(null, [args[1..], false]) is null) return 12;
    Console.Out.Write("physical and semantic preflight completed\n");
    return 0;
}
catch (TargetInvocationException e) when (e.InnerException is IOException or InvalidDataException or System.Text.Json.JsonException
    or InvalidOperationException or KeyNotFoundException)
{
    Console.Error.Write("physical or semantic preflight refused\n");
    return 2;
}
