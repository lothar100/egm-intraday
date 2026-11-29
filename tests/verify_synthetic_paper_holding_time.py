#!/usr/bin/env python3
"""Actual native effects plus independent physical/clock-cut checks for the closed holding episode."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

TIME, REPLAY = (Path(arg).resolve() for arg in sys.argv[1:3])
REPORT = Path(sys.argv[3])
ROOT = Path(__file__).resolve().parents[1]
NAMES = ("plan-v1.json", "quotes-v1.jsonl", "management-v1.json", "clock-v1.json")
FILES = tuple(ROOT/"fixtures"/f"synthetic-paper-holding-time-{name}" for name in NAMES)
PINS = ("3072674c061fe58992fb790d93d0db46cc11f4eda48ef74ebc10b39f6d97ea28",
        "f7d6a127c632eb2e1da5b707a2bf5bd33adf6d5a642bd258912ce1ee454197f3",
        "8b770a1e8cba149e2366487515459bbae13af86acfec1acc0381d1a671c4796d",
        "3383f953a993363fcac02f85a0479e16df6f0988d69d3d781c7405149703789e")
CLOCK_BASE = (14 * 3600 + 30 * 60) * 10_000_000
DUE, CANCEL, SUBMIT = (CLOCK_BASE+x for x in (40_000_000,41_000_000,42_000_000))
GOLDEN = "880645da2a24e4dfa718696fefc4c86b54e323446d07058e57c4bfbeaeea6bc4"
REFUSAL = b"Synthetic time-stop rehearsal refused: invalid or unavailable fixture evidence.\n"
PLAN, TAPE, MANAGEMENT, CLOCK = (p.read_bytes() for p in FILES)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(value):
    return json.dumps(value, separators=(",",":")).encode() + b"\n"


def invoke(exe,*args,tz="UTC"):
    return subprocess.run(["dotnet",exe,*args],check=False,capture_output=True,timeout=8,
                          env=os.environ|{"TZ":tz})


def cli(files=FILES,pins=PINS,tz="UTC"):
    return invoke(TIME,"rehearse",*(str(x) for pair in zip(files,pins,strict=True) for x in pair),tz=tz)


def success(result):
    assert (result.returncode,result.stderr) == (0,b""),result
    return result.stdout


def refused(result):
    assert (result.returncode,result.stdout,result.stderr) == (1,b"",REFUSAL),result


def fixture(work,name, *, q=None, acts=None, pulses=None, edits=None, clock_edits=None, plan_raw=None):
    p=work/name
    p.mkdir(mode=0o700)
    qraw = TAPE if q is None else q if isinstance(q,bytes) else b"".join(map(wire,q))
    m=json.loads(MANAGEMENT)
    if acts is not None:
        m["actions"]=acts
    m["quoteSha256"]=sha(qraw)
    mraw=wire(m)
    c=json.loads(CLOCK)
    if pulses is not None:
        c["pulses"]=pulses
    c.update(quoteSha256=sha(qraw))
    c.update(clock_edits or {})
    craw=wire(c)
    plan=json.loads(PLAN)
    plan.update(quoteSha256=sha(qraw),managementSha256=sha(mraw),clockSha256=sha(craw))
    plan.update(edits or {})
    raw=(wire(plan) if plan_raw is None else plan_raw(wire(plan)),qraw,mraw,craw)
    paths=tuple(p/n for n in NAMES)
    for file,b in zip(paths,raw,strict=True):
        file.write_bytes(b)
    return paths,tuple(map(sha,raw))


def model(report):
    """Recover the observed trigger and first real acquisition from the report's native events."""
    assert report["clockBasis"]=="fixtureUtc100nsSinceMidnight"
    assert all(not report[k] for k in ("wallClockUsed","liquidityVerified","realFlatnessVerified","tradingAuthority"))
    first=None
    due=None
    trigger=None
    quotes={}
    last_observed=-1
    for row in report["rows"]:
        kind=row["kind"]
        if kind in ("quote","clock"):
            tick=row["receiptTick"] if kind=="quote" else row["tick"]
            assert tick>=last_observed
            last_observed=tick
            if kind=="quote":
                q=row["quoteLine"]
                assert q==len(quotes)+1
                quotes[q]=row
                cut=dict(kind="quote",tick=tick,physicalQuoteLine=q,pulseId=None)
            else:
                assert row["afterQuoteLine"]==len(quotes)
                cut=dict(kind="clock",tick=tick,physicalQuoteLine=len(quotes),pulseId=row["id"])
            should_start=due is not None and trigger is None and tick>=due and not row.get("duplicate")
            assert row["started"]==should_start
            if should_start:
                trigger=cut
            continue
        result=row["result"]
        if result and result["fill"] and result["fill"]["side"]=="buy" and first is None:
            f=result["fill"]
            q=result["quoteLine"]
            first=dict(quoteLine=q,fillId=f["id"],receiptTick=quotes[q]["receiptTick"],units=f["units"])
            due=first["receiptTick"]+report["holdingDurationTicks"]
    assert report["firstAcquisition"]==first and report["scheduledDueTick"]==due
    assert (report["firstStop"]["observed"] if report["firstStop"] else None)==trigger
    assert report["actualNativeDrainCalls"]==int(trigger is not None)
    assert sum(x["reducingSubmit"] is not None for x in quotes.values())==report["actualReducingSubmitCalls"]
    native=[row.get("reducingSubmit") if row["kind"]=="quote" else row.get("result") for row in report["rows"]]
    observed=[r for r in native if r is not None]
    assert [r["index"] for r in observed]==list(range(1,report["nativeActionCount"]+1))
    holding=0
    for r in observed:
        if f:=r["fill"]:
            holding += f["units"] if f["side"]=="buy" else -f["units"]
            assert holding>=0
            assert r["outcome"]=="accepted"
        assert r["after"]["heldUnits"]==holding
    assert report["end"]["state"]["heldUnits"]==holding
    return quotes


