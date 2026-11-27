"""Verify fresh-process prefix rebuild, epoch change and restart parity from actual paper runs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


FIX=Path(__file__).resolve().parents[1]/"fixtures"
CHECKPOINT_SHA="cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e"
RESUME_SHA="af18cf39edda214fd9f4895597429fc8df53ce44980c1f2bf3b22eb846e4883c"


def check(value,detail):
    if not value: raise AssertionError(detail)


def sha(data): return hashlib.sha256(data).hexdigest()


def encode(obj): return json.dumps(obj,separators=(",",":")).encode()


def verify(dll,d):
    q,s,p,receipt=(d/n for n in ("quotes","scenario","policy","checkpoint"))
    qref=(FIX/"synthetic-quotes.jsonl").read_bytes()
    sref=(FIX/"synthetic-risk-scenario.json").read_bytes()
    pref=(FIX/"synthetic-risk-policy.json").read_bytes()
    q.write_bytes(qref);s.write_bytes(sref);p.write_bytes(pref)
    orig=json.loads(sref)
    def run(mode,cut=0,age=250,zone="UTC",epoch="incremental-restored-epoch"):
        args=["dotnet",dll,mode,q,"--scenario",s,"--policy",p]
        if mode=="engine-checkpoint": args+=["--after-actions",str(cut)]
        if mode in ("engine-inspect-checkpoint","engine-resume"): args+=["--checkpoint",receipt]
        if mode=="engine-resume": args+=["--restart-epoch",epoch]
        return subprocess.run([*args,"--max-quote-age-ms",str(age)],capture_output=True,
                              env=dict(os.environ,TZ=zone,LANG="C"))

    def good(*args,**kwargs):
        x=run(*args,**kwargs)
        check(x.returncode==0 and not x.stderr and x.stdout.endswith(b"\n") and x.stdout.count(b"\n")==1,x)
        return x.stdout

    def bad(mode,marker,code=1,**kwargs):
        r=run(mode,**kwargs)
        check(r.returncode==code and not r.stdout and marker.encode().lower() in r.stderr.lower(),(marker,r))

    def cut_at(cut):
        out=good("engine-checkpoint",cut)
        receipt.write_bytes(out)
        return out

    def same_frames(full,cut):
        before=full["snapshots"][cut]["frame"]
        old_receipt=cut_at(cut)
        ck=json.loads(old_receipt)
        check(ck["kind"]=="incrementalEngineCheckpoint" and ck["afterActions"]==cut and
              ck["quoteLineRead"]==full["snapshots"][cut]["quoteLineRead"] and
              ck["snapshotSha256"]==before["snapshotSha256"] and ck["runId"]==full["runId"],
              "Checkpoint did not identify the actual cut")
        inspection=good("engine-inspect-checkpoint")
        check(json.loads(inspection)==dict(schemaVersion=1,kind="incrementalEngineCheckpointInspection",
              status="checkpointNotCurrent",current=False,readOnly=True,terminalStateVerified=False,
              afterActions=cut,quoteLineRead=ck["quoteLineRead"],checkpoint=before) and
              not before["snapshot"]["state"]["complete"] and receipt.read_bytes()==old_receipt,
              "Inspection did not report the unmodified historical frame")
        out=good("engine-resume")
        if cut==4:
            check(inspection==good("engine-inspect-checkpoint",zone="America/New_York"),
                  "Historical inspection changed after recovery or timezone change")
        r=json.loads(out)
        check(receipt.read_bytes()==old_receipt and r["checkpoint"]==before and r["afterActions"]==cut and
              r["quoteLineReadAtCheckpoint"]==ck["quoteLineRead"] and not r["observerStale"] and not r["fault"] and
              r["revision"]==full["publishedRevision"] and r["runStatus"]=="completed" and
              r["finalRiskReportSha256"]==full["finalRiskReportSha256"],"Resume final parity or checkpoint overwritten")
        resumed=[r["restored"],*r["suffix"]]
        for actual,expected in zip(resumed,full["snapshots"][cut:],strict=True):
            snap=actual["snapshot"]
            check(snap["epoch"]!=before["snapshot"]["epoch"] and sha(encode(snap))==actual["snapshotSha256"] and
                  snap["runId"]==full["runId"],"Restored frame epoch or digest")
            check(dict(snap,epoch=before["snapshot"]["epoch"])==expected["frame"]["snapshot"],
                  "Restart changed reconstructed or subsequent engine state")
        return old_receipt,out,r

    full=json.loads(good("engine-rehearsal"))
    for n in range(12):
        checkpoint,out,r=same_frames(full,n)
        if n==4:
            check(sha(checkpoint)==CHECKPOINT_SHA and sha(out)==RESUME_SHA and
                  good("engine-resume",zone="America/New_York")==out,"Canonical prefix/end evidence")
            state=r["restored"]["snapshot"]["state"]
            check((state["heldUnits"],state["contingentBuyUnits"],state["workingOrderId"],
                   state["lastAction"]["type"])==(2,2,"B","requestCancel"),"Pending reservation or cancel lost")
            after=r["suffix"][0]["snapshot"]["state"]
            check(after["heldUnits"]==3 and after["contingentBuyUnits"]==1,"Late fill lost after restore")
    valid=cut_at(4)
    left=json.loads(good("engine-resume"))["restored"]["snapshot"]
    right=json.loads(good("engine-resume",epoch="second-fixture-restore"))["restored"]["snapshot"]
    check(left["epoch"]!=right["epoch"] and dict(left,epoch=right["epoch"])==right,
          "Independent restore incarnations share an epoch or change rebuilt state")
    bad("engine-resume","cannot switch",epoch="incremental-fixture-epoch")
    bad("engine-resume","usage",code=2,epoch="invalid / id")
    for b in [b"",valid[:-1],valid.replace(b"\n",b"\r\n"),valid+b"\n",
              valid.replace(b'"quoteLineRead":4',b'"quoteLineRead":3'),
              valid.replace(b'"afterActions":4',b'"afterActions":5'),
              valid.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":2'),
              valid.replace(b'"kind":',b'"extra":true,"kind":')]:
        receipt.write_bytes(b)
        bad("engine-resume","checkpoint")
        bad("engine-inspect-checkpoint","checkpoint")
    receipt.write_bytes(valid.ljust(4096))
    bad("engine-resume","engineCheckpointMismatch")
    receipt.write_bytes(valid.ljust(4097))
    bad("engine-resume","engineCheckpointByteLimit")
    bad("engine-inspect-checkpoint","engineCheckpointByteLimit")
    receipt.write_bytes(valid)
    bad("engine-resume","different frozen run",age=251)
    bad("engine-inspect-checkpoint","different frozen run",age=251)
    p.write_bytes(encode(dict(json.loads(pref),maxPotentialUnits=50)))
    bad("engine-resume","different frozen run")
    p.write_bytes(pref+b"\n")
    good("engine-resume")  # equivalent policy formatting is not a new run
    p.write_bytes(pref)
    bad("engine-checkpoint","engineCheckpointBoundary",cut=12)
    bad("engine-checkpoint","usage",code=2,cut=-1)

    def save(actions,quotes=qref):
        q.write_bytes(quotes)
        s.write_bytes(encode(dict(orig,quoteSha256=sha(quotes),actions=actions)))
        p.write_bytes(encode(dict(json.loads(pref),quoteSha256=sha(quotes),scenarioSha256=sha(s.read_bytes()))))

    # Finishing the input is not an order cancellation or a flat paper position.
    save(orig["actions"][:4])
    _,_,r=same_frames(json.loads(good("engine-rehearsal")),4)
    check(r["revision"]==5 and len(r["suffix"])==1,"Missing completion after final action checkpoint")
    restored=r["restored"]["snapshot"]["state"]
    terminal=r["suffix"][0]["snapshot"]["state"]
    check(not restored["complete"] and terminal["complete"] and restored["lastAction"]["type"]=="requestCancel",
          "Restored cancellation request or completion status changed")
    risk=run("risk-rehearsal")
    check(risk.returncode==0 and not risk.stderr and risk.stdout.endswith(b"\n") and
          sha(risk.stdout)==r["finalRiskReportSha256"],"Resumed risk digest differs from uninterrupted run")
    end=json.loads(risk.stdout.splitlines()[-1])
    fields=("heldUnits","contingentBuyUnits","potentialUnits","workingOrderId")
    check(end["kind"]=="riskComplete" and
          all(tuple(state[k] for k in fields)==(2,2,4,"B") for state in (restored,terminal,end)),
          "Completion cleared the unresolved order or its exposure")

    submit=orig["actions"][1]
    save([submit,submit])
    _,_,r=same_frames(json.loads(good("engine-rehearsal")),1)
    check(r["suffix"][0]["snapshot"]["state"]["lastAction"]["outcome"]=="duplicate",
          "Resume lost same-anchor duplicate history")
    save([submit,dict(submit,units=3)])
    bad("engine-checkpoint","engineCheckpointPrefixFault",cut=2)
    save([])
    same_frames(json.loads(good("engine-rehearsal")),0)
    save(orig["actions"][:3],qref+b"{}\n")
    ck=json.loads(cut_at(3))
    check(ck["quoteLineRead"]==3,"Checkpoint consumed the bad tail")
    inspection=json.loads(good("engine-inspect-checkpoint"))
    check(inspection["quoteLineRead"]==3 and inspection["checkpoint"]["snapshotSha256"]==ck["snapshotSha256"] and
          inspection["terminalStateVerified"] is False and not inspection["checkpoint"]["snapshot"]["state"]["complete"],
          "Inspection advanced beyond the valid prefix or asserted terminal state")
    res=run("engine-resume")
    check(res.returncode==1 and b"faulted after checkpoint" in res.stderr,res)
    fault=json.loads(res.stdout)
    check(fault["runStatus"]=="faulted" and fault["observerStale"] and fault["finalRiskReportSha256"] is None and
          fault["revision"]==3 and fault["lastQuoteLine"]==24 and not fault["suffix"],
          "Late malformed quote was ignored or fabricated completion")
    save(orig["actions"][:3],qref+b'{"different":true}\n')
    bad("engine-inspect-checkpoint","different frozen run")
    # Simulate a claimed cut on an input whose first quote fails validation. Here prefix replay,
    # not the no-match digest check after replay, must be what prevents a view.
    save(orig["actions"][:3],b"{}\n"+qref)
    begin=json.loads(cut_at(0))
    receipt.write_bytes(encode(dict(begin,afterActions=1))+b"\n")
    bad("engine-inspect-checkpoint","engineCheckpointPrefixFault")
    for name in ("engine-checkpoint","engine-inspect-checkpoint","engine-resume"):
        (d/name).write_bytes(qref)
        r=subprocess.run(["dotnet",dll,name,"--max-quote-age-ms","250"],cwd=d,capture_output=True)
        check(r.returncode==0 and sha(r.stdout)=="3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755",
              "Legacy filename route")
    print("PASS: checkpoints and historical inspection at 12 cuts, restart parity, open terminal reservation, duplicate history, late fault")


if __name__=="__main__":
    with TemporaryDirectory() as d:
        verify(Path(sys.argv[1]).resolve(strict=True),Path(d))
