using System.Globalization;
using System.Reflection;
using System.Text.Json;
using Egm.Replay;

internal static class ActualEdgeWitness
{
    private static int Main(string[] args)
    {
        if(args.Length==7 && args[0]=="detached")
        {
            var raw=File.ReadAllBytes(args[1]);
            if(PinnedSyntheticInput.Hash(raw)!=args[2])return 3;
            var quotes=File.ReadAllLines(args[1]);
            int cut=int.Parse(args[3],CultureInfo.InvariantCulture), units=int.Parse(args[6],CultureInfo.InvariantCulture);
            var q=new QuoteReplayReader(250).Read(quotes).ToArray()[cut-1];
            if(q.Line!=cut || !q.EntryDataReady || q.Quote.Ask!=1.00m)return 3;
            using var output=new StringWriter(CultureInfo.InvariantCulture);
            var native=new PaperOrderProcessor(new PaperLedger(output),18);
            var command=new PaperAction(cut,"submit",args[4],args[5],"buy",units);
            Console.Error.Write(args[4]+"\n"); // Test-only stream immediately before actual detached native mutation.
            var result=native.Apply(command,1,q);
            var actual=native.ReadControlState();
            if(result.Outcome!="accepted" || result.Action!=command || result.Filled || result.ReservedBuyAfter!=units ||
               result.HeldAfter!=0 || actual.HeldUnits!=0 || actual.WorkingOrder?.Outstanding!=units)return 3;
            native.Complete(new PaperScenario(args[2],quotes,[]),250,1);
            Console.Out.Write(output.ToString());
            return 0;
        }
        if(args.Length!=19 || args[0] is not ("enrolled" or "test-structural"))return 3;
        var actualType=typeof(Egm.EntryOrderTermsEvidence.Study);
        var method=actualType.GetMethod("Execute",BindingFlags.Static|BindingFlags.NonPublic)!;
        var opts=(JsonSerializerOptions)actualType.GetField("ResultJson",BindingFlags.Static|BindingFlags.NonPublic)!.GetValue(null)!;
        var seen=new List<string>();
        Action<string> edge=seen.Add;
        try
        {
            var r=method.Invoke(null,[args[1..],args[0]=="enrolled",edge])!;
            var data=JsonSerializer.Serialize(r,r.GetType(),opts);
            Console.WriteLine(JsonSerializer.Serialize(new {edges=seen, report=data}));
            return 0;
        }
        catch(TargetInvocationException e) when(e.InnerException is ArgumentException or IOException or InvalidDataException or JsonException or
            InvalidOperationException or KeyNotFoundException or OverflowException or NotSupportedException)
        {
            Console.WriteLine(JsonSerializer.Serialize(new {edges=seen, report=(string?)null}));
            return 2;
        }
    }
}
