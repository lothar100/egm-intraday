#!/usr/bin/env python3
"""Exercise the exact stage order, native cap, independent scoring and managed sell."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

ENTRY, REPLAY = (Path(arg).resolve() for arg in sys.argv[1:3])
REPORT = Path(sys.argv[3])
ROOT = Path(__file__).resolve().parents[1]
NAMES = ("plan-v1.json", "quotes-v1.jsonl", "cases-v1.json", "receipts-v1.json")
FILES = tuple(ROOT/"fixtures"/f"synthetic-paper-ordered-entry-{name}" for name in NAMES)
PINS = ("6371e93ab3f768f4855f144ac55618cde467d51f399d343305b8f6f243dd0712",
        "699b624740afd81daf3aff81f67de45ac46d3cb457c1c2769b4898ea04552cfb",
        "c36cfe5734651e3d3216e38ff3b55b32bdde00ca2bb3e7b8d47e3622a73eac00",
        "c05aeccb88dd835d12dced08778556fb619620a29286ec1c937a70c3193711b0")
PLAN, TAPE, CASES, RECEIPTS = (p.read_bytes() for p in FILES)
GOLDEN = "b28aa86ce313e8ec109e66d1a46e6251b7d1d4ef7efa751674c6a61b10c5e881"
REFUSAL = b"Synthetic ordered-advisory rehearsal refused: invalid or unavailable fixture evidence.\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wire(value):
    return json.dumps(value,separators=(",",":"),ensure_ascii=True).encode()


def invoke(exe,*args,tz="UTC"):
    return subprocess.run(["dotnet",exe,*args],check=False,capture_output=True,timeout=8,
                          env=os.environ|{"TZ":tz})


def cli(f=FILES,p=PINS,tz="UTC"):
    return invoke(ENTRY,"compare",*(str(x) for pair in zip(f,p,strict=True) for x in pair),tz=tz)


def success(r):
    assert (r.returncode,r.stderr)==(0,b""),r
    return r.stdout


def refused(r):
    assert (r.returncode,r.stdout,r.stderr)==(1,b"",REFUSAL),r


def material(work,name, *, q=None, cases=None, data=None, changed_plan=None, raw_plan=None):
    p=work/name
    p.mkdir(mode=0o700)
    tq=TAPE if q is None else q if isinstance(q,bytes) else b"".join(wire(x)+b"\n" for x in q)
    c=json.loads(CASES)
    c.update(quoteSha256=sha(tq))
    if cases is not None:
        c["cases"]=cases
    cb=wire(c)+b"\n"
    r=json.loads(RECEIPTS)
    r.update(caseSha256=sha(cb))
    if data is not None:
        r["receipts"]=data
    rb=wire(r)+b"\n"
    plan=json.loads(PLAN)
    plan.update(quoteSha256=sha(tq),caseSha256=sha(cb),receiptSha256=sha(rb))
    plan.update(changed_plan or {})
    pb=wire(plan)+b"\n"
    raw=(pb if raw_plan is None else raw_plan(pb),tq,cb,rb)
    paths=tuple(p/n for n in NAMES)
    for path,value in zip(paths,raw,strict=True):
        path.write_bytes(value)
    return paths,tuple(map(sha,raw))


def rows(raw):
    result=json.loads(raw)
    assert result["kind"]=="syntheticOrderedPaperAdvisory" and result["syntheticOnly"]
    assert all(result[k] is False for k in ("modelCalled","realCalibrationChecked","fillLikelihoodMeasured","actualPayoffEstimated","tradingAuthority"))
    return {row["id"]:(row["advisoryRequired"],row["rulesOnly"]) for row in result["cases"]}


def actual_spy(work):
    d=work/"separate ordered native observer"
    d.mkdir(mode=0o700)
    tested=d/"tested"
    tested.mkdir(mode=0o700)
    for name in (ENTRY.name,"Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(ENTRY.parent/name,tested/name)
    (d/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
                                  "<auditSources><clear /></auditSources></configuration>\n")
    (d/"TraceOrdered.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.PaperAdvisoryEntryEvidence"><HintPath>tested/Egm.PaperAdvisoryEntryEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>\n')
    (d/"Program.cs").write_text("""
using System;
using System.IO;
using System.Linq;
using System.Reflection;
var method = Assembly.Load("Egm.PaperAdvisoryEntryEvidence").GetType("Egm.PaperAdvisoryEntryEvidence.OrderedEntry")!
    .GetMethod("WriteCaptured", BindingFlags.NonPublic | BindingFlags.Static)!;
