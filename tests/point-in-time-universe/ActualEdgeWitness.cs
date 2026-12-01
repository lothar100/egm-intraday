using System.Reflection;
using System.Text.Json;

// Detached instrumentation, not a route in the product assembly.
if (args.Length != 18) return 11;
const BindingFlags statics=BindingFlags.NonPublic | BindingFlags.Static;
const BindingFlags instances=BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance;
var assembly=Assembly.LoadFrom(Path.GetFullPath(args[1]));
var study=assembly.GetType("Egm.NativeUniverseEvidence.Study",throwOnError:true)!;
string[] wired=args[2..];
var seen=new List<string>();
Action<string,string> watch=(b,id)=>seen.Add(b+":"+id);
object Property(object target,string name)=>target.GetType().GetProperty(name,instances)!.GetValue(target)!;
try
{
    if(args[0] is "measured" or "rebound")
    {
        var answer=study.GetMethod("Execute",statics)!.Invoke(null,new object[]{wired,args[0]=="measured",watch});
        if(answer is null) return 11;
        Console.WriteLine(JsonSerializer.Serialize(seen));
        return 0;
    }
    bool tie=args[0]=="otherwise-viable-c7";
    if(!tie && args[0]!="otherwise-viable-c10")return 11;
    var staged=study.GetMethod("Prepare",statics)!.Invoke(null,new object[]{wired,true})!;
    var starts=(Array)Property(Property(staged,"Opening"),"Books");
    var rows=(Array)Property(staged,"Cuts");
    object Q(int cut)=>Property(rows.GetValue(cut-1)!,"A");
    var bookType=study.GetNestedType("Book",BindingFlags.NonPublic)!;
    var book=bookType.GetMethod("Open",statics)!.Invoke(null,new[]{starts.GetValue(0)!,watch})!;
    var send=bookType.GetMethod("Submit",instances)!;
    var fill=bookType.GetMethod("ObserveFill",instances)!;
    _=send.Invoke(book,new object[]{Q(2),"AE","A-OPEN","FIRST-02","buy",1});
    _=fill.Invoke(book,new object[]{Q(3),"AF","A-OPEN","FIRST-02",1});
    var before=Property(book,"State");
    if ((int)Property(before,"Held")!=1 || Property(before,"Working") is not null) return 12;
    int cut=tie?7:10;
    string native=tie?"AU7":"AR", order=tie?"AU7-ORD":"A-NEW", origin=tie?"UNSEEN-07":"FRESH-10";
    var prev=send.Invoke(book,new object[]{Q(cut),native,order,origin,"buy",1})!;
    var end=Property(book,"State");
    Console.WriteLine(JsonSerializer.Serialize(new {
        cut, beforeHeld=Property(before,"Held"), beforeWorking=Property(before,"Working"), actual=seen,
        id=Property(prev,"Id"), outcome=Property(prev,"NativeOutcome"), ledger=Property(prev,"LedgerLine"),
        held=Property(end,"Held"), working=Property(end,"Working"), principal=Property(end,"DiagnosticPrincipalCents")}));
    return 0;
}
catch(TargetInvocationException e) when(e.InnerException is IOException or InvalidDataException or JsonException or InvalidOperationException
    or KeyNotFoundException or ArgumentException or OverflowException)
{
    Console.Error.WriteLine($"semantic preflight refused; actual native apply count={seen.Count}");
    return 2;
}
