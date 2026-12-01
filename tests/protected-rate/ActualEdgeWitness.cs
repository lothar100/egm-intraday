using System.Reflection;
using System.Text.Json;

var tool = Assembly.LoadFrom(args[0]);
foreach (var name in new[] { "Egm.Replay.dll", "Egm.Snapshot.dll" })
    _ = Assembly.LoadFrom(Path.Combine(Path.GetDirectoryName(args[0])!, name));
var t = tool.GetType("Egm.ProtectedOrderRateEvidence.Study", throwOnError: true)!;
var run = t.GetMethod("Run", BindingFlags.NonPublic | BindingFlags.Static)!;
var probe = t.GetMethod("Probe", BindingFlags.NonPublic | BindingFlags.Static)!;
int applies = 0, reads = 0;
Action a = () => applies++, r = () => reads++;
try
{
    if (args[1] == "guard")
    {
        var report = probe.Invoke(null, [args[3..], args[2], a])!;
        Console.WriteLine(JsonSerializer.Serialize(new { applies, reads, report }));
        return 0;
    }
    _ = run.Invoke(null, [args[2..], a, r]);
    if (args[1] != "admit") return 2;
}
catch (TargetInvocationException e) when (args[1] == "refuse" && applies == 0 && reads == 0 &&
    e.InnerException is InvalidDataException or IOException or JsonException or InvalidOperationException or KeyNotFoundException)
{
    Console.WriteLine("refused 0 0");
    return 0;
}
Console.WriteLine($"admitted {applies} {reads}");
return 0;
