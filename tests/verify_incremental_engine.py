"""Prove one simulated engine step per cursor transition, including faulted detached runs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


FIX = Path(__file__).resolve().parents[1] / "fixtures"
QUOTES = FIX / "synthetic-quotes.jsonl"
SCENARIO = FIX / "synthetic-risk-scenario.json"
POLICY = FIX / "synthetic-risk-policy.json"
REFERENCE = "46356e9a7643cfde759b4d1abaed6ab4b1881653de95f4ac7f4cff38365611c9"


def check(ok, detail):
    if not ok: raise AssertionError(detail)


def sha(data): return hashlib.sha256(data).hexdigest()


def encode(obj): return json.dumps(obj, separators=(",",":")).encode()


def verify(dll, directory):
    q,s,p=QUOTES,SCENARIO,POLICY
    def run(mode="engine-rehearsal", age=250, zone="UTC"):
        return subprocess.run(["dotnet",dll,mode,q,"--scenario",s,"--policy",p,"--max-quote-age-ms",str(age)],
                              capture_output=True,env=dict(os.environ,TZ=zone,LANG="C"))

    def valid(age=250):
        rr=run(age=age)
        reference=run(mode="risk-rehearsal",age=age)
        check(rr.returncode==reference.returncode==0 and not rr.stderr and not reference.stderr,(rr,reference))
        observed=json.loads(rr.stdout)
        expected=[json.loads(r) for r in reference.stdout.splitlines()]
        policy=json.loads(p.read_bytes())
        identity=dict(protocol="incremental-risk-v1",quoteSha256=sha(q.read_bytes()),scenarioSha256=sha(s.read_bytes()),
                      maxPotentialUnits=policy["maxPotentialUnits"],maxQuoteAgeMs=age)
        check(observed["runId"]==sha(encode(identity)) and observed["finalRiskReportSha256"]==sha(reference.stdout),
              "Pinned identity or batch/step projection drift")
        all_frames=observed["snapshots"]
        check(observed["runStatus"]=="completed" and observed["fault"] is None and not observed["observerStale"] and
              observed["observerRevision"]==observed["publishedRevision"]==len(expected) and
              len(all_frames)==len(expected)+1 and observed["paperOnly"], "Final state")
        for i,row in enumerate(all_frames):
            frame=row["frame"]
            snapshot=frame["snapshot"]
            st=snapshot["state"]
            check(snapshot["runId"]==observed["runId"] and snapshot["revision"]==i and
                  frame["snapshotSha256"]==sha(encode(snapshot)) and
                  st["quoteSha256"]==identity["quoteSha256"] and st["scenarioSha256"]==identity["scenarioSha256"],
                  "Revision or per-step hash")
            check(st["complete"]==(i==len(expected)), "Early completion")
            if i==0:
                check(row["quoteLineRead"]==0 and st["heldUnits"]==0 and st["lastAction"] is None, "Premature parse")
                continue
            x=expected[i-1]
            check(all(st[k]==x[k] for k in ["heldUnits","contingentBuyUnits","potentialUnits","workingOrderId",
                                           "maxPotentialUnits"]), "Projection differed from original risk step")
            if i<len(expected):
                check(st["lastAction"]=={k:x[k] for k in ("index","line","id","type","outcome","reason")} and
                      row["quoteLineRead"]==x["line"], "Quote parsing stayed ahead of the step")
            else:
                check(row["quoteLineRead"]==len(q.read_bytes().splitlines()),"Completion without validating input tail")
                check(st["lastAction"]==all_frames[-2]["frame"]["snapshot"]["state"]["lastAction"],
                      "Completion changed last action")
        return rr.stdout,observed

    def fault(marker, revisions, observed_revision, last_line):
        r=run()
        check(r.returncode==1 and b"prior validated checkpoints" in r.stderr, r)
        check(run(mode="risk-rehearsal").stdout==b"", "Legacy risk emitted a partial report")
        x=json.loads(r.stdout)
        frames=[i["frame"]["snapshot"] for i in x["snapshots"]]
        check(x["runStatus"]=="faulted" and marker in x["fault"] and x["finalRiskReportSha256"] is None and
              all(not f["state"]["complete"] for f in frames) and [f["revision"] for f in frames]==revisions and
              x["publishedRevision"]==revisions[-1] and x["observerStale"] and
              x["observerRevision"]==observed_revision and x["lastQuoteLine"]==last_line,
              "Late fault published an unverified state or obscured last-known")
        return x

    out,base=valid()
    check(sha(out)==REFERENCE and run(zone="America/New_York").stdout==out,"Canonical report or timezone changed")
    check([f["quoteLineRead"] for f in base["snapshots"][:3]]==[0,2,2],"Same-anchor actions advanced read position")

    orig=json.loads(SCENARIO.read_bytes())
    pins=json.loads(POLICY.read_bytes())
    q,s,p=directory/"quotes",directory/"scenario",directory/"policy"
    def save(actions, qbytes=QUOTES.read_bytes(), cap=4):
        q.write_bytes(qbytes)
        s.write_bytes(encode(dict(orig,quoteSha256=sha(qbytes),actions=actions)))
        p.write_bytes(encode(dict(pins,quoteSha256=sha(qbytes),scenarioSha256=sha(s.read_bytes()),maxPotentialUnits=cap)))

    save(orig["actions"][:3])
    _,x=valid()
    last=x["snapshots"][-1]["frame"]["snapshot"]["state"]
    check(last["heldUnits"]==2 and last["contingentBuyUnits"]==2 and last["workingOrderId"]=="B",
          "Zero subscribers hid held or pending exposure")
    _,changed=valid(251)
    check(x["runId"]!=changed["runId"], "Age configuration does not identify the run")
    p.write_bytes(p.read_bytes()+b"\n")
    check(valid()[1]["runId"]==x["runId"], "Ineffective policy formatting changed the run identity")

    save([])
    _,x=valid()
    check(x["publishedRevision"]==1 and x["lastObservedDuringRun"]==0,"Empty run fabricated an action")
    save([],b"")
    fault("at least one quote",[0],0,0)
    save(orig["actions"][:3],QUOTES.read_bytes()+b"{}\n")
    x=fault("schemaVersion",[0,1,2,3],1,24)
    check(x["snapshots"][-1]["frame"]["snapshot"]["state"]["heldUnits"]==2,"Late fault discarded held units")
    save(orig["actions"][:2]+[dict(orig["actions"][1],line=2,units=3)])
    fault("conflictingId",[0,1,2],1,2)
    save(orig["actions"][:2]+[dict(orig["actions"][2],line=24)])
    fault("past EOF",[0,1,2],1,23)
    max_buy=dict(orig["actions"][1],units=2**31-1)
    save([max_buy]*1000,cap=2**31-1)
    _,large=valid()
    st=large["snapshots"][-1]["frame"]["snapshot"]["state"]
    check(large["publishedRevision"]==1001 and st["contingentBuyUnits"]==2**31-1 and
          st["lastAction"]["outcome"]=="duplicate", "Maximum action count or quantity changed")
    p.write_bytes(encode(dict(pins,quoteSha256=sha(q.read_bytes()),scenarioSha256="a"*64)))
    r=run()
    check(r.returncode==1 and not r.stdout and b"policyScenarioHash" in r.stderr,"Unpinned engine started")
    r=run(age=0)
    check(r.returncode==2 and not r.stdout and b"Usage" in r.stderr,"Invalid age admitted")
    (directory/"engine-rehearsal").write_bytes(QUOTES.read_bytes())
    r=subprocess.run(["dotnet",dll,"engine-rehearsal","--max-quote-age-ms","250"],cwd=directory,capture_output=True)
    check(r.returncode==0 and sha(r.stdout)=="3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755",
          "Legacy filename route")
    print("PASS: detached incremental actions, per-step parity, causal boundaries, preserved last-good fault and EOF")


if __name__=="__main__":
    with TemporaryDirectory() as d:
        verify(Path(sys.argv[1]).resolve(strict=True),Path(d))
