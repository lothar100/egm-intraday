"""Actual notification prefix/read model, GTK popup callbacks and compatible pinned launch."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from verify_explorer_history import PREVIEW, fake
from verify_native_reattach_gtk import Driver

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE,TIMELINE,OUT=(Path(x).resolve() for x in sys.argv[1:])
DLL=EVIDENCE/PREVIEW
sys.path.insert(0,str(ROOT/"ops"))
import omarchy_paper_hour as pub
from omarchy_paper_launcher import NOTIFICATIONS_MANIFEST,NOTIFICATIONS_PASS,STRATEGIES_ID,STRATEGIES_PASS

COUNTS=[0,0,0,1,2,2,4,4,5,5,6,6,7,8,9,9]
HEADLESS="--native-strategies-notifications-summary"
VISIBLE="--gtk-strategies-timeline-with-notifications"


def digest(data):return hashlib.sha256(data).hexdigest()


def run(*argv,env=None,code=0):
    p=subprocess.run(argv,env=env,capture_output=True,timeout=55)
    assert p.returncode==code,p
    if code==0:assert not p.stderr,p
    else:assert not p.stdout,p
    return p.stdout if code==0 else p.stderr


def model(d):
    folder=d/"actual notice model";folder.mkdir()
    (folder/"Guard.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>')
    (folder/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    (folder/"Program.cs").write_text("""using System.Reflection;
const BindingFlags Inst = BindingFlags.Instance|BindingFlags.NonPublic;
var asm=Assembly.LoadFrom(args[0]);
var gui=asm.GetType("Egm.Omarchy.Preview.StrategyTimelineProjection+Gui")!;
var scene=gui.GetMethod("Capture",BindingFlags.Static|BindingFlags.NonPublic)!.Invoke(null,[args[1]])!;
object Call(object target,string name,params object[] parameters)=>target.GetType().GetMethod(name,Inst)!.Invoke(target,parameters)!;
object Get(object target,string prop)=>target.GetType().GetProperty(prop)!.GetValue(target)!;
void Verify(bool b){if(!b)throw new Exception("Native notice prefix or read mismatch");}
var c=Call(scene,"Notifications");
var different=Call(scene,"Notifications");
int Read(int i)=>(int)Call(c,"Unread",i);
var expected=new[] {0,0,0,1,2,2,4,4,5,5,6,6,7,8,9,9};
for(int i=0;i<expected.Length;i++)Verify(Read(i)==expected[i]);
var open=Call(c,"Open",5);
Array Items(object display,int n)=>(Array)Call(c,"Items",display,n);
Verify(Items(open,5).Length==2 && Items(open,6).Length==2 && Read(6)==4);
Call(c,"MarkAll",Call(different,"Open",6),6);
Verify(Read(6)==4);
Call(c,"MarkAll",open,6);
Verify(Read(6)==2 && Read(0)==0 && Read(3)==0 && Items(open,0).Length==0);
var refreshed=Call(c,"Open",6);
var rows=Items(refreshed,6);
Verify(rows.Length==4);
var fill=Get(rows.GetValue(0)!,"Notice");var recovery=Get(rows.GetValue(1)!,"Notice");
Verify((string)Get(fill,"EvidenceId")=="M-final" && (string)Get(fill,"Owner")=="momentum" &&
       (string)Get(recovery,"Kind")=="quoteRecovery" && Get(recovery,"Owner")==null);
