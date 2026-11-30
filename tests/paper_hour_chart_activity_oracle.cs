using System.Diagnostics;
using System.Numerics;
using System.Reflection;
using System.Text.Json;

var asm = Assembly.LoadFrom(args[0]);
Type Type(string n) => asm.GetType("Egm.Omarchy.Preview." + n, true)!;
object? Get(object o, string n) => o.GetType().GetProperty(n, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)!.GetValue(o);
T Value<T>(object o, string n) => (T)Get(o,n)!;
object[] Items(object o, string n) => Value<System.Collections.IEnumerable>(o, n).Cast<object>().ToArray();
object Call(object target, string name, params object?[] argv) => target.GetType()
    .GetMethod(name, BindingFlags.NonPublic | BindingFlags.Instance)!.Invoke(target, argv)!;
object Static(string t, string name, params object?[] argv) => Type(t)
    .GetMethod(name, BindingFlags.NonPublic | BindingFlags.Static)!.Invoke(null, argv)!;
object New(Type t, params object[] argv) => Activator.CreateInstance(t,
    BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic, null, argv, null)!;
void Change(object obj, string name, object? val) => obj.GetType().GetProperty(name)!.SetValue(obj,val);
void Check(bool ok, string evidence)
{
    if (!ok) throw new InvalidDataException("Independent chart oracle: " + evidence);
}
void Refuses(Action candidate, object view, object activity)
{
    try { candidate(); }
    catch (TargetInvocationException e) when (e.InnerException is InvalidDataException or InvalidOperationException)
    {
        Check(ReferenceEquals(Get(activity,"Current"),view), "invalid frame changed installed view");
        return;
    }
    throw new InvalidDataException("An incompatible plot/frame or scope was admitted.");
}

using var raw = JsonDocument.Parse(File.ReadAllBytes(args[1]));
using var native = JsonDocument.Parse(File.ReadAllBytes(args[2]));
using var symbols = JsonDocument.Parse(File.ReadAllBytes(args[3]));
var q = raw.RootElement.GetProperty("cuts").EnumerateArray().ToArray();
var owner = native.RootElement;
var acts = owner.GetProperty("actions").EnumerateArray().ToArray();
var ownerCuts = owner.GetProperty("cuts").EnumerateArray().ToArray();
var tracks = symbols.RootElement.GetProperty("tracks").EnumerateArray().ToArray();
var origin = new DateTimeOffset(2026,1,5,14,30,0,TimeSpan.Zero);
var clock = New(Type("HourPlayback"));
var mode = Static("PaperHourMode","Capture",args[1]);
var explorer = Static("SymbolExplorer","Capture",args[3],origin,null);
var receipt = Call(mode,"ReadOwners",args[2]);
var controllerType = Type("PaperHourMode").GetNestedType("ChartActivity",BindingFlags.NonPublic)!;
var model = New(controllerType,mode,receipt);
long step = Stopwatch.Frequency * 5L;
long generation = 0;
object? bookmark = null, oldHandle = null;
object? latest = null;

var expectedCuts = new[]{11,29,38,47,54,61,71,89,108,124,175,192,209,229,253,268,309,326,339,364,400,419,
                          440,461,480,510,529,549,572,609,645,668,682,704};
var expectedKinds = new[]{"nativeRejected","submitAccepted","nativeRejected","acceptedFill","cancelRequested",
    "acceptedFill","cancelConfirmed","submitAccepted","acceptedFill","acceptedFill","nativeRejected","submitAccepted",
    "acceptedFill","nativeRejected","submitAccepted","acceptedFill","submitAccepted","cancelRequested","cancelConfirmed",
    "nativeRejected","submitAccepted","acceptedFill","submitAccepted","acceptedFill","acceptedFill","submitAccepted",
    "acceptedFill","cancelRequested","cancelConfirmed","submitAccepted","acceptedFill","submitAccepted","cancelRequested",
    "cancelConfirmed"};
