"""True combined launcher, independently bound native proof, and actual GTK/Cairo callbacks."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_current_stream_advisory import EXPECTED, actual_bars
from verify_explorer_history import (
    REPLAY, PREVIEW, ROOT, assert_prefix, attach, await_draw, draw, fake, ready, seal, sha, start,
)

LAUNCHER = ROOT/"ops/omarchy_joint_paper.py"
FIX = ROOT/"fixtures"
Q = FIX/"synthetic-quotes.jsonl"
SCENARIO = FIX/"synthetic-joint-paper-v1.json"
POLICY = FIX/"synthetic-joint-policy-v1.json"
SAMPLE = FIX/"synthetic-joint-receipts-v1.json"
RUN = "5d4ada4faa64891fffa54e8caecb80ed29bb5f181f6e7c9778066a24ecba9204"
MODE = "--gtk-joint-paper"
HEADLESS = "--native-joint-paper-plan"
CUTS = (None,2,3,7,None)
REPORT = "3532c4a0d8a2b8002da309daa4c57be4547fe8d4aa87d095b719cda61bbaf3f8"
WIRE = "5c61047ae1141ad8280def9555ff251b95a6e42578ba7da2291caafd71159b31"
EXPECTED_SEMANTIC = "4de6c88819924642286e7b88baa5361c62431163392234d6d87f493949e8a0d7"


def compact(value):
    return json.dumps(value, separators=(",",":"), ensure_ascii=True).encode()


def tick(source):
    t=datetime.fromisoformat(source.replace("Z","+00:00"))
    return (t.toordinal()-1)*864000000000 + t.hour*36000000000 + t.minute*600000000 + t.second*10000000 + t.microsecond*10


def call(args, **kwargs):
    result=start(args,**kwargs)
    assert result.returncode==0,result
    return result


def extract(wire):
    result=[]
    while wire:
        n,=struct.unpack(">I",wire[:4])
        assert 0<n<=2048 and len(wire)>=4+n
        result.append(wire[:4+n]); wire=wire[4+n:]
    return result


def products(evidence, work):
    dll=evidence/REPLAY
    age=["--max-quote-age-ms","250"]
    stream,tape_doc,clock_doc,artifact=(
        call(["dotnet",dll,"snapshot-pipe",Q,"--scenario",SCENARIO,"--policy",POLICY,*age]),
        call(["dotnet",dll,"recorded-quote-receipt",Q,*age]),
        call(["dotnet",dll,"recorded-quote-clock",Q,*age]),
        call(["dotnet",dll,"synthetic-joint-same-run-paper",Q,SCENARIO,POLICY,SAMPLE]),
    )
    assert b"revision 4; risk SHA-256 66712625" in stream.stderr
    assert not any(item.stderr for item in (tape_doc,clock_doc,artifact))
    assert sha(stream.stdout)==WIRE and sha(artifact.stdout)==REPORT
    proof=[]
    for i,v in enumerate((stream,tape_doc,clock_doc,artifact)):
        path=work/f"verified-{i}.data"
        path.write_bytes(v.stdout); proof.append(path)
    frames=extract(stream.stdout)
    snap=[json.loads(x[4:]) for x in frames]
    assert len(frames)==5 and [f["snapshot"]["revision"] for f in snap]==list(range(5))
    assert all(f["snapshot"]["runId"]==RUN and sha(compact(f["snapshot"]))==f["snapshotSha256"] for f in snap)
    paper=json.loads(artifact.stdout)
    tape,clock=(json.loads(r.stdout,parse_float=Decimal) for r in (tape_doc,clock_doc))
    assert [r["result"] for r in tape["rows"][:7]]==[
        "snapshotRequired","ready","ready","duplicate","sequenceConflict","snapshotRequired","ready"]
    assert paper["final"]==snap[-1] and paper["forecastInfluencedPaper"] is False
    raw=Q.read_bytes().splitlines()
    selected=json.loads(SAMPLE.read_bytes())["cases"]
    for i,(cut,row,fixture) in enumerate(zip(CUTS[1:4],paper["candidates"],selected,strict=True)):
        assert row["prior"]==snap[i] and row["after"]==snap[i+1]
        assert row["after"]["snapshot"]["state"]["lastAction"]["line"]==cut
        exact=json.loads(raw[cut-1],parse_float=Decimal)
        expected_quote=dict(line=cut,sequence=exact["sequence"],source=exact["source"],instrument=exact["instrument"],
            kind=exact["kind"],marketStatus=exact["marketStatus"],result="ready",eventTick=tick(exact["eventAtUtc"]),
            receivedTick=tick(exact["receivedAtUtc"]),bidCents=int(exact["bid"]*100),askCents=int(exact["ask"]*100),
            lineSha256=sha(raw[cut-1]))
        input_=row["input"]
        assert input_["quote"]==expected_quote
        assert row["inputSha256"]==sha(compact(input_))==json.loads(fixture["capture"]["rawPayload"])["inputSha256"]
        assert input_["priorSnapshotSha256"]==snap[i]["snapshotSha256"]
        assert expected_quote["receivedTick"] < input_["inputCutoffTick"] < input_["requestTick"] < input_["deadlineTick"] <= (
            input_["applicationCutTick"]) < tick(json.loads(raw[cut])["receivedAtUtc"])
        assert clock["rows"][cut-1]["signedAgeTicks"]==expected_quote["receivedTick"]-expected_quote["eventTick"]
        rule=row["paperRule"]
        assert rule["filled"] is False and rule["heldAfter"]==0
    assert [f["snapshot"]["state"]["contingentBuyUnits"] for f in snap]==[0,0,4,4,4]
    assert [f["snapshot"]["state"]["heldUnits"] for f in snap]==[0]*5
    return proof,frames,tape,clock


def public(evidence,folder,tape,clock):
    manifest=sha((evidence/"demo-build.sha256").read_bytes())
    args=[sys.executable,LAUNCHER,evidence,manifest]
    env=dict(os.environ)
    for k in ("DISPLAY","WAYLAND_DISPLAY","WAYLAND_SOCKET"): env.pop(k,None)
    output=call(args,env=env,cwd=folder)
    assert not output.stderr and output.stdout.endswith(b"\n")
    original=[json.loads(row,parse_float=Decimal) for row in output.stdout.splitlines()]
    assert len(original)==9
    normal_hash=[]
    ordinary=[json.loads(line) for line in output.stdout.splitlines()]
    for j, (row,want) in enumerate(zip(original,
        [("initial",None),*[("update",i) for i in range(5)],("end",4),("armed",4),("end",4)], strict=True)):
        stage, rev=want
        assert row["stage"]==stage and row["plan"]["cursor"]["revision"]==rev
        plan=row["plan"]
        assert plan["selectedRunId"]==RUN and plan["controlsAvailable"] is False
        assert [w["role"] for w in plan["initialWindows"]]==["explorer","paper","detail","liveDisabled"]
        e,p,d,l=plan["initialWindows"]
        plot=e.get("recordedQuotes")
        cut=CUTS[rev] if stage=="update" else None
        if cut is None:
            assert plot is None and "recordedForecast" not in d and "recordedNativeRule" not in d
        else:
            segments=assert_prefix(plot,cut,tape,clock)
            assert segments=={2:[[2]],3:[[2,3]],7:[[2,3],[7]]}[cut]
            assert plot["maxPrice"]=={2:Decimal("100.02"),3:Decimal("100.03"),7:Decimal("100.05")}[cut]
            assert f"physical line {cut}" in e["body"] and f"quote line {cut}," in d["body"]
            assert d["recordedNativeRule"].get("percent")=={2:0,3:100,7:None}[cut]
            bars=d["recordedForecast"]["rows"]
            assert [x["barText"] for x in bars]=={2:["50%","50%","0%"],3:[],7:["33.3333%","33.3334%","33.3333%"]}[cut]
            if cut==3:
                assert d["recordedForecast"]["abstainReason"]=="lateReceipt"
            if cut==7:
                assert "Not evaluated" in d["body"] and "workingOrder" in d["body"]
        for item in (p,l):
            assert "recordedQuotes" not in item and "recordedForecast" not in item and "recordedNativeRule" not in item
        one=ordinary[j]
        one["value"].pop("readPending")
        normal_hash.append(compact(one))
    normalized=b"\n".join(normal_hash)+b"\n"
    assert sha(normalized)==EXPECTED_SEMANTIC
    bad=start([*args[:-1],"0"*64],env=env,cwd=folder)
    assert bad.returncode==1 and not bad.stdout and b"could not verify" in bad.stderr
    return args, normalized


def finish(p, gui, open_roles):
    for i in open_roles[:-1]: assert not gui.call(f"close {i}")
    assert gui.call(f"close {open_roles[-1]}")==["quit"]
    assert gui.line(time.monotonic()+12)=="timer-remove:23"
    assert p.wait(timeout=12)==0 and not p.stderr.read()


def direct(evidence, proofs, frames, work, compiler):
    preview=evidence/PREVIEW
    shown=fake(work/"joint-direct",compiler,"-DSTREAM_ADVISORY")
    with attach(preview,proofs,shown,mode=MODE) as (p,gui,first,_,_):
        ready(gui)
        assert draw(gui,0)==(0,0,[])
        actual_bars(gui,2,EXPECTED[0])
        first.write(frames[1])
        one=await_draw(gui,0,lambda w,v:"physical line 2" in w[0][4] and len(v[2])==2)
        actual_bars(gui,2,EXPECTED[1])
        assert one[2]==[(150.0,168.0),(150.0,12.0)]
        first.write(frames[2])
        two=await_draw(gui,0,lambda w,v:"physical line 3" in w[0][4] and len(v[2])==4)
        assert two[1]==4 and two[0]>one[0]
        actual_bars(gui,2,EXPECTED[2])  # The Cairo draw updated Detail too; no GTK timer.
        first.write(frames[3])
        assert not gui.call("close 2")
        until=time.monotonic()+12
        while not any(w[0] and "physical line 7" in w[4] for w in gui.dump().values()):
            assert time.monotonic()<until
            assert not gui.call("activate 1 Detail")
            time.sleep(.005)
        actual_bars(gui,4,EXPECTED[3])
        assert len(draw(gui,0)[2])==6
        first.write(frames[4])
        await_draw(gui,0,lambda w,v:"Replay complete" in w[0][4] and not v[2])
        actual_bars(gui,4,EXPECTED[4])
        first.close()
        await_draw(gui,0,lambda w,v:"endOfStream" in w[0][4] and not v[2])
        actual_bars(gui,4,EXPECTED[4])
        finish(p,gui,[0,1,3,4])

    # Active EOF, wrong frame digest/state, and reset-required epoch must
    # clear *both* views even if no timer tick occurs after the transition.
    for trigger,expected in ((None,"endOfStream"),(seal(frames[2],line=7),"No chart or prices bound"),
                             (seal(frames[2],epoch="joint-test-later"),"resetRequired")):
        with attach(preview,proofs,shown,mode=MODE) as (p,gui,first,_,_):
            ready(gui)
            first.write(frames[1])
            await_draw(gui,0,lambda w,v:len(v[2])==2)
            actual_bars(gui,2,EXPECTED[1])
            if trigger is None:
                first.close()
            else:
                first.write(trigger)
            await_draw(gui,0,lambda w,v:expected in w[0][4] and not v[2])
            actual_bars(gui,2,EXPECTED[4])
            finish(p,gui,[0,1,2,3])

    # An ABI missing either mode's widget support cannot initialize GTK.
    for defines, label in (((),"no-viewport"),("-DSTREAM_ADVISORY","no-cairo")):
        if not defines:
            env=fake(work/label,compiler)
        else:
            env=fake(work/label,compiler,defines,"-DNO_EXPLORER_STATUS")
        with attach(preview,proofs,env,mode=MODE) as (p,_,_,_,_):
            stdout,stderr=p.communicate(timeout=12)
            assert p.returncode==3 and not stdout and b"no display initialized" in stderr, (stdout,stderr)


def invalid(evidence,proofs,work,compiler):
    env=fake(work/"joint-before-init",compiler,"-DSTREAM_ADVISORY")
    replay=evidence/REPLAY
    old_tape=FIX/"synthetic-same-run-paper-v1.json"
    old_policy=FIX/"synthetic-same-run-policy-v1.json"
    old_receipts=FIX/"synthetic-same-run-receipts-v1.json"
    oldreport=work/"old-advisory"
    oldwire=work/"old-advisory-wire"
    oldreport.write_bytes(call(["dotnet",replay,"synthetic-same-run-paper",Q,old_tape,old_policy,old_receipts,"recorded"]).stdout)
    oldwire.write_bytes(call(["dotnet",replay,"snapshot-pipe",Q,"--scenario",old_tape,"--policy",old_policy,
                              "--max-quote-age-ms","250"]).stdout)
    assert sha(oldreport.read_bytes())=="31251cfbc37b20ac2bd8b380b16427a8f5fc246eec4169540d4065e18a7a8619"
    assert sha(oldwire.read_bytes())=="0a2b77bb1b03e5097d1aecd4df2afe53be953cbfa2871424ead95572388c43a5"
    blocked=work/"fixture-fifo"
    os.mkfifo(blocked)
    linked=work/"fixture-link"
    linked.symlink_to(Q)
    for argv in ([blocked,SCENARIO,POLICY,SAMPLE],[linked,SCENARIO,POLICY,SAMPLE],[Q,old_tape,old_policy,old_receipts]):
        negative=start(["dotnet",replay,"synthetic-joint-same-run-paper",*argv])
        assert negative.returncode==1 and not negative.stdout and b"could not be verified" in negative.stderr
    for i, wrong in ((0,oldwire),(3,oldreport),(1,proofs[2]),(2,proofs[1])):
        altered=list(proofs)
        altered[i]=wrong
        with attach(evidence/PREVIEW,altered,env,mode=MODE) as (p,_,_,_,_):
            out,err=p.communicate(timeout=12)
            assert p.returncode==1 and not out and b"could not be verified" in err,(out,err)
    bad=work/"modified-proof"
    body=json.loads(proofs[3].read_bytes())
    body["candidates"][0]["input"]["quote"]["lineSha256"]="a"*64
    bad.write_bytes(compact(body)+b"\n")
    with attach(evidence/PREVIEW,[*proofs[:3],bad],env,mode=HEADLESS) as (p,_,_,_,_):
        out,err=p.communicate(timeout=12)
        assert p.returncode==1 and not out and b"could not be verified" in err


def paced(args,work,compiler):
    env=fake(work/"joint-paced",compiler,"-DSTREAM_ADVISORY","-DPACED_EXPLORER","-DJOINT_OPERATOR")
    trace=work/"joint GTK observed both windows"
    env["EGM_EXPLORER_TEST_TRACE"]=str(trace)
    result=call([*args,"--gtk"],env=env,cwd=work,timeout=26)
    assert not result.stdout and not result.stderr
    lines=trace.read_text().splitlines()
    assert lines[0].startswith("ready:") and lines[-1]=="closed"
    assert sum(v.startswith("view:") for v in lines)==4
    for known in (
        "observed:1:0:2:2:50%:50%:0%:0%","observed:2:0:4:4:-:-:-:100%",
        "observed:3:0:6:4:33.3333%:33.3334%:33.3333%:-","observed:4:1:0:0:-:-:-:-",
    ):
        assert known in lines,(known,lines)


def main(evidence,reports):
    cc=shutil.which("cc")
    assert cc
    with TemporaryDirectory(prefix="egm-native-joint-") as base:
        work=Path(base)
        proofs,frames,tape,clock=products(evidence,work)
        args,report=public(evidence,work,tape,clock)
        direct(evidence,proofs,frames,work,cc)
        invalid(evidence,proofs,work,cc)
        paced(args,work,cc)
        reports.write_bytes(report)
    print("PASS combined native paper operator: one verified cursor, bounded live-following chart and separate rule/forecast bars, both clear")


if __name__=="__main__":
    main(*[Path(x).resolve() for x in sys.argv[1:]])