try
{
    method.Invoke(null, new object[] {args.Take(4).Select(File.ReadAllBytes).ToArray(), args.Skip(4).ToArray(),
        Console.OpenStandardOutput(), (Action<string,string>)((stage,id) => Console.Error.WriteLine(stage+":"+id))});
    return 0;
}
catch (TargetInvocationException)
{
    Console.Error.WriteLine("refused");
    return 1;
}
""")
    r=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config",
                      "-p:NuGetAudit=false","-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],
                     cwd=d,check=False,capture_output=True,timeout=40)
    assert r.returncode==0,r
    rel=d/"bin/Release/net10.0"
    for name in ("Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(tested/name,rel/name)
    return rel/"TraceOrdered.dll"


def contract_matrix(report):
    outcomes={
        "late-exact": ("lateReceipt",None,None,"workingPaperBuy"),
        "low": ("belowFixedUtilityHurdle",Fraction(3,4),None,"workingPaperBuy"),
        "equality": (None,Fraction(1),100,"workingPaperBuy"),
        "below-ppm": ("belowFixedUtilityHurdle",Fraction(999993,1000000),None,"workingPaperBuy"),
        "too-large": ("potentialUnitCap",Fraction(8,5),0,"nativeRejected"),
        "working": ("workingOrderExists",Fraction(8,5),None,"nativeRejected"),
        "age-edge": (None,Fraction(8,5),100,"workingPaperBuy"),
        "age-over": ("sourceAgeAtApplication",None,None,"withheldBeforeNative"),
        "drift-cancel": ("nativeDecisionStateChanged",None,None,"withheldBeforeNative"),
        "drift-rejected": ("nativeDecisionStateChanged",None,None,"withheldBeforeNative"),
        "exit-no-forecast": ("missingAtDeadline",None,None,"nativeRejected"),
        "bad-reply": ("invalidPayload",None,None,"workingPaperBuy"),
        "foreign-identity": ("identityMismatch",None,None,"workingPaperBuy"),
        "incompatible-profile": ("incompatibleCalibrationFixture",None,None,"workingPaperBuy"),
        "application-profile-expired": ("compatibilityExpiredAtApplication",None,None,"workingPaperBuy"),
        "halted": ("nativeQuoteNotReadyAtRequest",None,None,"withheldBeforeNative"),
    }
    assert set(report)==set(outcomes)
    raw_quotes=TAPE.splitlines()
    for name,(a,b) in report.items():
        reason,expected,cap,base_outcome=outcomes[name]
        assert (a["reason"],a["nativeCapPercent"],b["outcome"])==(reason,cap,base_outcome)
        assert a["context"]==b["context"] and a["beforeCandidate"]==b["beforeCandidate"]
        c=a["context"]
        assert c["caseId"]==name and c["quote"]["instrument"]=="DEMO"
        assert c["quote"]["rawSha256"]==sha(raw_quotes[c["quote"]["line"]-1])
        assert c["physicalPredecessor"]["line"]==c["quote"]["line"]-1
        assert c["physicalPredecessor"]["rawSha256"]==sha(raw_quotes[c["physicalPredecessor"]["line"]-1])
        assert a["inputSha256"]==b["inputSha256"]==sha(wire(c))
        assert b["receipt"] is b["score"] is None
        if a["score"] is None:
            assert expected is None
        else:
            score=a["score"]
            p=c["frozenPolicy"]
            dist=a["receipt"]["evidencePpm"]
            gross=sum(dist[k]*p[v] for k,v in zip(("targetFirst","stopFirst","timeout"),("targetGross","stopGross","timeoutGross")))
            net=gross-p["costIfFilled"]*1_000_000
            weighted=Fraction(net,1_000_000)*Fraction(p["fillWeightPpm"],1_000_000)
            assert (int(score["weightedGrossPpm"]),int(score["netIfFilledPpm"]))==(gross,net)
            assert Fraction(int(score["numerator"]),int(score["denominator"]))==weighted==expected
            assert score["passed"]==(weighted>=p["minimumUtility"])
        for path in (a,b):
            if path["candidate"] is not None:
                n=path["candidate"]
                assert n["action"]==c["candidate"] and n["fill"] is None
                out=n["unitCap"]
                assert path["nativeCapPercent"]==(None if out is None else 100 if out["passed"] else 0)
            else:
                assert path["nativeCapPercent"] is None
    late,compare=report["late-exact"]
    assert late["receipt"]["observerReceivedTick"]==late["context"]["deadlineTick"]
    assert late["candidate"] is None and late["terminal"]["reservedBuy"]==0
    assert compare["candidate"]["after"]["reservedBuy"]==4 and compare["candidate"]["after"]["held"]==0
    equality=report["equality"][0]
    assert equality["receipt"]["observerReceivedTick"]+1==equality["context"]["deadlineTick"]
    assert equality["candidate"]["after"]["workingOrder"]["outstanding"]==4
    assert report["too-large"][0]["candidate"]["unitCap"]==dict(heldBefore=0,reservedBuyBefore=0,cap=4,passed=False)
    assert report["working"][0]["candidate"]["unitCap"] is None
    assert report["working"][0]["candidate"]["after"]["workingOrder"]["orderId"]=="B"
    for name,ticks in (("age-edge",2_500_000),("age-over",2_500_001)):
        arm=report[name][0]
        assert arm["context"]["quote"]["nativeResult"]=="ready"
        assert arm["context"]["applicationTick"]-arm["context"]["quote"]["sourceTick"]==ticks
        assert arm["receipt"]["evidencePpm"] is not None
    dc=report["drift-cancel"][0]
    prior,now=dc["context"]["beforeRequest"],dc["beforeCandidate"]
    assert prior["held"]==now["held"] and prior["reservedBuy"]==now["reservedBuy"] and now["revision"]==prior["revision"]+1
    assert not prior["workingOrder"]["cancelPending"] and now["workingOrder"]["cancelPending"]
    dr=report["drift-rejected"][0]
    assert dr["intervening"][0]["reason"]=="unknownOrder"
    assert dr["beforeCandidate"]==dr["context"]["beforeRequest"]|{"revision":1}
    exp=report["application-profile-expired"][0]
    assert exp["compatibleAtApplication"] is False
    assert exp["receipt"]["evidenceStatus"]=="eligibleSyntheticEvidence"
    assert exp["context"]["applicationTick"]-exp["context"]["quote"]["receiptTick"]==101
    for arm in report["exit-no-forecast"]:
        a=arm["after"]
        assert [n["outcome"] for n in a]==["accepted","accepted"]
        assert a[0]["after"]["held"]==2 and a[0]["after"]["workingOrder"]["side"]=="sell"
        assert a[1]["fill"]==dict(id="reduce-fill",orderId="S",side="sell",units=2,price=106)
        assert arm["terminal"]["held"]==0 and arm["terminal"]["workingOrder"] is None


def main(work):
    assert tuple(sha(f.read_bytes()) for f in FILES)==PINS
    assert ENTRY.parent!=REPLAY.parent and REPLAY.stat().st_size<2_097_152
    for name in (REPLAY.name,"Egm.Snapshot.dll"):
        assert (ENTRY.parent/name).read_bytes()==(REPLAY.parent/name).read_bytes()
    assert not any("AdvisoryEntryEvidence" in p.name for p in REPLAY.parent.iterdir())
    raw=success(cli())
    assert sha(raw)==GOLDEN and raw==success(cli(tz="America/New_York"))
    report=rows(raw)
    contract_matrix(report)
    joint=success(invoke(REPLAY,"synthetic-joint-same-run-paper",ROOT/"fixtures/synthetic-quotes.jsonl",
        ROOT/"fixtures/synthetic-joint-paper-v1.json",ROOT/"fixtures/synthetic-joint-policy-v1.json",
        ROOT/"fixtures/synthetic-joint-receipts-v1.json"))
    assert sha(joint)=="3532c4a0d8a2b8002da309daa4c57be4547fe8d4aa87d095b719cda61bbaf3f8"
    old=json.loads(joint)
    assert not old["forecastInfluencedPaper"]
    assert old["candidates"][1]["forecast"]["abstainReason"]=="lateReceipt"
    assert old["candidates"][1]["paperRule"]["outcome"]=="accepted"

    traced=actual_spy(work)
    r=invoke(traced,*FILES,*PINS)
    assert r.returncode==0 and r.stdout==raw
    records=[line.split(":") for line in r.stderr.decode().splitlines()]
    substages=lambda name,arm:[fields[0] for fields in records if fields[1:3]==[name,arm]]
    for name in ("late-exact","bad-reply","foreign-identity","incompatible-profile","application-profile-expired","age-over"):
        assert substages(name,"advisoryRequired")==["validateReceipt"]
    for name in ("low","below-ppm"):
        assert substages(name,"advisoryRequired")==["validateReceipt","evaluatePayoff"]
    for name in ("equality","too-large","age-edge"):
        assert substages(name,"advisoryRequired")==["validateReceipt","evaluatePayoff","candidateNative"]
        assert substages(name,"rulesOnly")==["candidateNative"]
    assert substages("working","advisoryRequired")==["openingNative","validateReceipt","evaluatePayoff","candidateNative"]
    assert substages("drift-cancel","advisoryRequired")==["openingNative","interveningNative","validateReceipt"]
    assert substages("drift-rejected","advisoryRequired")==["interveningNative","validateReceipt"]
    assert substages("halted","advisoryRequired")==substages("halted","rulesOnly")==[]
    assert substages("exit-no-forecast","advisoryRequired")==[
        "openingNative","openingNative","validateReceipt","managementNative","managementNative"]

    reply=json.loads(RECEIPTS)["receipts"]
    cases=json.loads(CASES)["cases"]
    named={str(x["caseId"]):i for i,x in enumerate(reply)}
    future=deepcopy(reply)
    f=named["exit-no-forecast"]
    future[f].update(receivedOffset=61,rawPayload="arbitrary future body (not inspected)")
    visible=rows(success(cli(*material(work,"absent-versus-future",data=future))))
    assert visible==report  # whole visible cases, not only a null score
    altered=deepcopy(reply)
    i=named["equality"]
    p=json.loads(altered[i]["rawPayload"])
    altered[i]["rawPayload"]=wire(p|{"units":1,"maxPotentialUnits":100}).decode()
    injected=rows(success(cli(*material(work,"attempt to change submitted units",data=altered))))["equality"][0]
    assert injected["reason"]=="invalidPayload" and injected["candidate"] is None
    malformed=deepcopy(reply)
    malformed[i]["rawPayload"]=wire(p|{"distributionPpm":{"targetFirst":450000,"stopFirst":50000,"timeout":499999}}).decode()
    wrong_weight=rows(success(cli(*material(work,"non-normalized probability vector",data=malformed))))["equality"][0]
    assert wrong_weight["reason"]=="invalidDistribution" and wrong_weight["candidate"] is None
    premature=deepcopy(reply)
    premature[i]["receivedOffset"]=9
    output=rows(success(cli(*material(work,"predispatch reply",data=premature))))["equality"][0]
    assert output["reason"]=="receiptBeforeRequest" and output["nativeCapPercent"] is None

    moved=[json.loads(x) for x in TAPE.splitlines()]
    # q8 now arrives exactly at the q7 candidate's application cut with valid quote clocks.
    moved[7].update(eventAtUtc="2026-01-05T14:30:00.53Z",receivedAtUtc="2026-01-05T14:30:00.5500101Z")
    bad_case=deepcopy(cases)
    bad_case[-1]["after"].append(dict(line=7,type="submit",id="instead-buy",orderId="X",side="buy",units=1))
    duplicate_case=deepcopy(cases)
    duplicate_case[-1]["requestId"]=duplicate_case[0]["requestId"]
    altered_case=deepcopy(cases)
    altered_case[-1]["candidate"]["units"]=0
    outs=deepcopy(reply)
    outs[-1].update(receivedOffset=20,rawPayload=None)
    alias=deepcopy(reply)
    alias[-1]["caseId"]=alias[0]["caseId"]
    too_wide=deepcopy(cases)
    too_wide[-1]["requestOffset"]=1001
    fails=[
        material(work,"malformed physical suffix",q=TAPE+b"{bad}\n"),
        material(work,"prechecked equal-time successor",q=moved),
        material(work,"invalid after-management route",cases=bad_case),
        material(work,"duplicate request identity",cases=duplicate_case),
        material(work,"late bad candidate",cases=altered_case),
        material(work,"late bad captured role",data=outs),
        material(work,"late duplicate captured case",data=alias),
        material(work,"invalid fixture request bound",cases=too_wide),
        material(work,"invalid plan shape",changed_plan={"extra":0}),
        material(work,"duplicate plan identity",raw_plan=lambda b:b.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1')),
    ]
    for files, pins in fails:
        refused(cli(files,pins))
        probe=invoke(traced,*files,*pins)
        assert (probe.returncode,probe.stdout,probe.stderr)==(1,b"",b"refused\n"),probe
    refused(cli(FILES,PINS[:3]+("0"*64,)))
    fifo=work/"refuse special before raw read"
    os.mkfifo(fifo)
    refused(cli(FILES[:3]+(fifo,),PINS))
    link=work/"refuse symlink"
    link.symlink_to(FILES[3])
    refused(cli(FILES[:3]+(link,),PINS))
    REPORT.write_bytes(raw)
    print("PASS: exact native advice/payoff/risk order and independent managed exits, no real model or provider")


with tempfile.TemporaryDirectory(prefix="native-ordered-advisory-") as temp:
    main(Path(temp))
