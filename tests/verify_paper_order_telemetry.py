#!/usr/bin/env python3
"""Render only matched sealed paper annotations, using the genuine native ABI and pipe reader."""
import base64
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_native_reattach_gtk import Driver, TITLES, queued
from verify_snapshot_pipe import FIX, enc, framed

EXE, REPLAY, PREVIEW, REPORT = (Path(p).resolve() for p in sys.argv[1:])
QUOTES, SCENARIO, POLICY = (FIX/x for x in ("synthetic-quotes.jsonl","synthetic-risk-scenario.json","synthetic-risk-policy.json"))
RECEIPT_SHA = "f4ac01aa8658e0adf29bbb2a243ce3d8e4ddff9aecdd131ee565981fa6630807"
WIRE_SHA = "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae"
OLD_SHA = "957e777557f9a11332088e3167483ffe0f676453ff85d9d60bf190b223a27a88"
MODE = "--native-paper-order-telemetry-plan"
GTK = "--gtk-paper-order-telemetry"
TIMEOUT = 12
LIMITATION = "Sealed recording of one synthetic fixture branch only. The cursor does not attest current order or control state."
UNKNOWN = "Order and position details unknown."
STALE = "STALE · No current order or position evidence."
ALIGNED = "Confirmed local cursor · matched sealed fixture recording."
TERMINAL = "Completed recorded fixture replay · terminal observation only."
REFUSED = b"Sealed synthetic paper order telemetry could not be verified or shown. No trading controls.\n"
ENV = {k:v for k,v in os.environ.items() if k not in ("DISPLAY","WAYLAND_DISPLAY","WAYLAND_SOCKET")}


def digest(raw):
    return sha256(raw).hexdigest()


class Parcel:
    def __init__(self, child):
        self.child = child
        self.pending = b""

    def next(self):
        until = time.monotonic() + TIMEOUT
        while b"\n" not in self.pending:
            remain = until-time.monotonic()
            assert remain > 0 and select.select([self.child.stdout], [], [], remain)[0], "no native observation"
            read = os.read(self.child.stdout.fileno(), 65536)
            assert read, ("short native observation",self.child.poll(),self.pending)
            self.pending += read
        row,self.pending = self.pending.split(b"\n",1)
        return json.loads(row)


@contextmanager
def run_plan(receipt, mode=MODE, *, env=ENV):
    with ExitStack() as stack:
        i, iw = os.pipe()
        r, rw = os.pipe()
        ci = None
        if mode==GTK:
            ci, cw = os.pipe()
            control = stack.enter_context(os.fdopen(cw,"wb",buffering=0))
        else:
            control = None
        files=[i,r] if ci is None else [i,r,ci]
        for fd in files:
            stack.enter_context(os.fdopen(fd,"rb",buffering=0))
        initial, spare = (stack.enter_context(os.fdopen(fd,"wb",buffering=0)) for fd in (iw,rw))
        child_env=dict(env)
        if ci is not None:
            child_env["EGM_GTK_ABI_CONTROL_FD"]=str(ci)
        with subprocess.Popen(["dotnet",PREVIEW,mode,str(i),str(r),receipt],
                              env=child_env,pass_fds=tuple(files),bufsize=0,stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
            try:
                yield child,initial,spare,control,r
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=TIMEOUT)


def paper(r):
    assert not r["plan"]["controlsAvailable"]
    body=next(x["body"] for x in r["plan"]["initialWindows"] if x["role"]=="paper")
    assert LIMITATION in body
    return body


def lines(body,*parts):
    for part in parts:
        assert part in body.splitlines(),(part,body)


def no_work(body):
    assert "Recorded working order:" not in body and "Recorded held units:" not in body


