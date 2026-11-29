"""Exercise the actual bounded same-run strategy producer and selected-cut projections."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

EVIDENCE,OUT=(Path(x).resolve() for x in sys.argv[1:])
NATIVE=EVIDENCE/"build/bin/Egm.PaperOrderTelemetryEvidence/release/Egm.PaperOrderTelemetryEvidence.dll"
PREVIEW=EVIDENCE/"preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
WITNESS="b294f397252bf44897f8dae8e214a46f715697d8a7fcf7a5b628e37cbadd2bad"


def run(*argv,code=0):
    p=subprocess.run(argv,capture_output=True,timeout=12)
    assert p.returncode==code,p
    if code==0:
        assert not p.stderr
    else:
        assert not p.stdout
    return p


with TemporaryDirectory(prefix="strategy-stage-timeline-") as d:
    tmp=Path(d)
    raw=run("dotnet",NATIVE,"capture-synthetic-strategy-timeline").stdout
    assert hashlib.sha256(raw).hexdigest()==WITNESS and len(raw)<131072
    report=tmp/"timeline.json";report.write_bytes(raw)
    native=json.loads(raw)
    cuts=native["cuts"]
    assert len(cuts)==16 and sum(c["complete"] for c in cuts)==1 and cuts[-1]["complete"]
    changes=[c["healthEvent"] for c in cuts if c["healthEvent"] is not None]
    assert [(x["event"],x["cutMs"],x["previousFault"]) for x in changes]==[
        ("fault",20000,None),("recovery",30000,"quote-4"),("fault",65000,None),("recovery",70000,"quote-13")]
    actions=[v["native"] for c in cuts for v in c["cycles"] if v["native"] is not None]
    assert [a["index"] for a in actions]==list(range(1,12))
    fills=[(a["id"],a["owner"],a["fill"]["units"]) for a in actions if a["fill"] is not None]
    assert fills==[("M-part","momentum",2),("M-final","momentum",1),("M-closed","momentum",3),
                   ("R-fill","range",2),("R-closed","range",2)]

    def plan(i):
        return json.loads(run("dotnet",PREVIEW,"--native-strategies-timeline-plan",report,str(i)).stdout)

    def detail(i,owner):
        return json.loads(run("dotnet",PREVIEW,"--native-strategy-timeline-detail",report,str(i),owner).stdout)

    views=[plan(i) for i in range(16)]
    for i,p in enumerate(views):
        assert p["initialView"]=="strategies" and p["selectedStrategy"] is None and not p["detailOpensAutomatically"]
        assert p["runId"]==native["runId"] and p["cut"]==i and p["health"]["elapsedMs"]==i*5000
        assert [r["name"] for r in p["rows"]]==["Momentum Watch","Range Guard"]
        for j,r in enumerate(p["rows"]):
            assert [n["key"] for n in r["nodes"]]==["quote","decision","admission","risk","order","fill"]
            assert r["paperPnl"].startswith("Unavailable:")
            assert [n["key"] for n in r["nodes"] if n["observed"]]==[n["node"] for n in cuts[i]["cycles"][j]["observed"]]
            assert all(n["state"] is None and n["reason"] is None for n in r["nodes"] if not n["observed"])
    assert all(row["status"]=="Waiting · no trade" for row in views[0]["rows"])
    assert views[1]["rows"][0]["status"]=="Blocked by hard rule"
    assert views[1]["rows"][0]["currentStage"]=="risk" and not views[1]["rows"][0]["nodes"][4]["observed"]
    assert views[2]["rows"][1]["status"]=="Blocked by working order"
    assert views[2]["rows"][1]["currentStage"]=="admission" and not any(n["observed"] for n in views[2]["rows"][1]["nodes"][3:])
    assert detail(1,"momentum")["nativeRulePercent"]==0
    assert detail(2,"momentum")["nativeRulePercent"]==100
    assert detail(2,"range")["nativeRulePercent"] is None and detail(2,"range")["jevProbabilities"] is None
    assert detail(2,"range")["native"]["admission"]=="occupied" and detail(2,"range")["native"]["outcome"]=="rejected"
    assert all(row["currentStage"]=="quote" and row["blockedForMs"]==5000 for row in views[5]["rows"])
    assert all(row["blockedForMs"] is None for row in views[6]["rows"])
    assert views[6]["health"]["change"]["previousFault"]=="quote-4"
    assert [r["heldUnits"] for r in views[3]["rows"]]==[2,0]
    assert [r["heldUnits"] for r in views[10]["rows"]]==[0,2]
    assert all(row["status"]=="Complete" and row["heldUnits"]==row["workingLeaves"]==0 for row in views[15]["rows"])
    assert detail(10,"range")["cycleId"]=="range:10" and detail(10,"range")["native"]["fill"]["id"]=="R-fill"
    assert detail(0,"range")["native"] is None and views[0]["health"]["change"] is None

    changed=tmp/"tampered.json";changed.write_bytes(raw.replace(b"Range Guard",b"Other Guard",1))
    assert b"exact sealed fixture" in run("dotnet",PREVIEW,"--native-strategies-timeline-plan",changed,"0",code=1).stderr
    assert b"explicit selected row" in run("dotnet",PREVIEW,"--native-strategy-timeline-detail",report,"4","alias",code=1).stderr
    run("dotnet",PREVIEW,"--native-strategies-timeline-plan",report,"16",code=1)
    OUT.write_bytes(raw)
print("PASS: same-run native owner/fill receipts, fixed observed/skipped stages, causal quote fault age and recovery, list-first explicit detail and unavailable P&L.")
