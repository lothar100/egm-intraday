"""Exercise a real finite OS pipe between the paper producer and standalone preview."""
from array import array
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import termios
import time


FIX=Path(__file__).resolve().parents[1]/"fixtures"
REPORT_SHA="a686eeb6c769b400d0ec438a7013ec60d72ce07224d25167feb3833e8b21ed99"
RISK=b"86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
TIMEOUT=12


def check(ok,detail):
    if not ok: raise AssertionError(detail)


def enc(x): return json.dumps(x,separators=(",",":")).encode()
def sha(x): return sha256(x).hexdigest()
def framed(x):
    raw=x if isinstance(x,bytes) else enc(x)
    return struct.pack(">I",len(raw))+raw


def verify_paused_reader(command,frames,control):
    # Keep the reader open without draining it, unlike the closed-reader case.
    with subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,pipesize=4096) as producer:
        try:
            fd=producer.stdout.fileno()
            capacity=fcntl.fcntl(fd,fcntl.F_GETPIPE_SZ)
            atomic_limit=os.fpathconf(fd,"PC_PIPE_BUF")
            # SnapshotFraming writes each header and payload separately.
            sizes=[size for frame in frames for size in (4,len(frame)-4)]
            check(capacity<len(control.stdout) and max(sizes)<=atomic_limit,
                  ("Fixture must exceed pipe capacity in atomic writes",capacity,atomic_limit))
            blocked_at=0
            for size in sizes:
                if blocked_at+size>capacity: break
                blocked_at+=size
            queued=array("i",[0])
            deadline=time.monotonic()+TIMEOUT
            while True:
                fcntl.ioctl(fd,termios.FIONREAD,queued,True)
                check(producer.poll() is None and queued[0]<=blocked_at,
                      ("Producer bypassed expected backpressure",queued[0],blocked_at,producer.returncode))
                if queued[0]==blocked_at: break
                check(time.monotonic()<deadline,("Producer did not reach pipe capacity",queued[0],blocked_at))
                time.sleep(.01)
            out,err=producer.communicate(timeout=TIMEOUT)
            check(producer.returncode==0 and out==control.stdout and err==control.stderr,
                  "Draining the paused reader did not restore the exact frames and terminal risk result")
        finally:
            if producer.poll() is None:
                producer.kill()
                producer.wait(timeout=TIMEOUT)