def generate():
    options=[QUOTES,"--scenario",SCENARIO,"--policy",POLICY,"--max-quote-age-ms","250"]
    src=subprocess.run(["dotnet",REPLAY,"snapshot-pipe",*options],env=ENV,capture_output=True,timeout=TIMEOUT)
    assert src.returncode==0 and digest(src.stdout)==WIRE_SHA,src
    control=subprocess.run(["dotnet",EXE,"capture",QUOTES,SCENARIO,POLICY],env=ENV,capture_output=True,timeout=TIMEOUT)
    assert control.returncode==0 and not control.stderr and digest(control.stdout)==RECEIPT_SHA,control
    raw=src.stdout
    frames=[]
    while raw:
        (n,)=struct.unpack(">I",raw[:4])
        assert n>0 and len(raw)>=4+n
        frames.append(raw[:4+n])
        raw=raw[4+n:]
    sealed=json.loads(control.stdout)
    assert [base64.b64decode(r["snapshotBase64"],validate=True) for r in sealed["rows"]]==[frame[4:] for frame in frames]
    old=subprocess.run(["dotnet",PREVIEW,"--native-stream-plan",json.loads(frames[0][4:])["snapshot"]["runId"]],
                       input=src.stdout,env=ENV,capture_output=True,timeout=TIMEOUT)
    assert old.returncode==0 and not old.stderr and digest(old.stdout)==OLD_SHA
    return frames,control.stdout


def reframe(frame,edit):
    row=json.loads(frame[4:])
    edit(row["snapshot"])
    row["snapshotSha256"]=digest(enc(row["snapshot"]))
    return framed(row)


def check_unmatched(receipt,frame,source_accepted):
    with run_plan(receipt) as (child,initial,spare,_,_):
        observe=Parcel(child)
        assert UNKNOWN in paper(observe.next())
        initial.write(frame)
        r=observe.next()
        no_work(paper(r))
        if source_accepted:
            assert r["value"]["projection"]["cursor"]["status"]=="validatedSnapshot"
            assert "No sealed fixture recording matches" in paper(r)
            initial.close()
            assert "No matched recorded order" in paper(observe.next())
            assert observe.next()["stage"]=="armed"
            spare.close()
            assert "No matched recorded order" in paper(observe.next())
            assert child.wait(timeout=TIMEOUT)==0
        else:
            assert r["stage"]=="end" and r["value"]["endReason"]=="resetRequired"
            assert "No matched recorded order" in paper(r)
            assert child.wait(timeout=TIMEOUT)==1
        assert not child.stderr.read()


def check_headless(receipt,frames):
    observed=[]
    with run_plan(receipt) as (child,first,replacement,_,_):
        obs=Parcel(child)
        def pull(stage):
            r=obs.next()
            assert r["stage"]==stage,r
            observed.append(r)
            return paper(r)
        no_work(pull("initial"))
        for i in range(5):
            first.write(frames[i])
            b=pull("update")
            assert ALIGNED in b
            lines(b,f"Fixture revision: {i}")
            if i==0:
                lines(b,"Recorded held units: 0","Recorded working order: none at this fixture cut.")
            if i in (3,4):
                lines(b,"Recorded held units: 2","Recorded buy reserve: 2","Recorded working order: B · buy",
                      "Recorded working leaves: 2",f'Recorded cancel pending: {"yes" if i==4 else "no"}')
        first.close()
        lines(pull("end"),STALE,"Recorded working leaves: 2","Recorded cancel pending: yes")
        lines(pull("armed"),STALE,"Recorded working leaves: 2")
        for k in (4,3):
            replacement.write(frames[k])
            b=pull("update")
            lines(b,STALE,"Fixture revision: 4","Recorded working leaves: 2","Recorded cancel pending: yes")
            assert ALIGNED not in b
        for i in range(5,13):
            replacement.write(frames[i])
            b=pull("update")
            lines(b,f"Fixture revision: {i}")
            if i==5:
                lines(b,ALIGNED,"Recorded held units: 3","Recorded buy reserve: 1","Recorded working leaves: 1",
                      "Recorded cancel pending: yes","Recorded native fill on this action: B · buy · 1 units")
            if i==6:
                lines(b,"Recorded held units: 3","Recorded working order: none at this fixture cut.",
                      "Recorded last action: A1 · confirmCancel · accepted")
            if i==10:
                lines(b,"Recorded held units: 4","Recorded buy reserve: 0","Recorded working order: S · sell",
                      "Recorded working leaves: 4","Recorded filled on this order: 0 of 4")
                assert "Recorded native fill" not in b
            if i==11:
                lines(b,"Recorded held units: 0","Recorded working order: none at this fixture cut.",
                      "Recorded native fill on this action: S · sell · 4 units")
            if i==12:
                assert ALIGNED not in b and "Recorded native fill" not in b
                lines(b,TERMINAL)
        replacement.close()
        lines(pull("end"),STALE,"Last observed fixture replay was complete.")
        assert not obs.pending and child.wait(timeout=TIMEOUT)==0 and not child.stdout.read() and not child.stderr.read()
    for row in observed:
        row["value"].pop("readPending")  # existing thread query is not a deterministic fixture fact
    return observed


