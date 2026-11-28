using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using System.Text.Json;
using Egm.Snapshot;

static void Require(bool value, string message)
{
    if (!value) throw new InvalidDataException(message);
}

// Test only: call the exact playback builder below its production envelope pin.
if (args is ["--quote-binding", var previewPath, var artifact, var wanted])
{
    var preview = AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.GetFullPath(previewPath));
    var type = preview.GetType("Egm.Omarchy.Preview.SameRunPaperPresentation", true)!;
    var method = type.GetMethod("BuildPlayback", BindingFlags.NonPublic | BindingFlags.Static, null,
        [typeof(JsonElement), typeof(bool)], null)!;
    using var doc = JsonDocument.Parse(File.ReadAllBytes(artifact));
    try
    {
        Require(method.Invoke(null, [doc.RootElement, true]) is not null &&
            wanted == "accept", "Quote binding accepted unexpected evidence.");
    }
    catch (TargetInvocationException e) when (wanted != "accept" &&
        e.InnerException is InvalidDataException && e.InnerException.Message.Contains(wanted, StringComparison.Ordinal))
    { }
    Console.WriteLine("PASS quote binding: " + wanted);
    return;
}

if (args is not [var dll, var quotes, var scenario, var policy, var expected])
    throw new ArgumentException("Expected exact built Release and a matched fixture per invocation.");
var replay = AssemblyLoadContext.Default.LoadFromAssemblyPath(Path.GetFullPath(dll));
const BindingFlags all = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.Instance;
var riskType = replay.GetType("Egm.Replay.RiskRehearsal", true)!;
var parameters = (ITuple)riskType.GetMethod("LoadPinned", all)!.Invoke(null, [quotes, scenario, policy])!;
var (input, pinned) = (parameters[0], parameters[1]);
var engineType = replay.GetType("Egm.Replay.IncrementalRiskAuthority", true)!;
object New() => Activator.CreateInstance(engineType, all, null, [input, pinned, 250], null)!;
using var a = (IDisposable)New();
using var b = (IDisposable)New();
var oldAdvance = engineType.GetMethods(all).Single(x => x.Name == "Advance" && x.GetParameters().Length == 0);
var newAdvance = engineType.GetMethods(all).Single(x => x.Name == "Advance" && x.GetParameters().Length == 1 && x.GetParameters()[0].IsOut);
byte[]? Read(object engine) => (byte[]?)engineType.GetMethod("Read", all)!.Invoke(engine, null);
object? Property(object engine, string key) => engine.GetType().GetProperty(key, all)!.GetValue(engine);
void Rebind(object engine, string epoch) => engineType.GetMethod("RebindEpoch", all)!.Invoke(engine, [epoch]);

const string rebound = "parity-rebound-epoch";
var firstA = Read(a)!;
var firstB = Read(b)!;
var f = SnapshotCodec.Decode(firstA);
Require(firstA.SequenceEqual(firstB) && f.Snapshot.Revision == 0, "Genesis mismatch");
var ca = new SnapshotView();
var cb = new SnapshotView();
ca.Attach(f.Snapshot.RunId);
cb.Attach(f.Snapshot.RunId);
Require(ca.Receive(ca.Request(), firstA) == ReadDisposition.Applied &&
        cb.Receive(cb.Request(), firstB) == ReadDisposition.Applied, "Genesis read mismatch");
int count = 0;
var callerStorage = new object?[1];
object? priorNative = null;
string disposition;
do
{
    Require(Equals(Property(a, "Current"), Property(b, "Current")), "Pre-step cursor differs");
    var next = oldAdvance.Invoke(a, null)!;
    callerStorage[0] = priorNative; // Deliberately seed the prior exposure before out is written.
    var typed = newAdvance.Invoke(b, callerStorage)!;
    var native = callerStorage[0];
    var verdict = next.ToString()!;
    Require(Equals(next, typed), "Step disposition differs");
    var rawA = Read(a);
    var rawB = Read(b);
    Require(rawA is null ? rawB is null : rawB is not null && rawA.SequenceEqual(rawB), "Committed bytes differ");
    foreach (var key in new[] { "Current", "FinalRiskReportSha256", "LastQuoteLine", "FaultReason" })
        Require(Equals(Property(a, key), Property(b, key)), $"Committed {key} differs");
    if (verdict == "ActionPublished")
    {
        count++;
        Require(native is not null && rawB is not null, "Committed action not returned");
        var r = SnapshotCodec.Decode(rawB!);
        var last = r.Snapshot.State.LastAction!;
        var action = Property(native!, "Action")!;
        var audit = Property(native!, "Audit")!;
        Require(Equals(Property(native!, "Index"), count) && r.Snapshot.Revision == count &&
                Equals(Property(action, "Id"), last.Id) && Equals(Property(audit, "Line"), last.Line) &&
                Equals(Property(native!, "Outcome"), last.Outcome) && Equals(Property(native!, "Reason"), last.Reason),
            "Native action is not of the committed cursor");
        if (expected == "same-quote")
            Require(last.Line == 2 && (Property(native!, "UnitCap") is PaperUnitCapEvaluation) == (count != 3),
                "Same quote cap evaluation state differs");
        if (priorNative is null) priorNative = native;
        if (count == 1)
        {
            Require(ca.Receive(ca.Request(), rawA) == ReadDisposition.Applied &&
                    cb.Receive(cb.Request(), rawB) == ReadDisposition.Applied, "Initial observed action mismatch");
            var ta = ca.Request();
            var tb = cb.Request();
            ca.Disconnect();
            cb.Disconnect();
            Rebind(a, rebound);
            Rebind(b, rebound);
            Require(ca.Receive(ta, Read(a)) == ReadDisposition.Superseded &&
                    cb.Receive(tb, Read(b)) == ReadDisposition.Superseded && ca.Stale && cb.Stale &&
                    ca.Current!.Snapshot.Epoch != rebound && cb.Current!.Snapshot.Epoch != rebound,
                "Superseded observer exposed rebound state");
        }
    }
    else Require(native is null, $"Old returned action leaked through {verdict}");
    disposition = verdict;
} while (disposition == "ActionPublished");
bool faulted = expected is "fault" or "tail-fault";
var want = faulted ? "Faulted" : "Completed";
Require(disposition == want && count == (expected == "fault" ? 2 : 3), "Unexpected final test mode and count");
Require(ca.Stale && cb.Stale && ca.Current == cb.Current && ca.Current!.Snapshot.Revision == 1,
    "Detached observers did not keep identical historical frames");
ca.Attach(f.Snapshot.RunId);
cb.Attach(f.Snapshot.RunId);
var wantRead = faulted ? ReadDisposition.Offline : ReadDisposition.Applied;
Require(ca.Receive(ca.Request(), Read(a)) == wantRead &&
        cb.Receive(cb.Request(), Read(b)) == wantRead &&
        ca.Current == cb.Current && ca.Stale == faulted,
    "Fresh observers did not agree on fault/completion");
var beforeTerminal = Property(b, "Current");
callerStorage[0] = priorNative;
Require(oldAdvance.Invoke(a, null)!.ToString() == "Terminal" &&
        newAdvance.Invoke(b, callerStorage)!.ToString() == "Terminal" && callerStorage[0] is null &&
        Equals(beforeTerminal, Property(b, "Current")), "Terminal returned a prior action or advanced.");
Console.WriteLine($"PASS {expected}: {count} matching immutable actions; stale/rebound/final/terminal parity.");