def verify(replay,preview,work,evidence=None):
    q,s,p=FIX/"synthetic-quotes.jsonl",FIX/"synthetic-risk-scenario.json",FIX/"synthetic-risk-policy.json"
    def engine(mode,extra=(),age=250):
        return ["dotnet",replay,mode,q,"--scenario",s,"--policy",p,*extra,"--max-quote-age-ms",str(age)]
    def run(command,**options):
        return subprocess.run(command,capture_output=True,timeout=TIMEOUT,**options)
    def expected(mode,extra=()):
        r=run(engine(mode,extra))
        check(r.returncode==0 and not r.stderr,(mode,r))
        return r.stdout

    original=json.loads(expected("engine-rehearsal"))
    want=[f["frame"] for f in original["snapshots"]]
    run_id=original["runId"]
    consumer=["dotnet",preview,"--snapshot-stream",run_id]
    def pull(data,zone="UTC"):
        return run(consumer,input=data,env=dict(os.environ,TZ=zone,LANG="C"))

    result=run(engine("snapshot-pipe"))
    binary=result.stdout
    check(result.returncode==0 and b"revision 12" in result.stderr and RISK in result.stderr,result)
    frames=[]
    while binary:
        check(len(binary)>=4,"Producer partial header")
        n=struct.unpack_from(">I",binary)[0]
        check(0<n<=2048 and len(binary)>=4+n,"Producer emitted an invalid bound")
        frames.append(binary[:4+n])
        binary=binary[4+n:]
    check([json.loads(x[4:]) for x in frames]==want and result.stdout==b"".join(map(framed,want)),
          "Pipe producer did not generate the same canonical engine frames")

    def read(r,reason,code,previous,frames=None):
        check(r.returncode==code and r.stdout.count(b"\n")==1 and r.stdout.endswith(b"\n"),r)
        x=json.loads(r.stdout)
        check(x["kind"]=="omarchySnapshotPipe" and x["endReason"]==reason and
              (frames is None or x["frames"]==frames),x)
        c=x["cursor"]
        check(c["status"]==("noSnapshot" if previous is None else "staleLastKnown") and
              c["snapshotSha256"]==(previous and previous["snapshotSha256"]),c)
        check(x["views"][1]["cursor"]==c and x["views"][-1]["status"]=="unavailable","Views diverged")
        check(x["completeBeforeEnd"]==bool(previous and previous["snapshot"]["state"]["complete"]),x)
        return x

    r=pull(result.stdout)
    x=read(r,"endOfStream",0,want[-1],13)
    check(x["applied"]==13 and not x["repeats"] and not x["older"] and not r.stderr and
          sha(r.stdout)==REPORT_SHA and r.stdout==pull(result.stdout,"America/New_York").stdout,
          "Normal EOF report changed")
    # A genuine pipe: consumer stdin is the actual producer process stdout, no staged report or sockets.
    with subprocess.Popen(engine("snapshot-pipe"),stdout=subprocess.PIPE,stderr=subprocess.PIPE) as producer:
        connected=run(consumer,stdin=producer.stdout)
        producer.stdout.close()
        check(producer.wait(timeout=TIMEOUT)==0 and RISK in producer.stderr.read(), "Producer failed in a real pipe")
    check(connected.returncode==0 and connected.stdout==r.stdout,"Actual pipe differed")

    verify_paused_reader(engine("snapshot-pipe"),frames,result)

    # Writes are separated, including within the header and within the first body. Timeout is only a test guard.
    with subprocess.Popen(consumer,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as client:
        for chunk in [result.stdout[:1], result.stdout[1:3], result.stdout[3:12], result.stdout[12:]]:
            client.stdin.write(chunk)
            client.stdin.flush()
            time.sleep(.01)
        client.stdin.close()
        client.stdin=None
        data,err=client.communicate(timeout=TIMEOUT)
        check(client.returncode==0 and data==r.stdout and not err,"Fragmented writes broke framing")

    for suffix,why in [(b"","endOfStream"),(frames[4][:3],"truncatedHeader"),
                       (frames[4][:-1],"truncatedPayload"),(struct.pack(">I",0),"invalidSize"),
                       (struct.pack(">I",2049),"invalidSize"),(framed(b"\xff"),"invalid")]:
        read(pull(b"".join(frames[:4])+suffix),why,1,want[3])
    read(pull(b""),"endOfStream",1,None,0)
    read(pull(frames[0]*1003),"frameCountLimit",1,want[0],1002)
    read(pull(frames[0]*1002+b"\x00"),"frameCountLimit",1,want[0],1002)
    read(pull(frames[-1]+struct.pack(">I",2049)),"invalidSize",1,want[-1],1)
    read(pull(frames[-1]),"endOfStream",0,want[-1],1)  # late attach is not continuity proof
    x=read(pull(frames[0]+frames[3]+frames[3]+frames[1]+frames[-1]),"endOfStream",0,want[-1],5)
    check(x["older"]==1 and x["repeats"]==1,"Old revisions or repeats applied")

    receipt=work/"receipt"
    receipt.write_bytes(expected("engine-checkpoint",["--after-actions","4"]))
    resume=json.loads(expected("engine-resume",["--checkpoint",receipt,"--restart-epoch","pipe-restarted"]))
    # Genuine new epoch frames fail the old attachment; a fresh explicit process can choose the run again.
    restarted=[resume["restored"],*resume["suffix"]]
    read(pull(frames[3]+framed(restarted[0])),"resetRequired",1,want[3])
    read(pull(b"".join(map(framed,restarted))),"endOfStream",0,restarted[-1])
    read(pull(framed(restarted[0])+frames[3]),"resetRequired",1,restarted[0])

    # Both producers complete legitimately, but changing the risk policy changes the
    # selected run. Even its valid terminal frame cannot replace the open original.
    other_policy = work / "other-policy"
    other_policy.write_bytes(enc(dict(json.loads(p.read_bytes()), maxPotentialUnits=5)))
    other = run(["dotnet", replay, "snapshot-pipe", q, "--scenario", s, "--policy", other_policy,
                 "--max-quote-age-ms", "250"])
    check(other.returncode == 0 and b"completed at revision 12" in other.stderr, other)
    alternative = []
    offset = 0
    while offset < len(other.stdout):
        size = struct.unpack_from(">I", other.stdout, offset)[0]
        end = offset + 4 + size
        check(0 < size <= 2048 and end <= len(other.stdout), "Invalid alternate producer frame")
        alternative.append(json.loads(other.stdout[offset + 4:end]))
        offset = end
    check(len(alternative) == len(want), "Alternate policy changed the number of snapshots")
    foreign = alternative[-1]
    foreign_run = foreign["snapshot"]["runId"]
    check(foreign_run != run_id and foreign["snapshot"]["state"]["maxPotentialUnits"] == 5 and
          foreign["snapshot"]["state"]["complete"], "Alternate policy did not yield a distinct completed run")
    read(pull(framed(foreign)), "resetRequired", 1, None, 1)
    open_original = want[4]
    guarded = read(pull(frames[4] + framed(foreign) + frames[-1]), "resetRequired", 1, open_original, 2)
    check(guarded["applied"] == 1 and open_original["snapshot"]["state"]["contingentBuyUnits"] == 2,
          "Wrong-run terminal frame displaced the selected exposure")
    explicitly_selected = run(["dotnet", preview, "--snapshot-stream", foreign_run], input=other.stdout)
    read(explicitly_selected, "endOfStream", 0, foreign, len(alternative))

    # Close the reader before spawn. Terminal risk digest on independent stderr proves full computation,
    # even if the platform console stream suppresses the expected low-level EPIPE.
    reader_fd, writer_fd=os.pipe()
    os.close(reader_fd)
    try:
        with subprocess.Popen(engine("snapshot-pipe"),stdout=writer_fd,stderr=subprocess.PIPE) as producer:
            os.close(writer_fd)
            writer_fd=None
            err=producer.communicate(timeout=TIMEOUT)[1]
            check(producer.returncode==0 and RISK in err and b"completed at revision 12" in err,
                  "A closed observer aborted engine processing")
    finally:
        if writer_fd is not None: os.close(writer_fd)

    # A producer fault is still failure, even with a valid framed prefix and normal frame-boundary EOF.
    prefix_s=json.loads(s.read_bytes())
    prefix_q=q.read_bytes()+b"{}\n"
    q,s,p=work/"quotes",work/"scenario",work/"policy"
    q.write_bytes(prefix_q)
    s.write_bytes(enc(dict(prefix_s,quoteSha256=sha(prefix_q))))
    p.write_bytes(enc(dict(json.loads((FIX/"synthetic-risk-policy.json").read_bytes()),
                           quoteSha256=sha(prefix_q),scenarioSha256=sha(s.read_bytes()))))
    aborted=run(engine("snapshot-pipe"))
    check(aborted.returncode==1 and b"faulted after revision 11" in aborted.stderr and RISK not in aborted.stderr,
          "Producer reported success with invalid tail")
    first_len=struct.unpack_from(">I",aborted.stdout)[0]
    aborted_run=json.loads(aborted.stdout[4:4+first_len])["snapshot"]["runId"]
    last=run(["dotnet",preview,"--snapshot-stream",aborted_run],input=aborted.stdout)
    d=json.loads(last.stdout)
    check(last.returncode==1 and d["endReason"]=="endOfStream" and d["cursor"]["revision"]==11 and
          d["cursor"]["status"]=="staleLastKnown" and not d["completeBeforeEnd"], "Unfinished EOF was called success")
    p.write_bytes(b"{}")
    preflight=run(engine("snapshot-pipe"))
    check(preflight.returncode==1 and not preflight.stdout,"Unpinned producer emitted bytes")
    (work/"snapshot-pipe").write_bytes((FIX/"synthetic-quotes.jsonl").read_bytes())
    legacy=run(["dotnet",replay,"snapshot-pipe","--max-quote-age-ms","250"],cwd=work)
    check(legacy.returncode==0 and sha(legacy.stdout)=="3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755",
          "Legacy file dispatch")
    if evidence:
        with evidence.open("xb") as f: f.write(r.stdout)
    print(f"PASS: real process pipe, paused/closed reader, EOF/truncation/caps, epoch reset and genuine engine fault; SHA-256 {sha(r.stdout)}")


if __name__=="__main__":
    with TemporaryDirectory() as d:
        verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True),Path(d),
               Path(sys.argv[3]) if len(sys.argv)>3 else None)