var expectedFills = new (int Cut, string Id, string Owner, string Order, string Side, int Units, int Cents)[]
{
    (47,"F01","momentum","B01","buy",2,10012),(61,"F02","momentum","B01","buy",1,10014),
    (108,"F03","momentum","S01","sell",1,10059),(124,"F04","momentum","S01","sell",2,10089),
    (209,"F05","range","B02","buy",5,10176),(268,"F06","range","S02","sell",5,10101),
    (419,"F07","momentum","B04","buy",6,10052),(461,"F08","momentum","S04","sell",4,10069),
    (480,"F09","momentum","S04","sell",2,10083),(529,"F10","range","B05","buy",2,10142),
    (645,"F11","range","S05","sell",2,10252)
};
var rowKind = expectedCuts.Zip(expectedKinds).ToDictionary(p => p.First,p => p.Second);
Check(acts.Select(a=>a.GetProperty("cut").GetInt32()).SequenceEqual(expectedCuts), "native 34-cut roster");
var ownerRun = owner.GetProperty("runId").GetString();
var tape = raw.RootElement.GetProperty("quoteSha256").GetString();
object Original() => Call(mode,"View",clock,explorer);
object Show(object frame, bool restarting=false) => Call(model,"Show",frame,explorer,restarting);
object Chart(object frame) => Items(frame,"InitialWindows").Single(x=>Value<string>(x,"Role")=="explorer");
int Cut(object row) => Value<int>(Get(row,"Key")!,"Cut");
string Id(object row) => Value<string>(Get(row,"Key")!,"ActionId");
string Order(object row) => Value<string>(row,"RecordedOrderId");
object Row(object frame,string id) => Items(frame,"Events").Single(x=>Id(x)==id);
object Mark(object frame,string id) => Items(frame,"Marks").Single(x=>Id(x)==id);
object Select(object frame, string id)
{
    object key = Get(Row(frame,id),"Key")!;
    Check((bool)Call(model,"TrySelect",Get(frame,"Handle"),key), "selection did not bind visible exact event");
    return Get(Get(model,"Current")!,"Inspection")!;
}
string[] History(object detail) => Items(Get(detail,"AcceptedOrder")!,"History").Select(Id).ToArray();
long cents(JsonElement row,string which) => decimal.ToInt64(row.GetProperty(which).GetDecimal()*100m);

void BookMatches(object book, int cut)
{
    if(cut < 0)
    {
        Check(Value<int>(book,"HeldUnits")==0 && Value<int>(book,"ReservedBuyUnits")==0 && Get(book,"Working") is null,
              "genesis book");
        return;
    }
    var work = Get(book,"Working");
    var nativeWork = ownerCuts[cut][5];
    bool has = nativeWork.ValueKind != JsonValueKind.Null;
    int reserved = has && nativeWork[2].GetString()=="buy" ? nativeWork[3].GetInt32() : 0;
    Check(Value<int>(book,"HeldUnits")==q[cut].GetProperty("held").GetInt32() &&
          Value<int>(book,"ReservedBuyUnits")==reserved && (work is not null)==has, "native before/after book");
    var held = Items(book,"OwnerHoldings");
    Check(held.Length == 2 &&
          held.Select(actor=>Value<string>(actor,"Owner")).SequenceEqual(new[]{"momentum","range"}) &&
          held[0].GetType().GetProperty("ReservedBuyUnits") is null &&
          held.Select(actor=>Value<int>(actor,"HeldUnits")).SequenceEqual(
              ownerCuts[cut][6].EnumerateArray().Select(row=>row[0].GetInt32())), "separate captured per-owner holdings");
    if(work is not null)
        Check(Value<string>(work,"Owner")==nativeWork[0].GetString() &&
              Value<string>(work,"OrderId")==nativeWork[1].GetString() &&
              Value<string>(work,"Side")==nativeWork[2].GetString() &&
              Value<int>(work,"Leaves")==nativeWork[3].GetInt32() &&
              Value<bool>(work,"CancelPending")==nativeWork[4].GetBoolean(), "native before/after working");
}

