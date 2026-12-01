using System.Reflection;
using System.Text.Json;

if(args.Length!=24 || args[0] is not ("measure" or "semantic-rebound"))return 11;
const BindingFlags scope=BindingFlags.Static|BindingFlags.NonPublic;
var assembly=Assembly.LoadFrom(Path.GetFullPath(args[1]));
var study=assembly.GetType("Egm.LimitBasisSizingEvidence.Study+Timed",throwOnError:true)!;
var edges=new List<(string Kind,int Cut,string? Action)>();
Action<string,int,string?> observe=(k,i,a)=>edges.Add((k,i,a));
object[] Serialized()=>edges.Select(e=>(object)new {kind=e.Kind,cut=e.Cut,action=e.Action}).ToArray();
try
{
    var result=study.GetMethod("Execute",scope)!.Invoke(null,[args[2..],args[0]=="measure",observe])!;
    var json=(JsonSerializerOptions)study.DeclaringType!.GetField("ResultJson",scope)!.GetValue(null)!;
    var report=JsonSerializer.Serialize(result,result.GetType(),json);
    Console.WriteLine(JsonSerializer.Serialize(new {edges=Serialized(),report}));
    return 0;
}
catch(TargetInvocationException e) when(e.InnerException is IOException or InvalidDataException or JsonException or
    ArgumentException or InvalidOperationException or KeyNotFoundException or OverflowException or NotSupportedException or NullReferenceException)
{
    Console.WriteLine(JsonSerializer.Serialize(new {edges=Serialized(),report=(string?)null}));
    return 2;
}
