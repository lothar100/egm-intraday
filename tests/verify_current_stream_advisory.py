"""Test the actual local producer and current Detail bars across paced, inherited read pipes."""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_native_reattach_gtk import Driver, queued

FIX = Path(__file__).resolve().parents[1] / "fixtures"
TIMEOUT = 12
DETAIL = "EGM | Detail | OFFLINE"
SUCCESSOR = "advisory-test-successor"
EXPECTED = {
    0: (None, None, None, None),
    1: ((.5, "50%"), (.5, "50%"), (0, "0%"), (0, "0%")),
    2: (None, None, None, (1, "100%")),
    3: ((.333333, "33.3333%"), (.333334, "33.3334%"), (.333333, "33.3333%"), None),
    4: (None, None, None, None),
}
SWITCH = ("--native-advisory-reattach-plan", "--gtk-local-advisory-reattach",
          "--native-advisory-restart-plan", "--gtk-local-advisory-restart")


def packed(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()


def altered(frame, *, epoch=None, line=None, run=None):
    s = deepcopy(frame["snapshot"])
    if epoch is not None:
        s["epoch"] = epoch
    if line is not None:
        s["state"]["lastAction"]["line"] = line
    if run is not None:
        s["runId"] = run
    content = packed(dict(snapshot=s, snapshotSha256=sha256(packed(s)).hexdigest()))
    return struct.pack(">I", len(content)) + content


def produce(replay, report):
    source = subprocess.run(["dotnet", replay, "snapshot-pipe", FIX/"synthetic-quotes.jsonl",
                             "--scenario", FIX/"synthetic-same-run-paper-v1.json",
                             "--policy", FIX/"synthetic-same-run-policy-v1.json",
                             "--max-quote-age-ms", "250"], capture_output=True, timeout=TIMEOUT)
    assert source.returncode == 0 and b"Snapshot pipe completed at revision 4" in source.stderr
    lines, frames = [], []
    data = source.stdout
    while data:
        size = struct.unpack_from(">I", data)[0]
        assert 0 < size <= 2048 and len(data) >= 4+size
        lines.append(data[:4+size])
        frames.append(json.loads(lines[-1][4:]))
        data = data[4+size:]
    assert len(frames) == 5
    evidence = json.loads(report.read_bytes())
    for i, action in enumerate(evidence["candidates"]):
        assert action["prior"] == frames[i] and action["after"] == frames[i+1]
    assert frames[-1] == evidence["final"]
    return lines, frames


@contextmanager
def launch(preview, mode, frame, path, env=None, *, restart_past=None):
    start, a = os.pipe()
    next_, b = os.pipe()
    ctrl, c = os.pipe()
    with ExitStack() as resources:
        files = [resources.enter_context(os.fdopen(fd, operation, buffering=0))
                 for fd, operation in ((start,"rb"),(a,"wb"),(next_,"rb"),(b,"wb"),(ctrl,"rb"),(c,"wb"))]
        r0,w0,r1,w1,rc,wc = files
        args = ["dotnet", preview, mode, frame["snapshot"]["runId"], frame["snapshot"]["epoch"]]
        if restart_past is not None:
            args += [SUCCESSOR, restart_past["snapshotSha256"]]
        args += [str(start), str(next_)]
        if path is not None:
            args += [path]
        p = subprocess.Popen(args, pass_fds=(start,next_,ctrl),
                             env=dict(env or os.environ, EGM_GTK_ABI_CONTROL_FD=str(ctrl)),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        with p:
            r0.close()
            rc.close()
            try:
                yield p, Driver(p, wc), r1, w0, w1
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=TIMEOUT)


def send(fd, raw):
    assert fd.write(raw) == len(raw)


def semantic(plan, revision, expected):
    detail = next(w for w in plan["initialWindows"] if w["role"] == "detail")
    assert plan["cursor"]["revision"] == revision and not plan["controlsAvailable"]
    assert "SYNTHETIC FIXTURE EVIDENCE ONLY" in detail["body"] and "no provider calls" in detail["body"]
    bars = [None]*4
    if forecast := detail.get("recordedForecast"):
        for i, value in enumerate(forecast["rows"]):
            bars[i] = value["barFraction"], value["barText"]
    if (rule := detail.get("recordedNativeRule")) and rule["percent"] is not None:
        bars[3] = rule["percent"]/100.0, str(rule["percent"])+"%"
    assert tuple(bars) == expected, detail
    if expected == EXPECTED[0]:
        assert "No advisory or hard-rule bars bound" in detail["body"] and "recordedForecast" not in detail
    else:
        assert "fixed-buy-candidates-v1" in detail["body"] and "line 2, sequence 2" in detail["body"]
        if revision == 2:
            assert forecast["abstainReason"] == "lateReceipt"
        if revision == 3:
            assert rule["disposition"] == "Not evaluated" and "No cap percentage" in detail["body"]
    assert all("recordedForecast" not in w and "recordedNativeRule" not in w
               for w in plan["initialWindows"] if w["role"] != "detail")
    assert all("streamDetail" not in w and "technicalBody" not in w for w in plan["initialWindows"])
    return detail


def read_stage(gui, name, revision, bars):
    row = json.loads(gui.line(time.monotonic()+TIMEOUT))
    assert row["stage"] == name, row
    semantic(row["plan"], revision, bars)
    return row


def finished(p, code=0):
    assert p.wait(timeout=TIMEOUT) == code
    assert not p.stdout.read() and not p.stderr.read()


def headless(preview, report, raw, frames):
    capture=report.with_name("headless-captured.json")
    capture.write_bytes(report.read_bytes())
    none = EXPECTED[0]
    with launch(preview, SWITCH[0], frames[0], capture) as (p,gui,repl,first,new):
        read_stage(gui,"initial",None,none)
        capture.unlink() # Must not open it again while evidence advances or reconnects.
        capture.write_text("not the frozen evidence")
        send(first,raw[1]); read_stage(gui,"update",1,EXPECTED[1]) # trusted direct arrival, not a claim UI saw r0
        first.close(); read_stage(gui,"end",1,none); read_stage(gui,"armed",1,none)
        send(new,raw[1]); read_stage(gui,"update",1,none)
        send(new,raw[2]); read_stage(gui,"update",2,EXPECTED[2])
        send(new,raw[0]); read_stage(gui,"update",2,EXPECTED[2]) # ignored older cannot clear or translate bars
        send(new,raw[3]); read_stage(gui,"update",3,EXPECTED[3])
        send(new,raw[4]); read_stage(gui,"update",4,none)
        new.close(); read_stage(gui,"end",4,none)
        assert queued(repl.fileno()) == 0
        finished(p)
    with launch(preview, SWITCH[0], frames[0], report) as (p,gui,_,first,new):
        read_stage(gui,"initial",None,none)
        send(first,raw[1]); read_stage(gui,"update",1,EXPECTED[1])
        first.close(); read_stage(gui,"end",1,none); read_stage(gui,"armed",1,none)
        send(new,altered(frames[2],line=3)); read_stage(gui,"update",2,none) # valid rehash but wrong native observation
        send(new,raw[2]); failed=read_stage(gui,"end",2,none)
        assert failed["value"]["endReason"]=="invalid"
        finished(p,1)
    with launch(preview, SWITCH[0], frames[0], report) as (p,gui,_,first,new):
        read_stage(gui,"initial",None,none)
        send(first,altered(frames[1],run="a"*64)); failed=read_stage(gui,"end",None,none)
        assert failed["value"]["endReason"]=="resetRequired"
        finished(p,1)
    with launch(preview, SWITCH[2], frames[0], report, restart_past=frames[1]) as (p,gui,_,first,new):
        read_stage(gui,"initial",None,none)
        send(first,raw[1]); read_stage(gui,"update",1,EXPECTED[1])
        first.close(); read_stage(gui,"end",1,none); read_stage(gui,"armed",1,none)
        send(new,altered(frames[1],epoch=SUCCESSOR)); rec=read_stage(gui,"update",1,none)
        assert rec["plan"]["cursor"]["epoch"]==SUCCESSOR
        for rev in (2,3,4):
            send(new,altered(frames[rev],epoch=SUCCESSOR))
            read_stage(gui,"update",rev,none)
        new.close();read_stage(gui,"end",4,none)
        finished(p)


def actual_bars(gui, detail_id, expected):
    rows=[]
    for line in gui.call("bars"):
        typ, window, i, c, b, no_c, no_b, show_text, fraction, caption, text=line.split(":")
        assert typ=="row" and int(window)>=2
        if int(window)!=detail_id:
            continue
        caption, text=bytes.fromhex(caption).decode(),bytes.fromhex(text).decode()
        assert int(i)==len(rows) and no_c==no_b=="1"  # GTK show_all cannot resurrect placeholders
        if expected[int(i)] is None:
            assert c==b==show_text=="0" and float(fraction)==0 and caption==text=="", line
            rows.append(None)
        else:
            assert c==b==show_text=="1" and caption and text
            rows.append((float(fraction),text))
            if int(i)==3:
                assert ("Block" if float(fraction)==0 else "Pass") in caption, line
    assert tuple(rows)==expected, rows


def show_menu_until(gui, menu, predicate):
    end=time.monotonic()+TIMEOUT
    while time.monotonic()<end:
        assert not gui.call(menu)
        w=gui.dump()
        if predicate(w):
            return w
        time.sleep(.005)
    raise AssertionError("A native menu failed to present the latest confirmed mailbox without a timer tick.")


def gui_start(gui):
    until=time.monotonic()+TIMEOUT
    assert [gui.line(until) for _ in range(4)]==["backend:wayland","init","timer-install:50","ready"]


def gui_finish(p, gui, opened):
    for i in opened[:-1]:
        assert not gui.call(f"close {i}")
    assert gui.call(f"close {opened[-1]}")==["quit"]
    assert gui.line(time.monotonic()+TIMEOUT)=="timer-remove:23"
    finished(p)



def viewport(gui, detail, exactly, *, writes=None, other=(0, 1, 3)):
    observed, plain = {}, []
    for line in gui.call("layout"):
        kind, index, *fields = line.split(":")
        if kind == "plain":
            assert not fields
            plain.append(int(index))
            continue
        assert kind == "viewport"
        handle, written, header = fields
        observed[int(index)] = (int(handle), int(written), bytes.fromhex(header).decode())
    assert list(observed) == [detail] and plain == list(other)
    handle, written, header = observed[detail]
    assert handle > 0 and header == "Offline synthetic paper\n" + exactly
    if writes is not None:
        assert written == writes
    return handle, written


def technical(body, revision):
    assert "SYNTHETIC FIXTURE EVIDENCE ONLY" in body and "not the forecast observer clock" in body
    assert "Forecast protocol: same-run-paper-forecast-v1" in body and "no calibration measured" in body
    assert "Authored artifact: authored-paper-candidate-fixture-v1" in body
    assert "outcome basis: exclusive-target-stop-timeout-v1." in body
    assert "Horizon: 20 fixture UTC ticks from the authored observer receipt (synthetic-observer-receipt)." in body
    if revision == 1:
        assert "Authored source age: 7 fixture UTC ticks" in body
        assert "Target first: 50%\nStop first: 50%\nTimeout: 0%" in body
        assert ("potential unit cap · Block: 0% (binary verdict, not a probability).\n"
                "Recorded predicate: held 0 + reserved 0 + requested 5; cap 4. No fill on this action.") in body
    elif revision == 2:
        assert "receipt at or after the deadline" in body and "Unavailable: late receipt" in body
        assert "Authored source age: 38 fixture UTC ticks" in body and "Target first:" not in body
        assert ("potential unit cap · Pass: 100% (binary verdict, not a probability).\n"
                "Recorded predicate: held 0 + reserved 0 + requested 4; cap 4. No fill on this action.") in body
    elif revision == 3:
        assert "Authored source age: 64 fixture UTC ticks" in body
        assert "Target first: 33.3333%\nStop first: 33.3334%\nTimeout: 33.3333%" in body
        assert "Not evaluated: Earlier native disposition: workingOrderExists. No cap percentage." in body
        assert "Binary paper rule: no percentage" in body and "(binary verdict, not a probability)" not in body
    else:
        raise AssertionError("Expected one authored case")


def no_technical_advice(body):
    assert "No advisory or hard-rule bars bound" in body
    for marker in ("Authored outcome percentages", "Recorded predicate:", "Forecast protocol:", "fixture UTC ticks"):
        assert marker not in body, (marker, body)

def native(preview, report, raw, frames, env):
    capture=report.with_name("native-captured.json")
    capture.write_bytes(report.read_bytes())
    none=EXPECTED[0]
    with launch(preview, SWITCH[1], frames[0], capture, env) as (p,gui,repl,first,new):
        gui_start(gui)
        capture.unlink()
        raw_change=bytearray(report.read_bytes()); raw_change[-3]^=1
        capture.write_bytes(raw_change)
        actual_bars(gui,2,none)
        initial = viewport(gui,2,"Waiting for a verified snapshot",writes=1)
        assert not gui.call("activate 1 Detail")
        assert viewport(gui,2,"Waiting for a verified snapshot",writes=1) == initial
        send(first,raw[0]); gui.wait(lambda w: "Revision: 0" in w[2][4])
        opened = viewport(gui,2,"Current · r0\nNo bound advisory or rule",writes=2)
        assert opened[0] == initial[0]
        send(first,raw[1]); bound = gui.wait(lambda w: "Revision: 1" in w[2][4])
        technical(bound[2][4],1)
        actual_bars(gui,2,EXPECTED[1])
        assert viewport(gui,2,"Current · r1 · action 1\nAuthored forecast · binary paper rule",writes=3)[0] == initial[0]
        assert not gui.call("close 2")
        first.close() # EOF after last GTK timer but before opening via actual Views menu.
        rows=show_menu_until(gui,"activate 0 Detail",lambda w: "endOfStream" in w[4][4])
        assert all("Stale last-known snapshot" in rows[i][4] for i in (0,1,4)) and rows[4][3]==DETAIL
        actual_bars(gui,4,none)
        no_technical_advice(rows[4][4])
        stale = viewport(gui,4,"Stale · r1 · no current bars")
        assert stale[0] != initial[0] and stale[1] in (1, 2)
        # A click before the worker published EOF may legitimately have opened once on r1.
        assert not gui.call("activate 1 Detail")
        assert viewport(gui,4,"Stale · r1 · no current bars") == stale
        send(new,raw[1])
        assert queued(repl.fileno())==len(raw[1])
        assert not gui.call("activate 0 Reattach read-only input")
        rows=show_menu_until(gui,"activate 1 Detail",lambda w: queued(repl.fileno())==0 and "endOfStream" not in w[4][4])
        assert all("Stale last-known snapshot" in rows[i][4] for i in (0,1,4))
        actual_bars(gui,4,none)
        assert viewport(gui,4,"Stale · r1 · no current bars") == (stale[0], stale[1]+1)
        no_technical_advice(rows[4][4])
        send(new,raw[2])
        # Re-present an open Detail without a g_timeout callback. All text and bars refresh together.
        rows=show_menu_until(gui,"activate 1 Detail",lambda w: "Revision: 2" in w[4][4])
        assert all("Revision: 2" in rows[i][4] and "Validated recorded snapshot" in rows[i][4] for i in (0,1,4))
        technical(rows[4][4],2)
        actual_bars(gui,4,EXPECTED[2])
        accepted = viewport(gui,4,"Current · r2 · action 2\nForecast withheld: late receipt",writes=stale[1]+2)
        assert accepted[0] == stale[0]
        assert not gui.call("activate 0 Detail")
        assert viewport(gui,4,"Current · r2 · action 2\nForecast withheld: late receipt") == accepted
        assert not gui.call("close 4")
        send(new,raw[3])
        rows=show_menu_until(gui,"activate 0 Detail",lambda w: "Revision: 3" in w[5][4])
        assert all("Revision: 3" in rows[i][4] for i in (0,1,5)) and "Not evaluated" in rows[5][4]
        technical(rows[5][4],3)
        actual_bars(gui,5,EXPECTED[3])
        reopened = viewport(gui,5,"Current · r3 · action 3\nAuthored forecast · rule not evaluated")
        assert reopened[0] not in (initial[0], stale[0]) and reopened[1] in (1, 2)
        assert not gui.call("activate 0 Detail")
        assert viewport(gui,5,"Current · r3 · action 3\nAuthored forecast · rule not evaluated") == reopened
        send(new,raw[4]); terminal = gui.wait(lambda w:"Revision: 4" in w[5][4]); actual_bars(gui,5,none)
        no_technical_advice(terminal[5][4])
        assert viewport(gui,5,"Replay complete · r4 · no current bars",writes=reopened[1]+1)[0] == reopened[0]
        gui_finish(p,gui,(0,1,3,5)) # independent still-open replacement writer; no join or mutation.

    with launch(preview, SWITCH[1], frames[0], report, env) as (p,gui,_,first,_):
        gui_start(gui)
        empty = viewport(gui,2,"Waiting for a verified snapshot",writes=1)
        first.close()
        ended = gui.wait(lambda w: "endOfStream" in w[2][4])
        assert "Stale last-known snapshot" not in ended[2][4]
        no_technical_advice(ended[2][4])
        actual_bars(gui,2,none)
        assert viewport(gui,2,"Input ended · no verified snapshot",writes=2)[0] == empty[0]
        gui_finish(p,gui,(0,1,2,3))

    with launch(preview, SWITCH[3], frames[0], report, env, restart_past=frames[1]) as (p,gui,_,first,new):
        gui_start(gui)
        send(first,raw[1]);gui.wait(lambda w:"Revision: 1" in w[2][4]);actual_bars(gui,2,EXPECTED[1])
        first.close()
        show_menu_until(gui,"activate 0 Detail",lambda w:"Stale last-known snapshot" in w[2][4]);actual_bars(gui,2,none)
        assert not gui.call("activate 0 Attach pinned restart")
        send(new,altered(frames[1],epoch=SUCCESSOR))
        later=gui.wait(lambda w:SUCCESSOR in w[2][4])
        assert "Validated recorded snapshot" in later[2][4]
        no_technical_advice(later[2][4])
        actual_bars(gui,2,none)
        viewport(gui,2,"Current · r1 · action 1\nNo bound advisory or rule")
        send(new,altered(frames[2],epoch=SUCCESSOR));gui.wait(lambda w:"Revision: 2" in w[2][4]);actual_bars(gui,2,none)
        send(new,b"\x00"*4)
        show_menu_until(gui,"activate 0 Detail",lambda w:"invalidSize" in w[2][4]);actual_bars(gui,2,none)
        gui_finish(p,gui,(0,1,2,3))


def shim_env(root, compiler, omit_progress=False, omit_viewport=False):
    root.mkdir()
    source=Path(__file__).with_name("fake_native_reattach_gtk.c")
    target=root/"libgtk-3.so.0"
    cmd=[compiler,"-std=c11","-Wall","-Wextra","-Werror","-shared","-fPIC","-DSTREAM_ADVISORY"]
    if omit_progress:
        cmd+=["-DNO_ADVISORY_PROGRESS"]
    if omit_viewport:
        cmd+=["-DNO_STREAM_VIEWPORT"]
    subprocess.run([*cmd,source,"-o",target],check=True,capture_output=True,timeout=TIMEOUT)
    for lib in ("libgdk-3.so.0","libglib-2.0.so.0","libgobject-2.0.so.0"):
        (root/lib).symlink_to(target.name)
    e=dict(os.environ,LD_LIBRARY_PATH=str(root),XDG_RUNTIME_DIR=str(root),WAYLAND_DISPLAY="test-stream-advisory")
    e.pop("WAYLAND_SOCKET",None);e.pop("DISPLAY",None)
    return e


def refuse(preview, report, raw, frames, env, missing_progress, missing_viewport):
    absolute=report.resolve(strict=True)
    fifo=report.with_name("no-writer.fifo")
    os.mkfifo(fifo)
    sym=report.with_name("alias.json")
    sym.symlink_to(absolute)
    bad=report.with_name("mutated.json")
    data=bytearray(report.read_bytes());data[-3]^=1;bad.write_bytes(data)
    tiny=report.with_name("truncated.json")
    tiny.write_bytes(data[:-1])
    with ExitStack() as files:
        readfd,writefd=os.pipe()
        alias=files.enter_context(os.fdopen(readfd,"rb",buffering=0))
        producer=files.enter_context(os.fdopen(writefd,"wb",buffering=0))
        send(producer,b"not evidence and do not read")
        for path in (fifo, sym, bad, tiny, report.parent, Path(f"/proc/{os.getpid()}/fd/{alias.fileno()}")):
            with launch(preview, SWITCH[1], frames[0], path, env) as (p,_,_,_,_):
                output,error=p.communicate(timeout=TIMEOUT)
                assert p.returncode==1 and not output and b"could not be verified" in error, (path,p.returncode,output,error)
        assert queued(alias.fileno())==len(b"not evidence and do not read")
    for missing in (missing_progress, missing_viewport):
        with launch(preview, SWITCH[1], frames[0], report, missing) as (p,_,_,_,_):
            output,error=p.communicate(timeout=TIMEOUT)
            assert p.returncode==3 and not output and b"no display initialized" in error
    # The narrower opt-in probe must not break the old live-following labels.
    with launch(preview,"--gtk-local-reattach",frames[0],None,missing_viewport) as (p,gui,_,first,_):
        gui_start(gui)
        send(first,raw[0])
        gui.wait(lambda w:"Revision: 0" in w[2][4])
        assert gui.call("layout") == ["plain:0","plain:1","plain:2","plain:3"]
        gui_finish(p,gui,(0,1,2,3))
    # FD shape/alias refusals must stay silent, even if the refuting sidecar would otherwise fail.
    start,writer=os.pipe()
    try:
        rx=subprocess.run(["dotnet",preview,SWITCH[1],frames[0]["snapshot"]["runId"],frames[0]["snapshot"]["epoch"],
                           str(start),str(start),fifo],pass_fds=(start,),stdin=subprocess.DEVNULL,
                           capture_output=True,timeout=TIMEOUT)
        assert rx.returncode==1 and not rx.stdout and not rx.stderr
    finally:
        os.close(start);os.close(writer)


def verify(replay,preview,artifact):
    if not sys.platform.startswith("linux"):
        print("SKIP: current-stream advisory tests need local Linux inherited read pipes.")
        return
    raw,frames=produce(replay,artifact)
    with TemporaryDirectory() as t:
        directory=Path(t)
        report=directory/"trusted.json";report.write_bytes(artifact.read_bytes())
        headless(preview,report,raw,frames)
        if not (compiler:=shutil.which("cc")):
            print("SKIP: current-stream native GTK callbacks require a C compiler.")
            return
        env=shim_env(directory/"gtk",compiler)
        missing=shim_env(directory/"no-progress",compiler,omit_progress=True)
        no_viewport=shim_env(directory/"no-viewport",compiler,omit_viewport=True)
        refuse(preview,report,raw,frames,env,missing,no_viewport)
        native(preview,report,raw,frames,env)
    print("PASS: actual native producer, viewport hierarchy and cursor-bound bars, stable buffer/menu/EOF and pre-GTK ABI gate; no provider or display")


if __name__=="__main__":
    verify(*(Path(p).resolve(strict=True) for p in sys.argv[1:4]))