// Independent integer rational oracle: decode the actual .NET decimal bits
// and prove exact nearest 10^-28, ties-to-even for each nonnegative ratio.
var place = BigInteger.Pow(10, 28);
void Rational(decimal actual, long numerator, long denominator, string hint)
{
    Check(denominator > 0 && numerator >= 0 && numerator <= denominator, "invalid test rational");
    var want = BigInteger.DivRem(place * numerator, denominator, out var remainder);
    if (2 * remainder > denominator || (2 * remainder == denominator && !want.IsEven)) want++;
    int[] bits = decimal.GetBits(actual);
    int scale = (bits[3] >> 16) & 0xFF;
    BigInteger coeff = (uint)bits[0] + ((BigInteger)(uint)bits[1] << 32) + ((BigInteger)(uint)bits[2] << 64);
    Check(bits[3] >= 0 && (coeff * BigInteger.Pow(10,28-scale)) == want, hint);
}

Call(clock,"Restart",0L);
for (int n = 0; n < q.Length; n++)
{
    if (n != 0) Check((bool)Call(clock,"Tick",n * step), "existing timer test source");
    var source = Original();
    var view = Show(source);
    var handle = Get(view,"Handle")!;
    var scope = Get(handle,"Scope")!;
    int left = Math.Max(0,n-59);
    Check(Value<int>(handle,"Cut")==n && Value<long>(handle,"Generation")==++generation &&
          Value<string>(handle,"RawQuoteSha256")==q[n].GetProperty("rawQuoteSha256").GetString() &&
          Value<int>(view,"FirstCut")==left &&
          Value<string>(scope,"PlotStatus")=="verifiedRollingSyntheticHour" &&
          Value<string>(view,"CurrentQuoteStatus")==q[n].GetProperty("quoteStatus").GetString(), "actual chart cursor");
    Check(Value<string>(scope,"Key")=="paper:test" && Value<string>(scope,"Source")=="synthetic-hour" &&
          Value<string>(scope,"Instrument")=="TEST" && Value<string>(scope,"InputQuoteSha256")==tape &&
          Value<string>(scope,"ReceiptSha256")=="0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0" &&
          Value<string>(scope,"OwnerRunId")==ownerRun, "TEST composite identity");
    var plot = Get(Chart(source),"RecordedQuotes");
    Check(ReferenceEquals(plot,Get(view,"Plot")), "overlay made a second plot");
    var plotted = q[left..(n+1)].Where(r=>r.GetProperty("bid").ValueKind==JsonValueKind.Number).ToArray();
    var actualPoints = plot is null ? [] : Items(plot,"Segments").SelectMany(s=>Items(s,"Points")).ToArray();
    Check(actualPoints.Length==plotted.Length, "prefix quote coverage");
    long low = plotted.Min(r=>cents(r,"bid")), high = plotted.Max(r=>cents(r,"ask"));
    if (low==high) high++;
    var events = Items(view,"Events");
    var want = acts.Where(a=>a.GetProperty("cut").GetInt32()>=left && a.GetProperty("cut").GetInt32()<=n).ToArray();
    Check(events.Length==want.Length, "prefix event roster");
    foreach(var (row,a) in events.Zip(want))
    {
        int cut = Cut(row);
        var key=Get(row,"Key")!;
        var ch=q[cut];
        Check(Id(row)==a.GetProperty("id").GetString() && Value<int>(key,"PhysicalLine")==cut+1 &&
              Value<string>(key,"RawQuoteSha256")==ch.GetProperty("rawQuoteSha256").GetString() &&
              Value<string>(key,"Owner")==a.GetProperty("owner").GetString() &&
              Value<string>(key,"ChartKey")=="paper:test" && Value<string>(key,"OwnerRunId")==ownerRun &&
              Value<int>(key,"NativeActionIndex")==a.GetProperty("index").GetInt32() &&
              Value<long>(row,"QuoteSequence")==ch.GetProperty("sequence").GetInt64(), "native event identity");
        Check(Value<string>(row,"Kind")==rowKind[cut] && Order(row)==a.GetProperty("orderId").GetString() &&
              Value<string>(row,"QuoteStatus")==ch.GetProperty("quoteStatus").GetString() &&
              (Get(row,"AcceptedOrder") is null)==(rowKind[cut]=="nativeRejected") &&
              row.GetType().GetProperty("Y") is null && row.GetType().GetProperty("Price") is null, "rail not a price");
        BookMatches(Get(row,"BookBefore")!, cut-1);
        BookMatches(Get(row,"BookAfter")!, cut);
        Rational(Value<decimal>(row,"X"),n==left?1:cut-left,n==left?2:n-left,"rail x");
    }
    var marks = Items(view,"Marks");
    var wantedFills = expectedFills.Where(f=>f.Cut>=left&&f.Cut<=n).ToArray();
    Check(marks.Length==wantedFills.Length, "future/past fill leak");
    foreach(var (mark, fill) in marks.Zip(wantedFills))
    {
        int cut = fill.Cut;
        string executable = fill.Side=="buy"?"ask":"bid";
        long expected = cents(q[cut],executable);
        Check(cut==Cut(mark) && expected==fill.Cents && Id(mark)==fill.Id &&
              Value<string>(Get(mark,"Key")!,"Owner")==fill.Owner &&
              Value<string>(mark,"Side")==fill.Side && Value<string>(mark,"ExecutableSide")== (fill.Side=="buy"?"Ask":"Bid") &&
              Value<int>(mark,"Units")==fill.Units && Value<decimal>(mark,"Price")==expected/100m &&
              Order(Row(view,fill.Id))==fill.Order &&
              Value<string>(mark,"Label").Contains(fill.Side=="buy"?"Ask":"Bid",StringComparison.Ordinal) &&
              Get(mark,"Key")!.Equals(Get(Row(view,fill.Id),"Key")), "priced linked actual fill");
        Rational(Value<decimal>(mark,"X"),n==left?1:cut-left,n==left?2:n-left,"fill pixel x");
        Rational(Value<decimal>(mark,"Y"),high-expected,high-low,"independent executable side pixel y");
    }
    if (oldHandle is not null)
    {
        var current = Get(model,"Current");
        Check(!(bool)Call(model,"TrySelect",oldHandle,bookmark), "stale generation accepted");
        Check(ReferenceEquals(current,Get(model,"Current")), "stale input mutated selection");
    }
    if(n == 38)
    {
        var refusal = Select(view,"A03");
        var row=Get(refusal,"Event")!;
        Check(Get(row,"NativeCap") is null && Get(refusal,"AcceptedOrder") is null &&
              Value<string>(Get(Get(row,"BookBefore")!,"Working")!,"Owner")=="momentum" &&
              Value<int>(Get(Get(row,"BookBefore")!,"Working")!,"Leaves")==4, "other owner slot and no cap/lineage");
    }
    if(n == 47)
    {
        var detail = Select(view,"F01");
        Check(History(detail).SequenceEqual(new[]{"A02","F01"}), "native initial lineage");
        bookmark=Get(Row(view,"F01"),"Key");
        oldHandle=handle;
        var later = acts.First(a=>a.GetProperty("id").GetString()=="C01");
        var futureKey=New(bookmark!.GetType(), ownerRun!, "paper:test", 71, 72,
            q[71].GetProperty("rawQuoteSha256").GetString()!, "momentum", "C01", later.GetProperty("index").GetInt32());
        var kept = Get(model,"Current");
        Check(!(bool)Call(model,"TrySelect",handle,futureKey) && ReferenceEquals(kept,Get(model,"Current")),
              "current handle cannot select a genuine future key");
        var foreign=New(controllerType,mode,receipt);
        var foreignFrame=Call(foreign,"Show",source,explorer,false);
        Check(!(bool)Call(foreign,"TrySelect",handle,bookmark) &&
              !(bool)Call(model,"TrySelect",Get(foreignFrame,"Handle"),bookmark), "same-run different view handles");
    }
    if(n == 61)
    {
        var selection=Get(view,"Inspection")!;
        var order=Get(selection,"AcceptedOrder")!;
        Check(History(selection).SequenceEqual(new[]{"A02","F01","A04","F02"}) &&
              Value<string>(order,"State")=="cancelPending" &&
              Value<int>(Get(order,"TargetWorking")!,"Leaves")==1, "no future C01 from a visible pending order");
    }
    if(n == 71)
        Check(Value<string>(Get(Get(view,"Inspection")!,"AcceptedOrder")!,"State")=="canceled", "clear after C01");
    if(n == 106)
    {
        var detail = Get(view,"Inspection")!;
        var order = Get(detail,"AcceptedOrder")!;
        Check(Value<decimal>(Mark(view,"F01"),"X")==0m &&
              History(detail).SequenceEqual(new[]{"A02","F01","A04","F02","C01"}) &&
              Get(order,"TargetWorking") is null &&
              Value<string>(Get(Get(detail,"DisplayBook")!,"Working")!,"OrderId")=="S01", "left edge old B01 versus S01");
    }
    if(n == 107) Check(Get(view,"Inspection") is null && !marks.Any(m=>Id(m)=="F01"),"forward expiration");
    if(n == 175 || n == 364)
    {
        var row=events.Single(e=>Cut(e)==n);
        Check(Value<string>(row,"Reason")=="quoteNotReady" && !marks.Any(m=>Cut(m)==n),"stale/halted rail only");
        var pick=Select(view,Id(row));
        Check(Get(pick,"AcceptedOrder") is null && Get(pick,"Fill") is null,"unpriced attempt selection");
    }
    if(n == 229)
    {
        var detail=Select(view,"A08");
        var ev=Get(detail,"Event")!;
        var c=Get(ev,"NativeCap")!;
        var display=Get(detail,"DisplayBook")!;
        Check(Value<int>(c,"HeldBefore")==5&&Value<int>(c,"RequestedUnits")==2&&Value<int>(c,"Limit")==6&&
              !Value<bool>(c,"Passed")&&Get(detail,"AcceptedOrder") is null,"shared native cap context");
        foreach(var book in new[]{Get(ev,"BookBefore")!,Get(ev,"BookAfter")!,display})
        {
            var positions=Items(book,"OwnerHoldings");
            Check(Value<int>(book,"HeldUnits")==5 && Value<int>(book,"ReservedBuyUnits")==0 &&
                  Value<string>(positions[0],"Owner")=="momentum" && Value<int>(positions[0],"HeldUnits")==0 &&
                  Value<string>(positions[1],"Owner")=="range" && Value<int>(positions[1],"HeldUnits")==5,
                  "A08 actual current and historical actor holdings are distinct from shared cap");
        }
        BookMatches(display,229);
    }
    if(n == 419)
    {
        Select(view,"F07");
        bookmark=Get(Row(view,"F07"),"Key");
        oldHandle=handle;
    }
    if(n == 450)
    {
        var detail=Get(view,"Inspection")!;
        var order=Get(detail,"AcceptedOrder")!;
        var display=Get(detail,"DisplayBook")!;
        Check(Value<string>(view,"CurrentQuoteStatus")=="staleQuote" && Value<int>(display,"ReservedBuyUnits")==0 &&
              Value<string>(Get(display,"Working")!,"OrderId")=="S04" &&
              Value<string>(order,"State")=="filled" && Get(order,"TargetWorking") is null &&
              Value<int>(Get(Get(detail,"Event")!,"BookBefore")!,"ReservedBuyUnits")==6 &&
              marks.Any(m=>Id(m)=="F07") && !marks.Any(m=>Cut(m)==450), "current stale versus historical event, sell reserve not a buy");
    }
    if(n == 529)
        Check(Value<long>(Mark(view,"F10"),"QuoteSequence")==531 && Value<int>(Get(Mark(view,"F10"),"Key")!,"PhysicalLine")==530,
              "sequence and physical line not aliases");
    if(n == 572)
    {
        var detail=Select(view,"C03");
        var steps=Items(Get(detail,"AcceptedOrder")!,"History");
        Check(steps.Select(Id).SequenceEqual(new[]{"A15","F10","A16","C03"}) &&
              Value<bool>(steps[0],"EarlierThanPlot") && !Value<bool>(steps[1],"EarlierThanPlot"), "older accepted submit lineage");
    }
    if(n == 720)
        Check(marks.Length==0 && events.Select(Id).SequenceEqual(new[]{"A18","A19","C04"}) &&
              Get(view,"Inspection") is null,"terminal window and unpriced events");
    latest = Get(model,"Current");
}
Console.WriteLine("PASS independent rational executable-side geometry, all 721 actual chart prefixes and the 34 native action roster");

