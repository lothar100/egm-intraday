"""Exercise the actual native risk+quote producers, public launcher, and GTK/Cairo cut updates."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_native_reattach_gtk import Driver, TITLES, queued

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT/"ops/omarchy_explorer_history.py"
REPLAY = "build/bin/Egm.Replay/release/Egm.Replay.dll"
PREVIEW = "preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
HEADLESS, GTK = "--native-explorer-history-plan", "--gtk-explorer-history"
OUTPUTS = (
    ("snapshot-pipe", 8163, "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae"),
    ("recorded-quote-receipt", 2903, "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c"),
    ("recorded-quote-clock", 3348, "6f8b8c27ae81f288c491907b571e6e332631931f2ef53c7f1feb8cd2d3302e28"),
)
CUTS = (None,2,2,3,4,7,8,13,13,18,18,19,None)
RUN = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747"
EPOCH = "incremental-fixture-epoch"
TIMEOUT = 12


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def start(args, env=None, cwd=ROOT, timeout=TIMEOUT):
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True,
                          stdin=subprocess.DEVNULL, timeout=timeout)


def obtain(evidence, folder):
    paths, args = [], []
    quote = ROOT/"fixtures/synthetic-quotes.jsonl"
    for i,(mode,length,digest) in enumerate(OUTPUTS):
        flags=[mode,quote]
        if not i:
            flags.extend(["--scenario",ROOT/"fixtures/synthetic-risk-scenario.json",
                          "--policy",ROOT/"fixtures/synthetic-risk-policy.json"])
        flags.extend(["--max-quote-age-ms","250"])
        actual=start(["dotnet",evidence/REPLAY,*flags])
        assert actual.returncode==0 and len(actual.stdout)==length and sha(actual.stdout)==digest,actual
        if mode!="snapshot-pipe":
            assert not actual.stderr
        else:
            assert b"Snapshot pipe completed at revision 12; risk SHA-256 86a17d" in actual.stderr
        path=folder/mode
        path.write_bytes(actual.stdout)
        paths.append(path)
        args.append(actual.stdout)
    frames, wire = [], args[0]
    while wire:
        n,=struct.unpack(">I",wire[:4])
        assert 0<n<=2048
        frames.append(wire[:4+n])
        wire=wire[n+4:]
    assert len(frames)==13
    tape,clock=(json.loads(raw,parse_float=Decimal) for raw in args[1:])
    return paths,frames,tape,clock


def line(x):
    return datetime.fromisoformat(x["receivedAtUtc"])


def near(left,right):
    assert abs(left-right)<Decimal("0.000000000000000000000000001"), (left,right)


def assert_prefix(plot, cut, tape, clock):
    r=tape["rows"][:cut]
    assert (plot["firstLine"],plot["lastLine"],plot["status"]) == (
        1,cut,"readyAtActionCut" if r[-1]["result"]=="ready" else "noPriceAtActionCut")
    assert plot["rows"]==r and plot["quoteClock"]["rows"]==clock["rows"][:cut]
    assert plot["quoteClock"]["receiptSha256"]==OUTPUTS[1][2] and plot["receiptSha256"]==OUTPUTS[1][2]
    assert (plot["source"],plot["instrument"],plot["maxQuoteAgeMs"])==("synthetic","DEMO",250)
    assert "receipt time" in plot["horizontalAxis"] and "not engine or live latency" in plot["horizontalAxis"]
    assert "archiveMarkers" not in plot
    eligible=[x for x in r if x["result"]=="ready"]
    lo,hi=min(w["bid"] for w in eligible),max(w["ask"] for w in eligible)
    assert (plot["minPrice"],plot["maxPrice"],plot["readyCount"])==(lo,hi,len(eligible))
    groups=[]
    for quote in eligible:
        if (not groups or groups[-1][-1]["line"]+1!=quote["line"] or
                groups[-1][-1]["sequence"]+1!=quote["sequence"]):
            groups.append([])
        groups[-1].append(quote)
    assert len(plot["segments"])==len(groups)
    for seq,got in zip(groups,plot["segments"],strict=True):
        for q,p in zip(seq,got["points"],strict=True):
            assert (p["line"],p["sequence"],p["bid"],p["ask"])==(q["line"],q["sequence"],q["bid"],q["ask"])
            # Independent source/receipt oracle: timestamps with milliseconds in these exact fixture rows.
            ms=lambda a,b:Decimal(round((line(a)-line(b)).total_seconds()*1000))
            if len(eligible)==1 or line(eligible[0])==line(eligible[-1]):
                near(p["x"],Decimal(".5"))
            else:
                near(p["x"],ms(q,r[0])/ms(r[-1],r[0]))
            near(p["bidY"],(hi-q["bid"])/(hi-lo))
            near(p["askY"],(hi-q["ask"])/(hi-lo))
    return [[p["line"] for p in s["points"]] for s in plot["segments"]]


def cli(evidence, folder, tape, clock):
    manifest=sha((evidence/"demo-build.sha256").read_bytes())
    args=[sys.executable,LAUNCHER,evidence,manifest]
    env=dict(os.environ)
    for key in ("DISPLAY","WAYLAND_DISPLAY","WAYLAND_SOCKET"):
        env.pop(key,None)
    result=start(args,env,cwd=folder)
    assert result.returncode==0 and not result.stderr,result
    rows=[json.loads(x,parse_float=Decimal) for x in result.stdout.splitlines()]
    assert len(rows)==17 and result.stdout.endswith(b"\n")
    expected=[("initial",None),*[("update",i) for i in range(13)],("end",12),("armed",12),("end",12)]
    found={}
    for step,(wanted,rev) in zip(rows,expected,strict=True):
        assert step["stage"]==wanted and step["plan"]["cursor"]["revision"]==rev
        win=step["plan"]["initialWindows"]
        assert [w["title"] for w in win]==TITLES and not step["plan"]["controlsAvailable"]
        assert all("recordedQuotes" not in w for w in win[1:])
        plot=win[0].get("recordedQuotes")
        cut=CUTS[rev] if wanted=="update" else None
        if cut is None:
            assert plot is None
            assert any(label in win[0]["body"] for label in (
                "No chart or current prices", "Replay complete", "quote chart and prices are cleared"))
        else:
            fragments=assert_prefix(plot,cut,tape,clock)
            assert f"physical line {cut}" in win[0]["body"] and "SYNTHETIC PAPER" in win[0]["body"]
            assert f'{tape["rows"][cut-1]["result"]}.' in win[0]["body"]
            found[rev]=plot
            if cut in (4,8):
                assert "No current price at this cut" in win[0]["body"]
                assert plot["rows"][-1]["bid"] is None and plot["rows"][-1]["ask"] is None
            if cut==7:
                assert fragments==[[2,3],[7]]
    assert found[1]==found[2] and found[7]==found[8] and found[9]==found[10]
    assert found[3]["minPrice"]==Decimal("100") and found[3]["maxPrice"]==Decimal("100.03")
    # Physical order is authoritative even when the next line had the same receipt timestamp.
    assert found[4]["rows"][-1]["receivedAtUtc"]==tape["rows"][4]["receivedAtUtc"]
    assert len(found[4]["rows"])==4 and found[4]["rows"][-1]["result"]=="duplicate"
    assert found[10]["lastLine"]==18 and found[11]["lastLine"]==19
    tied=found[11]["segments"][-1]["points"]
    assert [p["line"] for p in tied]==[18,19] and [p["x"] for p in tied]==[1,1]
    assert tied[0]["bid"]!=tied[1]["bid"] and tied[0]["ask"]!=tied[1]["ask"]
    no_display=start([*args,"--gtk"],env,cwd=folder)
    assert no_display.returncode==3 and not no_display.stdout and b"local Linux Wayland" in no_display.stderr
    wrong=start([sys.executable,LAUNCHER,evidence,"0"*64,"--gtk"],env,cwd=folder)
    assert wrong.returncode==1 and not wrong.stdout and b"independent, already tested build" in wrong.stderr
    return args


def seal(frame, *, epoch=None, line=None):
    snap=deepcopy(json.loads(frame[4:])["snapshot"])
    if epoch is not None:
        snap["epoch"]=epoch
    if line is not None:
        snap["state"]["lastAction"]["line"]=line
    native=lambda x:json.dumps(x,ensure_ascii=True,separators=(",",":")).encode()
    wire=native(dict(snapshot=snap,snapshotSha256=sha(native(snap))))
    return struct.pack(">I",len(wire))+wire


def fake(root,compiler,*defines):
    root.mkdir()
    binary=root/"libgtk-3.so.0"
    subprocess.run([compiler,"-std=c11","-Wall","-Wextra","-Werror","-shared","-fPIC","-DEXPLORER_HISTORY",
                    *defines,ROOT/"tests/fake_native_reattach_gtk.c","-o",binary],
                   capture_output=True,check=True,timeout=TIMEOUT)
    for lib in ("libgdk-3.so.0","libglib-2.0.so.0","libgobject-2.0.so.0","libcairo.so.2"):
        (root/lib).symlink_to(binary.name)
    env=dict(os.environ,LD_LIBRARY_PATH=str(root),XDG_RUNTIME_DIR=str(root),WAYLAND_DISPLAY="offline-explorer-fixture")
    env.pop("WAYLAND_SOCKET",None)
    return env


@contextmanager
def attach(preview, proofs, env, mode=GTK):
    with ExitStack() as fds:
        def pipe():
            r,w=os.pipe()
            return (fds.enter_context(os.fdopen(r,"rb",buffering=0)),fds.enter_context(os.fdopen(w,"wb",buffering=0)))
        start_, first=pipe()
        spare, new=pipe()
        control, send=pipe()
        p=subprocess.Popen(["dotnet",preview,mode,str(start_.fileno()),str(spare.fileno()),*proofs],
                           env=dict(env,EGM_GTK_ABI_CONTROL_FD=str(control.fileno())),
                           pass_fds=(start_.fileno(),spare.fileno(),control.fileno()),
                           stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        with p:
            start_.close()
            control.close()
            try:
                yield p,Driver(p,send),first,new,spare
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)


def ready(gui):
    assert [gui.line(time.monotonic()+TIMEOUT) for _ in range(4)]==[
        "backend:wayland","init","timer-install:50","ready"]
    assert [x[3] for x in gui.dump().values()]==TITLES


def draw(gui, index):
    output=gui.call(f"draw {index}")
    assert len(output)==1
    kind,w,queue,dots,n,*positions=output[0].split(":")
    assert kind=="paint" and int(w)==index and int(dots)==len(positions)
    return int(queue),int(n),[tuple(map(float,position.split(","))) for position in positions]


def await_draw(gui,index,until):
    # No timer callback: actual native draw/menu paths have to see the newest confirmed state.
    deadline=time.monotonic()+TIMEOUT
    while time.monotonic()<deadline:
        projection=draw(gui,index)
        windows=gui.dump()
        if until(windows,projection):
            return projection
        time.sleep(.005)
    raise AssertionError("Explorer draw did not see newest matched or stale state without a timer tick.")


def main_display(preview, proofs, raw, shim):
    with attach(preview,proofs,shim) as (p,gui,first,next_,spare):
        ready(gui)
        original=gui.call("areas")
        assert len(original)==1 and original[0].startswith("area:0:")
        assert draw(gui,0)==(0,0,[])
        first.write(raw[1])
        mark1=await_draw(gui,0,lambda w,v:"physical line 2" in w[0][4] and len(v[2])==2)
        assert mark1[2]==[(150.0,168.0),(150.0,12.0)]
        first.write(raw[2])
        mark2=await_draw(gui,0,lambda w,v:"Revision: 2" in w[0][4])
        assert mark1==mark2 # Same physical cut does not queue another scale update.
        for width,height in ((24,180),(300,24),(0,0)):
            assert not gui.call(f"size 0 {width} {height}")
            assert draw(gui,0)==(mark1[0],0,[]), "Tiny allocation must erase the previous persistent pixels"
            assert not gui.call("size 0 300 180")
            assert draw(gui,0)==mark1
        first.close()
        stale=await_draw(gui,0,lambda w,v:"endOfStream" in w[0][4] and not v[2])
        assert stale[0]==mark1[0]+1 and stale[1]==0
        assert not gui.call("close 0")
        assert not gui.call("activate 1 Explorer")
        reopened=gui.call("areas")
        assert len(reopened)==1 and reopened[0].startswith("area:4:") and reopened!=original
        assert draw(gui,4)==(0,0,[])
        assert not gui.call("activate 1 Reattach read-only input")
        assert next_.write(raw[2])==len(raw[2])
        await_draw(gui,4,lambda w,v:queued(spare.fileno())==0 and "endOfStream" not in w[4][4] and not v[2])
        assert "Stale input" in gui.dump()[4][4]
        assert next_.write(raw[3])==len(raw[3])
        advanced=await_draw(gui,4,lambda w,v:"Revision: 3" in w[4][4] and len(v[2])==4)
        assert advanced[1]==4 and [x[0] for x in advanced[2]]==[150.,288.,150.,288.]
        assert [x[1] for x in advanced[2]]==[168.,116.,64.,12.]
        next_.write(raw[2]) # Old confirmed input does not roll back the matched cut.
        await_draw(gui,4,lambda w,v:queued(spare.fileno())==0)
        assert draw(gui,4)==advanced and "Revision: 3" in gui.dump()[4][4]
        next_.write(raw[12])
        ended=await_draw(gui,4,lambda w,v:"Replay complete" in w[4][4] and not v[2])
        assert ended[1:]==(0,[])
        for i in (1,2,3):
            assert not gui.call(f"close {i}")
        assert gui.call("close 4")==["quit"]
        assert gui.line(time.monotonic()+TIMEOUT)=="timer-remove:23"
        assert p.wait(timeout=TIMEOUT)==0 and not p.stderr.read()

    for corrupted,accepted in ((seal(raw[1],line=19),True),(seal(raw[1],epoch="successor"),False)):
        with attach(preview,proofs,shim) as (p,gui,first,_,_):
            ready(gui)
            first.write(corrupted)
            note="No chart or prices bound" if accepted else "resetRequired"
            caught=await_draw(gui,0,lambda w,v:note in w[0][4])
            assert not caught[2] and caught[1]==0
            for i in (0,1,2):
                assert not gui.call(f"close {i}")
            assert gui.call("close 3")==["quit"]
            assert gui.line(time.monotonic()+TIMEOUT)=="timer-remove:23"
            assert p.wait(timeout=TIMEOUT)==0 and not p.stderr.read()


def refuse_native(preview,proofs,raw,folder,good,cc):
    for flag in ("-DNO_EXPLORER_QUEUE","-DNO_EXPLORER_CAIRO","-DNO_EXPLORER_STATUS"):
        env=fake(folder/flag,cc,flag)
        with attach(preview,proofs,env) as (p,_,_,_,_):
            out,err=p.communicate(timeout=TIMEOUT)
            assert p.returncode==3 and not out and b"no display initialized" in err
    for i,path in enumerate(proofs):
        invalid=folder/f"wrong-{i}"
        data=path.read_bytes()
        invalid.write_bytes(data[:-1]+bytes([data[-1]^1]))
        p_list=list(proofs)
        p_list[i]=invalid
        with attach(preview,p_list,good) as (p,_,_,_,_):
            out,err=p.communicate(timeout=TIMEOUT)
            assert p.returncode==1 and not out and b"could not be verified" in err
    fifo=folder/"unsupplied fifo"
    os.mkfifo(fifo)
    with attach(preview,(fifo,*proofs[1:]),good) as (p,_,_,_,_):
        out,err=p.communicate(timeout=TIMEOUT)
        assert p.returncode==1 and not out and b"could not be verified" in err
    broken=dict(good,EGM_TEST_FAIL_DRAWING_AREA="1")
    with attach(preview,proofs,broken) as (p,_,_,_,_):
        out,err=p.communicate(timeout=TIMEOUT)
        assert p.returncode==1 and b"ready" not in out and b"could not be verified or presented" in err

    for phase in ("before","after"):
        fault=dict(good,EGM_TEST_EXPLORER_CAIRO_STATUS=phase)
        with attach(preview,proofs,fault) as (p,gui,first,_,_):
            ready(gui)
            first.write(raw[1])
            gui.wait(lambda w: "physical line 2" in w[0][4])
            messages=gui.call("draw 0")
            assert len(messages)==2 and messages[0]=="quit"
            chart=messages[1].split(":")
            assert chart[:3]==["paint","0","1"] and int(chart[3])==(0 if phase=="before" else 2),messages
            assert gui.line(time.monotonic()+TIMEOUT)=="timer-remove:23"
            assert p.wait(timeout=TIMEOUT)==1 and b"could not update safely" in p.stderr.read()


def actual_paced(args,folder,cc):
    trace=folder/"native Cairo callback trace"
    env=fake(folder/"paced-fixture",cc,"-DPACED_EXPLORER")
    env["EGM_EXPLORER_TEST_TRACE"]=str(trace)
    result=start([*args,"--gtk"],env,cwd=folder,timeout=30)
    assert result.returncode==0 and not result.stdout and not result.stderr,result
    lines=trace.read_text().splitlines()
    assert lines[0].startswith("ready:") and lines[1:5]==[f"view:{t}" for t in TITLES]
    assert lines[-1]=="closed"
    for expected in ("observed:3:0:4:4","observed:4:0:4:4","observed:5:0:6:4",
                     "observed:6:0:6:4","observed:11:0:12:6","observed:12:1:0:0"):
        assert expected in lines,(expected,lines)


def main(evidence):
    if not sys.platform.startswith("linux"):
        print("SKIP: opt-in Explorer history needs Linux inherited read pipes.")
        return
    with TemporaryDirectory(prefix="egm-explorer-history-test-") as tmp:
        folder=Path(tmp)
        proofs,raw,tape,clock=obtain(evidence,folder)
        driver=cli(evidence,folder,tape,clock)
        if cc:=shutil.which("cc"):
            preview=evidence/PREVIEW
            usable=fake(folder/"controlled-fixture",cc)
            refuse_native(preview,proofs,raw,folder,usable,cc)
            main_display(preview,proofs,raw,usable)
            actual_paced(driver,folder,cc)
        else:
            print("SKIP: Explorer callback ABI requires an available local C compiler.")
    print("PASS: native action-cut Explorer history, tied receipts and exact prefix scales, stale redraw and real one-command native pipe")


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