def check_sell_without_fill(receipt,frames):
    with run_plan(receipt) as (child,first,spare,_,_):
        obs=Parcel(child)
        no_work(paper(obs.next()))
        first.write(frames[10])
        b=paper(obs.next())
        lines(b,ALIGNED,"Recorded working order: S · sell","Recorded working leaves: 4")
        first.close()
        lines(paper(obs.next()),STALE,"Recorded held units: 4","Recorded working leaves: 4")
        assert obs.next()["stage"]=="armed"
        assert spare.write(frames[10])==len(frames[10])
        lines(paper(obs.next()),STALE,"Recorded working leaves: 4")
        spare.close()
        lines(paper(obs.next()),STALE,"Recorded working order: S · sell","Recorded working leaves: 4")
        assert child.wait(timeout=TIMEOUT)==0 and not child.stderr.read()


def build_abi(work):
    shim=work/"libgtk-3.so.0"
    cc=shutil.which("cc")
    assert cc,"native paper order telemetry tests require the GTK ABI double"
    src=Path(__file__).with_name("fake_native_reattach_gtk.c")
    subprocess.run([cc,"-std=c11","-Wall","-Wextra","-Werror","-shared","-fPIC",src,"-o",shim],
                   check=True,capture_output=True,timeout=TIMEOUT)
    for name in ("libgdk-3.so.0","libgobject-2.0.so.0","libglib-2.0.so.0"):
        (work/name).symlink_to(shim.name)
    return dict(ENV,LD_LIBRARY_PATH=str(work),XDG_RUNTIME_DIR=str(work),WAYLAND_DISPLAY="telemetry-mock-only")


def check_gtk(receipt,frames,env):
    # The ABI double runs no timers unless explicitly told to tick. These
    # updates and reopen/present paths are all genuine GTK menu callbacks.
    with run_plan(receipt,GTK,env=env) as (child,first,spare,control,spare_read):
        gui=Driver(child,control)
        until=time.monotonic()+TIMEOUT
        assert [gui.line(until) for _ in range(4)]==["backend:wayland","init","timer-install:50","ready"]
        rows=gui.dump()
        assert [rows[i][3] for i in range(4)]==TITLES
        assert all(rows[i][0] for i in range(4))
        no_work(rows[1][4])
        assert LIMITATION in rows[1][4]

        def sync(pred,window=1):
            end=time.monotonic()+TIMEOUT
            while True:
                assert not gui.call("activate 0 Paper")
                paint=gui.dump()
                if pred(paint[window][4]):
                    return paint
                assert child.poll() is None and time.monotonic()<end,paint
                time.sleep(.003)

        first.write(frames[3])
        prior=sync(lambda b:"Fixture revision: 3" in b)
        lines(prior[1][4],ALIGNED,"Recorded cancel pending: no")
        first.write(frames[4])
        pending=sync(lambda b:"Fixture revision: 4" in b)
        lines(pending[1][4],ALIGNED,"Recorded cancel pending: yes","Recorded working leaves: 2")
        assert all("Revision: 4" in pending[i][4] for i in (0,2))
        assert "Recorded cancel pending:" not in pending[2][4]
        # Replace the exact inode after startup: reopening must use captured rows.
        corrupt=receipt.with_name("substitution")
        corrupt.write_bytes(b"x")
        corrupt.replace(receipt)
        first.close()
        stale=sync(lambda b:STALE in b)
        lines(stale[1][4],STALE,"Recorded cancel pending: yes","Recorded working leaves: 2")
        assert "Stale last-known snapshot" in stale[0][4]
        assert not gui.call("close 1")
        assert not gui.call("activate 0 Paper")
        reopened=gui.dump()
        assert not reopened[1][0] and reopened[4][3]==TITLES[1]
        lines(reopened[4][4],STALE,"Fixture revision: 4","Recorded cancel pending: yes")
        spare.write(frames[4])
        assert queued(spare_read)>0
        assert not gui.call("activate 0 Reattach read-only input")
        armed=sync(lambda b:STALE in b,4)
        lines(armed[4][4],STALE,"Recorded working leaves: 2")
        spare.write(frames[5])
        now=sync(lambda b:"Fixture revision: 5" in b,4)
        lines(now[4][4],ALIGNED,"Recorded held units: 3","Recorded working leaves: 1")
        assert not now[1][0] and now[4][2]>reopened[4][2]
        spare.write(frames[10])
        sell=sync(lambda b:"Fixture revision: 10" in b,4)
        lines(sell[4][4],ALIGNED,"Recorded working order: S · sell","Recorded working leaves: 4","Recorded buy reserve: 0")
        spare.write(frames[12])
        complete=sync(lambda b:TERMINAL in b,4)
        lines(complete[4][4],TERMINAL,"Fixture revision: 12")
        for i in (0,2,3):
            assert not gui.call(f"close {i}")
            assert child.poll() is None
        assert gui.call("close 4")==["quit"]
        assert not spare.closed and child.wait(timeout=TIMEOUT)==0
        assert gui.line(time.monotonic()+TIMEOUT)=="timer-remove:23"
        assert not gui.pending and not child.stdout.read() and not child.stderr.read()


