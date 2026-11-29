"""Verify actual protective-limit applications against independent legacy native Drain."""
from decimal import Decimal
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

APP, REPLAY = (Path(x).resolve() for x in sys.argv[1:3])
REPORT = Path(sys.argv[3])
FIX = Path(__file__).resolve().parents[1]/"fixtures"
FILES = tuple(FIX/name for name in (
    "synthetic-paper-protective-limit-plan-v1.json","synthetic-paper-marked-loss-quotes-v1.jsonl",
    "synthetic-paper-protective-limit-scenario-v1.json","synthetic-paper-protective-limit-exit-v1.json"))
PINS = ("74711c2784addea43f67edf179fa67d7edd38da49278cc4886f4b412e6f172dd",
        "16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2",
        "c6e6e12e8c741163aa70d562e2931296f245caca5e8932522650a5c962041799",
        "d9ceb66a3dda421d61d9bd45ad443817452e672ca170d51ad4d5d49964befdea")
REFUSAL = b"Synthetic protective-limit paper rehearsal refused: invalid or unavailable fixture evidence.\n"
PLAN, QUOTES, SCENARIO, EXIT = [x.read_bytes() for x in FILES]
ACTIONS = json.loads(SCENARIO)["actions"]
OFFER = json.loads(EXIT)["offer"]
CALLBACKS = json.loads(EXIT)["callbacks"]
LOW, HIGH = "lowerLimit", "higherLimit"


def sha(raw): return hashlib.sha256(raw).hexdigest()
def wire(obj): return json.dumps(obj,separators=(",",":")).encode()+b"\n"
def invoke(dll,*args,tz="UTC"):
    return subprocess.run(["dotnet",dll,*args],capture_output=True,timeout=10,env=os.environ|{"TZ":tz})
def ok(r):
    assert (r.returncode,r.stderr)==(0,b""),r
    return r.stdout
def cli(paths,pins,**kw):
    return invoke(APP,"rehearse",*(str(x) for pair in zip(paths,pins,strict=True) for x in pair),**kw)
def find(rows,id_): return next(s for s in rows if s["id"]==id_)


def material(work,name,*,quotes=QUOTES,actions=ACTIONS,offer=OFFER,callbacks=CALLBACKS,plan=None,exit_=None,raw=None):
    p=work/name
    p.mkdir(mode=0o700)
    sd=wire(json.loads(SCENARIO)|{"quoteSha256":sha(quotes),"actions":actions})
    ed=wire(json.loads(EXIT)|{"quoteSha256":sha(quotes),"scenarioSha256":sha(sd),
                             "offer":offer,"callbacks":callbacks}|(exit_ or {}))
    if raw: ed=raw(ed)
    pd=wire(json.loads(PLAN)|{"quoteSha256":sha(quotes),"scenarioSha256":sha(sd),"exitSha256":sha(ed)}|(plan or {}))
    paths=tuple(p/f.name for f in FILES)
    data=(pd,quotes,sd,ed)
    for path,b in zip(paths,data,strict=True): path.write_bytes(b)
    return paths,tuple(map(sha,data))


def result(paths,pins):
    raw=ok(cli(paths,pins))
    doc=json.loads(raw,parse_float=Decimal)
    assert doc["syntheticOnly"] and doc["nativeCompletedFixture"]
    assert not any(doc[k] for k in ("firstMarketCrossingVerified","fillOrProtectionGuaranteed","realFlatnessVerified",
                                   "brokerOrderSent","tradingAuthority"))
    assert doc["inputPins"]==dict(zip(("planSha256","quoteSha256","scenarioSha256","exitSha256"),pins,strict=True))
    assert doc[LOW]["trigger"]==doc[HIGH]["trigger"]
    return raw,doc[LOW],doc[HIGH]


