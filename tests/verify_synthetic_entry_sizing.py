"""Sealed q13 sizing, independently checked with exact fractions, native risk replay and a call-site spy."""
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import shutil
import subprocess
import sys

EMITTER, REPLAY, OUT = (Path(p).resolve() for p in sys.argv[1:])
FIX = Path(__file__).resolve().parents[1] / "fixtures"
FILES = [FIX/"synthetic-quotes.jsonl"] + [FIX/f"synthetic-account-entry-gate-{p}-v1.json" for p in ("scenario","policy","observations")] + [FIX/f"synthetic-entry-sizing-{p}-v1.json" for p in ("policy","buying-power","participation")]
EXPECTED = "278465761ff9bee9783ba844481494c32c126c6875302bcb6a444259e49e29af"
OLD = "d816a63842cad8ba454d30bc51d8d7ac0e88331cc3859d3ceb8a0a2dac9acd3a"
SPY = """
using System.Collections;
using System.Reflection;
var g = Assembly.Load("Egm.PaperOrderTelemetryEvidence").GetType("PaperReconciliationGate")!;
if (args[0] == "--stale")
{
    var r = Assembly.Load("Egm.Replay").GetType("Egm.Replay.QuoteReplayReader")!;
    var parser = Activator.CreateInstance(r, new object[] { 250 })!;
    var rows = ((IEnumerable)r.GetMethod("Read")!.Invoke(parser, new object[]{ File.ReadAllLines(args[1]) })!).Cast<object>().ToArray();
    var audit = rows[13]; var decision = g.GetMethod("Decide", BindingFlags.NonPublic|BindingFlags.Static)!.Invoke(null, new object?[]{null, audit, false})!;
    Console.WriteLine($"{audit.GetType().GetProperty("Result")!.GetValue(audit)} {decision.GetType().GetProperty("Status")!.GetValue(decision)}");
    return 0;
}
try {
    g.GetMethod("SizeCaptured", BindingFlags.NonPublic|BindingFlags.Static)!.Invoke(null, new object?[]{
        args.Select(File.ReadAllBytes).ToArray(), Console.OpenStandardOutput(),
        (Action<string,string,string>)((arm,kind,key)=>Console.Error.WriteLine($"{arm}:{kind}:{key}"))});
    return 0;
} catch (TargetInvocationException) { Console.Error.WriteLine("refused"); return 1; }
"""
def run(*args,cwd=None,timeout=25):
    return subprocess.run(args,cwd=cwd,capture_output=True,timeout=timeout)
def ok(*args,**kw):
    p=run(*args,**kw);assert (p.returncode,p.stderr)==(0,b""),(p.returncode,p.stderr);return p.stdout