def check_same_frame_alias(work,frames):
    """On native typed control, show why a v1 cursor cannot authenticate cancel state."""
    d=work/"alias witness"
    d.mkdir(mode=0o700)
    for name in (REPLAY.name,"Egm.Snapshot.dll"):
        shutil.copyfile(REPLAY.parent/name,d/name)
    (d/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
                                  "<auditSources><clear /></auditSources></configuration>\n")
    (d/"Alias.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.Replay"><HintPath>Egm.Replay.dll</HintPath></Reference>'
        '</ItemGroup></Project>\n')
    (d/"Program.cs").write_text("""
using System;
using System.Linq;
using System.Reflection;
const BindingFlags all = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
var assembly = Assembly.Load("Egm.Replay");
var loaded = assembly.GetType("Egm.Replay.RiskRehearsal").GetMethod("LoadPinned",all).Invoke(null,args);
var type = assembly.GetType("Egm.Replay.IncrementalRiskAuthority");
using var engine = (IDisposable)Activator.CreateInstance(type, all, null,
    new[] {loaded.GetType().GetField("Item1").GetValue(loaded), loaded.GetType().GetField("Item2").GetValue(loaded), (object)250},null);
for (int i=0;i<3;i++)
    if (type.GetMethod("Advance",all,null,Type.EmptyTypes,null).Invoke(engine,null).ToString() != "ActionPublished") return 1;
var read = type.GetMethod("Read",all);
var control = type.GetMethod("ReadFixtureControlState",all);
bool Pending()
{
    var obj = control.Invoke(engine,null);
    var working = obj.GetType().GetProperty("WorkingOrder").GetValue(obj);
    return (bool)working.GetType().GetProperty("CancelPending").GetValue(working);
}
byte[] before = (byte[])read.Invoke(engine,null);
if (Pending()) return 2;
var draining = Enum.Parse(assembly.GetType("Egm.Replay.PaperEntryControl"),"Draining");
type.GetMethod("ApplyFixtureEntryControl",all).Invoke(engine,new object[] {draining});
byte[] after = (byte[])read.Invoke(engine,null);
if (!Pending() || !before.SequenceEqual(after)) return 3;
Console.OpenStandardOutput().Write(after);
return 0;
""")
    p=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false",
                      "-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],cwd=d,capture_output=True,timeout=40)
    assert p.returncode==0,p
    rel=d/"bin/Release/net10.0"
    shutil.copyfile(d/"Egm.Snapshot.dll",rel/"Egm.Snapshot.dll")
    p=subprocess.run(["dotnet",rel/"Alias.dll",QUOTES,SCENARIO,POLICY],capture_output=True,timeout=TIMEOUT)
    assert p.returncode==0 and not p.stderr and p.stdout==frames[3][4:],p
    return framed(p.stdout)


