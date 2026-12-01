// Controlled witness for the production site immediately before native Apply.
// This never becomes part of the application or the ordinary Replay assembly.
using System.Reflection;

var tool = Assembly.LoadFrom(args[0]);
_ = Assembly.LoadFrom(Path.Combine(Path.GetDirectoryName(args[0])!, "Egm.Replay.dll"));
_ = Assembly.LoadFrom(Path.Combine(Path.GetDirectoryName(args[0])!, "Egm.Snapshot.dll"));
var select = tool.GetType("Egm.PaperCausalStudy.CausalStudy", throwOnError: true)!;
var entry = select.GetMethod("Run", BindingFlags.NonPublic | BindingFlags.Static)!;
int count = 0;
try
{
    _ = entry.Invoke(null, [args[2..], (Action)(() => count++), false]);
    if (args[1] == "refuse") return 2;
}
catch (TargetInvocationException e) when (args[1] == "refuse" && count == 0 &&
    e.InnerException is InvalidDataException or IOException or System.Text.Json.JsonException or InvalidOperationException)
{
    Console.WriteLine("refused 0");
    return 0;
}
Console.WriteLine($"admitted {count}");
return 0;
