using System.Reflection;
using System.Text.Json;

if (args.Length != 14) return 11;
const BindingFlags statics=BindingFlags.NonPublic | BindingFlags.Static;
const BindingFlags instance=BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
var study=Assembly.LoadFrom(Path.GetFullPath(args[1])).GetType("Egm.CivilSessionEvidence.Study",throwOnError:true)!;
string[] wire=args[2..];
var applies=new List<string>();
Action<string> beforeApply=applies.Add;
object Property(object target,string name)=>target.GetType().GetProperty(name,instance)!.GetValue(target)!;
try
{
    if(args[0] is "measure" or "rebound")
    {
        var result=study.GetMethod("Execute",statics)!.Invoke(null,new object[]{wire,args[0]=="measure",beforeApply});
        if(result is null)return 12;
        Console.WriteLine(JsonSerializer.Serialize(applies));
        return 0;
    }
    if(!args[0].StartsWith("viable-",StringComparison.Ordinal))return 13;
    var words=args[0].Split('-');
    if(words.Length!=3 || !int.TryParse(words[2],out var cut) || words[1] is not ("flat" or "early" or "late"))return 14;
    var p=study.GetMethod("Prepare",statics)!.Invoke(null,new object[]{wire,true})!;
    var cuts=(Array)Property(p,"Cuts");
    var bookType=study.GetNestedType("Book",BindingFlags.NonPublic)!;
    var book=bookType.GetMethod("Open",statics)!.Invoke(null,new object[]{beforeApply})!;
    var place=bookType.GetMethod("Place",instance)!;
    var fill=bookType.GetMethod("Fill",instance)!;
    object Invoke(MethodInfo method,int at)
    {
        var row=cuts.GetValue(at-1)!;
        return method.Invoke(book,new[]{Property(row,"Quote"),Property(row,"Action")})!;
    }
    if(words[1] is "early" or "late")
    {
        int which=words[1]=="early"?3:9;
        _=Invoke(place,which);
        _=Invoke(fill,which+1);
    }
    var before=Property(book,"State");
    var after=Invoke(place,cut);
    Console.WriteLine(JsonSerializer.Serialize(new {cut,id=Property(after,"Id"),outcome=Property(after,"Outcome"),
        priorHeld=Property(before,"Held"),priorWorking=Property(before,"Working"),receipt=Property(after,"NativeLedgerLine"),applies}));
    return 0;
}
catch(TargetInvocationException e) when(e.InnerException is IOException or InvalidDataException or JsonException or
    InvalidOperationException or KeyNotFoundException or ArgumentException or OverflowException)
{
    Console.Error.WriteLine($"semantic preflight refused; actual native apply count={applies.Count}");
    return 2;
}