def check_alias_annotation(receipt,identical_controlled_frame):
    with run_plan(receipt) as (child,first,spare,_,_):
        observe=Parcel(child)
        no_work(paper(observe.next()))
        first.write(identical_controlled_frame)
        body=paper(observe.next())
        # This is exactly the old wire of an alternate native branch where
        # cancel-pending is already true. The displayed 'no' is deliberately
        # confined to the matched sealed recording, never the unseen branch.
        lines(body,LIMITATION,ALIGNED,"Recorded cancel pending: no")
        first.close()
        lines(paper(observe.next()),STALE,"Recorded cancel pending: no")
        assert observe.next()["stage"]=="armed"
        spare.close()
        lines(paper(observe.next()),STALE,"Recorded cancel pending: no")
        assert child.wait(timeout=TIMEOUT)==0 and not child.stderr.read()


def main(work):
    assert REPLAY.stat().st_size<2_097_152 and PREVIEW.stat().st_size<1_048_576
    assert (EXE.parent/REPLAY.name).read_bytes()==REPLAY.read_bytes()
    receipt=work/"sealed generated receipt.json"
    frames,body=generate()
    receipt.write_bytes(body)
    observation=check_headless(receipt,frames)
    check_sell_without_fill(receipt,frames)
    check_unmatched(receipt,reframe(frames[4],lambda snap:snap["state"]["lastAction"].update(id="different-same-shape")),True)
    check_unmatched(receipt,reframe(frames[4],lambda snap:snap.update(epoch="another-epoch")),False)
    check_alias_annotation(receipt,check_same_frame_alias(work,frames))
    env=build_abi(work)
    prefix,token,suffix=body.rpartition(b'"original":4,"filled":0,"canceled":0,"outstanding":4')
    assert token and b'"orderId":"S"' in prefix[-128:]
    changed_hidden_late=prefix+b'"original":3,"filled":0,"canceled":0,"outstanding":3'+suffix
    assert len(changed_hidden_late)==len(body) and json.loads(changed_hidden_late)["rows"][10]["workingOrder"]["outstanding"]==3
    for label,raw in (("coherent JSON changed only future sell leaves",changed_hidden_late),
                      ("tamper sealed risk identity",body.replace(b'"riskSha256"',b'"mistSha256"',1)),
                      ("alter last row only",body[:-4]+b"BAD!"),("oversize",body+b" "),("short",body[:-1])):
        path=work/label
        path.write_bytes(raw)
        with run_plan(path,GTK,env=env) as (child,*_):
            assert child.wait(timeout=TIMEOUT)==1 and not child.stdout.read() and child.stderr.read()==REFUSED,label
    special=work/"receipt fifo never opened"
    os.mkfifo(special)
    file_link=work/"receipt symlink"
    file_link.symlink_to(receipt)
    for path in (special,file_link):
        with run_plan(path,GTK,env=env) as (child,*_):
            assert child.wait(timeout=TIMEOUT)==1 and not child.stdout.read() and child.stderr.read()==REFUSED
    si,so=os.pipe()
    try:
        silent=subprocess.run(["dotnet",PREVIEW,GTK,str(si),str(si),receipt],pass_fds=(si,),
                              capture_output=True,env=env,timeout=TIMEOUT)
        assert (silent.returncode,silent.stdout,silent.stderr)==(1,b"",b"")
    finally:
        os.close(si)
        os.close(so)

    check_gtk(receipt,frames,env)
    foreign=work/"altered policy"
    foreign.write_bytes(POLICY.read_bytes()+b" ")
    bad=subprocess.run(["dotnet",EXE,"capture",QUOTES,SCENARIO,foreign],capture_output=True,env=ENV,timeout=TIMEOUT)
    assert bad.returncode==1 and not bad.stdout and b"exact synthetic evidence" in bad.stderr
    REPORT.write_bytes(enc(dict(schemaVersion=1, kind="sealed-paper-order-telemetry-offline-test",
                     receiptSha256=RECEIPT_SHA, observation=observation,
                     sameWireDoesNotAttestNativeControl=True, gtkAbiDoubleOnly=True))+b"\n")
    print("PASS: actual matched sealed native order telemetry, stale/current/unknown and real GTK ABI menu, no authority attestation")


with TemporaryDirectory(prefix="native-paper-order-telemetry-") as tmp:
    main(Path(tmp))
