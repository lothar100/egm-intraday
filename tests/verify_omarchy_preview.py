"""Cross-process headless Omarchy adapter tests with actual EGM snapshot frames."""
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


FIX=Path(__file__).resolve().parents[1]/"fixtures"
DIGEST="89ec58f9f114be8d11d908312c2849531d7ec8ffbff51052db1ffb21fa9f3be9"


def enc(o): return json.dumps(o,separators=(",",":")).encode()
def sha(b): return sha256(b).hexdigest()
def ck(ok,msg):
    if not ok: raise AssertionError(msg)


def verify(replay,preview,work,evidence=None):
    files=[FIX/"synthetic-quotes.jsonl","--scenario",FIX/"synthetic-risk-scenario.json",
           "--policy",FIX/"synthetic-risk-policy.json"]
    def egm(cmd,age=250,more=()):
        r=subprocess.run(["dotnet",replay,cmd,*files,*more,"--max-quote-age-ms",str(age)],capture_output=True)
        ck(r.returncode==0 and not r.stderr,r)
        return r.stdout

    fixture=work/"trace"
    receipt=work/"receipt"
    receipt.write_bytes(egm("engine-checkpoint",more=["--after-actions","4"]))
    reference=json.loads(egm("engine-rehearsal"))
    initial=[s["frame"] for s in reference["snapshots"]]
    resumed=json.loads(egm("engine-resume",more=["--checkpoint",receipt,"--restart-epoch","preview-fixture"]))
    alternate=json.loads(egm("engine-rehearsal",251))
    run_id=reference["runId"]
    old=initial[3]
    newest=resumed["restored"]
    other=alternate["snapshots"][0]["frame"]
    def step(kind,**args): return dict(kind=kind,**args)
    def req(id): return step("request",id=id)
    def deliver(id,frame):
        payload=frame if isinstance(frame,bytes) else enc(frame)
        return step("deliver",id=id,frameBase64=b64encode(payload).decode())
    def attach(run=run_id): return step("attach",runId=run)
    def trace(e): return enc(dict(schemaVersion=1,events=e))
    def call(data,zone="UTC"):
        fixture.write_bytes(data)
        return subprocess.run(["dotnet",preview,fixture],capture_output=True,env=dict(os.environ,TZ=zone,LANG="C"))
    def ok(data):
        r=call(data)
        ck(r.returncode==0 and not r.stderr and r.stdout.count(b"\n")==1 and r.stdout.endswith(b"\n"),r)
        return json.loads(r.stdout),r.stdout
    def bad(data,name):
        r=call(data)
        ck(r.returncode==1 and not r.stdout and name.lower().encode() in r.stderr.lower(),(name,r))

    events=[attach(),req("initial"),deliver("initial",initial[0]),req("older"),req("newer"),
            deliver("newer",old),deliver("older",initial[2]),req("slow"),req("pause"),step("offline",id="pause"),
            attach(),req("known"),deliver("known",old),step("offline",id="slow"),req("revision"),deliver("revision",initial[1]),
            req("epoch"),deliver("epoch",newest),attach(),req("restored"),deliver("restored",newest),
            step("closeView",role="paper"),step("closeView",role="detail"),step("openView",role="paper")]
    raw=trace(events)
    x,w=ok(raw)
    ck(w==call(raw,"America/New_York").stdout and x["traceSha256"]==sha(raw) and
       DIGEST==sha(w), "Deterministic report")
    want={3:("applied","validatedSnapshot",0),6:("applied","validatedSnapshot",3),
          7:("superseded","validatedSnapshot",3),10:("offline","staleLastKnown",3),
          13:("repeat","validatedSnapshot",3),14:("superseded","validatedSnapshot",3),
          16:("olderRevision","validatedSnapshot",3),18:("resetRequired","staleLastKnown",3),
          21:("applied","validatedSnapshot",4)}
    for n,(why,status,rev) in want.items():
        row=x["steps"][n-1]
        ck((row["disposition"],row["cursor"]["status"],row["cursor"]["revision"])==(why,status,rev),row)
    exp,paper,detail,live=x["views"]
    ck(x["kind"]=="omarchyHeadlessPreview" and x["source"]=="offlineTrace" and not x["buttonsAvailable"],x)
    ck(exp["open"] and paper["open"] and not detail["open"] and
       live=={"role":"liveDisabled","open":True,"status":"unavailable","controls":False},"Independent view roles")
    ck(exp["cursor"]==paper["cursor"]==detail["cursor"]==x["steps"][-1]["cursor"] and
       paper["cursor"]["snapshotSha256"]==newest["snapshotSha256"],"Views disagree about authority state")
    st=newest["snapshot"]["state"]
    ck(paper["data"]=={k:st[k] for k in ("heldUnits","contingentBuyUnits","potentialUnits","maxPotentialUnits",
                                         "workingOrderId","complete")} and
       paper["data"]["heldUnits"]==paper["data"]["contingentBuyUnits"]==2 and detail["data"]["lastAction"]==st["lastAction"],
       "Lost authoritative exposure or action")
    ck(exp["data"]==dict(quoteSha256=st["quoteSha256"],scenarioSha256=st["scenarioSha256"],runMode="paper"),
       "Explorer lost input provenance")

    baseline=[attach(),req("old"),deliver("old",old)]
    for intruder,disposition in [(other,"resetRequired"),(b"\xff","invalid"),(b"x"*2049,"invalid")]:
        result,_=ok(trace(baseline+[req("bad"),deliver("bad",intruder)]))
        row=result["steps"][-1]
        ck(row["disposition"]==disposition and row["cursor"]["snapshotSha256"]==old["snapshotSha256"] and
           row["cursor"]["status"]=="staleLastKnown","A rejected frame replaced last-known")
    impossible=deepcopy(old)
    impossible["snapshot"]["state"]["potentialUnits"]+=1
    impossible["snapshotSha256"]=sha(enc(impossible["snapshot"]))
    ck(ok(trace(baseline+[req("bad"),deliver("bad",impossible)]))[0]["steps"][-1]["disposition"]=="invalid",
       "Rehashed impossible exposure accepted")
    x,_=ok(trace(baseline+[attach(other["snapshot"]["runId"]),req("wrong"),deliver("wrong",old)]))
    ck(x["selectedRunId"]!=run_id and x["views"][1]["cursor"]["runId"]==run_id and
       x["views"][1]["cursor"]["status"]=="staleLastKnown","Prior values presented as the newly selected run")
    x,_=ok(trace([attach(),req("offline"),step("offline",id="offline")]))
    ck(x["views"][1]["cursor"]["status"]=="noSnapshot" and x["views"][1]["data"] is None,
       "No frame appeared current")
    bad(trace([req("not-selected")]),"first event")
    bad(trace([attach(),req("dup"),req("dup")]),"unique")
    bad(trace([attach(),step("closeView",role="unknown")]),"view role")
    bad(trace([attach(),deliver("not-requested",old)]),"pending")
    bad(trace([attach(),req("x"),step("deliver",id="x",frameBase64="?")]),"base-64")
    bad(trace([attach(),dict(req("x"),extra=True)]),"extra")
    bad(trace([attach(),step("disconnect"),req("offline")]),"attach")
    bad(trace([attach()]*65),"64")
    bad(enc(dict(schemaVersion=2,events=events)),"schemaVersion")
    large=raw.ljust(256*1024)
    ck(ok(large)[0]["traceSha256"]==sha(large),"Exact byte bound")
    bad(large+b" ","previewTraceByteLimit")
    if evidence:
        with evidence.open("xb") as f: f.write(w)
        with evidence.with_name("omarchy-trace.json").open("xb") as f: f.write(raw)
    print(f"PASS: actual snapshot wire, epoch and stale callbacks, projected view state, trace bounds; SHA-256 {sha(w)}")


if __name__=="__main__":
    with TemporaryDirectory() as d:
        verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True),Path(d),
               Path(sys.argv[3]) if len(sys.argv)>3 else None)
