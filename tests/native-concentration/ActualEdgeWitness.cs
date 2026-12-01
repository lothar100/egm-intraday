using System.Reflection;
using System.Text.Json;

var module = Assembly.LoadFrom(args[0]);
foreach (var name in new[] { "Egm.Replay.dll", "Egm.Snapshot.dll" })
    _ = Assembly.LoadFrom(Path.Combine(Path.GetDirectoryName(args[0])!, name));
var method = module.GetType("Egm.NativeConcentrationEvidence.Study", true)!
    .GetMethod("Run", BindingFlags.NonPublic | BindingFlags.Static)!;
var actual = new List<string>();
try
{
    _ = method.Invoke(null, [args[2..], (Action<string, string>)((role, id) => actual.Add(role + ":" + id))]);
    if (args[1] != "admit") return 2;
}
catch (TargetInvocationException e) when (args[1] == "refuse" && actual.Count == 0 &&
    e.InnerException is InvalidDataException or IOException or JsonException or InvalidOperationException or KeyNotFoundException)
{
    Console.WriteLine("refused 0");
    return 0;
}
Console.WriteLine(JsonSerializer.Serialize(actual));
return 0;