Call(c,"Mark",refreshed,5,Get(fill,"Key"));
Verify(Read(6)==2);
Call(c,"Mark",refreshed,6,Get(fill,"Key"));
Verify(Read(6)==1);
var terminal=Items(Call(c,"Open",15),15);
Verify(terminal.Length==9 && terminal.Cast<object>().Select(x=>(string)Get(Get(x,"Notice"),"Key")).Distinct().Count()==9);
Console.WriteLine("Actual managed model binds stable event IDs and immutable displayed snapshot");
""")
    p=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false",
                      "-p:UseSharedCompilation=false","-m:1","-nr:false"],capture_output=True,cwd=folder,timeout=55)
    assert p.returncode==0,(p.stdout,p.stderr)
    assert b"immutable displayed snapshot" in run("dotnet",folder/"bin/Release/net10.0/Guard.dll",DLL,TIMELINE)


@contextmanager
def ui(env):
    r,w=os.pipe()
    with os.fdopen(r,"rb",buffering=0) as reader,os.fdopen(w,"wb",buffering=0) as writer:
        with subprocess.Popen(["dotnet",DLL,VISIBLE,TIMELINE],env=dict(env,EGM_GTK_ABI_CONTROL_FD=str(r)),pass_fds=(r,),
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
            reader.close()
            try: yield p,Driver(p,writer)
            finally:
                if p.poll() is None:p.kill();p.wait(timeout=5)


def widgets(g,i):
    data=[]
    for line in g.call(f"browser {i}"):
        kind,idx,role,shown,payload=line.split(":")
        assert kind=="browser"
        data.append((int(idx),role,shown=="1",bytes.fromhex(payload).decode()))
    return data


def button(g,i,partial,keyboard=True):
    matches=[j for j,k,shown,name in widgets(g,i) if shown and k=="B" and partial in name]
    assert len(matches)==1,(partial,widgets(g,i))
    if keyboard:
        assert not g.call(f"focus {i} {matches[0]}")
        assert not g.call("key Return")
    else: assert not g.call(f"button {i} {matches[0]}")


def labels(g,i):
    return [s for _,k,shown,s in widgets(g,i) if shown]


def notice_rows(g,i):
    return [s for s in labels(g,i) if s.startswith(("Read ·","Mark read ·"))]


def stage(tmp,graph,extra):
    d=tmp/"evidence";d.mkdir()
    assets=(EVIDENCE/pub.MANIFEST).read_bytes()
    for row in assets.decode().splitlines():
        _,relative=row.split("  ",1)
        path=d/relative;path.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(EVIDENCE/relative,path)
    report=d/pub.STRATEGIES_LEAF;report.parent.mkdir();report.write_bytes(graph)
    (d/pub.NOTIFICATIONS_LEAF).write_bytes(extra)
    if (EVIDENCE/"PASS").exists():
        for leaf in ("PASS","suites.log"):shutil.copyfile(EVIDENCE/leaf,d/leaf)
    else:
        suite=re.search(rb"^suite=\(\n([\s\w]+?)^\)\n",(ROOT/"tests/run_offline.sh").read_bytes(),re.M)[1].split()
        (d/"PASS").write_text(f"PASS: {len(suite)} synthetic suites; no real-market, brokerage, service or desktop verification.\n")
        markers=(STRATEGIES_PASS+"\n"+NOTIFICATIONS_PASS+"\n").encode()
        (d/"suites.log").write_bytes(b"".join(b"== "+n+b" ==\nstructural harness only\n"+
             (markers if n==b"verify_paper_hour" else b"")+b"\n" for n in suite[:-1])+
             b"== verify_offline_focus ==\nFocused native evidence: pinned exact recipes, true SDK-less reuse, scoped preflight, bounded delivery.\n")
    transcript=(d/"suites.log").read_bytes()
    beginning=assets+f"{digest(graph)}  {pub.STRATEGIES_LEAF}\n".encode()
    older=beginning+f"{digest(transcript)}  suites.log\n".encode()
    newer=beginning+f"{digest(extra)}  {pub.NOTIFICATIONS_LEAF}\n{digest(transcript)}  suites.log\n".encode()
    (d/pub.STRATEGIES_MANIFEST).write_bytes(older);(d/NOTIFICATIONS_MANIFEST).write_bytes(newer)
    if (EVIDENCE/NOTIFICATIONS_MANIFEST).exists():assert (EVIDENCE/NOTIFICATIONS_MANIFEST).read_bytes()==newer
    return d,transcript,older,newer


summary=run("dotnet",DLL,HEADLESS,TIMELINE)
parsed=json.loads(summary)
assert digest(summary)==pub.NOTIFICATIONS_REPORT and parsed["counts"]==COUNTS and parsed["sameCutSix"]==["paperFill","quoteRecovery"]
assert not parsed["diskPersistence"] and not parsed["externalNotifications"]
with tempfile.TemporaryDirectory(prefix="strategies-notices-") as path:
    d=Path(path);model(d)
    flags=["-DSTREAM_ADVISORY","-DSTRATEGIES_GTK","-DTHEME_PROBE","-DOMARCHY_FILE_PROBE"]
    env=fake(d/"bell GTK",shutil.which("cc"),*flags,"-DNOTIFICATIONS_GTK")
    with ui(env) as (p,g):
        until=time.monotonic()+10
        assert [g.line(until) for _ in range(4)]==["backend:wayland","init","timer-install:100","ready"]
        assert set(g.dump())=={0} and any("Notifications (0 unread)" in s for s in labels(g,0))
        assert all("simulated " not in s and "recovered" not in s for _,_,_,s in widgets(g,0))
        button(g,0,"Notifications (0 unread)")
        assert not notice_rows(g,0)
        assert not g.call("key Return")  # initial popup focus is the real Refresh button
        assert not g.call("escape 0") and "Refresh notifications" not in labels(g,0)
        button(g,0,"Open Momentum Watch")
        assert len(g.dump())==2
        for cut in range(1,6):
            time.sleep(5.13);assert not g.call("tick")
            assert any(f'Notifications ({COUNTS[cut]} unread)' in s for s in labels(g,0))
        button(g,0,"Notifications (2 unread)")
        before=notice_rows(g,0);assert len(before)==2 and "sequence gap" in before[0] and "simulated buy fill, 2" in before[1]
        # Actual callback reaches cut 6 while the popup owns the displayed cut-5 snapshot.
        time.sleep(5.13);assert not g.call("tick")
        assert before==notice_rows(g,0) and any("Notifications (4 unread)" in s for s in labels(g,0))
        button(g,0,"Mark all displayed read")
        assert len(notice_rows(g,0))==2 and all(s.startswith("Read ·") for s in notice_rows(g,0))
        assert any("Notifications (2 unread)" in s for s in labels(g,0))
        button(g,0,"Refresh notifications")
        now=notice_rows(g,0)
        assert len(now)==4 and "Momentum Watch: simulated buy fill, 1" in now[0] and "recovered" in now[1]
        assert now[0].startswith("Mark read ·") and now[1].startswith("Mark read ·")
        button(g,0,"Momentum Watch: simulated buy fill, 1")
        assert any("Notifications (1 unread)" in s for s in labels(g,0)) and len(g.dump())==2
        assert not g.call("escape 0")
        assert not g.call("close 0") and g.dump()[1][0]
        assert not g.call("activate 1 Strategies") and g.dump()[2][0]
        assert any("Notifications (1 unread)" in s for s in labels(g,2))
        button(g,2,"Notifications (1 unread)")
        after=notice_rows(g,2)
        assert after[0].startswith("Read ·") and after[1].startswith("Mark read ·")
        assert not g.call("escape 2") and not g.call("activate 2 Restart session")
        assert any("Notifications (0 unread)" in s for s in labels(g,2)) and not notice_rows(g,2)
        for _ in range(3):
            time.sleep(5.13);assert not g.call("tick")
        assert any("Notifications (0 unread)" in s for s in labels(g,2))
        button(g,2,"Notifications (0 unread)")
        assert len(notice_rows(g,2))==1 and notice_rows(g,2)[0].startswith("Read ·")
        assert not g.call("escape 2") and not g.call("close 1")
        assert g.call("close 2")==["quit"]
        assert p.wait(timeout=6)==0 and not p.stderr.read() and g.pending+p.stdout.read()==b"timer-remove:23\n"

    mounted,transcript,older,newer=stage(d,TIMELINE.read_bytes(),summary)
    limit=Path(shutil.which("dotnet")).resolve().parent
    home=d/"home";home.mkdir()
    config=d/"config";data=d/"data";state=d/"state";runtime=d/"runtime";runtime.mkdir(mode=0o700)
    os.mknod(runtime/"wayland-test",stat.S_IFSOCK|0o600)
    menu_env=dict(os.environ,HOME=str(home),XDG_CONFIG_HOME=str(config),XDG_DATA_HOME=str(data),
                  XDG_STATE_HOME=str(state),XDG_RUNTIME_DIR=str(runtime),WAYLAND_DISPLAY="wayland-test")
    menu_env.pop("LD_LIBRARY_PATH",None)
    prefix=[sys.executable,"-B",ROOT/"ops/omarchy_paper_hour.py",mounted]
    assert json.loads(run(*prefix,digest(older),"--strategies",env=menu_env))["initialView"]=="strategies"
    assert run(*prefix,digest(newer),"--strategies",env=menu_env)==summary
    assert not config.exists() and not data.exists() and not state.exists()
    stripped=transcript.replace((NOTIFICATIONS_PASS+"\n").encode(),b"",1);assert transcript!=stripped
    false_new=newer.replace(digest(transcript).encode(),digest(stripped).encode(),1)
    (mounted/"suites.log").write_bytes(stripped);(mounted/NOTIFICATIONS_MANIFEST).write_bytes(false_new)
    saved=d/"pin";saved.write_text(digest(false_new)+"\n")
    install=[sys.executable,"-I","-B",ROOT/"ops/omarchy_paper_launcher.py","install","--strategies","--checkout",ROOT,
             "--evidence",mounted,"--saved-pin",saved,"--dotnet",limit]
    assert b"required Strategies notifications guard" in run(*install,env=menu_env,code=1)
    assert run(*prefix,digest(false_new),"--strategies","--gtk",env=menu_env,code=1)
    assert not config.exists() and not data.exists() and not state.exists()
    (mounted/"suites.log").write_bytes(transcript);(mounted/NOTIFICATIONS_MANIFEST).write_bytes(newer);saved.write_text(digest(newer)+"\n")
    assert b"EGM Strategies TEST" in run(*install,env=menu_env)
    entry=data/"applications"/(STRATEGIES_ID+".desktop")
    if shutil.which("desktop-file-validate"):assert not run("desktop-file-validate",entry,env=menu_env)
    if shutil.which("gio"):
        assert not run("gio","launch",entry,env=menu_env)
        end=time.monotonic()+14
        while True:
            finished=[p for p in (state/STRATEGIES_ID).glob("launch-*.log") if b"EGM Strategies exit: " in p.read_bytes()]
            if finished:break
            assert time.monotonic()<end
            time.sleep(.025)
        assert len(finished)==1 and stat.S_IMODE(finished[0].stat().st_mode)==0o600
        assert b"EGM Strategies exit: 3\n" in finished[0].read_bytes()  # real GTK; deliberate absent compositor
    actual=fake(d/"public current GTK",shutil.which("cc"),*flags,"-DSTRATEGIES_AUTOTEST","-DNOTIFICATIONS_GTK")
    original=fake(d/"public earlier GTK",shutil.which("cc"),*flags,"-DSTRATEGIES_AUTOTEST")
    assert not run(*prefix,digest(newer),"--strategies","--gtk",env=actual)
    assert not run(*prefix,digest(older),"--strategies","--gtk",env=original)
    OUT.write_bytes(summary)
print("PASS: actual in-app notifications, immutable displayed keys across arrival and rewind, native keyboard controls, compatible pinned Strategies menu.")
print(NOTIFICATIONS_PASS)
