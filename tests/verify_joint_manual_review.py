"""Verify manually selected Joint cuts through the existing native producers and GTK callbacks."""
from contextlib import contextmanager
from decimal import Decimal
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_current_stream_advisory import EXPECTED, actual_bars
from verify_explorer_history import PREVIEW, ROOT, assert_prefix, draw, fake, sha, start
from verify_joint_paper_operator import CUTS, RUN, products
from verify_native_reattach_gtk import Driver, TITLES, queued

HEAD = "--native-joint-review-plan"
GTK = "--gtk-joint-review"
TRACE = (
    "review:0:0:0:-:-:-:-", "review:1:2:2:50%:50%:0%:0%", "review:2:4:4:-:-:-:100%",
    "review:3:6:4:33.3333%:33.3334%:33.3333%:-", "review:4:0:0:-:-:-:-",
    "review:3:6:4:33.3333%:33.3334%:33.3333%:-", "review:2:4:4:-:-:-:100%", "closed",
)
MARKER = "Recorded Joint review · read only · r"


def read_plan(raw, frames, tape, clock):
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1
    body = json.loads(raw,parse_float=Decimal)
    assert body | {"revisions":[]} == dict(schemaVersion=1,kind="omarchyJointHistoricalReview",
        historicalOnly=True,controlsAvailable=False,initialRevision=0,revisions=[])
    for i,(item,raw_frame,cut) in enumerate(zip(body["revisions"],frames,CUTS,strict=True)):
        f=json.loads(raw_frame[4:])
        snap=f["snapshot"]
        state=snap["state"]
        assert i==item["revision"]==snap["revision"]
        assert item["previousRevision"]==(i-1 if i else None)
        assert item["nextRevision"]==(i+1 if i<4 else None)
        plan=item["plan"]
        assert not plan["controlsAvailable"] and plan["selectedRunId"]==RUN
        assert plan["cursor"]==dict(status="selectedHistoricalFixture",runId=RUN,epoch=snap["epoch"],
                                     revision=i,snapshotSha256=f["snapshotSha256"])
        rows=plan["initialWindows"]
        assert [w["title"] for w in rows]==TITLES
        assert all(w["body"].startswith(f"{MARKER}{i}\n") for w in rows)
        assert all("Local input ended:" not in w["body"] and "CURRENT LOCAL PAPER CURSOR" not in w["body"] for w in rows)
        x,paper,d,live=rows
        assert f'Held units: {state["heldUnits"]}' in paper["body"]
        assert f'Reserved buy units: {state["contingentBuyUnits"]}' in paper["body"]
        assert f'Replay input completed: {"yes" if i==4 else "no"}' in paper["body"]
        assert "Live view unavailable." in live["body"]
        assert not any("recordedQuotes" in w for w in (paper,d,live))
        assert not any("recordedForecast" in w or "recordedNativeRule" in w for w in (x,paper,live))
        if cut is None:
            assert "recordedQuotes" not in x and "recordedForecast" not in d and "recordedNativeRule" not in d
            assert ("Recorded start" if i==0 else "Recorded replay complete") in x["body"]
        else:
            segments=assert_prefix(x["recordedQuotes"],cut,tape,clock)
            assert len(x["recordedQuotes"]["rows"])==cut and f"physical line {cut}" in x["body"]
            if i==3: assert segments==[[2,3],[7]]
            assert [w["barText"] for w in d["recordedForecast"]["rows"]]==(
                {1:["50%","50%","0%"],2:[],3:["33.3333%","33.3334%","33.3333%"]}[i])
            assert d["recordedNativeRule"]["percent"]=={1:0,2:100,3:None}[i]
            if i==2:
                assert state["heldUnits"]==0 and state["contingentBuyUnits"]==4
                assert d["recordedForecast"]["abstainReason"]=="lateReceipt"


@contextmanager
def interactive(preview, proofs, env):
    r,w=os.pipe()
    with os.fdopen(r,"rb",buffering=0) as control, os.fdopen(w,"wb",buffering=0) as writer:
        with subprocess.Popen(["dotnet",preview,GTK,*proofs],env=dict(env,EGM_GTK_ABI_CONTROL_FD=str(r)),
                              pass_fds=(r,),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
            control.close()
            try:
                yield p,Driver(p,writer)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)


def direct(preview,proofs,abi):
    with interactive(preview,proofs,abi) as (p,gui):
        assert [gui.line(time.monotonic()+10) for _ in range(3)]==["backend:wayland","init","ready"]
        # The next redraw/reopen must use stored exact figures, not read those same paths again.
        for proof in proofs:
            proof.write_bytes(b"invalid after managed capture\n")
        def at(rev,detail=2,chart=0):
            windows=gui.dump()
            opened={i:w for i,w in windows.items() if w[0]}
            assert len(opened)==4 and [w[3] for w in windows.values()][:4]==TITLES
            assert all(w[4].startswith(f"{MARKER}{rev}\n") for w in opened.values())
            actual_bars(gui,detail,EXPECTED[rev])
            d=draw(gui,chart)
            assert len(d[2])==[0,2,4,6,0][rev]
            layout=[x for x in gui.call("layout") if x.startswith(f"viewport:{detail}:")]
            assert len(layout)==1
            text=bytes.fromhex(layout[0].split(":")[4]).decode()
            assert text.startswith(f"{MARKER}{rev}\n")
            return windows,d,layout[0].split(":")[2:4]

        begin=at(0)
        assert not gui.call("activate 3 Previous recorded cut") and at(0)==begin
        assert not gui.call("activate 1 Next recorded cut")
        one=at(1)
        assert one[1][2]==[(150.0,168.0),(150.0,12.0)]
        assert not gui.call("activate 2 Next recorded cut")
        two=at(2)
        assert two[2][0]==one[2][0] and int(two[2][1])==int(one[2][1])+1
        assert not gui.call("activate 1 Detail") and at(2)[2]==two[2] # presenting does not reset selection/buffer
        assert not gui.call("close 2")
        assert not gui.call("activate 0 Next recorded cut")
        assert not gui.call("activate 3 Detail")
        three=at(3,4)
        assert three[2][0]!=two[2][0] and three[2][1]=="1"
        assert not gui.call("activate 4 Next recorded cut")
        end=at(4,4)
        assert not gui.call("activate 3 Next recorded cut") and at(4,4)==end
        assert not gui.call("activate 0 Previous recorded cut")
        assert at(3,4)[1][1:]==three[1][1:]
        assert not gui.call("activate 1 Previous recorded cut")
        assert at(2,4)[1][1:]==two[1][1:]
        for i in (0,1,3): assert not gui.call(f"close {i}")
        assert gui.call("close 4")==["quit"]
        assert p.wait(timeout=5)==0 and not p.stderr.read() and not p.stdout.read() # no timer guard/removal.


