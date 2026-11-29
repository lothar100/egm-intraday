#!/usr/bin/env python3
"""Paired finite session policies, with real native action/cancel/fill evidence."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

EXE, REPLAY = (Path(x).resolve() for x in sys.argv[1:3])
REPORT = Path(sys.argv[3])
ROOT = Path(__file__).resolve().parents[1]
NAMES = ("plan-v1.json", "quotes-v1.jsonl", "management-v1.json", "calendar-v1.json")
FILES = tuple(ROOT/"fixtures"/"synthetic-paper-session-boundary"/n for n in NAMES)
PINS = ("5ca054d4dd7bb24a8048c8071d2cfc39dfcdead2c97e83648dcd800049261b24",
        "ab7ba346e39d00d3b7c4bd814c6e96beef6270786f178310ffb48c6e1d16734f",
        "7b8343258b3cbe69eaac5168ec6e7e7ab601cc943e195a96b68d4ec27137dca8",
        "8bc6b349ad041a25a22c841aaaac75d3389480e171d615a5475b6aef43317e19")
RAW = tuple(x.read_bytes() for x in FILES)
BASE = (14*3600+30*60)*10_000_000
TRIGGER, FINAL_FILL = BASE+40_000_000, BASE+42_800_000
GOLDEN = "3c16eafa8f9f3f2aa351d90525fab0c76b3e46b553c72a9a1524576075366811"
REFUSAL = b"Synthetic session-boundary rehearsal refused: invalid or unavailable fixture evidence.\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wire(value):
    return json.dumps(value,separators=(",",":")).encode()+b"\n"


def invoke(exe,*args,tz="UTC"):
    return subprocess.run(["dotnet",str(exe),*map(str,args)],capture_output=True,timeout=8,
                          env=os.environ|{"TZ":tz})


def cli(files=FILES,pins=PINS,tz="UTC"):
    return invoke(EXE,"rehearse",*(x for row in zip(files,pins,strict=True) for x in row),tz=tz)


def success(result):
    assert (result.returncode,result.stderr)==(0,b""),result
    return result.stdout


def refused(result):
    assert (result.returncode,result.stdout,result.stderr)==(1,b"",REFUSAL),result


def fixture(work,name,*,quotes=None,actions=None,clock=None,reduction=None,plan=None,plan_raw=None):
    d=work/name
    d.mkdir(mode=0o700)
    q=RAW[1] if quotes is None else quotes if isinstance(quotes,bytes) else b"".join(map(wire,quotes))
    m=json.loads(RAW[2])
    m["quoteSha256"]=sha(q)
    if actions is not None:
        m["actions"]=actions
    c=json.loads(RAW[3])|dict(quoteSha256=sha(q))|(clock or {})
    m,c=wire(m),wire(c)
    p=json.loads(RAW[0])|dict(quoteSha256=sha(q),managementSha256=sha(m),calendarSha256=sha(c))|(plan or {})
    if reduction:
        p["reduction"]|=reduction
    t=(wire(p) if plan_raw is None else plan_raw(wire(p)),q,m,c)
    paths=tuple(d/n for n in NAMES)
    for path,value in zip(paths,t,strict=True):
        path.write_bytes(value)
    return paths,tuple(map(sha,t))


def row(a,event_id):
    return next(r for r in a["rows"] if r.get("id")==event_id)


def qrow(a,line):
    return next(r for r in a["rows"] if r["kind"]=="quote" and r["quoteLine"]==line)


def pair(paths,pins):
    return arms(json.loads(success(cli(paths,pins))))


def arms(result):
    a,b=result["closeAttempt"],result["holdResidual"]
    assert a["cutoff"]==b["cutoff"]
    assert (a["policy"],b["policy"])==("closeAttempt","holdResidual")
    assert all(r.get("result") is None for r in b["rows"] if r["kind"].startswith("sealed"))
    assert all(not result[x] for x in ("realCalendarVerified","afterHoursOrOvernightCoverageVerified",
                                      "realFlatnessVerified","shutdownSafetyVerified","tradingAuthority"))
    return a,b


def action(line,kind,id_,order,*,side=None,units=None):
    v=dict(line=line,type=kind,id=id_,orderId=order)
    if side is not None:
        v["side"]=side
    if units is not None:
        v["units"]=units
    return v


def independent_native(work,name,quotes,actions,cut=None):
    q=quotes.read_bytes()
    scenario=work/(name+" scenario.json")
    scenario.write_bytes(wire(dict(schemaVersion=1,quoteSha256=sha(q),actions=actions)))
    if cut is None:
        data=success(invoke(REPLAY,"paper",quotes,"--scenario",scenario,"--max-quote-age-ms",250))
    else:
        policy=work/(name+" policy.json")
        policy.write_bytes(wire(dict(schemaVersion=1,quoteSha256=sha(q),scenarioSha256=sha(scenario.read_bytes()),
                                     maxPotentialUnits=8)))
        data=success(invoke(REPLAY,"drain-rehearsal",quotes,"--scenario",scenario,"--policy",policy,
                            "--after-actions",cut,"--max-quote-age-ms",250))
    return [json.loads(line) for line in data.splitlines()]


def native_effects(ours,ordinary):
    expect=[r for r in ordinary if r["kind"]=="riskAction"]
    got=[r["result"] for r in ours["rows"] if r.get("result") is not None]
    keys=("index","type","id","orderId","outcome","reason")
    assert len(got)==len(expect)
    for a,b in zip(got,expect,strict=True):
        assert {k:a[k] for k in keys}=={k:b[k] for k in keys},(a,b)
        assert (a["quoteLine"],a["after"]["heldUnits"],a["after"]["contingentBuyUnits"])==(
            b["line"],b["heldUnits"],b["contingentBuyUnits"])
        assert (a["after"]["working"] or {}).get("orderId")==b["workingOrderId"]
    finish=next(r for r in ordinary if r["kind"]=="drainComplete")
    assert ours["final"]["heldUnits"]==finish["heldUnits"]
    assert (ours["final"]["working"] or {}).get("orderId")==finish["workingOrderId"]


def spy(work):
    d=work/"separate private native-call observer"
    d.mkdir(mode=0o700)
    for name in (EXE.name,"Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(EXE.parent/name,d/name)
    (d/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
                                  "<auditSources><clear /></auditSources></configuration>\n")
    (d/"TraceSession.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.PaperSessionBoundaryEvidence"><HintPath>Egm.PaperSessionBoundaryEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>\n')
    (d/"Program.cs").write_text("""
