using System.Reflection;
using System.Text.Json;

if(args.Length!=20)return 11;
const BindingFlags statics=BindingFlags.NonPublic | BindingFlags.Static;
const BindingFlags instance=BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
var t=Assembly.LoadFrom(Path.GetFullPath(args[1])).GetType("Egm.CommonEntryEvidence.Study",throwOnError:true)!;
string[] wire=args[2..];
var edges=new List<string>();
Action<string> watch=edges.Add;
object Property(object value,string name)=>value.GetType().GetProperty(name,instance)!.GetValue(value)!;
try
{
    if(args[0] is "measure" or "rebound")
    {
        var result=t.GetMethod("Execute",statics)!.Invoke(null,new object[]{wire,args[0]=="measure",watch});
        if(result is null)return 12;
        Console.WriteLine(JsonSerializer.Serialize(edges));
        return 0;
    }
    string[] mode=args[0].Split("-");
    if(mode.Length!=3 || mode[0]!="viable" || mode[1] is not ("flat" or "held") ||
        !int.TryParse(mode[2],out var cut))return 13;
    var p=t.GetMethod("Prepare",statics)!.Invoke(null,new object[]{wire,true})!;
    var cuts=(Array)Property(p,"Cuts");
    var b=t.GetNestedType("Book",BindingFlags.NonPublic)!;
    var book=b.GetMethod("Open",statics)!.Invoke(null,new object[]{watch})!;
    var place=b.GetMethod("Place",instance)!;var fill=b.GetMethod("Fill",instance)!;
    object Invoke(MethodInfo member,int i)
    {
        var row=cuts.GetValue(i-1)!;
        return member.Invoke(book,new[]{Property(row,"Quote"),Property(row,"Action")})!;
    }
    if(mode[1]=="held"){_=Invoke(place,5);_=Invoke(fill,6);}
    var prior=Property(book,"State");var edge=Invoke(place,cut);
    Console.WriteLine(JsonSerializer.Serialize(new {cut,priorHeld=Property(prior,"Held"),priorWorking=Property(prior,"Working"),
        id=Property(edge,"ActionId"),outcome=Property(edge,"Outcome"),ledgerLine=Property(edge,"LedgerLine"),edges}));
    return 0;
}
catch(TargetInvocationException e) when(e.InnerException is IOException or InvalidDataException or JsonException or InvalidOperationException
    or KeyNotFoundException or ArgumentException or OverflowException)
{
    Console.Error.WriteLine($"semantic preflight refused; actual native apply count={edges.Count}");
    return 2;
}
