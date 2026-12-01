using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Security.Cryptography;
using System.Runtime.Loader;
using System.Text.Json;

string dll=Path.GetFullPath(args[0]);
if(args[1]=="methodParity")
{
    static Dictionary<string,string> Rows(string path)
    {
        using var file=File.OpenRead(path);
        using var pe=new PEReader(file);
        var reader=pe.GetMetadataReader();
        var result=new Dictionary<string,string>();
        foreach(var handle in reader.TypeDefinitions)
        {
            var type=reader.GetTypeDefinition(handle);
            var label=reader.GetString(type.Namespace)+"."+reader.GetString(type.Name);
            foreach(var entry in type.GetMethods())
            {
                var m=reader.GetMethodDefinition(entry);int rva=m.RelativeVirtualAddress;
                var signature=Convert.ToHexString(reader.GetBlobBytes(m.Signature));
                var key=MetadataTokens.GetToken(entry)+"/"+label+"/"+reader.GetString(m.Name)+"/"+signature;
                var body=rva==0?"-":Convert.ToHexString(SHA256.HashData(pe.GetSectionData(rva)
                    .GetContent(0,pe.GetMethodBody(rva).Size).AsSpan()));
                result.Add(key,body);
            }
        }
        return result;
    }
    var old=Rows(dll);var current=Rows(args[2]);
    int different=old.Count(r=>!current.TryGetValue(r.Key,out var v)||v!=r.Value);
    if(old.Count!=current.Count || different!=0)throw new InvalidDataException("Legacy native method parity mismatch.");
    Console.WriteLine($"methods:{old.Count};different:{different}");
    return;
}
AssemblyLoadContext.Default.Resolving+=(context,name)=>
{
    string p=Path.Combine(Path.GetDirectoryName(dll)!,name.Name+".dll");
    return File.Exists(p)?context.LoadFromAssemblyPath(p):null;
};
var app=AssemblyLoadContext.Default.LoadFromAssemblyPath(dll);
if(args[1] is "friendOn" or "friendOff")
{
    bool present=app.GetCustomAttributesData().Any(c=>
        c.AttributeType.FullName=="System.Runtime.CompilerServices.InternalsVisibleToAttribute" &&
        (string?)c.ConstructorArguments[0].Value=="Egm.PaperFiniteDepthEvidence");
    if(present!=(args[1]=="friendOn"))throw new InvalidDataException("Incorrect optional native friend.");
    Console.WriteLine("friend:"+present);
    return;
}
var run=app.GetType("Egm.PaperFiniteDepthEvidence.FiniteDepth")!
    .GetMethod("Run",BindingFlags.Static|BindingFlags.NonPublic)!;
int applies=0;var pending=new List<int>();var observed=new List<int>();
using var report=new MemoryStream();
Action atApply=()=>applies++;
Action<int,bool> after=(line,yes)=>
{
    observed.Add(line);
    if(yes)pending.Add(line);
};
bool refused=false;
try{run.Invoke(null,[args[2..],report,atApply,after]);}
catch(TargetInvocationException e) when(e.InnerException is InvalidDataException or IOException or
    ArgumentException or JsonException or KeyNotFoundException or InvalidOperationException or OverflowException)
{refused=true;}
if(args[1]=="refuse")
{
    if(!refused || applies!=0 || report.Length!=0 || observed.Count!=0)
        throw new InvalidDataException("A refused preflight crossed the genuine native Apply edge.");
}
else if(refused || report.Length==0 || applies==0)throw new InvalidDataException("Unobserved authentic Apply edge.");
Console.WriteLine(JsonSerializer.Serialize(new {applies,pending,observed,bytes=report.Length,refused}));
