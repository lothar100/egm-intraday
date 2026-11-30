"""Actual same-run paper data + monotonic one-hour playback and native controls."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from verify_explorer_history import PREVIEW,fake,draw
from verify_native_reattach_gtk import Driver

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE,OUT=(Path(p).resolve() for p in sys.argv[1:])
NATIVE=EVIDENCE/"build/bin/Egm.PaperOrderTelemetryEvidence/release/Egm.PaperOrderTelemetryEvidence.dll"
DLL=EVIDENCE/PREVIEW
PIN="0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0"

def ran(*args,**kw):
    p=subprocess.run(args,timeout=20,capture_output=True,**kw)
    assert p.returncode==0 and not p.stderr,p
    return p.stdout

def digest(b):return hashlib.sha256(b).hexdigest()

def model(tmp):
    d=tmp/"actual-hour-clock";d.mkdir()
    (d/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    (d/"Clock.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>')
    (d/"Program.cs").write_text('''
using System.Reflection;
var cls=Assembly.LoadFrom(args[0]).GetType("Egm.Omarchy.Preview.HourPlayback")!;
var inst=Activator.CreateInstance(cls, true)!;
object Run(string n,params object[] a)=>cls.GetMethod(n,BindingFlags.Instance|BindingFlags.NonPublic)!.Invoke(inst,a)!;
object Prop(string n)=>cls.GetProperty(n,BindingFlags.Instance|BindingFlags.NonPublic)!.GetValue(inst)!;
static void Assert(bool t){if(!t)throw new Exception("Clock mismatch");}
long step=System.Diagnostics.Stopwatch.Frequency*5;
Run("Restart",0L);
Assert(!(bool)Run("Tick",step-1) && (int)Prop("Index")==0);
Assert((bool)Run("Tick",8*step) && (int)Prop("Index")==1 && !(bool)Run("Tick",8*step));
Assert((bool)Run("Pause") && !(bool)Run("Tick",10*step) && (int)Prop("Index")==1);
Assert((bool)Run("Resume",10*step) && !(bool)Run("Tick",11*step-1L) && (bool)Run("Tick",11*step));
Run("Restart",0L);
for(int n=1;n<=720;n++){
  Assert(!(bool)Run("Tick",n*step-1L) && (int)Prop("Index")==n-1);
  Assert((bool)Run("Tick",n*step) && (int)Prop("Index")==n);
}
Assert((string)Prop("Status")=="Complete" && !(bool)Run("Tick",800*step));
Console.WriteLine("native playback model requires all 720 elapsed five-second steps");
''')
    p=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false","-p:UseSharedCompilation=false"],
        capture_output=True,cwd=d,timeout=50)
    assert p.returncode==0,(p.stdout,p.stderr)
    assert b"720 elapsed five-second steps" in ran("dotnet",d/"bin/Release/net10.0/Clock.dll",DLL)

@contextmanager
def display(a,env):
    r,w=os.pipe()
    with os.fdopen(r,"rb",buffering=0) as fd,os.fdopen(w,"wb",buffering=0) as writer:
        argv=["dotnet",DLL,"--gtk-paper-hour",a]
        with subprocess.Popen(argv,env=dict(env,EGM_GTK_ABI_CONTROL_FD=str(r)),
                              pass_fds=(r,),stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
            fd.close()
            try:yield p,Driver(p,writer)
            finally:
                if p.poll() is None:p.kill();p.wait(timeout=5)

def ui(gui,needle):
    w=gui.dump()
    for i in (0,1,2,3):
        if w[i][0]:assert needle in w[i][4],w[i][4]
    return w

with tempfile.TemporaryDirectory(prefix="hour-offline-") as tmp:
    d=Path(tmp);raw=ran("dotnet",NATIVE,"capture-synthetic-paper-hour")
    assert digest(raw)==PIN and len(raw)<512*1024
    file=d/"canonical-hour.json";file.write_bytes(raw)
    payload=json.loads(raw);rows=payload["cuts"]
    assert len(rows)==721 and all(r["elapsedMs"]==5000*i and r["index"]==i for i,r in enumerate(rows))
    assert len({r["rawQuoteSha256"] for r in rows})==721 and len({r["regime"] for r in rows})==8
    assert all(not r["complete"] for r in rows[:-1]) and rows[-1]["complete"] and rows[-1]["working"] is None
    assert [(r["quoteStatus"],r["actions"][0]["cap"]) for r in (rows[175],rows[364])]==[("staleQuote",None),("marketHalted",None)]
    assert {r["quoteStatus"] for r in rows} >= {"ready","staleQuote","marketHalted","sequenceGap"}
    assert rows[11]["actions"][0]["cap"]["passed"] is False and rows[29]["working"]["outstanding"]==4 and rows[29]["held"]==0
    assert rows[38]["actions"][0]["reason"]=="workingOrderExists" and rows[38]["actions"][0]["cap"] is None
    assert rows[54]["working"]["cancelPending"] and rows[61]["actions"][0]["fill"]["units"]==1 and rows[71]["working"] is None
    complete=json.loads(ran("dotnet",DLL,"--native-paper-hour-summary",file))
    assert complete["durationMs"]==3_600_000 and complete["cuts"]==721 and complete["nativeFills"]==11 and not complete["actualElapsedPlaybackMeasured"]
    corrupted=d/"corrupt";corrupted.write_bytes(raw[:-2]+b"x\n")
    denied=subprocess.run(["dotnet",DLL,"--gtk-paper-hour",corrupted],capture_output=True,timeout=5)
    assert denied.returncode==1 and not denied.stdout and b"before GTK" in denied.stderr
    model(d)
    env=fake(d/"hour GTK",shutil.which("cc"),"-DSTREAM_ADVISORY")
    with display(file,env) as (p,g):
        assert [g.line(time.monotonic()+9) for _ in range(4)]==["backend:wayland","init","timer-install:100","ready"]
        ui(g,"Playing · TEST · 00:00:00")
        assert g.call("activate 0 Pause playback")==["timer-remove:23"]
        ui(g,"Paused · TEST · 00:00:00")
        assert g.call("activate 1 Pause playback")==[]
        assert g.call("activate 3 Resume playback")==["timer-install:100"]
        assert not g.call("tick")
        ui(g,"Playing · TEST · 00:00:00")
        time.sleep(5.15)
        assert not g.call("tick")
        ui(g,"Playing · TEST · 00:00:05")
        assert not g.call("tick")
        ui(g,"Playing · TEST · 00:00:05")
        assert draw(g,0)[2] # actual updated bid/ask chart
        assert not g.call("close 2")
        assert not g.call("activate 1 Detail")
        assert "00:00:05" in g.dump()[4][4]
        assert not g.call("activate 4 Restart session")
        ui(g,"Playing · TEST · 00:00:00")
        assert "00:00:00" in g.dump()[4][4]
        for i in (0,1,3):assert not g.call(f"close {i}")
        assert g.call("close 4")==["quit"]
        # The Driver may have read the final source removal alongside done.
        assert p.wait(timeout=6)==0 and g.pending+p.stdout.read()==b"timer-remove:23\n" and not p.stderr.read()
    # Exercise the actual bounded hour launcher and its separate pin roster.
    sys.path.insert(0,str(ROOT/"ops"))
    import omarchy_paper_hour as entry
    stage=d/"tested-hour-build";stage.mkdir()
    rows_manifest=[]
    for group,names in entry.FILES.items():
        for name in names:
            relative=f"{group}/{name}";src=EVIDENCE/relative;dest=stage/relative
            dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dest)
            rows_manifest.append(f"{digest(dest.read_bytes())}  {relative}\n")
    m="".join(rows_manifest).encode()
    recorded=EVIDENCE/entry.MANIFEST
    if recorded.is_file(): assert recorded.read_bytes()==m
    (stage/entry.MANIFEST).write_bytes(m)
    proof=EVIDENCE/"PASS"
    if proof.is_file() and (EVIDENCE/"suites.log").is_file():
        for leaf in ("PASS","suites.log"):shutil.copyfile(EVIDENCE/leaf,stage/leaf)
    else:
        # Guard runs before it publishes PASS. Separate post-PASS proof reuses its genuine files.
        import re
        suite=re.search(rb"^suite=\(\n([\s\w]+?)^\)\n",(ROOT/"tests/run_offline.sh").read_bytes(),re.M)[1].split()
        (stage/"PASS").write_text(f"PASS: {len(suite)} synthetic suites; no real-market, brokerage, service or desktop verification.\n")
        (stage/"suites.log").write_bytes(b"".join(b"== "+n+b" ==\nstructural harness only\n\n" for n in suite[:-1])+
             b"== verify_offline_focus ==\nFocused native evidence: pinned exact recipes, true SDK-less reuse, scoped preflight, bounded delivery.\n")
    expected=d/"retained-hour.sha256";expected.write_text(digest(m)+"\n")
    launch=[sys.executable,"-B",ROOT/"ops/omarchy_paper_hour.py",stage,digest(m)]
    assert json.loads(ran(*launch))==complete
    wrong=subprocess.run([*launch[:-1],"0"*64],capture_output=True,timeout=10)
    assert wrong.returncode==1 and not wrong.stdout and wrong.stderr
    home=d/"local demo home";home.mkdir()
    launch_env=dict(os.environ,HOME=str(home),XDG_CONFIG_HOME=str(home/"XDG c"),XDG_DATA_HOME=str(home/"XDG a"),
                    XDG_STATE_HOME=str(home/"XDG s"))
    installer=[sys.executable,"-I","-B",ROOT/"ops/omarchy_paper_launcher.py","install",
               "--checkout",ROOT,"--evidence",stage,"--saved-pin",expected,"--dotnet",Path(shutil.which("dotnet")).resolve().parent]
    # A real existing manual entry is not overwritten by the new identifier.
    entries=home/"XDG a/applications";entries.mkdir(parents=True)
    previous=entries/"egm-paper-review.desktop";previous.write_bytes(b"pre-existing manual entry\n")
    ran(*installer,"--hour",env=launch_env)
    hour_entry=entries/"egm-paper-test-hour.desktop"
    assert previous.read_bytes()==b"pre-existing manual entry\n" and " launch-hour " in hour_entry.read_text()
    validator=shutil.which("desktop-file-validate")
    if validator: assert ran(validator,hour_entry)==b""
    # Verify the exact known prior manual roster and defend against an
    # arbitrary altered subset, even with the same suite count and terminal.
    original_pass=(stage/"PASS").read_bytes()
    original_log=(stage/"suites.log").read_bytes()
    previous_log=original_log
    import re
    previous_log,n=re.subn(rb"^== verify_paper_hour ==\n[\s\S]*?(?=^== |\Z)",b"",previous_log,flags=re.M)
    assert n==1
    # A plausible PASS, intact pinned apps and a real previous manual
    # roster are not authorization to run either public Hour call path.
    denied_host=d/"must not launch dotnet"
    denied_host.mkdir()
    called=d/"unexpected native invocation"
    spy=denied_host/"dotnet"
    spy.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(called)!r}).touch()\nraise SystemExit(29)\n")
    spy.chmod(0o700)
    denied_env=dict(os.environ,PATH=str(denied_host)+":"+os.environ["PATH"])
    def refuse_direct():
        for switch in ([],["--gtk"]):
            result=subprocess.run([*launch,*switch],env=denied_env,capture_output=True,timeout=8)
            assert result.returncode==1 and not result.stdout and result.stderr and not called.exists()
    (stage/"suites.log").unlink()
    refuse_direct()
    (stage/"suites.log").write_bytes(original_log.replace(b"== verify_quotes ==",b"== verify_forged ==",1))
    refuse_direct()
    (stage/"PASS").write_bytes(re.sub(rb"PASS: [0-9]+",b"PASS: 143",original_pass))
    (stage/"suites.log").write_bytes(previous_log)
    refuse_direct()
    demo_pin=d/"prior-manual.sha256"
    demo_manifest=b"independently pinned manual test manifest\n"
    (stage/"demo-build.sha256").write_bytes(demo_manifest)
    demo_pin.write_text(digest(demo_manifest)+"\n")
    manual=installer.copy();manual[manual.index(expected)]=demo_pin
    previous.unlink()
    assert b"EGM Paper Review" in ran(*manual,env=launch_env)
    old_hour=subprocess.run([*installer,"--hour"],capture_output=True,env=launch_env,timeout=8)
    assert old_hour.returncode==1 and b"another guard" in old_hour.stderr
    (stage/"suites.log").write_bytes(previous_log.replace(b"== verify_quotes ==",b"== verify_forged ==",1))
    forged=subprocess.run(manual,capture_output=True,env=launch_env,timeout=8)
    assert forged.returncode==1 and b"another guard" in forged.stderr
    OUT.write_text(json.dumps(complete,separators=(",",":"))+"\n")
print("PASS: 721 immutable physical cuts, genuine native lifecycle and EOF, monotonic one-hour clock model and real GTK controls.")