Call(clock,"Restart",0L);
var rewind = Show(Original());
Check(Get(rewind,"Inspection") is null && Value<int>(Get(rewind,"Handle")!,"Cut")==0,"rewind clears");
Check(!ReferenceEquals(Get(rewind,"Handle"),Get(latest!,"Handle")),"rewound generation alias");
for(int i=1;i<=61;i++) Check((bool)Call(clock,"Tick",i*step),"rebase test time");
var testSource=Original();
var testModel=Show(testSource);
Select(testModel,"F02");
var future=Show(testSource,true);
Check(Get(future,"Inspection") is null && !ReferenceEquals(Get(testModel,"Handle"),Get(future,"Handle")),"same-cut restart clears");
Select(future,"F02");
// Attempt a forged ownership/price basis before trying valid symbol switches.
var fakeSource=Original();
var counterfeit=Get(Chart(fakeSource),"RecordedQuotes")!;
Change(counterfeit,"MaxPrice",Value<decimal>(counterfeit,"MaxPrice")+.01m);
Refuses(()=>Show(fakeSource),Get(model,"Current")!,model);
var prior = Get(model,"Current")!;
var tracked = Value<string>(explorer,"Selected");
Check(tracked=="paper:test","original selected chart value unchanged");
foreach(var track in tracks)
{
    string key=track.GetProperty("key").GetString()!;
    Check((bool)Call(explorer,"Select",key,false),"actual symbol selection");
    var original=Original();
    Refuses(()=>Show(testSource),prior,model);
    var view=Show(original);
    prior=view;
    var scope=Get(Get(view,"Handle")!,"Scope")!;
    Check(Value<string>(scope,"Key")==key && Value<string>(scope,"PlotStatus")=="verifiedExplorerFictionalTrack" &&
          Value<string>(scope,"Source")=="synthetic-explorer" &&
          Value<string>(scope,"Instrument")==track.GetProperty("symbol").GetString() &&
          Value<string>(scope,"ReceiptSha256")==track.GetProperty("quoteSha256").GetString() &&
          Value<string>(scope,"InputQuoteSha256")==tape && Get(scope,"OwnerRunId") is null &&
          Items(view,"Events").Length==0 && Items(view,"Marks").Length==0 && Get(view,"Inspection") is null &&
          ReferenceEquals(Get(view,"Plot"),Get(Chart(original),"RecordedQuotes")), "four companion own scopes despite common tape ID");
    Check(!(bool)Call(model,"TrySelect",Get(view,"Handle"),Get(Row(future,"F02"),"Key")), "TEST selection on other track");
    if(key=="stock:aapl")
    {
        var falseReceipt=Original();
        Change(Get(Chart(falseReceipt),"RecordedQuotes")!,"ReceiptSha256","zero");
        Refuses(()=>Show(falseReceipt),view,model);
        var falsePrice=Original();
        var falsePricePlot=Get(Chart(falsePrice),"RecordedQuotes")!;
        var firstPoint=Items(Items(falsePricePlot,"Segments")[0],"Points")[0];
        Change(firstPoint,"Bid",Value<decimal>(firstPoint,"Bid")+123m);
        Refuses(()=>Show(falsePrice),view,model);
        var falseScale=Original();
        Change(Get(Chart(falseScale),"RecordedQuotes")!,"MaxPrice",4444m);
        Refuses(()=>Show(falseScale),view,model);
        var falseGeometry=Original();
        var geo=Get(Chart(falseGeometry),"RecordedQuotes")!;
        Change(Items(Items(geo,"Segments")[0],"Points")[0],"BidY",.123m);
        Refuses(()=>Show(falseGeometry),view,model);
        var falseGap=Original();
        var gap=Get(Chart(falseGap),"RecordedQuotes")!;
        var segments=(Array)Get(gap,"Segments")!;
        var one=segments.GetValue(0)!;
        var points=(Array)Get(one,"Points")!;
        Check(points.Length>1,"captured AAPL nonempty multi-point segment");
        points.SetValue(points.GetValue(0),1);
        Refuses(()=>Show(falseGap),view,model);
    }
}
Check((bool)Call(explorer,"Select","paper:test",false),"restore TEST selection");
var restored=Show(Original());
Check(Get(restored,"Inspection") is null && Items(restored,"Marks").Any(x=>Id(x)=="F02"),"no implicit resume of old selection");
Console.WriteLine("PASS existing-frame identity, typed stale/foreign handles, rewind/restart and separate companion charts");
