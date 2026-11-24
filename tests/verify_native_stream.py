"""Headless native stream presentation, stale evidence and close while real stdin remains open."""
import json
import os
from hashlib import sha256
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory


FIX=Path(__file__).resolve().parents[1]/"fixtures"
REFERENCE="957e777557f9a11332088e3167483ffe0f676453ff85d9d60bf190b223a27a88"


def check(value,error):
    if not value: raise AssertionError(error)


def verify(replay,preview,root,evidence=None):
    files=[FIX/"synthetic-quotes.jsonl","--scenario",FIX/"synthetic-risk-scenario.json","--policy",FIX/"synthetic-risk-policy.json"]
    env=dict(os.environ,TZ="UTC",LANG="C",XDG_RUNTIME_DIR=str(root))
    for key in ("DISPLAY","WAYLAND_DISPLAY","WAYLAND_SOCKET"): env.pop(key,None)
    def run(args,**kw):
        return subprocess.run(args,capture_output=True,env=kw.pop("env",env),timeout=12,**kw)
    producer=run(["dotnet",replay,"snapshot-pipe",*files,"--max-quote-age-ms","250"])
    check(producer.returncode==0,producer)
    def decode(data):
        parts=[]
        while data:
            n=struct.unpack_from(">I",data)[0]
            check(len(data)>=n+4,"Unexpected producer frame")
            parts.append(data[:n+4]);data=data[n+4:]
        return parts
    frames=decode(producer.stdout)
    current=lambda n: json.loads(frames[n][4:])
    run_id=current(0)["snapshot"]["runId"]
    command=["dotnet",preview,"--native-stream-plan",run_id]
    p=run(command,input=producer.stdout)
    check(p.returncode==0 and not p.stderr,p)
    report=json.loads(p.stdout)
    summary=report["finalPlan"]
    check(report["kind"]=="nativePipeWindowPlans" and report["endReason"]=="endOfStream" and
          report["completeBeforeEnd"] and len(report["updates"])==14,"Native headless stream completion")
    check([x["plan"]["cursor"]["revision"] for x in report["updates"]]==[None,*range(13)] and
          [x["framesRead"] for x in report["updates"]]==list(range(14)),"Native plans failed to follow actual revisions")
    start=report["updates"][0]["plan"]["initialWindows"][1]["body"]
    opening=report["updates"][5]["plan"]
    paper=opening["initialWindows"][1]["body"]
    check("No validated snapshot" in start and "Held units:" not in start and
          "Held units: 2" in paper and "Reserved buy units: 2" in paper and "Working order: B" in paper,
          "Native buffer changed real exposure or invented bootstrap values")
    check("Type: requestCancel" in opening["initialWindows"][2]["body"],"Native detail did not update")
    check(summary["cursor"]["status"]=="staleLastKnown" and summary["cursor"]["revision"]==12 and
          summary["cursor"]["snapshotSha256"]==current(12)["snapshotSha256"] and
          "Stale last-known snapshot" in summary["initialWindows"][1]["body"] and
          "Local input ended: endOfStream" in summary["initialWindows"][1]["body"] and
          "Replay input completed: yes" in summary["initialWindows"][1]["body"] and
          "Live view unavailable" in summary["initialWindows"][3]["body"],
          "EOF rendered fresh or erased last known")
    check(run(command,input=producer.stdout,env=dict(env,TZ="America/New_York")).stdout==p.stdout,"Native plan timezone")
    digest=sha256(p.stdout).hexdigest()
    check(digest==REFERENCE,"Native stream reference digest")

    for last,reason in [(b"","endOfStream"),(frames[5][:-1],"truncatedPayload"),
                        (struct.pack(">I",2049),"invalidSize")]:
        bad=run(command,input=b"".join(frames[:5])+last)
        d=json.loads(bad.stdout)
        body=d["finalPlan"]["initialWindows"][1]["body"]
        check(bad.returncode==1 and not d["completeBeforeEnd"] and d["endReason"]==reason and
              d["finalPlan"]["cursor"]["snapshotSha256"]==current(4)["snapshotSha256"] and
              "Held units: 2" in body and "Reserved buy units: 2" in body and
              f"Local input ended: {reason}" in body and "Stale last-known snapshot" in body,
              "Native projection dropped the last validated position on stream failure")

    r=run(["dotnet",preview,"--gtk-stream",run_id],input=frames[0])
    check(r.returncode==3 and not r.stdout and b"no GTK initialization" in r.stderr,
          "Headless native stream attempted a display")

    # The actual worker reaches a second-read boundary while the writer stays open. Do not signal EOF
    # or release another frame; a close implementation waiting on stdin cannot pass this check.
    with subprocess.Popen(command+["--close-check"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,env=env) as client:
        client.stdin.write(frames[4]);client.stdin.flush()
        try:
            check(client.wait(timeout=12)==0,"Worker blocked preview close while a writer kept stdin open")
            r,stderr=client.stdout.read(),client.stderr.read()
        finally:
            if client.poll() is None: client.kill()
            client.stdin.close()
        check(not stderr,stderr)
    cancelled=json.loads(r)
    before,after=cancelled["before"],cancelled["after"]
    check(cancelled["kind"]=="nativePipeCancellationCheck" and before["readPending"] and before["frames"]==1 and
          before["projection"]["cursor"]["status"]=="validatedSnapshot" and before["endReason"] is None and
          after["frames"]==before["frames"] and after["version"]==before["version"]+1 and
          not after["readPending"] and after["endReason"]=="cancelled" and
          dict(after["projection"]["cursor"],status="validatedSnapshot")==before["projection"]["cursor"] and
          after["projection"]["state"]==before["projection"]["state"] and
          "Local input ended: cancelled" in cancelled["plan"]["initialWindows"][1]["body"],
          "Close failed to suppress updates while preserving stale data")
    if evidence:
        with evidence.open("xb") as f: f.write(p.stdout)
        with evidence.with_name("native-stream-close.json").open("xb") as f: f.write(r)
    print(f"PASS: actual frames update native plans; stale EOF/failure; a pending stdin read did not block close; SHA-256 {digest}")


if __name__=="__main__":
    with TemporaryDirectory() as d:
        verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True),Path(d),
               Path(sys.argv[3]) if len(sys.argv)>3 else None)
