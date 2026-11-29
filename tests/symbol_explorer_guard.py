"""Native fictional symbol cuts, strict public Explorer launch, GTK inputs and private favorites."""
from concurrent.futures import ThreadPoolExecutor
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

from verify_explorer_history import PREVIEW, fake, draw
from verify_native_reattach_gtk import Driver

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE,OUT=(Path(x).resolve() for x in sys.argv[1:])
PREVIEW=EVIDENCE/PREVIEW
NATIVE=EVIDENCE/"build/bin/Egm.PaperOrderTelemetryEvidence/release/Egm.PaperOrderTelemetryEvidence.dll"
sys.path.insert(0,str(ROOT/"ops"))
import omarchy_paper_hour as pub
from omarchy_paper_launcher import EXPLORER_PASS, EXPLORER_ID
import symbol_explorer_favorites as favorites


def run(*argv,**opts):
    p=subprocess.run(argv,capture_output=True,timeout=60,**opts)
    assert p.returncode==0 and not p.stderr,p
    return p.stdout


def digest(raw): return hashlib.sha256(raw).hexdigest()


@contextmanager
def desktop(a,b,config,env):
    r,w=os.pipe()
    with os.fdopen(r,"rb",buffering=0) as fd,os.fdopen(w,"wb",buffering=0) as writer:
        with subprocess.Popen(["dotnet",PREVIEW,"--gtk-paper-hour-explorer",a,b,config],
                              env=dict(env,EGM_GTK_ABI_CONTROL_FD=str(r)),
                              pass_fds=(r,),stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
            fd.close()
            try: yield p,Driver(p,writer)
            finally:
                if p.poll() is None:p.kill();p.wait(timeout=5)


def controls(g,index=0):
    result=[]
    for row in g.call(f"browser {index}"):
        kind,i,widget,shown,text=row.split(":")
        assert kind=="browser"
        result.append((int(i),widget,shown=="1",bytes.fromhex(text).decode()))
    return result


def button(g,label,index=0,widget="B"):
    matches=[i for i,k,shown,text in controls(g,index) if k==widget and shown and text.startswith(label)]
    assert len(matches)==1,(label,controls(g,index))
    assert not g.call(f"button {index} {matches[0]}")


def recent_model(tmp,a,b):
    d=tmp/"recent-model";d.mkdir()
    (d/"Check.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>')
    (d/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    (d/"Program.cs").write_text("""using System.Diagnostics;
using System.Reflection;
var asm=Assembly.LoadFrom(args[0]);
Type Type(string n)=>asm.GetType("Egm.Omarchy.Preview."+n)!;
object Create(string n)=>Activator.CreateInstance(Type(n),true)!;
object Call(object target,string n,params object[] a)=>target.GetType().GetMethod(n,BindingFlags.NonPublic|BindingFlags.Instance)!.Invoke(target,a)!;
object Static(string t,string n,params object?[] a)=>Type(t).GetMethod(n,BindingFlags.NonPublic|BindingFlags.Static)!.Invoke(null,a)!;
object Field(object target,string n)=>target.GetType().GetProperty(n)!.GetValue(target)!;
void Assert(bool ok){if(!ok) throw new Exception("Incorrect scoped chart/recency.");}
var playback=Create("HourPlayback");
var hour=Static("PaperHourMode","Capture",args[1]);
var origin=new DateTimeOffset(2026,1,5,14,30,0,TimeSpan.Zero);
var explorer=Static("SymbolExplorer","Capture",args[2],origin,null);
long delta=Stopwatch.Frequency*5;
Call(playback,"Restart",0L);
Assert((int)Call(hour,"LatestNativeFill",playback)==-1);
for (int n=1;n<=178;n++){
  Assert((bool)Call(playback,"Tick",n*delta));
  int last=(int)Call(hour,"LatestNativeFill",playback);
  if(n<47)Assert(last==-1);
  if(n==47||n==48)Assert(last==47);
}
Assert((bool)Call(explorer,"Select","stock:aapl",false));
var plan=Call(hour,"View",playback,explorer);
var windows=(Array)Field(plan,"InitialWindows");
var chart=windows.GetValue(0)!;
Assert(((string)Field(chart,"Body")).Contains("No quote at this cut (staleQuote)"));
var plot=Field(chart,"RecordedQuotes");
Assert((string)Field(plot,"Instrument")=="AAPL");
foreach(var segment in (Array)Field(plot,"Segments")){
  foreach(var point in (Array)Field(segment!,"Points")) Assert((int)Field(point!,"Line")<=178);
}
Call(playback,"Restart",900*delta);
Assert((int)Call(hour,"LatestNativeFill",playback)==-1);
var reset=(Array)Field(Call(hour,"View",playback,explorer),"InitialWindows");
Assert(((string)Field(reset.GetValue(0)!,"Body")).Contains("AAPL · 00:00:00"));
Console.WriteLine("native fill recency is bound to the selected physical cursor");
""")
    run("dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false",
        "-p:UseSharedCompilation=false","-m:1","-nr:false",cwd=d)
    assert b"selected physical cursor" in run("dotnet",d/"bin/Release/net10.0/Check.dll",PREVIEW,a,b)


def guarded_stage(d,verified):
    stage=d/"staged public evidence";stage.mkdir()
    paths=[f"{group}/{leaf}" for group,files in pub.FILES.items() for leaf in files]
    for leaf in paths:
        target=stage/leaf;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(EVIDENCE/leaf,target)
    plain="".join(f"{digest((stage/p).read_bytes())}  {p}\n" for p in paths).encode()
    assert (EVIDENCE/pub.MANIFEST).read_bytes()==plain
    (stage/pub.MANIFEST).write_bytes(plain)
    report=stage/pub.SYMBOL_LEAF
    report.parent.mkdir()
    report.write_bytes(verified)
    if (EVIDENCE/"PASS").is_file():
        for name in ("PASS","suites.log"):shutil.copyfile(EVIDENCE/name,stage/name)
    else:
        suite=re.search(rb"^suite=\(\n([\s\w]+?)^\)\n",(ROOT/"tests/run_offline.sh").read_bytes(),re.M)[1].split()
        (stage/"PASS").write_text(f"PASS: {len(suite)} synthetic suites; no real-market, brokerage, service or desktop verification.\n")
        (stage/"suites.log").write_bytes(b"".join(b"== "+n+b" ==\nstructural harness only\n"+
             (EXPLORER_PASS.encode()+b"\n" if n==b"verify_paper_hour" else b"")+b"\n" for n in suite[:-1])+
            b"== verify_offline_focus ==\nFocused native evidence: pinned exact recipes, true SDK-less reuse, scoped preflight, bounded delivery.\n")
    raw=plain+f"{digest(verified)}  {pub.SYMBOL_LEAF}\n{digest((stage/'suites.log').read_bytes())}  suites.log\n".encode()
    recorded=EVIDENCE/pub.SYMBOL_MANIFEST
    if recorded.is_file(): assert recorded.read_bytes()==raw
    (stage/pub.SYMBOL_MANIFEST).write_bytes(raw)
    return stage, digest(raw)


with tempfile.TemporaryDirectory(prefix="explorer-symbols-") as tmp:
    d=Path(tmp)
    a=d/"native-test-run.json"; a.write_bytes(run("dotnet",NATIVE,"capture-synthetic-paper-hour"))
    b=d/"native-quote-tracks.json"; b.write_bytes(run("dotnet",NATIVE,"capture-synthetic-symbol-explorer"))
    assert digest(a.read_bytes())==pub.REPORT and digest(b.read_bytes())==pub.SYMBOL_TAPE
    tracks=json.loads(b.read_bytes())["tracks"]
    assert len(tracks)==4
    assert all(len(t["cuts"])==721 and {c["result"] for c in t["cuts"]}==
        {"ready","marketHalted","snapshotRequired","sequenceGap","staleQuote"} for t in tracks)
    result=run("dotnet",PREVIEW,"--native-paper-hour-explorer-summary",a,b)
    assert digest(result)==pub.SYMBOL_REPORT
    assert json.loads(result)["firstRecentlyTradedCut"]==47
    bad=d/"mutated-tracks.json";bad.write_bytes(b.read_bytes().replace(b'AAPL',b'AAQL',1))
    p=subprocess.run(["dotnet",PREVIEW,"--gtk-paper-hour-explorer",a,bad,bad],capture_output=True,timeout=8)
    assert p.returncode==1 and not p.stdout and b"before GTK" in p.stderr
    recent_model(d,a,b)
    prefs=d/"local-favorite-prelude";prefs.write_bytes(favorites.payload((),True))
    env=fake(d/"toolkit",shutil.which("cc"),"-DSTREAM_ADVISORY","-DSYMBOL_EXPLORER")
    with desktop(a,b,prefs,env) as (p,g):
        until=time.monotonic()+9
        assert [g.line(until) for _ in range(4)]==["backend:wayland","init","timer-install:100","ready"]
        initial=g.dump()
        assert "TEST · 00:00:00" in initial[0][4]
        assert any(shown and "no accepted native fills" in text for _,_,shown,text in controls(g))
        assert not any(shown and "simulated fill" in text for _,k,shown,text in controls(g) if k=="B")
        assert not g.call("query 0 apple")
        button(g,"AAPL")
        assert "Fictional bid 159.62" in g.dump()[0][4]
        assert all(initial[i]==g.dump()[i] for i in (1,2,3))
        assert len(draw(g,0)[2])==2
        button(g,"Add favorite")
        assert any(shown and "AAPL" in text and "favorite" in text for _,_,shown,text in controls(g))
        assert not g.call("query 0 BTC/USD")
        button(g,"BTC/USD",widget="E")
        assert "Fictional bid 51006.98" in g.dump()[0][4]
        assert all(initial[i]==g.dump()[i] for i in (1,2,3))
        assert not g.call("query 0 no-such-asset")
        assert any(shown and "No matching symbols" in text for _,_,shown,text in controls(g))
        assert "BTC-USD" in g.dump()[0][4]
        assert not g.call("close 0")
        assert not g.call("activate 1 Explorer")
        assert "BTC-USD" in g.dump()[4][4]
        time.sleep(5.15)
        assert not g.call("tick")
        assert "BTC-USD · 00:00:05" in g.dump()[4][4] and "TEST · 00:00:05" in g.dump()[1][4]
        for i in (1,2,3):assert not g.call(f"close {i}")
        assert g.call("close 4")==["quit"]
        assert p.wait(timeout=8)==0 and not p.stderr.read()
        rest=g.pending+p.stdout.read()
        assert rest.startswith(b"timer-remove:23\n")
        assert favorites.receipt(rest.split(b"\n",1)[1])=={"stock:aapl":True}

    stage,pin=guarded_stage(d,result)
    launch=[sys.executable,"-B",ROOT/"ops/omarchy_paper_hour.py",stage,pin,"--symbols"]
    home=d/"private home";home.mkdir()
    cfg=home/"custom config";cfg.mkdir()
    actual=fake(d/"bounded public gtk",shutil.which("cc"),"-DSTREAM_ADVISORY","-DSYMBOL_EXPLORER","-DSYMBOL_EXPLORER_AUTOTEST")
    actual.update(HOME=str(home),XDG_CONFIG_HOME=str(cfg))
    assert run(*launch,env=actual)==result and not list(cfg.iterdir())
    invalid=subprocess.run([*launch[:-2],digest((stage/pub.MANIFEST).read_bytes()),"--symbols","--gtk"],env=actual,capture_output=True,timeout=8)
    assert invalid.returncode==1 and not invalid.stdout and invalid.stderr and not list(cfg.iterdir())

    # An old proof with exactly the same complete 144 names neither
    # authorizes a visible native call nor touches the two previous entries.
    log=stage/"suites.log"; manifest=stage/pub.SYMBOL_MANIFEST
    good_log,good_manifest=log.read_bytes(),manifest.read_bytes()
    old_log,n=good_log.replace(EXPLORER_PASS.encode()+b"\n",b"",1),good_log.count(EXPLORER_PASS.encode())
    assert n==1 and len(old_log)<len(good_log)
    old_manifest=good_manifest.replace(digest(good_log).encode(),digest(old_log).encode(),1)
    log.write_bytes(old_log);manifest.write_bytes(old_manifest)
    saved=d/"retained-explorer.sha256";saved.write_text(digest(old_manifest)+"\n")
    private=d/"app data";entries=private/"applications";entries.mkdir(parents=True)
    prior_entries={leaf:entries/leaf for leaf in ("egm-paper-review.desktop","egm-paper-test-hour.desktop")}
    for leaf,path in prior_entries.items():path.write_text(f"Existing {leaf}\n")
    existing={leaf:p.read_bytes() for leaf,p in prior_entries.items()}
    state=d/"private state";runtime=d/"wayland runtime";runtime.mkdir(mode=0o700)
    os.mknod(runtime/"wayland-verify",stat.S_IFSOCK|0o600)
    env_menu=dict(os.environ,HOME=str(home),XDG_CONFIG_HOME=str(cfg),XDG_DATA_HOME=str(private),XDG_STATE_HOME=str(state),
          XDG_RUNTIME_DIR=str(runtime),WAYLAND_DISPLAY="wayland-verify")
    env_menu.pop("LD_LIBRARY_PATH",None)
    installer=[sys.executable,"-I","-B",ROOT/"ops/omarchy_paper_launcher.py","install","--symbols",
               "--checkout",ROOT,"--evidence",stage,"--saved-pin",saved,"--dotnet",Path(shutil.which("dotnet")).resolve().parent]
    refused=subprocess.run([*launch[:-2],digest(old_manifest),"--symbols","--gtk"],env=actual,capture_output=True,timeout=8)
    assert refused.returncode==1 and not refused.stdout and refused.stderr and not list(cfg.iterdir())
    refused=subprocess.run(installer,env=env_menu,capture_output=True,timeout=8)
    assert refused.returncode==1 and b"required Symbol Explorer guard" in refused.stderr and not list(cfg.iterdir())
    log.write_bytes(good_log);manifest.write_bytes(good_manifest);saved.write_text(pin+"\n")
    assert b"EGM Paper Explorer TEST" in run(*installer,env=env_menu)
    entry=entries/(EXPLORER_ID+".desktop")
    assert " launch-symbols " in entry.read_text()
    assert all(existing[leaf]==p.read_bytes() for leaf,p in prior_entries.items())
    native_validator=shutil.which("desktop-file-validate")
    if native_validator:assert run(native_validator,entry,env=env_menu)==b""
    gio=shutil.which("gio")
    if gio:
        assert run(gio,"launch",entry,env=env_menu)==b""
        logs=state/EXPLORER_ID
        deadline=time.monotonic()+14
        while True:
            outputs=[f for f in logs.glob("launch-*.log") if b"EGM paper Explorer exit: " in f.read_bytes()]
            if outputs: break
            assert time.monotonic()<deadline,"GIO Explorer wrapper did not write a native terminal diagnostic."
            time.sleep(.025)
        assert len(outputs)==1 and stat.S_IMODE(outputs[0].stat().st_mode)==0o600
        assert b"EGM paper Explorer exit: 3\n" in outputs[0].read_bytes()
        assert b"local display could not be initialized" in outputs[0].read_bytes()
    assert run(*launch,"--gtk",env=actual)==b""
    pref=cfg/"egm-paper-symbol-explorer/favorites.json"
    assert pref.read_bytes()==b'{"schemaVersion":1,"keys":["stock:aapl"]}\n'
    assert stat.S_IMODE(pref.stat().st_mode)==0o600
    old_home,old_cfg=os.environ.get("HOME"),os.environ.get("XDG_CONFIG_HOME")
    try:
        os.environ.update(HOME=str(home),XDG_CONFIG_HOME=str(cfg))
        assert favorites.capture()==(("stock:aapl",),True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            for f in [pool.submit(favorites.save,{k:True}) for k in ("stock:msft","crypto:btc-usd")]:f.result()
        assert favorites.capture()==(("stock:aapl","stock:msft","crypto:btc-usd"),True)
        referred=d/"untouched.json";referred.write_bytes(b"outside file\n")
        pref.unlink();pref.symlink_to(referred)
        assert favorites.capture()==((),False)
        try:favorites.save({"crypto:eth-usd":True})
        except OSError:pass
        else:raise AssertionError("Followed preference symlink")
        assert pref.is_symlink() and referred.read_bytes()==b"outside file\n"
    finally:
        for key,v in (("HOME",old_home),("XDG_CONFIG_HOME",old_cfg)):
            if v is None:os.environ.pop(key,None)
            else:os.environ[key]=v
    OUT.write_bytes(result)
print("PASS: native stock/crypto chart prefixes, independent selected instrument, accepted-fill recency, real GTK-input callbacks and app-private persistent favorites.")
print(EXPLORER_PASS)