def wait(predicate, p=None):
    limit=time.monotonic()+12
    while not predicate():
        assert time.monotonic()<limit and (p is None or p.poll() is None)
        time.sleep(.01)


def verify_trace(path):
    rows=path.read_text().splitlines()
    assert len(rows)==1+len(TRACE) and rows[0].startswith("ready:")
    assert tuple(rows[1:])==TRACE,rows


def native_cleanup(args,env,work):
    trace=work/"wait for parent signal"
    with subprocess.Popen([*args,"--gtk"],env=dict(env,EGM_JOINT_REVIEW_ABI_TRACE=str(trace),
                          EGM_JOINT_REVIEW_ABI_WAIT="1"),stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
        try:
            wait(lambda:trace.exists() and trace.stat().st_size>0,p)
            child=int(trace.read_text().split(":")[1])
            assert Path(f"/proc/{child}").exists()
            p.send_signal(signal.SIGTERM)
            assert p.wait(timeout=5)==143 and not Path(f"/proc/{child}").exists()
            assert not p.stdout.read() and not p.stderr.read()
        finally:
            if p.poll() is None: p.kill()
    assert not list(Path(env["TMPDIR"]).iterdir())


def stalled_delivery(args,env):
    with subprocess.Popen(args,env=env,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
        try:
            ceiling=fcntl.fcntl(p.stdout,fcntl.F_SETPIPE_SZ,4096)
            wait(lambda:queued(p.stdout.fileno())==ceiling,p)
            p.send_signal(signal.SIGTERM)
            assert p.wait(timeout=5)==143 # no reader drank even one byte before clean exit.
            assert len(p.stdout.read())==ceiling and not p.stderr.read()
        finally:
            if p.poll() is None: p.kill()
    assert not list(Path(env["TMPDIR"]).iterdir())


def main(evidence,report_out):
    compiler=shutil.which("cc")
    assert compiler
    with TemporaryDirectory(prefix="egm-joint-manual-review-") as root:
        work=Path(root)
        proofs,frames,tape,clock=products(evidence,work)
        preview=evidence/PREVIEW
        proof=start(["dotnet",preview,HEAD,*proofs],cwd=work)
        assert proof.returncode==0 and not proof.stderr,proof
        read_plan(proof.stdout,frames,tape,clock)
        abi=fake(work/"native control",compiler,"-DSTREAM_ADVISORY")
        for i,pinned in enumerate(proofs):
            old=pinned.read_bytes()
            pinned.write_bytes(old[:-1]+bytes([old[-1]^1]))
            r=start(["dotnet",preview,GTK,*proofs],env=abi,cwd=work)
            assert r.returncode==1 and not r.stdout and b"could not verify" in r.stderr,r
            pinned.write_bytes(old)
        bad=fake(work/"incomplete ABI",compiler,"-DSTREAM_ADVISORY","-DNO_EXPLORER_STATUS")
        r=start(["dotnet",preview,GTK,*proofs],env=bad,cwd=work)
        assert r.returncode==3 and not r.stdout and b"no display initialized" in r.stderr,r
        direct(preview,proofs,abi)
        launcher=[sys.executable,"-B",ROOT/"ops/omarchy_joint_paper.py",evidence,
                  sha((evidence/"demo-build.sha256").read_bytes()),"--review"]
        temp=work/"private staging"
        temp.mkdir(mode=0o700)
        env=dict(os.environ,TMPDIR=str(temp))
        for v in ("DISPLAY","WAYLAND_DISPLAY","WAYLAND_SOCKET"): env.pop(v,None)
        good=start(launcher,env=env,cwd=work)
        assert good.returncode==0 and not good.stderr and good.stdout==proof.stdout
        refused=start([*launcher,"--gtk"],env=env,cwd=work)
        assert refused.returncode==3 and not refused.stdout and b"local Linux Wayland" in refused.stderr,refused
        actual=fake(work/"owned launcher ABI",compiler,"-DSTREAM_ADVISORY","-DREVIEW_LAUNCHER")
        trace=work/"actual native callback trace"
        gui=dict(actual,TMPDIR=str(temp),EGM_JOINT_REVIEW_ABI_TRACE=str(trace))
        display=start([*launcher,"--gtk"],env=gui,cwd=work)
        assert display.returncode==0 and not display.stdout and not display.stderr,display
        verify_trace(trace)
        assert not list(temp.iterdir())
        native_cleanup(launcher,gui,work)
        stalled_delivery(launcher,env)
        report_out.write_bytes(proof.stdout)
    print("PASS: exact historical Joint cuts, independent multi-window manual callbacks/reopen and verified clean portable-ready pipeline.")


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