using System;
using System.IO;
using System.Linq;
using System.Reflection;
var method = Assembly.Load("Egm.PaperSessionBoundaryEvidence")
    .GetType("Egm.PaperSessionBoundaryEvidence.SessionBoundary")!
    .GetMethod("WriteCaptured", BindingFlags.NonPublic | BindingFlags.Static)!;
try
{
    method.Invoke(null, new object[] {args.Take(4).Select(File.ReadAllBytes).ToArray(), args.Skip(4).ToArray(),
        Console.OpenStandardOutput(), (Action<string,string,string>)((arm,phase,id) =>
            Console.Error.WriteLine(arm+":"+phase+":"+id))});
    return 0;
}
catch (TargetInvocationException)
{
    Console.Error.WriteLine("refused");
    return 1;
}
""")
    result=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config",
                           "-p:NuGetAudit=false","-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],
                          cwd=d,capture_output=True,timeout=40)
    assert result.returncode==0,result
    dist=d/"bin/Release/net10.0"
    for name in ("Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(d/name,dist/name)
    return dist/"TraceSession.dll"


def main(work):
    assert tuple(map(sha,RAW))==PINS
    assert REPLAY.parent!=EXE.parent and REPLAY.stat().st_size<2_097_152
    for n in (REPLAY.name,"Egm.Snapshot.dll"):
        assert (EXE.parent/n).read_bytes()==(REPLAY.parent/n).read_bytes()
    raw=success(cli())
    assert sha(raw)==GOLDEN and success(cli(tz="America/New_York"))==raw
    close,hold=arms(json.loads(raw))
    assert close["cutoff"]["observed"]==dict(kind="pulse",physicalQuoteLine=3,tick=TRIGGER,pulseId="entry-cutoff-pulse")
    assert row(close,"one-tick-before-entry-cutoff")["transition"] is None
    assert close["cutoff"]["before"]["working"]["outstanding"]==1
    assert close["cutoff"]["after"]["working"]["cancelPending"]
    assert close["cutoff"]["after"]["heldUnits"]==4
    assert row(close,"confirm-old")["result"]["order"]["canceled"]==1
    assert row(close,"later-new-buy")["result"]["reason"]=="entriesDraining"
    offer=row(close,"session-close-offer")
    assert offer["result"]["outcome"]=="accepted" and offer["result"]["fill"] is None
    assert (offer["after"]["heldUnits"],offer["after"]["working"]["outstanding"])==(4,4)
    assert row(close,"same-physical-cut")["withheld"]=="notLaterThanCloseOffer"
    assert row(close,"source-tied-to-submission")["withheld"]=="sourceNotAfterCloseOffer"
    assert qrow(close,8)["quoteResult"]=="ready"
    assert row(close,"bound-later-fill")["result"]["fill"]==dict(id="bound-later-fill",orderId="S",side="sell",units=4,price=96)
    assert qrow(close,10)["quoteResult"]=="ready" and row(close,"after-session-end")["withheld"]=="atOrAfterSessionEnd"
    assert close["sessionEnd"]["observed"]["tick"]==FINAL_FILL+1
    assert close["sessionEnd"]["beforeActions"]["heldUnits"]==0 and hold["sessionEnd"]["beforeActions"]["heldUnits"]==4
    assert close["final"]["heldUnits"]==0 and close["final"]["working"] is None and hold["final"]["heldUnits"]==4
    assert hold["finalDisposition"]=="positionRemainsInFixture" and close["finalDisposition"]=="noModeledPositionOrWorkingLeaves"

    plan,actions,calendar=(json.loads(RAW[i]) for i in (0,2,3))
    actions=actions["actions"]
    quotes=[json.loads(line) for line in RAW[1].splitlines()]
    legacy=independent_native(work,"ordinary counterfactual",FILES[1],actions)
    control=next(r for r in legacy if r.get("id")=="later-new-buy")
    assert (control["outcome"],control["position"],control["order"]["outstanding"])==("accepted",4,2)
    native_effects(hold,independent_native(work,"drain then hold",FILES[1],actions,3))
    extra=[action(7,"submit","session-close-offer","S",side="sell",units=4),
           action(9,"fill","bound-later-fill","S",units=4)]
    native_effects(close,independent_native(work,"drain then scripted close",FILES[1],actions+extra,3))
    native_closed=independent_native(work,"paper pricing control",FILES[1],actions+extra)
    assert next(r["fill"] for r in native_closed if r.get("id")=="bound-later-fill")==row(close,"bound-later-fill")["result"]["fill"]

    # Equality and one tick each side are controlled by physical receipt, not source,
    # data readiness, a holding clock, or an action-index lookup.
    flat=[actions[0],actions[3],actions[4],actions[5]]
    actual=independent_native(work,"unarmed ordinary",FILES[1],flat)
    x=next(r for r in actual if r.get("id")=="later-new-buy")
    assert (x["outcome"],x["position"],x["order"]["outstanding"])==("accepted",0,2)
    buy_tick=BASE+41_000_000
    for offset in (-1,0,1):
        a,_=pair(*fixture(work,f"entry fence {offset}",actions=flat,
                    clock=dict(entryCutoffTick=buy_tick+offset,pulses=[])))
        x=row(a,"later-new-buy")
        assert x["result"]["outcome"]==("accepted" if offset==1 else "rejected")
        assert x["after"]["heldUnits"]==0
        assert a["cutoff"]["observed"]["physicalQuoteLine"]==(6 if offset==1 else 5)
        if offset==0:
            assert a["cutoff"]["observed"]["tick"]==buy_tick and qrow(a,5)["transition"]=="entryCutoff"
            assert x["result"]["reason"]=="entriesDraining" and a["cutoff"]["before"]["working"]["outstanding"]==5
        if offset==1:
            assert qrow(a,6)["quoteResult"]=="marketHalted"
            assert a["cutoff"]["before"]["working"]["orderId"]=="X"
    a,_=pair(*fixture(work,"flat and empty before first observation",actions=[actions[5]]))
    assert a["cutoff"]["before"]["heldUnits"]==0 and a["cutoff"]["before"]["working"] is None
    assert row(a,"later-new-buy")["result"]["reason"]=="entriesDraining"
    a,_=pair(*fixture(work,"pre-open despite native Ready",clock=dict(openTick=BASE+10_000_001)))
    assert row(a,"initial")["withheld"]=="beforeSessionOpen"
    assert qrow(a,1)["quoteResult"]=="ready" and qrow(a,1)["beforeActions"]["entryControl"]=="open"
    later=[action(2,"submit","in-session","B",side="buy",units=5)]
    a,_=pair(*fixture(work,"pre-open does not latch",clock=dict(openTick=BASE+10_000_001),actions=later))
    assert row(a,"in-session")["result"]["outcome"]=="accepted"
    a,_=pair(*fixture(work,"receipt in session but source before open",clock=dict(openTick=BASE+9_500_001)))
    assert qrow(a,1)["sourceTick"]<BASE+9_500_001<qrow(a,1)["receiptTick"]
    assert row(a,"initial")["withheld"]=="beforeSessionOpen"

    for offset in (-1,0,1):
        a,b=pair(*fixture(work,f"end fence {offset}",clock=dict(sessionEndTick=FINAL_FILL+offset,pulses=calendar["pulses"][:2])))
        c=row(a,"bound-later-fill")
        assert (c["result"] is not None)==(offset==1)
        assert a["final"]["heldUnits"]==(0 if offset==1 else 4)
        if offset<=0:
            assert c["withheld"]=="atOrAfterSessionEnd" and qrow(a,9)["quoteResult"]=="ready"
            assert qrow(a,9)["sourceTick"]<FINAL_FILL+offset<=qrow(a,9)["receiptTick"]
            assert a["sessionEnd"]["beforeActions"]["working"]["outstanding"]==4
        assert b["final"]["heldUnits"]==4
    a,_=pair(*fixture(work,"offer at exact end",clock=dict(sessionEndTick=BASE+42_000_000,pulses=calendar["pulses"][:2])))
    assert row(a,"session-close-offer")["withheld"]=="atOrAfterSessionEnd" and a["final"]["working"] is None
    a,_=pair(*fixture(work,"partial close retains leaves after end",
                reduction=dict(callbacks=[dict(quoteLine=9,id="partial",units=1),dict(quoteLine=10,id="late",units=3)])))
    assert row(a,"partial")["result"]["fill"]["units"]==1 and row(a,"late")["result"] is None
    assert (a["final"]["heldUnits"],a["final"]["working"]["outstanding"])==(3,3)
    assert a["finalDisposition"]=="workingLeavesRemainInFixture"
    a,_=pair(*fixture(work,"no callback leaves working offer",reduction=dict(callbacks=[])))
    assert a["final"]["heldUnits"]==4 and a["final"]["working"]["outstanding"]==4

    closing_all=pair(*fixture(work,"pending entry fill limited to session",
                     actions=actions[:2]+[action(4,"fill","during-cancel","B",units=1),
                                         action(9,"fill","end-cross-buy","B",units=1),
                                         action(10,"confirmCancel","settle-nonprice","B")],
                     clock=dict(sessionEndTick=FINAL_FILL,pulses=calendar["pulses"][:2])))
    for a in closing_all:
        assert row(a,"during-cancel")["result"]["fill"]["units"]==1
        assert row(a,"during-cancel")["after"]["working"]["cancelPending"]
        assert row(a,"end-cross-buy")["withheld"]=="atOrAfterSessionEnd"
        assert a["sessionEnd"]["beforeActions"]["working"]["outstanding"]==1
        cancel=row(a,"settle-nonprice")
        assert cancel["result"]["outcome"]=="accepted" and cancel["result"]["fill"] is None
        assert a["final"]["heldUnits"]==4 and a["final"]["working"] is None
    a,_=pair(*fixture(work,"same row cancel cannot enable offer",
                     reduction=dict(quoteLine=5)))
    assert row(a,"session-close-offer")["withheld"]=="workingSlotNotClear" and row(a,"confirm-old")["result"]["outcome"]=="accepted"
    a,_=pair(*fixture(work,"nonready sealed offer",reduction=dict(quoteLine=6)))
    assert row(a,"session-close-offer")["withheld"]=="quoteNotReady" and a["final"]["heldUnits"]==4
    for offset in (0,1):
        later=deepcopy(quotes)
        later[6]["receivedAtUtc"]="2026-01-05T14:30:04.410000"+str(offset)+"Z"
        later[7].update(eventAtUtc="2026-01-05T14:30:04.4100000Z",receivedAtUtc="2026-01-05T14:30:04.44Z")
        later[8].update(eventAtUtc="2026-01-05T14:30:04.45Z",receivedAtUtc="2026-01-05T14:30:04.48Z")
        later[9].update(eventAtUtc="2026-01-05T14:30:04.50Z",receivedAtUtc="2026-01-05T14:30:04.54Z")
        a,_=pair(*fixture(work,f"native close quote max age plus {offset}",quotes=later,
                         clock=dict(sessionEndTick=BASE+45_000_000,pulses=calendar["pulses"][:2])))
        assert qrow(a,7)["receiptTick"]-qrow(a,7)["sourceTick"]==2_500_000+offset
        assert qrow(a,7)["quoteResult"]==("staleQuote" if offset else "ready")
        assert (row(a,"session-close-offer")["result"] is None)==bool(offset)
    a,_=pair(*fixture(work,"mismatched size never resized",reduction=dict(units=5)))
    assert row(a,"session-close-offer")["withheld"]=="holdingDoesNotMatchSealedReduction"
    a,_=pair(*fixture(work,"still working existing sell instead",
                actions=[action(1,"submit","buy","B",side="buy",units=4),
                         action(2,"fill","take","B",units=4),
                         action(3,"submit","existing-exit","T",side="sell",units=3),
                         action(8,"fill","ordinary-exit-fill","T",units=1),
                         action(10,"requestCancel","late-ordinary-request","T")]))
    assert a["cutoff"]["nativeDisposition"]=="workingSellUntouched"
    assert row(a,"session-close-offer")["withheld"]=="workingSlotNotClear"
    assert row(a,"ordinary-exit-fill")["result"]["fill"]["units"]==1
    assert a["final"]["working"]["outstanding"]==2 and a["final"]["working"]["cancelPending"]
    sell_cancel=[action(1,"submit","buy","B",side="buy",units=4),
                 action(2,"fill","take","B",units=4),
                 action(3,"submit","working-exit","T",side="sell",units=3),
                 action(4,"requestCancel","ask-sell-cancel","T"),
                 action(5,"confirmCancel","accept-sell-cancel","T")]
    source_tied=deepcopy(quotes)
    source_tied[5]["eventAtUtc"]="2026-01-05T14:30:04.095Z"
    source_tied[6]["eventAtUtc"]="2026-01-05T14:30:04.1000000Z"
    a,_=pair(*fixture(work,"source equal to released sell slot",
                quotes=source_tied,actions=sell_cancel))
    assert row(a,"accept-sell-cancel")["result"]["outcome"]=="accepted"
    assert qrow(a,7)["quoteResult"]=="ready"
    assert row(a,"session-close-offer")["withheld"]=="notAfterNativeSlotRelease"
    assert a["final"]["heldUnits"]==4 and a["final"]["working"] is None

    a,b=pair(*fixture(work,"EOF before any cutoff witness",quotes=quotes[:3],actions=actions[:3],
                     reduction=dict(quoteLine=3,callbacks=[]),clock=dict(pulses=[])))
    assert a["cutoff"] is a["sessionEnd"] is None and b["final"]["entryControl"]=="open"
    no_cut=quotes[:3]+[quotes[5]]
    a,_=pair(*fixture(work,"first observed end is a halted quote",quotes=no_cut,actions=actions[:3],
                     reduction=dict(quoteLine=4,callbacks=[]),
                     clock=dict(entryCutoffTick=TRIGGER,sessionEndTick=TRIGGER+1,pulses=[])))
    assert a["cutoff"]["observed"]==a["sessionEnd"]["observed"]
    assert qrow(a,4)["quoteResult"]!="ready" and qrow(a,4)["transition"]=="entryCutoffAndSessionEnd"
    assert row(a,"session-close-offer")["withheld"]=="atOrAfterSessionEnd"

    repeated=deepcopy(quotes)
    repeated[7].update(eventAtUtc=repeated[6]["eventAtUtc"],receivedAtUtc=repeated[6]["receivedAtUtc"])
    a,_=pair(*fixture(work,"same-receipt distinct physical quote",
        quotes=repeated,reduction=dict(callbacks=[dict(quoteLine=8,id="cb",units=4),dict(quoteLine=9,id="cb",units=4)])))
    assert qrow(a,7)["receiptTick"]==qrow(a,8)["receiptTick"]
    assert row(a,"cb")["withheld"]=="notLaterThanCloseOffer"
    assert [r["withheld"] for r in a["rows"] if r.get("id")=="cb"]==["notLaterThanCloseOffer","duplicateCloseCallback"]
    assert a["final"]["working"]["outstanding"]==4
    a,_=pair(*fixture(work,"same attested clock pulse never relatches",
                     clock=dict(pulses=calendar["pulses"][:2]+[calendar["pulses"][1]]+calendar["pulses"][2:])))
    clock_rows=[r for r in a["rows"] if r.get("id")=="entry-cutoff-pulse"]
    assert [(r["duplicate"],r["transition"]) for r in clock_rows]==[(False,"entryCutoff"),(True,None)]

    reflected=spy(work)
    traced=invoke(reflected,*FILES,*PINS)
    assert traced.returncode==0 and traced.stdout==raw
    mgmt=[x["id"] for x in actions]
    oracle=[]
    for arm,exit_ in (("closeAttempt",True),("holdResidual",False)):
        oracle += [f"{arm}:management:{x}" for x in mgmt[:3]]
        oracle += [f"{arm}:drain:entry-cutoff-pulse"]
        oracle += [f"{arm}:management:{x}" for x in mgmt[3:]]
        if exit_:
            oracle.extend([f"{arm}:closeSubmit:session-close-offer",f"{arm}:closeCallback:bound-later-fill"])
    assert traced.stderr.decode().splitlines()==oracle

    negatives=[
        fixture(work,"bad cutoff order",clock=dict(openTick=TRIGGER)),
        fixture(work,"foreign date",clock=dict(dateUtc="2026-01-06")),
        fixture(work,"foreign session",clock=dict(sessionId="OTHER")),
        fixture(work,"invalid late quote",quotes=RAW[1]+b"{oops}\n"),
        fixture(work,"different late quote symbol",quotes=quotes[:-1]+[quotes[-1]|dict(instrument="DEMOX")]),
        fixture(work,"past EOF management",actions=actions+[action(11,"requestCancel","bad","B")]),
        fixture(work,"contradictory late action",actions=actions+[action(10,"submit","initial","B",side="buy",units=3)]),
        fixture(work,"reserved generated order identity",actions=actions+[action(10,"requestCancel","bad","S")]),
        fixture(work,"lying late pulse position",clock=dict(pulses=calendar["pulses"]+[dict(id="bad",afterQuoteLine=10,tick=FINAL_FILL+5)])),
        fixture(work,"unsealed clock tie",clock=dict(pulses=calendar["pulses"]+[dict(id="bad",afterQuoteLine=10,tick=BASE+43_300_000)])),
        fixture(work,"contradictory late callback",reduction=dict(callbacks=plan["reduction"]["callbacks"]+[dict(quoteLine=10,id="bound-later-fill",units=1)])),
        fixture(work,"bad callback alias",reduction=dict(callbacks=[dict(quoteLine=10,id="confirm-old",units=1)])),
        fixture(work,"duplicate plan key",plan_raw=lambda b:b.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1')),
        fixture(work,"extra plan authority",plan=dict(forcedClose=True)),
    ]
    for paths,pins in negatives:
        refused(cli(paths,pins))
        no_effect=invoke(reflected,*paths,*pins)
        assert (no_effect.returncode,no_effect.stdout,no_effect.stderr)==(1,b"",b"refused\n"),no_effect
    refused(cli(FILES,(PINS[0],PINS[2],PINS[1],PINS[3])))
    refused(cli(FILES,PINS[:3]+("0"*64,)))
    fifo=work/"fifo"
    os.mkfifo(fifo)
    refused(cli(FILES[:3]+(fifo,),PINS))
    symlink=work/"link"
    symlink.symlink_to(FILES[3])
    refused(cli(FILES[:3]+(symlink,),PINS))
    REPORT.write_bytes(raw)
    print("PASS: actual paired native cutoff, close versus hold, session clock bounds and existing exposure")


with tempfile.TemporaryDirectory(prefix="native-paper-session-boundary-") as temp:
    main(Path(temp))