def run(paths, pins):
    report=json.loads(success(cli(paths,pins)))
    assert report["pins"]==dict(zip(("planSha256","quoteSha256","managementSha256","clockSha256"),pins))
    return report,model(report)


def spy(work):
    d=work/"separate native call observer"
    d.mkdir(mode=0o700)
    tested=d/"tested"
    tested.mkdir(mode=0o700)
    for name in (TIME.name,"Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(TIME.parent/name,tested/name)
    (d/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
                                  "<auditSources><clear /></auditSources></configuration>\n")
    (d/"TraceTime.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.PaperTimeStopEvidence"><HintPath>tested/Egm.PaperTimeStopEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>\n')
    (d/"Program.cs").write_text("""
using System;
using System.IO;
using System.Linq;
using System.Reflection;
var method = Assembly.Load("Egm.PaperTimeStopEvidence").GetType("Egm.PaperTimeStopEvidence.HoldingTimeStop")!
    .GetMethod("WriteCaptured", BindingFlags.NonPublic | BindingFlags.Static)!;
try
{
    method.Invoke(null, new object[] {args.Take(4).Select(File.ReadAllBytes).ToArray(), args.Skip(4).ToArray(),
        Console.OpenStandardOutput(), (Action<string,string>)((phase,id) => Console.Error.WriteLine(phase+":"+id))});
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
                          cwd=d,check=False,capture_output=True,timeout=40)
    assert result.returncode==0,result
    rel=d/"bin/Release/net10.0"
    for name in ("Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(tested/name,rel/name)
    return rel/"TraceTime.dll"


def main(work):
    assert tuple(sha(p.read_bytes()) for p in FILES)==PINS
    assert TIME.parent!=REPLAY.parent and REPLAY.stat().st_size<2_097_152
    for n in (REPLAY.name,"Egm.Snapshot.dll"):
        assert (TIME.parent/n).read_bytes()==(REPLAY.parent/n).read_bytes()
    raw=success(cli())
    assert sha(raw)==GOLDEN and success(cli(tz="America/New_York"))==raw
    report,q=run(FILES,PINS)
    phase=report["firstStop"]
    assert report["firstAcquisition"]==dict(quoteLine=2,fillId="first-acquisition",receiptTick=CLOCK_BASE+20_000_000,units=3)
    assert report["scheduledDueTick"]==DUE
    assert phase["observed"]==dict(kind="clock",tick=DUE,physicalQuoteLine=3,pulseId="exact-deadline")
    pulses=[r for r in report["rows"] if r["kind"]=="clock"]
    assert [(r["tick"],r["started"]) for r in pulses]==[(DUE-1,False),(DUE,True)]
    assert phase["before"]["heldUnits"]==4 and phase["before"]["contingentBuyUnits"]==1
    assert phase["after"]==phase["before"]|dict(entryControl="draining",
        working=phase["before"]["working"]|{"cancelPending":True})
    assert phase["disposition"]=="buyCancelRequested"
    assert q[4]["quoteResult"]=="ready" and q[4]["sourceTick"]==DUE
    assert q[4]["reducingOfferVeto"]=="sourceNotAfterObservedStop"
    assert q[5]["quoteResult"]=="ready" and q[5]["receiptTick"]==CANCEL
    assert q[5]["reducingOfferVeto"]=="workingOrderStillOpen" and q[5]["beforeOffer"]["working"]["cancelPending"]
    assert q[6]["quoteResult"]=="marketHalted" and q[6]["reducingOfferVeto"]=="quoteNotReady"
    acts={r["result"]["id"]:r["result"] for r in report["rows"] if r["kind"]=="authoredManagement"}
    assert acts["request-old"]["reason"]=="alreadyPending"
    assert acts["confirm-old"]["outcome"]=="accepted" and acts["confirm-old"]["order"]["canceled"]==1
    assert acts["confirm-old"]["fill"] is None
    assert acts["later-new-buy"]["reason"]=="entriesDraining"
    offer=q[7]["reducingSubmit"]
    assert offer["outcome"]=="accepted" and offer["type"]=="submit" and offer["fill"] is None
    assert (offer["side"],offer["units"],offer["after"]["heldUnits"],offer["after"]["working"]["outstanding"])==("sell",4,4,4)
    assert report["acceptedReducingIntent"]==dict(quoteLine=7,receiptTick=SUBMIT,units=4,orderId="S",actionId="timed-reducing-submit")
    cb=[r for r in report["rows"] if r["kind"]=="reducingCallback"]
    assert cb[0]["result"] is None and cb[0]["withheld"]=="sourceNotAfterReducingIntent"
    assert q[8]["quoteResult"]=="ready" and q[8]["sourceTick"]==SUBMIT
    assert cb[1]["result"]["fill"]==dict(id="post-submit-native-fill",orderId="S",side="sell",units=4,price=96)
    assert report["end"]==dict(state=dict(entryControl="draining",heldUnits=0,contingentBuyUnits=0,working=None),
                               disposition="syntheticHoldingClosed")

    # This is the genuine existing native command on the exact same management,
    # not another copy of the new dispatcher with its time rule disabled.
    policy=work/"ordinary policy"
    policy.write_bytes(wire(dict(schemaVersion=1,quoteSha256=PINS[1],scenarioSha256=PINS[2],maxPotentialUnits=8)))
    old=success(invoke(REPLAY,"risk-rehearsal",FILES[1],"--scenario",FILES[2],"--policy",policy,"--max-quote-age-ms","250"))
    assert sha(old)=="174fd715d87ebf9e99c0d9d9b21993d4ddc5710edc35953799a090b24061c5b7"
    stops=[json.loads(x) for x in old.splitlines()]
    baseline=next(x for x in stops if x.get("id")=="later-new-buy")
    assert baseline["outcome"]=="accepted" and baseline["potentialUnits"]==6 and stops[-1]["heldUnits"]==4
    qa=success(invoke(REPLAY,FILES[1],"--max-quote-age-ms","250"))
    assert sha(qa)=="fabfeefbcd9c8da276dd844a85fa98779ba1f43f7b182d90acd5505058155eec"

    clock=json.loads(CLOCK)["pulses"]
    actions=json.loads(MANAGEMENT)["actions"]
    quotes=[json.loads(r) for r in TAPE.splitlines()]
    not_yet,_=run(*fixture(work,"EOF before observed cutoff",q=quotes[:3],acts=actions[:3],pulses=clock[:1],
                            edits={"exitFillCallbacks":[]}))
    assert not_yet["firstStop"] is None and not_yet["scheduledDueTick"]==DUE
    assert not_yet["end"]["disposition"]=="holdingOpenBeforeObservedTimeStop"
    only_clock,_=run(*fixture(work,"valid overdue pulse after last observed quote",q=quotes[:3],acts=actions[:3],
                               pulses=clock,edits={"exitFillCallbacks":[]}))
    assert only_clock["firstStop"]==phase and only_clock["acceptedReducingIntent"] is None
    assert only_clock["end"]["disposition"]=="timeStopWithPendingBuy"
    late,late_q=run(*fixture(work,"no eligible clock pulse",pulses=clock[:1]))
    assert late["firstStop"]["observed"]==dict(kind="quote",tick=CLOCK_BASE+40_500_000,physicalQuoteLine=4,pulseId=None)
    assert late_q[4]["reducingOfferVeto"]=="notAfterObservedStopCut" and late["scheduledDueTick"]==DUE
    no_holding,_=run(*fixture(work,"no acquisition",acts=actions[:1]))
    assert no_holding["scheduledDueTick"] is no_holding["firstStop"] is None
    assert no_holding["end"]["disposition"]=="noAcquisition" and no_holding["end"]["state"]["contingentBuyUnits"]==5
    missing,_=run(*fixture(work,"not usable by EOF after halt",q=quotes[:6],edits={"exitFillCallbacks":[]}))
    assert missing["end"]["disposition"]=="timeStopWithRemainingHolding"
    assert missing["actualReducingSubmitCalls"]==0 and missing["end"]["state"]["heldUnits"]==4
    working,_=run(*fixture(work,"EOF with real sell still working",q=quotes[:8],
        edits={"exitFillCallbacks":json.loads(PLAN)["exitFillCallbacks"][:1]}))
    assert working["end"]["disposition"]=="timeStopWithWorkingReduction" and working["end"]["state"]["working"]["outstanding"]==4

    while_pending=deepcopy(actions)
    while_pending[2]["line"]=4
    added,pq=run(*fixture(work,"native buy fill while time-stop cancel pending",acts=while_pending))
    assert added["firstStop"]["after"]["heldUnits"]==3 and added["firstStop"]["after"]["contingentBuyUnits"]==2
    add_result=next(r["result"] for r in added["rows"] if r.get("result") and r["result"]["id"]=="additional-acquisition")
    assert add_result["after"]["working"]["cancelPending"] and add_result["after"]["working"]["outstanding"]==1
    assert add_result["after"]["heldUnits"]==4 and pq[7]["reducingSubmit"]["units"]==4
    while_pending[2]["units"]=2
    changed,wq=run(*fixture(work,"different native held quantity cannot resize",acts=while_pending))
    assert changed["end"]["state"]["heldUnits"]==5 and changed["actualReducingSubmitCalls"]==0
    assert wq[7]["reducingOfferVeto"]=="heldDiffersFromSealedReducingUnits"
    tied_release=deepcopy(quotes)
    tied_release[6]["eventAtUtc"]="2026-01-05T14:30:04.1000000Z"
    # Keep the previous non-Ready quote source from being a clock regression.
    tied_release[5]["eventAtUtc"]="2026-01-05T14:30:04.095Z"
    release,eq=run(*fixture(work,"observed later quote not sourced after buy cancellation",q=tied_release))
    assert eq[7]["quoteResult"]=="ready" and eq[7]["sourceTick"]==CANCEL
    assert eq[7]["reducingOfferVeto"]=="quoteNotAfterNativeBuyRelease"
    assert release["acceptedReducingIntent"]["quoteLine"]==8

    duplicated, _=run(*fixture(work,"exact duplicated pulse and denied callback cannot re-age",
          pulses=clock+[deepcopy(clock[-1])],
          edits={"exitFillCallbacks":[{"quoteLine":8,"id":"copy","units":4},{"quoteLine":9,"id":"copy","units":4}]}))
    assert [r["duplicate"] for r in duplicated["rows"] if r["kind"]=="clock"]==[False,False,True]
    assert [r["withheld"] for r in duplicated["rows"] if r["kind"]=="reducingCallback"]==[
        "sourceNotAfterReducingIntent","duplicateCallback"]
    assert duplicated["end"]["state"]["working"]["outstanding"]==4
    after_accept,_=run(*fixture(work,"actual accepted callback signal repeated",
        edits={"exitFillCallbacks":json.loads(PLAN)["exitFillCallbacks"]+[dict(quoteLine=9,id="post-submit-native-fill",units=4)]}))
    assert after_accept["nativeActionCount"]==report["nativeActionCount"]
    assert after_accept["rows"][-1]["withheld"]=="duplicateCallback"
    assert after_accept["end"]["state"]["heldUnits"]==0

    for i,spelling in enumerate(("04.4000000Z","04.4000001Z")):
        moved=deepcopy(quotes)
        moved[6].update(eventAtUtc="2026-01-05T14:30:04.1500000Z",receivedAtUtc="2026-01-05T14:30:"+spelling)
        moved[7].update(eventAtUtc="2026-01-05T14:30:04.40Z",receivedAtUtc="2026-01-05T14:30:04.44Z")
        moved[8].update(eventAtUtc="2026-01-05T14:30:04.45Z",receivedAtUtc="2026-01-05T14:30:04.48Z")
        observed,aq=run(*fixture(work,f"native exact age difference {i}",q=moved))
        assert aq[7]["receiptTick"]-aq[7]["sourceTick"]==2_500_000+i
        assert aq[7]["quoteResult"]==("ready" if i==0 else "staleQuote")
        assert observed["actualReducingSubmitCalls"]==(1 if i==0 else 0)

    bad_pulse=clock+[dict(id="late-position-lie",afterQuoteLine=9,tick=DUE+1)]
    late_conflict=deepcopy(actions)
    late_conflict.append(dict(line=9,type="submit",id="later-new-buy",orderId="X",side="buy",units=1))
    wrong_order=actions+[dict(line=9,type="requestCancel",id="bad",orderId="S")]
    expected_callbacks=json.loads(PLAN)["exitFillCallbacks"]
    failures=[
        fixture(work,"invalid late quote",q=TAPE+b"{bad}\n"),
        fixture(work,"bad late action anchor",acts=actions+[dict(line=10,type="requestCancel",id="bad",orderId="B")]),
        fixture(work,"bad late action collision",acts=late_conflict),
        fixture(work,"management may not touch reducer",acts=wrong_order),
        fixture(work,"pre-computed pulse after wrong anchor",pulses=bad_pulse),
        fixture(work,"future claimed same-tick clock position",pulses=clock+[dict(id="equal-quote",afterQuoteLine=4,tick=CLOCK_BASE+40_500_000)]),
        fixture(work,"altered duplicate pulse",pulses=clock+[clock[-1]|dict(tick=DUE+1)]),
        fixture(work,"late contradictory callback",edits={"exitFillCallbacks":expected_callbacks+[dict(quoteLine=9,id="equal-source",units=1)]}),
        fixture(work,"reserved callback ID",edits={"exitFillCallbacks":expected_callbacks+[dict(quoteLine=9,id="first-acquisition",units=1)]}),
        fixture(work,"overflow duration",edits={"holdingDurationTicks":2**63-1}),
        fixture(work,"zero duration",edits={"holdingDurationTicks":0}),
        fixture(work,"unknown plan field",edits={"extra":False}),
        fixture(work,"duplicate plan field",plan_raw=lambda b:b.replace(b'"maxQuoteAgeMs":250',b'"maxQuoteAgeMs":250,"maxQuoteAgeMs":250')),
    ]
    reflected=spy(work)
    valid_trace=invoke(reflected,*FILES,*PINS)
    assert valid_trace.returncode==0 and valid_trace.stdout==raw
    assert valid_trace.stderr.decode().splitlines()==[
        "authoredManagement:initial","authoredManagement:first-acquisition","authoredManagement:additional-acquisition",
        "drain:exact-deadline","authoredManagement:request-old","authoredManagement:confirm-old",
        "authoredManagement:later-new-buy","authoredManagement:request-X","authoredManagement:confirm-X",
        "reducingSubmit:timed-reducing-submit","reducingCallback:post-submit-native-fill"]
    for paths,pins in failures:
        refused(cli(paths,pins))
        probed=invoke(reflected,*paths,*pins)
        assert (probed.returncode,probed.stdout,probed.stderr)==(1,b"",b"refused\n"),probed

    refused(cli(FILES,PINS[:3]+("0"*64,)))
    refused(cli(FILES,(PINS[0],PINS[2],PINS[1],PINS[3])))
    fifo=work/"blocking special input"
    os.mkfifo(fifo)
    refused(cli(FILES[:3]+(fifo,),PINS))
    symlink=work/"symbolic clock"
    symlink.symlink_to(FILES[3])
    refused(cli(FILES[:3]+(symlink,),PINS))
    REPORT.write_bytes(raw)
    print("PASS: synthetic actual first-fill holding clock and native time-stop/cancel/reducing ordering, no re-aged result")


with tempfile.TemporaryDirectory(prefix="native-paper-holding-time-") as temp:
    main(Path(temp))
