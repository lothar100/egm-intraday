"""Verify a persisted restart proof with a real finite producer, gated cut/fill, crash and late fault."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_snapshot_pipe import FIX,RISK,TIMEOUT,check,enc,framed,sha
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"ops"))
from latest_snapshot import LATEST,PENDING,drain,open_directory,open_regular,raw_write
from persisted_epoch_transition import CUT,RECORD_LIMIT,Transition,TransitionReader,create_publisher,publish,read_record,seed

CANONICAL_CUT = "b721a4f8043c2f525b8751f1562b3ee265754b66825b0b7ed3c365295e800c0c"
FAULT_CUT = "116db1a984d38d56805d920d34f59cf7d80d1ea1d3e57c340be5fd28d63de42b"
TOOL = Path(__file__).resolve().parents[1]/"ops/persisted_epoch_transition.py"

def verify(replay,preview,work):
    q,s,p=[FIX/f for f in ("synthetic-quotes.jsonl","synthetic-risk-scenario.json","synthetic-risk-policy.json")]
    env=dict(os.environ,TZ="UTC",LC_ALL="C")

    def execute(args):
        return subprocess.run(args,capture_output=True,timeout=TIMEOUT,env=env)

    def authority(label, q,s,p,expect_pin,normal):
        def cli(mode,*options):
            return ["dotnet",replay,mode,q,"--scenario",s,"--policy",p,*options,"--max-quote-age-ms","250"]
        cut=execute(cli("engine-checkpoint","--after-actions",str(CUT)))
        check(cut.returncode==0 and not cut.stderr,cut)
        receipt=work/f"{label}-checkpoint.json";receipt.write_bytes(cut.stdout)
        verified=execute(cli("engine-inspect-checkpoint","--checkpoint",receipt))
        check(verified.returncode==0 and not verified.stderr,verified)
        prev=json.loads(verified.stdout)["checkpoint"]
        run,old=prev["snapshot"]["runId"],prev["snapshot"]["epoch"]
        pin=prev["snapshotSha256"]
        check(pin==expect_pin==json.loads(cut.stdout)["snapshotSha256"] and prev["snapshot"]["revision"]==4,prev)
        new=f"persisted-transition-{label}"
        opts=["--checkpoint",receipt,"--restart-epoch",new]
        rehearsed=execute(cli("engine-resume",*opts))
        expected=json.loads(rehearsed.stdout)
        frames=[expected["restored"],*expected["suffix"]]
        last=12 if normal else 11
        check(rehearsed.returncode==(0 if normal else 1) and expected["checkpoint"]==prev and
              expected["finalRiskReportSha256"]==(RISK.decode() if normal else None) and
              (expected["fault"] is None)==normal and
              [x["snapshot"]["revision"] for x in frames]==list(range(4,last+1)) and
              all(x["snapshot"]["epoch"]==new and x["snapshot"]["runId"]==run for x in frames) and
              frames[-1]["snapshot"]["state"]["complete"]==normal and
              dict(frames[0]["snapshot"],epoch=old)==prev["snapshot"],"Separate authority evidence mismatch")
        return dict(previous=prev, pins=(run,old,new,pin), command=cli("snapshot-resume-pipe",*opts),
                    receipt=receipt,receipt_bytes=cut.stdout,frames=frames)

    normal=authority("canonical",q,s,p,CANONICAL_CUT,True)
    f,q2,p2=[work/f for f in ("fault-tape","fault-scenario","fault-policy")]
    f.write_bytes(q.read_bytes()+b"{}\n")
    q2.write_bytes(enc(dict(json.loads(s.read_bytes()),quoteSha256=sha(f.read_bytes()))))
    p2.write_bytes(enc(dict(json.loads(p.read_bytes()),quoteSha256=sha(f.read_bytes()),scenarioSha256=sha(q2.read_bytes()))))
    fault=authority("fault",f,q2,p2,FAULT_CUT,False)
    check(normal["pins"][0]!=fault["pins"][0],"Distinct fault run not pinned")

    @contextmanager
    def directory(label,case,cli=False):
        path=work/label
        transition=Transition(preview,*case["pins"])
        if cli:
            launch=execute([sys.executable,TOOL,"prepare",path,preview,*case["pins"],replay.parent,case["receipt"]])
            check(launch.returncode==0 and not launch.stderr and
                  json.loads(launch.stdout)==dict(status="priorOnly",frame=case["previous"]),launch)
        else:path.mkdir(mode=0o700)
        fd=open_directory(path)
        try:
            if not cli:seed(fd,transition,enc(case["previous"]))
            yield fd,path,transition
        finally:os.close(fd)

    def reported(reader,status,frame):
        result=reader.read()
        check(result==dict(status=status,frame=frame),result)
        return result

    def exact_read(stream,count):
        end=time.monotonic()+TIMEOUT
        result=bytearray()
        while len(result)<count:
            check(select.select([stream],[],[],max(0,end-time.monotonic()))[0],"No next paced frame")
            chunk=os.read(stream.fileno(),count-len(result))
            check(chunk,"Premature producer EOF")
            result.extend(chunk)
        return bytes(result)

    def observe_worker(pub,event):
        check(select.select([pub.read_fd],[],[],TIMEOUT)[0],"No publisher event")
        if event==b"A":
            previous=pub.acks
            pub.acknowledge()
            check(pub.acks==previous+1 and not pub.failed,"Publisher did not acknowledge persisted frame")
        else:
            check(os.read(pub.read_fd,1)==event,"Unexpected real pre-rename barrier")

    def authority_result(result,normal):
        exit_code=0 if normal else 1
        rev=12 if normal else 11
        check(result.exit_code==exit_code and result.received==rev-CUT+1,result)
        if normal:
            check(result.diagnostic==b"Snapshot pipe completed at revision 12; risk SHA-256 "+RISK+b".\n",result)
        else:
            check(b"faulted after revision 11:" in result.diagnostic and b"risk SHA-256" not in result.diagnostic,result)
        return dict(exitCode=exit_code,revision=rev,riskSha256=RISK.decode() if normal else None)

    with directory("canonical",normal,cli=True) as (fd,path,transition):
        reader=TransitionReader(fd,transition)
        prev=normal["previous"]
        prior=reported(reader,"priorOnly",prev)
        open_old=open_regular(fd,LATEST,os.O_RDONLY,allow_replaced=True)
        try:
            with create_publisher(fd,preview,*normal["pins"]) as publisher:
                with subprocess.Popen(normal["command"],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE,bufsize=0,env=env) as producer:
                    try:
                        cut,fill=normal["frames"][:2]
                        for frame in (cut,fill):
                            blob=framed(frame)
                            check(exact_read(producer.stdout,len(blob))==blob,"Wrong actual engine bytes at gated stage")
                            publisher.offer(blob);observe_worker(publisher,b"A")
                            observed=reported(reader,"historical",frame)
                            check(json.loads(read_record(fd))["restored"]==cut,"Anchor was coalesced away")
                            if frame==cut:restored=observed
                            else:first_fill=observed
                        observed_authority=authority_result(drain(producer,publisher,received=2),True)
                        outcome=publisher.finish()
                        check(outcome["status"]=="published" and outcome["acknowledgments"]>=3,outcome)
                    finally:
                        if producer.poll() is None:producer.kill();producer.wait(timeout=TIMEOUT)
            check(os.read(open_old,2049)==enc(prev),"Old open file handle yielded mixed replacement bytes")
        finally:os.close(open_old)

        final=normal["frames"][-1]
        payload=read_record(fd)
        check(payload==transition.envelope(prev,cut,final),"Transition does not exactly bind the final record")
        latest=reported(reader,"historical",final)
        inspection=execute([sys.executable,TOOL,"inspect",path,preview,*normal["pins"]])
        check(inspection.returncode==0 and not inspection.stderr and json.loads(inspection.stdout)==latest,
              "Fresh inspector needed replay or invented online state")
        check(normal["receipt"].read_bytes()==normal["receipt_bytes"] and
              (cut["snapshot"]["state"]["heldUnits"],cut["snapshot"]["state"]["contingentBuyUnits"])==(2,2) and
              (fill["snapshot"]["state"]["heldUnits"],fill["snapshot"]["state"]["contingentBuyUnits"])==(3,1),
              "Lost restored exposure or real first fill")
        bad_records=[
            enc(prev),                                      # known successor may not regress to prior-only
            transition.envelope(prev,cut,fill),              # lower successor watermark
            payload[:-1],                                   # malformed JSON
            b"x"*(RECORD_LIMIT+1),                           # oversized on disk
            b"["*1500+b"]"*1500,                            # too deeply nested JSON
            payload.replace(b'"schemaVersion":1',b'"schemaVersion":true',1),
        ]
        for bad in bad_records:
            raw_write(fd,bad,lambda:None)
            reported(reader,"staleLastKnown",final)
        raw_write(fd,payload,lambda:None)
        reported(reader,"historical",final)

    forged=dict(cut["snapshot"])
    forged["state"]=dict(forged["state"],heldUnits=1,contingentBuyUnits=3)
    def rehash(snapshot):return framed(dict(snapshot=snapshot,snapshotSha256=sha(enc(snapshot))))
    invalid={
        "r5First":framed(fill),"fullStateMismatch":rehash(forged),"wrongRun":rehash(dict(forged,runId="f"*64)),
        "wrongEpoch":rehash(dict(cut["snapshot"],epoch="unexpected-old-epoch")),
        "malformedFirst":framed(b"{")
    }
    for tag,bad in invalid.items():
        with directory(tag,normal) as (fd,path,transition), create_publisher(fd,preview,*normal["pins"]) as worker:
            # Second offer can coalesce only behind the already latched first; it can never heal rejection.
            worker.offer(bad);worker.offer(framed(cut))
            check(worker.finish()["status"]=="failed" and read_record(fd)==enc(prev) and not (path/PENDING).exists(),tag)
            reported(TransitionReader(fd,transition),"priorOnly",prev)

    # After valid cut and fill, earlier or conflicting frames cannot replace the envelope.
    same_revision=dict(fill["snapshot"],state=dict(fill["snapshot"]["state"],heldUnits=2,contingentBuyUnits=2))
    for tag,rollback in (("post-advance-rollback",framed(cut)),("post-advance-conflict",rehash(same_revision))):
        with directory(tag,normal) as (fd,path,transition), create_publisher(fd,preview,*normal["pins"]) as worker:
            for frame in (cut,fill):
                worker.offer(framed(frame));observe_worker(worker,b"A")
            worker.offer(rollback)
            check(worker.finish()["status"]=="failed" and not (path/PENDING).exists() and
                  read_record(fd)==transition.envelope(prev,cut,fill),tag)
            reported(TransitionReader(fd,transition),"historical",fill)

    with directory("wrong-external-old-pin",normal) as (fd,_,transition):
        pins=(*normal["pins"][:3],"a"*64)
        with create_publisher(fd,preview,*pins) as worker:
            worker.offer(framed(cut))
            check(worker.finish()["status"]=="failed" and read_record(fd)==enc(prev),"Worker accepted unpinned prior")
        reported(TransitionReader(fd,Transition(preview,*pins)),"noSnapshot",None)

    with directory("killed",normal) as (fd,path,transition):
        gate,release=os.pipe()
        try:
            with create_publisher(fd,preview,*normal["pins"],barrier_revision=4,gate=gate) as publisher:
                publisher.offer(framed(cut))
                observe_worker(publisher,b"B")
                check((path/PENDING).read_bytes()==transition.envelope(prev,cut,cut) and read_record(fd)==enc(prev),
                      "Prepared transition was not separated from committed prior")
                publisher.child.kill()
                check(publisher.child.wait(timeout=TIMEOUT)<0 and publisher.finish()["status"]=="failed",
                      "No real transition publisher kill")
                check(read_record(fd)==enc(prev) and (path/PENDING).exists(),"Pre-rename kill damaged prior")
                reported(TransitionReader(fd,transition),"priorOnly",prev)
        finally:os.close(gate);os.close(release)

    with directory("actual-fault",fault) as (fd,_,transition):
        result,outcome=publish(fault["command"],fd,preview,*fault["pins"])
        observed_fault=authority_result(result,False)
        last=fault["frames"][-1]
        historical_fault=reported(TransitionReader(fd,transition),"historical",last)
        check(outcome["status"]=="published" and not last["snapshot"]["state"]["complete"] and
              read_record(fd)==transition.envelope(fault["previous"],fault["frames"][0],last) and
              fault["receipt"].read_bytes()==fault["receipt_bytes"],"Fault hidden or malformed continuity record")

    return dict(schemaVersion=1,kind="finitePersistedEpochTransitionEvidence",prior=prior,
                restored=restored,firstFill=first_fill,latest=latest,authority=observed_authority,
                lateFault=historical_fault,lateFaultAuthority=observed_fault,refusedFirst=list(invalid),
                killedBeforeReplacementHeldPrior=True)

if __name__=="__main__":
    replay,preview=map(lambda v:Path(v).resolve(strict=True),sys.argv[1:3])
    with TemporaryDirectory() as temp:report=verify(replay,preview,Path(temp))
    evidence=enc(report)+b"\n"
    if len(sys.argv)>3:
        with Path(sys.argv[3]).open("xb") as file:file.write(evidence)
    print("PASS: persisted exact restart proof, actual paced cut/fill, canonical and failed authority, pre-replace kill; SHA-256",sha(evidence))