def reference(old,work,arm,withfills):
    # Separate legacy native process: one external exact timeline of native
    # actions and Drain after action2; it has no protective policy.
    extra=[dict(line=8,id=OFFER["id"],orderId="P",type="submit",side="sell",units=4)]
    if withfills:
        extra += [dict(line=c["physicalLine"],id=c["id"],orderId="P",type="fill",units=c["units"])
                  for c in (CALLBACKS[0],CALLBACKS[2])]
    sc=work/f"ref-{withfills}.json"
    policy=work/f"risk-{withfills}.json"
    sc.write_bytes(wire(json.loads(SCENARIO)|{"actions":ACTIONS+extra}))
    policy.write_bytes(wire(dict(schemaVersion=1,quoteSha256=PINS[1],scenarioSha256=sha(sc.read_bytes()),maxPotentialUnits=8)))
    rows=[json.loads(x) for x in ok(invoke(old,"drain-rehearsal",FILES[1],"--scenario",sc,"--policy",policy,
                                         "--after-actions","2","--max-quote-age-ms","250")).splitlines()]
    assert rows[2]["kind"]=="drainStarted" and rows[2]["heldUnits"]==3 and rows[2]["workingOutstanding"]==2
    native=arm["commonActions"]+[x["nativeResult"] for x in arm["exitStages"] if x["nativeResult"]]
    for a,r in zip(sorted(native,key=lambda x:x["applyOrdinal"]),[x for x in rows if x["kind"]=="riskAction"],strict=True):
        assert (a["id"],a["line"],a["outcome"],a["reason"],a["after"]["heldUnits"],a["after"]["contingentBuyUnits"])==(
                r["id"],r["line"],r["outcome"],r["reason"],r["heldUnits"],r["contingentBuyUnits"])
    assert rows[-1]["heldUnits"]==arm["endingBook"]["heldUnits"]
    assert rows[-1]["workingOutstanding"]==(arm["endingBook"]["workingOrder"] or {}).get("outstanding",0)


def spy(work):
    p=work/"native apply observer"
    p.mkdir(mode=0o700)
    for n in (APP.name,REPLAY.name,"Egm.Snapshot.dll"):
        shutil.copyfile(APP.parent/n,p/n)
    (p/"NuGet.Config").write_text("<configuration><packageSources><clear/></packageSources><auditSources><clear/></auditSources></configuration>")
    (p/"Spy.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework>'
        '<ImplicitUsings>enable</ImplicitUsings></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.PaperProtectiveLimitEvidence"><HintPath>Egm.PaperProtectiveLimitEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>')
    (p/"Program.cs").write_text("""
using System.Reflection;
var method=Assembly.Load("Egm.PaperProtectiveLimitEvidence").GetType("Egm.PaperProtectiveLimitEvidence.ProtectiveLimit")!
    .GetMethod("WriteCaptured",BindingFlags.Static | BindingFlags.NonPublic)!;
try {
    method.Invoke(null,new object[] {args[..4].Select(File.ReadAllBytes).ToArray(),args[4..],Console.OpenStandardOutput(),
        (Action<string,string,string>)((arm,stage,id)=>Console.Error.WriteLine(arm+":"+stage+":"+id))});
    return 0;
} catch (TargetInvocationException) { Console.Error.WriteLine("refused"); return 1; }
""")
    b=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false",
        "-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],cwd=p,capture_output=True,timeout=40)
    assert b.returncode==0,b
    release=p/"bin/Release/net10.0"
    for n in (REPLAY.name,"Egm.Snapshot.dll"): shutil.copyfile(p/n,release/n)
    return release/"Spy.dll"


