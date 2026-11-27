"""Causal offline authority, same-epoch latest file, and actual crash/fault checks."""
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_snapshot_pipe import FIX, RISK, TIMEOUT, check, enc, framed, sha
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops"))
from latest_snapshot import Codec, HistoricalReader, LATEST, PENDING, Publisher, drain, open_directory, open_regular, raw_write, run

def verify(replay,preview,work):
    q,s,p = [FIX/f for f in ("synthetic-quotes.jsonl","synthetic-risk-scenario.json","synthetic-risk-policy.json")]
    env = dict(os.environ, TZ="UTC", LC_ALL="C")
    complete_diag=b"Snapshot pipe completed at revision 12; risk SHA-256 "+RISK+b".\n"
    def command(q,s,p):
        return ["dotnet",replay,"snapshot-pipe",q,"--scenario",s,"--policy",p,"--max-quote-age-ms","250"]

    def unpack(data):
        frames=[]
        while data:
            n,=struct.unpack(">I",data[:4])
            check(0<n<=2048 and len(data)>=n+4,"Bad fixture frames")
            frames.append(data[:n+4])
            data=data[n+4:]
        return frames

    canonical=subprocess.run(command(q,s,p),capture_output=True,timeout=TIMEOUT,env=env)
    check(canonical.returncode==0 and canonical.stderr==complete_diag, canonical)
    expected=unpack(canonical.stdout)
    authoritative=[json.loads(frame[4:]) for frame in expected]
    check([x["snapshot"]["revision"] for x in authoritative]==list(range(13)), "Canonical revision series")
    check(authoritative[4]["snapshot"]["state"]["heldUnits"]==2 and
          authoritative[4]["snapshot"]["state"]["contingentBuyUnits"]==2,"Canonical cut lacks open exposure")
    pin=authoritative[0]["snapshot"]
    codec=Codec(preview,pin["runId"],pin["epoch"])

    @contextmanager
    def directory(name):
        path=work/name
        path.mkdir(mode=0o700)
        fd=open_directory(path)
        try: yield path, fd
        finally: os.close(fd)

    @contextmanager
    def barrier_publisher(fd, revision):
        gate,release=os.pipe()
        try:
            with Publisher(fd,preview,pin["runId"],pin["epoch"],revision,gate) as pub:
                os.close(gate);gate=None
                yield pub,release
        finally:
            if gate is not None: os.close(gate)
            os.close(release)

    def barrier(pub):
        check(select.select([pub.read_fd],[],[],TIMEOUT)[0] and os.read(pub.read_fd,1)==b"B",
              "No real pre-rename publisher barrier")

    def exact_read(src, count):
        data=bytearray()
        deadline=time.monotonic()+TIMEOUT
        while len(data)<count:
            check(select.select([src],[],[],max(0,deadline-time.monotonic()))[0], "Blocked fixture prefix")
            block=os.read(src.fileno(),count-len(data))
            check(block,"Producer ended before fixture prefix")
            data.extend(block)
        return bytes(data)

    def accepted(fd, revision):
        got=HistoricalReader(fd,codec).read()
        check(got==dict(status="historical",frame=authoritative[revision]),got)
        return got

    # Causal check: drain exactly through r4, then require more output bytes than the
    # actual pipe can hold. Producer must still be alive before any further drain.
    # Keep publisher blocked before rename until the same real engine has exited.
    with directory("causal") as (path,fd), barrier_publisher(fd,4) as (publisher,release):
        with subprocess.Popen(command(q,s,p),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,pipesize=4096,bufsize=0,env=env) as authority:
            try:
                capacity=fcntl.fcntl(authority.stdout,fcntl.F_GETPIPE_SZ)
                prefix=b"".join(expected[:5])
                check(capacity==4096 and len(canonical.stdout)-len(prefix)>capacity, "Producer could finish before drain")
                check(exact_read(authority.stdout,len(prefix))==prefix,"Unexpected canonical authority prefix")
                publisher.offer(expected[4]);barrier(publisher)
                check(authority.poll() is None and publisher.child.poll() is None and
                      (path/PENDING).read_bytes()==expected[4][4:] and
                      HistoricalReader(fd,codec).read()==dict(status="noSnapshot",frame=None),
                      "Blocked publisher was not held at the genuine pre-rename r4 point")
                result=drain(authority,publisher,received=5)
                check(result.exit_code==0 and result.diagnostic==complete_diag and result.received==13 and
                      publisher.inflight and publisher.waiting==expected[12] and publisher.acks==0 and
                      publisher.coalesced==7 and (path/PENDING).read_bytes()==expected[4][4:] and
                      not (path/LATEST).exists(),"Disk-side barrier prevented authority completion or leaked partial record")
                os.write(release,b"R")
                outcome=publisher.finish()
                check(outcome==dict(status="published",acknowledgments=2,coalesced=7),outcome)
                latest=accepted(fd,12)
                # A separate reader process starts here and gets only current published bytes.
                inspector=subprocess.run([sys.executable,Path(__file__).resolve().parents[1]/"ops/latest_snapshot.py",
                    "inspect",path,preview,pin["runId"],pin["epoch"]],capture_output=True,timeout=TIMEOUT,env=env)
                check(inspector.returncode==0 and not inspector.stderr and json.loads(inspector.stdout)==latest,
                      "Fresh reader needed replay or invented a live status")
            finally:
                if authority.poll() is None: authority.kill(); authority.wait(timeout=TIMEOUT)

    with directory("no-frame") as (path,fd), Publisher(fd,preview,pin["runId"],pin["epoch"]) as idle:
        check(idle.finish()==dict(status="noSnapshot",acknowledgments=0,coalesced=0) and not (path/LATEST).exists(),
              "An empty stream was called a publication")

    # Actual crash after file fsync and before rename: a pre-existing exact r4 still
    # survives; even a new reader cannot mistake separately staged bytes for latest.
    with directory("crash") as (path,fd):
        with Publisher(fd,preview,pin["runId"],pin["epoch"]) as seed:
            seed.offer(expected[4])
            check(seed.finish()["status"]=="published","Could not publish prior coherent revision")
        prior=accepted(fd,4)
        with barrier_publisher(fd,5) as (publisher,release):
            publisher.offer(expected[5]);barrier(publisher)
            check((path/PENDING).read_bytes()==expected[5][4:] and accepted(fd,4)==prior,
                  "Pending r5 became visible as latest")
            with Publisher(fd,preview,pin["runId"],pin["epoch"]) as competing:
                competing.offer(expected[5])
                check(competing.finish()["status"]=="failed","Competing publisher acquired the lock")
            publisher.child.kill()
            check(publisher.child.wait(timeout=TIMEOUT)<0,"No real process crash")
            failure=publisher.finish()
            check(failure["status"]=="failed" and accepted(fd,4)==prior and
                  (path/PENDING).read_bytes()==expected[5][4:],"Writer crash damaged coherent prior record")

    # One already-open prior FD may still read the old coherent inode after atomic
    # replacement, while the next open sees the new fully validated record.
    with directory("readers") as (path,fd):
        raw_write(fd,expected[4][4:],lambda:None)
        previous_fd=open_regular(fd,LATEST,os.O_RDONLY,allow_replaced=True)
        reader=HistoricalReader(fd,codec)
        first_read=reader.read()
        check(first_read==dict(status="historical",frame=authoritative[4]),"Initial read")
        first_read["frame"]["snapshot"]["state"]["heldUnits"]=0
        check(reader.read()==dict(status="historical",frame=authoritative[4]),"Caller changed retained evidence")
        try:
            raw_write(fd,expected[5][4:],lambda:None)
            check(os.read(previous_fd,2049)==expected[4][4:] and
                  reader.read()==dict(status="historical",frame=authoritative[5]),"Torn or mixed frame at replace")
        finally:
            os.close(previous_fd)

        forged=json.loads(expected[5][4:])
        forged["snapshot"]["state"]["heldUnits"]-=1
        forged["snapshot"]["state"]["contingentBuyUnits"]+=1
        forged["snapshotSha256"]=sha(enc(forged["snapshot"]))
        bad=(
            expected[4][4:],                            # rollback, with a kept watermark
            enc(forged),                                # same-revision coherent conflict
            expected[6][4:-1],                          # truncated/corrupt
            b"x"*2049,                                   # oversize
        )
        for raw in bad:
            raw_write(fd,raw,lambda:None)
            got=reader.read()
            check(got==dict(status="staleLastKnown",frame=authoritative[5]),got)
        for kind in ("symlink","fifo","hardlink"):
            os.unlink(path/LATEST)
            other=path/"other";other.write_bytes(expected[6][4:]);other.chmod(0o600)
            if kind=="symlink": (path/LATEST).symlink_to(other)
            elif kind=="fifo": os.mkfifo(path/LATEST,0o600)
            else: os.link(other,path/LATEST)
            check(reader.read()==dict(status="staleLastKnown",frame=authoritative[5]) and
                  HistoricalReader(fd,codec).read()==dict(status="noSnapshot",frame=None),kind)
        raw_write(fd,expected[6][4:],lambda:None)
        check(reader.read()==dict(status="historical",frame=authoritative[6]),"Couldn't recover from corruption")
        wrong_epoch=Codec(preview,pin["runId"],"different-epoch")
        check(HistoricalReader(fd,wrong_epoch).read()==dict(status="noSnapshot",frame=None),
              "A stored frame crossed epoch pin")

    # Different immutable fixture manifest with a genuine tail quote failure. A
    # clean relay EOF and successful file publication cannot imply authority success.
    fault_q,fault_s,fault_p=[work/f for f in ("late-tape","late-scenario","late-policy")]
    fault_q.write_bytes(q.read_bytes()+b"{}\n")
    fault_s.write_bytes(enc(dict(json.loads(s.read_bytes()),quoteSha256=sha(fault_q.read_bytes()))))
    fault_p.write_bytes(enc(dict(json.loads(p.read_bytes()),quoteSha256=sha(fault_q.read_bytes()),
                                 scenarioSha256=sha(fault_s.read_bytes()))))
    source=subprocess.run(command(fault_q,fault_s,fault_p),capture_output=True,timeout=TIMEOUT,env=env)
    fault_frames=unpack(source.stdout)
    want_fault=json.loads(fault_frames[-1][4:])
    x=want_fault["snapshot"]
    check(source.returncode==1 and b"faulted after revision 11:" in source.stderr and b"risk SHA-256" not in source.stderr and
          x["revision"]==11 and not x["state"]["complete"] and x["runId"]!=pin["runId"],source)
    with directory("fault") as (_,fd):
        result,obs=run(command(fault_q,fault_s,fault_p),fd,preview,x["runId"],x["epoch"])
        got=HistoricalReader(fd,Codec(preview,x["runId"],x["epoch"])).read()
        check(result.exit_code==1 and result.diagnostic==source.stderr and result.received==len(fault_frames) and
              obs["status"]=="published" and got==dict(status="historical",frame=want_fault),
              "Fault was hidden or an incomplete latest projection was called complete")

    return dict(schemaVersion=1,kind="finiteLocalLatestSnapshotEvidence",historical=latest,failedRun=got,
                authority=dict(exitCode=0,revision=12,riskSha256=RISK.decode(),completedBeforePublisherRelease=True),
                causal=dict(pipeCapacity=capacity,bytesAfterStop=len(canonical.stdout)-len(prefix),publication=outcome),
                crash=dict(publisherKilledBeforeReplace=True,retainedRevision=4),
                lateFault=dict(exitCode=1,revision=11,riskSha256=None))

if __name__=="__main__":
    replay,preview=map(lambda v:Path(v).resolve(strict=True),sys.argv[1:3])
    with TemporaryDirectory() as temp:
        report=verify(replay,preview,Path(temp))
    evidence=enc(report)+b"\n"
    if len(sys.argv)>3:
        with Path(sys.argv[3]).open("xb") as output:output.write(evidence)
    print("PASS: finite authority completes before blocked publisher release; latest is coherent and historical; pre-rename process kill preserves prior bytes; SHA-256",sha256(evidence).hexdigest())