def digest(b): return hashlib.sha256(b).hexdigest()
def write(p,x): p.write_bytes(json.dumps(x,separators=(",",":")).encode()+b"\n")
def spy(tmp):
    d=tmp/"spy";d.mkdir()
    (d/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    refs=["Egm.PaperOrderTelemetryEvidence","Egm.Replay","Egm.Snapshot"]
    for ref in refs: shutil.copyfile(EMITTER.parent/(ref+".dll"),d/(ref+".dll"))
    (d/"Spy.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings><Nullable>enable</Nullable></PropertyGroup><ItemGroup>'+''.join(f'<Reference Include="{x}"><HintPath>{x}.dll</HintPath></Reference>' for x in refs)+'</ItemGroup></Project>')
    (d/"Program.cs").write_text(SPY)
    b=run("dotnet","build","-c","Release","--configfile","NuGet.Config","-p:UseSharedCompilation=false","-p:NuGetAudit=false","-m:1","-nr:false","--warnaserror",cwd=d,timeout=90);assert b.returncode==0,(b.stdout,b.stderr)
    return ["dotnet",d/"bin/Release/net10.0/Spy.dll"]
def legacy(tmp,units):
    scenario=json.loads(FILES[1].read_bytes()); policy=json.loads(FILES[2].read_bytes())
    actions=scenario["actions"]
    if units is None: actions=[a for a in actions if a["id"]!="C4"]
    else: next(a for a in actions if a["id"]=="C4")["units"]=units
    if units!=1: actions=[a for a in actions if a["id"] not in ("C7","A7")]
    scenario["actions"]=actions
    sp=tmp/"actual-scenario";cp=tmp/"actual-risk";write(sp,scenario);policy["scenarioSha256"]=digest(sp.read_bytes());write(cp,policy)
    tape=ok("dotnet",REPLAY,"risk-rehearsal",FILES[0],"--scenario",sp,"--policy",cp,"--max-quote-age-ms","250")
    return {x["id"]:x for x in map(json.loads,tape.splitlines()) if "id" in x}
def current(row):
    return (row["account"],row["instrument"],row["epoch"],row["currency"])==("PAPER-DEMO","DEMO","fixture-epoch-v1","FIC") and 10980<=row["sourceTick"]<=row["receivedTick"]<11000

with TemporaryDirectory(prefix="paper-sizing-") as tmp:
    d=Path(tmp);cli=["dotnet",EMITTER,"rehearse-entry-sizing"];report=ok(*cli,*FILES);assert digest(report)==EXPECTED
    assert digest(ok("dotnet",EMITTER,"rehearse-account-reconciliation",*FILES[:4]))==OLD
    payload=json.loads(report);assert payload["realBuyingPowerVerified"] is payload["liquidityMeasured"] is payload["realAccountAuthority"] is False
    ps,bs,ls=[json.loads(f.read_bytes())["rows"] for f in FILES[4:]]
    quotes=[json.loads(l) for l in FILES[0].read_bytes().splitlines()]
    ask=Fraction(str(quotes[12]["ask"]))*100; assert ask==10009 and Fraction(str(quotes[12]["bid"]))*100==10007
    traces=[]; observed={}; legs={u:legacy(d,u) for u in (None,1,2,2147483647)}
    for row,p,b,l in zip(payload["rows"],ps,bs,ls,strict=True):
        case=row["id"]; assert case==p["id"]==b["id"]==l["id"]
        size,act=row["size"],row["candidate"]; early=p["early"]; frozen=early!="match-early";units=None
        cuts=row["comparisons"];assert cuts[-1]["comparison"]=="matched" and cuts[-1]["accountCurrent"]["cursor"]==20
        assert cuts[-1]["nativeBefore"]==dict(entryControl="paused" if frozen else "open",heldUnits=3,workingOrder=None)
        if frozen: status="reconciliationFrozen"
        elif not all(map(current,(p,b,l))) or None in (p["riskCents"],p["notionalCents"],p["stopCents"],p["stressCents"],b["value"],l["value"]): status="evidenceUnavailable"
        elif not 0<int(p["stopCents"])<ask: status="invalidStop"
        else:
            terms={"risk":Fraction(int(p["riskCents"]),ask-int(p["stopCents"])+int(p["stressCents"])),
                   "notional":Fraction(int(p["notionalCents"]),ask),"buyingPower":Fraction(int(b["value"]),ask),"participation":Fraction(int(l["value"]))}
            minimum=min(terms.values());rounded=(minimum//p["lot"])*p["lot"]
            assert size["askCents"]==str(ask) and size["binders"]==[k for k,v in terms.items() if v==minimum]
            assert {r["name"]:Fraction(int(r["numerator"]),int(r["denominator"])) for r in size["bounds"]}==terms and size["roundedUnits"]==str(rounded)
            status="knownZero" if minimum==0 else "belowLot" if not rounded else "belowMinimum" if rounded<p["minimum"] else "outsideNativeRange" if rounded>2147483647 else "sized"
            if status=="sized": units=rounded
        assert size["status"]==status and size["units"]==units
        if status in ("reconciliationFrozen","evidenceUnavailable","invalidStop"): assert all(x is None for k,x in size.items() if k!="status")
        assert act["id"]=="C4" and act["physicalLine"]==13 and act["fill"] is None
        if units is None:
            assert act["nativeOrdinal"] is act["unitCap"] is None and act["disposition"]=="notDispatched" and act["reason"]==status
        else:
            actual=legs[units]["C4"]
            assert act["nativeOrdinal"]==actual["index"] and (act["disposition"],act["reason"])==(actual["outcome"],actual["reason"])
            assert act["after"]["heldUnits"]==3 and actual["contingentBuyUnits"]==(1 if units==1 else 0)
        accepted=act["disposition"]=="accepted"
        assert all((y["nativeOrdinal"] is not None)==accepted for y in row["candidateManagement"])
        assert row["terminal"]==dict(heldUnits=0,workingOrder=None,entryControl="paused" if frozen else "open")
        assert row["reduceFill"]["fill"]==dict(id="F4",orderId="S",side="sell",units=3,price=100.09) and row["reduceFill"]["physicalLine"]==legs[units]["F4"]["line"]==23
        assert row["nativeActions"]==len(legs[units]) and row["nativeFills"]==3
        for key in legs[units]:
            traces.append(f"{case}:apply:{key}")
            if key=="F1" and frozen: traces.append(f"{case}:pause:{early}")
        traces.append(f"{case}:complete:physicalEOF")
        observed[case]=(status,units,size["binders"])
    assert observed["four-way-tie"]==("sized",2,["risk","notional","buyingPower","participation"])
    assert observed["false-floor-tie"]==("sized",1,["risk"]) and observed["missing-power-with-zero"][0]=="evidenceUnavailable"
    app=spy(d)
    p=run(*app,*FILES);assert p.returncode==0 and p.stdout==report and p.stderr.decode().splitlines()==traces,(p.returncode,p.stderr[-400:])
    assert ok(*app,"--stale",FILES[0])==b"StaleQuote quoteUnavailable\n"
    for i,f in enumerate(FILES):
        broken=d/str(i);broken.write_bytes(f.read_bytes()+b'{"late":');inputs=FILES.copy();inputs[i]=broken
        q=run(*app,*inputs); assert (q.returncode,q.stdout,q.stderr)==(1,b"",b"refused\n")
        q=run(*cli,*inputs); assert (q.returncode,q.stdout)==(1,b"")
    q=run(*app,*FILES[:5],FILES[6],FILES[5]);assert (q.returncode,q.stdout,q.stderr)==(1,b"",b"refused\n")
    OUT.write_bytes(report);print("PASS: four exact fictional size bounds at actual q13, independent native veto and reducing fills, malformed inputs dispatch nothing.")
