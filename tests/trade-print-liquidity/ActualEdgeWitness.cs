using System.Reflection;
using System.Text.Json;

if(args.Length!=14)return 11;
const BindingFlags statics=BindingFlags.NonPublic | BindingFlags.Static;
const BindingFlags instance=BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
var t=Assembly.LoadFrom(Path.GetFullPath(args[1])).GetType("Egm.TradePrintLiquidityEvidence.Study",throwOnError:true)!;
string[] wire=args[2..];
var applies=new List<string>();
Action<string> before=applies.Add;
object Property(object target,string name)=>target.GetType().GetProperty(name,instance)!.GetValue(target)!;
try
{
    if(args[0] is "measure" or "rebound")
    {
        var result=t.GetMethod("Execute",statics)!.Invoke(null,new object[]{wire,args[0]=="measure",before});
        if(result is null)return 12;
        Console.WriteLine(JsonSerializer.Serialize(applies));
        return 0;
    }
    int cut=args[0] switch {"viable-6"=>6,"viable-9"=>9,_=>-1};
    if(cut<0)return 13;
    var p=t.GetMethod("Prepare",statics)!.Invoke(null,new object[]{wire,true})!;
    var cuts=(Array)Property(p,"Cuts");
    var b=t.GetNestedType("Book",BindingFlags.NonPublic)!;
    var book=b.GetMethod("Open",statics)!.Invoke(null,new object[]{before})!;
    var place=b.GetMethod("Place",instance)!;var fill=b.GetMethod("Fill",instance)!;
    object Invoke(MethodInfo member,int i)
    {
        var row=cuts.GetValue(i-1)!;
        return member.Invoke(book,new[]{Property(row,"Quote"),Property(row,"Action")})!;
    }
    _=Invoke(place,2);_=Invoke(fill,3);
    if(cut==9){_=Invoke(place,6);_=Invoke(fill,8);}
    var state=Property(book,"State");
    var after=Invoke(place,cut);
    Console.WriteLine(JsonSerializer.Serialize(new {cut,id=Property(after,"Id"),outcome=Property(after,"Outcome"),
        priorHeld=Property(state,"Held"),priorWorking=Property(state,"Working"),principal=Property(state,"DiagnosticPrincipal"),
        nativeLedgerLine=Property(after,"NativeLedgerLine"),applies}));
    return 0;
}
catch(TargetInvocationException e) when(e.InnerException is IOException or InvalidDataException or JsonException or InvalidOperationException
    or KeyNotFoundException or ArgumentException or OverflowException)
{
    Console.Error.WriteLine($"semantic preflight refused; actual native apply count={applies.Count}");
    return 2;
}