def main(work):
    assert tuple(sha(f.read_bytes()) for f in FILES)==PINS and REPLAY.stat().st_size<2_097_152
    for n in (REPLAY.name,"Egm.Snapshot.dll"): assert (APP.parent/n).read_bytes()==(REPLAY.parent/n).read_bytes()
    old_dir=work/"separate native release"
    old_dir.mkdir(mode=0o700)
    for n in (REPLAY.name,"Egm.Replay.deps.json","Egm.Replay.runtimeconfig.json","Egm.Snapshot.dll"):
        shutil.copyfile(REPLAY.parent/n,old_dir/n)
    old=old_dir/REPLAY.name
    raw,lo,hi=result(FILES,PINS)
    assert ok(cli(FILES,PINS,tz="Pacific/Honolulu"))==raw
    assert lo["commonActions"]==hi["commonActions"]
    t=lo["trigger"]
    assert (t["cut"]["line"],t["cut"]["readyBid"],t["firstAcquisition"]["line"])==(3,"94",2)
    assert not t["heldObservationUnavailableOrSequenceGap"] and t["after"]["workingOrder"]["cancelPending"]
    assert t["drainDisposition"]=="buyCancelRequested" and t["after"]["contingentBuyUnits"]==2
    inflight=find(lo["commonActions"],"inflight-fill")
    assert inflight["fill"]["units"]==1 and inflight["after"]["heldUnits"]==4 and inflight["after"]["contingentBuyUnits"]==1
    assert inflight["after"]["workingOrder"]["cancelPending"]
    assert find(lo["commonActions"],"confirm-old")["after"]["workingOrder"] is None
    assert find(lo["commonActions"],"under-cap-retry")["reason"]=="entriesDraining"
    for arm, floor in ((lo,"90"),(hi,"93")):
        o=arm["exitStages"][0]
        assert (o["cut"]["line"],o["cut"]["readyBid"],arm["sellLimit"])==(8,"96",floor)
        assert o["disposition"]=="nativeRestingSellAccepted" and o["nativeResult"]["fill"] is None
        assert o["after"]["workingOrder"]["outstanding"]==4
        stale=find(arm["exitStages"],"protective-stale")
        assert stale["disposition"]=="callbackQuoteNonReady" and stale["nativeResult"] is None and stale["before"]==stale["after"]
        reference(old,work,arm,floor=="90")
    for i,(id_,price) in enumerate((("protective-partial",92),("protective-finish",90))):
        fill=find(lo["exitStages"],id_)["nativeResult"]
        assert (fill["fill"]["units"],fill["fill"]["price"],fill["after"]["heldUnits"])==(2,price,2-2*i)
        veto=find(hi["exitStages"],id_)
        assert veto["disposition"]=="readyBidBelowSellLimit" and veto["nativeResult"] is None and veto["before"]==veto["after"]
        assert veto["after"]["workingOrder"]["outstanding"]==4
    assert (lo["exitFilledUnits"],lo["exitDisposition"],lo["positionDisposition"])==(
        4,"fullyFilledInFixture","fixtureZeroHeldNoWorkingOrder")
    assert (hi["exitFilledUnits"],hi["exitDisposition"],hi["positionDisposition"])==(
        0,"workingUnfilledInFixture","heldUnitsAndWorkingExitRemain")

    def arms(name,**kw): return result(*material(work,name,**kw))[1:]
    native=ok(invoke(old,"paper",FILES[1],"--scenario",FILES[2],"--max-quote-age-ms","250"))
    assert sha(native)=="6d4d3e31787993fee7a91da5395ded452ffa1230f2571ba1346e287160b4c07f"
    assert all(a["trigger"] is None and a["exitDisposition"]=="triggerNotYetObservedAtOffer" and a["nativeLedgerSha256"]==sha(native)
               for a in arms("no observed trigger",plan={"stopBid":"89"}))
    assert all(a["trigger"]["cut"]["line"]==9 and a["trigger"]["heldObservationUnavailableOrSequenceGap"]
               and a["exitDisposition"]=="triggerNotYetObservedAtOffer" for a in arms("exact bid above stop",plan={"stopBid":"93.99999999999999999999999999"}))
    assert all(a["trigger"]==t for a in arms("exact bid below stop",plan={"stopBid":"94.00000000000000000000000001"}))
    assert arms("can rest below floor",plan={"higherSellLimit":"97"})[1]["exitDisposition"]=="workingUnfilledInFixture"
    assert all(a["exitDisposition"]=="nativeSlotStillWorking" for a in arms("offer on confirmation",offer=OFFER|{"physicalLine":6}))
    assert all(a["exitDisposition"]=="fixedOfferQuantityDoesNotMatchHeld" for a in arms("bound quantity mismatch",offer=OFFER|{"units":3}))
    same={"physicalLine":8,"id":"same-quote","units":2}
    assert all(find(a["exitStages"],same["id"])["disposition"]=="callbackNotStrictlyAfterAcceptance"
               for a in arms("cannot fill on submit row",callbacks=[same]+CALLBACKS))
    rows=[json.loads(b) for b in QUOTES.splitlines()]
    tape=lambda rr:b"".join(wire(q) for q in rr)
    modified=rows[:]
    modified[1]=rows[1]|{"bid":94,"ask":95}
    modified[2]=rows[2]|{"bid":95,"ask":96}
    assert all(a["trigger"]["cut"]["line"]==4 and a["observations"][1]["stopObservation"]=="noHeldUnitsAtThisCut"
               for a in arms("cannot trigger at fill that acquires",quotes=tape(modified)))
    jumped=rows[:2]+[q|{"sequence":q["sequence"]+1} for q in rows[2:]]
    jumped[3]|={"kind":"snapshot"}
    for reason, candidate in (
        ("sequenceGap",jumped),
        ("marketHalted",rows[:2]+[rows[2]|{"marketStatus":"halted"}]+rows[3:]),
        ("staleQuote",rows[:2]+[rows[2]|{"eventAtUtc":rows[1]["eventAtUtc"]}]+rows[3:]),
        ("duplicate",rows[:2]+[rows[1]|{"receivedAtUtc":rows[2]["receivedAtUtc"]},rows[3]|{"kind":"snapshot"}]+rows[4:]),
        ("outOfOrder",rows[:2]+[rows[0]|{"receivedAtUtc":rows[2]["receivedAtUtc"]},rows[3]|{"kind":"snapshot"}]+rows[4:]),
    ):
        assert all(a["observations"][2]["cut"]["quoteResult"]==reason and a["observations"][2]["cut"]["readyBid"] is None
                   and a["trigger"]["cut"]["line"]==4 and a["trigger"]["heldObservationUnavailableOrSequenceGap"]
                   for a in arms(reason,quotes=tape(candidate)))
    tied=rows[:]
    tied[8]=rows[8]|{"eventAtUtc":rows[7]["receivedAtUtc"],"receivedAtUtc":"2026-01-05T14:30:08.050Z"}
    late=arms("source equals submit receipt",quotes=tape(tied))
    assert all(find(a["exitStages"],"protective-partial")["cut"]["quoteResult"]=="ready" and
               find(a["exitStages"],"protective-partial")["disposition"]=="callbackNotStrictlyAfterAcceptance" for a in late)
    assert late[0]["exitDisposition"]=="workingPartiallyFilledInFixture"
    assert all(a["trigger"] is None and a["positionDisposition"]=="fixtureZeroHeldNoWorkingOrder"
               for a in arms("no acquisition",actions=[]))
    q=QUOTES.splitlines(keepends=True)
    assert all(a["trigger"] is None and a["endingBook"]["heldUnits"]==3 for a in
               arms("before trigger EOF",quotes=b"".join(q[:2]),actions=ACTIONS[:2],offer=None,callbacks=[]))
    assert all(a["trigger"]["cut"]["line"]==3 and a["endingBook"]["workingOrder"]["cancelPending"] for a in
               arms("after trigger early EOF",quotes=b"".join(q[:4]),actions=ACTIONS[:3],offer=None,callbacks=[]))
    assert all(a["exitFilledUnits"]==0 and a["endingBook"]["workingOrder"]["outstanding"]==4
               for a in arms("no callback",callbacks=[]))
    p=arms("partial EOF",quotes=b"".join(q[:9]),callbacks=CALLBACKS[:1])[0]
    assert p["exitDisposition"]=="workingPartiallyFilledInFixture" and p["endingBook"]["workingOrder"]["outstanding"]==2

    bad=[
        material(work,"foreign role",exit_={"source":"synthetic"}),
        material(work,"wrong scenario binding",exit_={"scenarioSha256":"0"*64}),
        material(work,"callback anchor past EOF",callbacks=CALLBACKS+[CALLBACKS[-1]|{"id":"too-late","physicalLine":12}]),
        material(work,"duplicate callback ID",callbacks=CALLBACKS[:-1]+[CALLBACKS[-1]|{"id":CALLBACKS[0]["id"]}]),
        material(work,"duplicate callback cut",callbacks=CALLBACKS[:-1]+[CALLBACKS[-1]|{"physicalLine":10}]),
        material(work,"callback common ID alias",callbacks=CALLBACKS[:-1]+[CALLBACKS[-1]|{"id":"First-Fill"}]),
        material(work,"offer uses common version",offer=OFFER|{"orderId":"B"}),
        material(work,"nonpositive callback",callbacks=CALLBACKS[:-1]+[CALLBACKS[-1]|{"units":0}]),
        material(work,"callbacks without offer",offer=None),
        material(work,"bad late quote",quotes=QUOTES+b'{"not":"a quote"}\n'),
        material(work,"bad precise tail",quotes=QUOTES.replace(b'10.950Z',b'10.950000001Z')),
        material(work,"changed native action ID",actions=ACTIONS+[ACTIONS[1]|{"line":11,"units":2}]),
        material(work,"wrong common sell",actions=ACTIONS+[dict(line=11,type="submit",side="sell",id="foreign",orderId="U",units=1)]),
        material(work,"duplicate JSON field",raw=lambda s:s.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1')),
    ]
    for i,x in enumerate((True,None,"0","-1","01","94.0","94e0","0."+"0"*28+"1")):
        bad.append(material(work,f"bad money {i}",plan={"stopBid":x}))
    watch=spy(work)
    positive=invoke(watch,*FILES,*PINS)
    assert (positive.returncode,positive.stdout)==(0,raw),positive
    trace=positive.stderr.decode().splitlines()
    for name in (LOW,HIGH):
        want=[f"{name}:apply:{a['id']}" for a in ACTIONS]
        want.insert(2,f"{name}:drain:3")
        want.append(f"{name}:apply:protective-submit")
        if name==LOW: want.extend(f"{name}:apply:protective-{x}" for x in ("partial","finish"))
        want.append(f"{name}:complete:")
        assert [x for x in trace if x.startswith(name+":")]==want
    for files,pins in bad:
        r=cli(files,pins)
        assert (r.returncode,r.stdout,r.stderr)==(1,b"",REFUSAL),r
        p=invoke(watch,*files,*pins)
        assert (p.returncode,p.stdout,p.stderr)==(1,b"",b"refused\n"),p
    fifo=work/"poison FIFO"
    os.mkfifo(fifo)
    link=work/"unsafe link"
    link.symlink_to(FILES[3])
    for files,pins in [(FILES,(*PINS[:3],"0"*64)),(FILES,(*PINS[:2],PINS[3],PINS[2])),
                       ((*FILES[:3],fifo),PINS),((*FILES[:3],link),PINS)]:
        r=cli(files,pins); assert (r.returncode,r.stdout,r.stderr)==(1,b"",REFUSAL),r
    REPORT.write_bytes(raw)
    print("PASS: genuine native bid-triggered Drain, one resting sale, below-limit working exposure, partial and equality fill")


with tempfile.TemporaryDirectory(prefix="native-protective-limit-") as p:
    main(Path(p))
