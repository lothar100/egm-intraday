"""Use the real managed Strategies entry and owned local GTK callbacks, no compositor."""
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
EVIDENCE,REPORT=(Path(a).resolve() for a in sys.argv[1:])
DLL=EVIDENCE/PREVIEW
sys.path.insert(0,str(ROOT/"ops"))
import omarchy_paper_hour as pub
from omarchy_paper_launcher import STRATEGIES_ID,STRATEGIES_PASS


def digest(blob):return hashlib.sha256(blob).hexdigest()


def run(*argv,env=None,code=0):
    result=subprocess.run(argv,env=env,capture_output=True,timeout=25)
    assert result.returncode==code,result
    if code==0:assert not result.stderr,result
    else:assert not result.stdout,result
    return result.stdout if code==0 else result.stderr


@contextmanager
def gui(path,env):
    r,w=os.pipe()
    with os.fdopen(r,"rb",buffering=0) as receiver,os.fdopen(w,"wb",buffering=0) as sender:
        args=["dotnet",DLL,"--gtk-strategies-timeline",path]
        with subprocess.Popen(args,env=dict(env,EGM_GTK_ABI_CONTROL_FD=str(r)),pass_fds=(r,),
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
            receiver.close()
            try:yield p,Driver(p,sender)
            finally:
                if p.poll() is None:p.kill();p.wait(timeout=5)


def parts(g,index=0):
    records=[]
    for line in g.call(f"browser {index}"):
        kind,id_,role,visible,payload=line.split(":")
        assert kind=="browser"
        records.append((int(id_),role,visible=="1",bytes.fromhex(payload).decode()))
    return records


def click(g,prefix,index=0):
    ids=[i for i,kind,visible,text in parts(g,index) if kind=="B" and visible and text.startswith(prefix)]
    assert len(ids)==1,ids
    assert not g.call(f"button {index} {ids[0]}")


def text(g,index=0):
    return [s for _,kind,visible,s in parts(g,index) if kind=="L" and visible]


def bar(g,window):
    vals=[]
    for line in g.call("bars"):
        kind,i,j,caption,bar,caption_skip,bar_skip,show,fraction,what,value=line.split(":")
        if int(i)!=window:continue
        assert kind=="row" and caption==bar and caption_skip==bar_skip=="1"
        if caption=="1":vals.append((int(j),bytes.fromhex(value).decode(),float(fraction)))
    return vals


def stamp(i):
    return f"{i*5//60:02}:{i*5%60:02}"


# Literal expectations from the sealed fixture, independent of the projection's order map.
FILLS = {
    (3, "Momentum Watch"): "M-part · buy 2 @ 100.12 · order M-1 · submitted by M-enter at cut 2",
    (6, "Momentum Watch"): "M-final · buy 1 @ 100.21 · order M-1 · submitted by M-enter at cut 2",
    (8, "Momentum Watch"): "M-closed · sell 3 @ 100.38 · order M-2 · submitted by M-exit at cut 7",
    (10, "Range Guard"): "R-fill · buy 2 @ 100.41 · order R-1 · submitted by R-enter at cut 9",
    (12, "Range Guard"): "R-closed · sell 2 @ 100.34 · order R-2 · submitted by R-exit at cut 11",
}


def check_origins(g, cut, detail):
    for name in ("Range Guard", "Momentum Watch"):
        click(g, "Open " + name, 2)
        windows = g.dump()
        body = windows[detail][4]
        assert windows[detail][0] and f"Selected strategy: {name} (TEST)" in body
        assert stamp(cut) + " / 01:15" in body
        prefix = "Simulated TEST fill "
        expected = FILLS.get((cut, name))
        lines = [line for line in body.splitlines() if line.startswith(prefix)]
        assert lines == ([prefix + expected + f" ({name})"] if expected else []), (cut, name, lines)
        assert prefix not in windows[2][4]
        if name == "Momentum Watch" and cut in (3, 6):
            working = "M-1 (1 units remaining)" if cut == 3 else "none"
            assert "Working order: " + working in body


def contradictions(tmp, graph):
    cases = []
    for fault in ("instrument", "unknown-order", "wrong-owner", "reused-order", "later-order"):
        doc = json.loads(graph)
        if fault == "instrument":
            doc["strategies"][1]["instrument"] = "OTHER"
        elif fault == "reused-order":
            doc["cuts"][9]["cycles"][1]["native"]["orderId"] = "M-1"
        else:
            fill = doc["cuts"][6]["cycles"][0]["native"]
            order = "M-2" if fault == "later-order" else "unknown"
            if fault == "wrong-owner":
                fill = doc["cuts"][10]["cycles"][1]["native"]
                order = "M-1"
            fill["fill"]["orderId"] = fill["orderId"] = order
        path = tmp / (fault + ".json")
        path.write_text(json.dumps(doc))
        cases.append(path)
    return cases


def clock_model(tmp, cases):
    d=tmp/"clock model";d.mkdir()
    (d/"Clock.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>')
    (d/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    (d/"Program.cs").write_text("""using System.Diagnostics;
using System.Reflection;
using System.Text.Json;
const BindingFlags Inst=BindingFlags.Instance|BindingFlags.NonPublic;
// Exercise structural contradictions separately from the public byte-seal gate.
var assembly=Assembly.LoadFrom(args[0]);
var timeline=assembly.GetType("Egm.Omarchy.Preview.StrategyTimelineProjection")!;
var document=timeline.GetNestedType("Document",BindingFlags.NonPublic)!;
var validate=timeline.GetMethod("Validate",BindingFlags.Static|BindingFlags.NonPublic)!;
var options=new JsonSerializerOptions { PropertyNamingPolicy=JsonNamingPolicy.CamelCase };
for(int i=1;i<args.Length;i++){
    var data=JsonSerializer.Deserialize(File.ReadAllBytes(args[i]),document,options)!;
    try { validate.Invoke(null,[data]); }
    catch(TargetInvocationException e) when(i>1 && e.InnerException is InvalidDataException){continue;}
    if(i>1)throw new Exception("Contradictory document passed structural validation: "+args[i]);
}
var type=assembly.GetType("Egm.Omarchy.Preview.StrategyPlayback")!;
var clock=Activator.CreateInstance(type,Inst|BindingFlags.Public,null,[15,5000L],null)!;
object Call(string key,params object[] a)=>type.GetMethod(key,Inst)!.Invoke(clock,a)!;
object Prop(string key)=>type.GetProperty(key,Inst)!.GetValue(clock)!;
void Check(bool yes){if(!yes)throw new Exception("Strategies clock changed.");}
long d=Stopwatch.Frequency*5;
Call("Restart",0L);
Check(!(bool)Call("Tick",d-1));
Check((bool)Call("Tick",4*d) && (int)Prop("Index")==1 && !(bool)Call("Tick",4*d));
Check((bool)Call("Pause") && !(bool)Call("Tick",100*d));
Check((bool)Call("Resume",100*d) && !(bool)Call("Tick",101*d-1) && (bool)Call("Tick",101*d));
Call("Restart",0L);
for(int i=1;i<=15;i++){
    Check(!(bool)Call("Tick",i*d-1L) && (int)Prop("Index")==i-1);
    Check((bool)Call("Tick",i*d) && (int)Prop("Index")==i);
}
Check((string)Prop("Status")=="Complete" && !(bool)Call("Tick",100*d));
Console.WriteLine("15 bounded unpaused strategy advances");
""")
    p=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false",
                      "-p:UseSharedCompilation=false","-m:1","-nr:false"],cwd=d,capture_output=True,timeout=45)
    assert p.returncode==0,(p.stdout,p.stderr)
    assert b"15 bounded unpaused strategy advances" in run("dotnet",d/"bin/Release/net10.0/Clock.dll",DLL,REPORT,*cases)


def staged(tmp,graph):
    p=tmp/"actual evidence";p.mkdir()
    plain=(EVIDENCE/pub.MANIFEST).read_bytes()
    for row in plain.decode().splitlines():
        sha,leaf=row.split("  ")
        out=p/leaf;out.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(EVIDENCE/leaf,out)
        assert digest(out.read_bytes())==sha
    r=p/pub.STRATEGIES_LEAF;r.parent.mkdir();r.write_bytes(graph)
    if (EVIDENCE/"PASS").is_file():
        for leaf in ("PASS","suites.log"):shutil.copyfile(EVIDENCE/leaf,p/leaf)
    else:
        # Full guard runs this test before emitting its final PASS/transcript.
        # The final repeat independently consumes the actual generated outputs.
        suite=re.search(rb"^suite=\(\n([\s\w]+?)^\)\n",(ROOT/"tests/run_offline.sh").read_bytes(),re.M)[1].split()
        (p/"PASS").write_text(f"PASS: {len(suite)} synthetic suites; no real-market, brokerage, service or desktop verification.\n")
        (p/"suites.log").write_bytes(b"".join(b"== "+n+b" ==\nstructural harness only\n"+
            (STRATEGIES_PASS.encode()+b"\n" if n==b"verify_paper_hour" else b"")+b"\n" for n in suite[:-1])+
            b"== verify_offline_focus ==\nFocused native evidence: pinned exact recipes, true SDK-less reuse, scoped preflight, bounded delivery.\n")
    good=(p/"suites.log").read_bytes()
    manifest=plain+f"{digest(graph)}  {pub.STRATEGIES_LEAF}\n{digest(good)}  suites.log\n".encode()
    if (EVIDENCE/pub.STRATEGIES_MANIFEST).is_file():assert (EVIDENCE/pub.STRATEGIES_MANIFEST).read_bytes()==manifest
    (p/pub.STRATEGIES_MANIFEST).write_bytes(manifest)
    return p,good,manifest


graph=REPORT.read_bytes()
assert digest(graph)==pub.STRATEGIES_REPORT
with tempfile.TemporaryDirectory(prefix="strategies-native-gtk-") as d:
    tmp=Path(d)
    cases=contradictions(tmp,graph)
    clock_model(tmp,cases)
    invalid=tmp/"bad-timeline.json";invalid.write_bytes(graph.replace(b"Range Guard",b"Other Guard",1))
    flags=["-DSTREAM_ADVISORY","-DSTRATEGIES_GTK","-DTHEME_PROBE","-DOMARCHY_FILE_PROBE"]
    env=fake(tmp/"toolkit",shutil.which("cc"),*flags)
    for bad in [invalid,*cases]:
        assert b"before GTK" in run("dotnet",DLL,"--gtk-strategies-timeline",bad,env=env,code=1)
    with gui(REPORT,env) as (p,g):
        until=time.monotonic()+9
        assert [g.line(until) for _ in range(4)]==["backend:wayland","init","timer-install:100","ready"]
        a=g.dump()
        assert set(a)=={0} and a[0][0] and "EGM | Strategies | TEST" in a[0][3]
        assert "Playing · TEST · 00:00 / 01:15" in a[0][4]
        rendered=text(g)
        assert sum("Waiting · no trade" in x for x in rendered)==2 and sum("Paper P&L unavailable" in x for x in rendered)==2
        assert sum("Native admission\nNot reached" in x for x in rendered)==2
        assert sum("Decision\nCurrent: No trade" in x and "<span foreground=" in x for x in rendered)==2
        assert g.call("activate 0 Pause playback")==["timer-remove:23"]
        assert "Paused" in g.dump()[0][4] and set(g.dump())=={0}
        assert g.call("activate 0 Resume playback")==["timer-install:100"]
        click(g,"Open Momentum Watch")
        assert set(g.dump())=={0,1} and "Momentum Watch" in g.dump()[1][4] and not bar(g,1)
        # Real separate windows must not leave a stale Detail command in a recreated
        # roster. See the actual menu callbacks as well as the visible bodies.
        assert not g.call("close 0") and not g.dump()[0][0] and g.dump()[1][0]
        assert g.call("menus 1")==["menu:Strategies","menu:Pause playback","menu:Resume playback","menu:Restart session"]
        assert not g.call("activate 1 Strategies") and set(g.dump())=={0,1,2} and g.dump()[2][0]
        assert not g.call("close 1") and not g.dump()[1][0]
        assert g.call("menus 2")==["menu:Strategies","menu:Pause playback","menu:Resume playback","menu:Restart session"]
        click(g,"Open Momentum Watch",2)
        assert len(g.dump())==4 and "Momentum Watch" in g.dump()[3][4] and not bar(g,3)
        check_origins(g,0,3)
        detail=4
        fault_red=None
        for i in range(1,16):
            time.sleep(5.13)
            assert g.call("tick")==(["timer-complete"] if i==15 else [])
            assert stamp(i) in g.dump()[2][4]
            rows=text(g,2)
            if i==1:
                assert any("Native veto · Blocked by hard rule" in s and "<span" not in s for s in rows)
                assert any("Hard rule\nCurrent: Blocked" in s for s in rows)
                assert bar(g,3)==[(3,"0%",0.0)]
                assert "No Jev probabilities" in g.dump()[3][4]
                check_origins(g,1,3)
                assert not g.call("close 3") and not g.dump()[3][0]
            if i==2:
                assert not g.dump()[3][0] and len(g.dump())==4
                click(g,"Open Range Guard",2)
                assert len(g.dump())==5 and "Range Guard" in g.dump()[4][4]
                assert any("Native admission\nCurrent: Blocked" in s for s in rows) and not bar(g,4)
                click(g,"Open Momentum Watch",2)
                assert len(g.dump())==5 and "Momentum Watch" in g.dump()[4][4] and bar(g,4)==[(3,"100%",1.0)]
            if i==4:
                assert sum("Quote fault · Quote blocked" in s and "<span foreground=" in s for s in rows)==2
                colors=[re.search(r'foreground="(#[0-9A-F]{6})"',s)[1] for s in rows
                        if "Quote fault ·" in s or "Quote\nCurrent: Blocked" in s]
                assert len(colors)==4 and len(set(colors))==1
                fault_red=colors[0]
                assert not bar(g,4)
            if i==5:assert sum("blocked 5 fixture seconds" in s for s in rows)==2
            if i==6:
                assert sum("Quote fault" in s for s in rows)==0 and any("Simulated fill recorded" in s for s in rows)
                assert "Quote input recovered on a verified native Ready receipt." in g.dump()[2][4]
                assert "Held units: 3" in g.dump()[4][4] and not bar(g,4)
            if i>=2:
                check_origins(g,i,detail)
            if i==6:
                assert not g.call("close 4") and not g.dump()[4][0]
                detail=5
                check_origins(g,i,detail)
            if i==13:
                fault=[s for s in rows if "Quote fault ·" in s or "Quote\nCurrent: Blocked" in s]
                assert len(fault)==4 and all(f'foreground="{fault_red}"' in s for s in fault)
                assert "past the fixture age bound" in g.dump()[detail][4]
            if i==14:
                assert sum("Quote fault" in s for s in rows)==0 and "Quote input recovered" in g.dump()[2][4]
        assert "Complete · TEST · 01:15 / 01:15" in g.dump()[2][4]
        assert not g.call(f"close {detail}")
        assert g.call("activate 2 Restart session")==["timer-install:100"]
        assert "00:00 / 01:15" in g.dump()[2][4] and all(not g.dump()[j][0] for j in (0,1,3,4,5))
        assert g.call("close 2")==["quit"]
        assert p.wait(timeout=7)==0 and not p.stderr.read() and g.pending+p.stdout.read()==b"timer-remove:23\n"

    staged_dir,trace,bound=staged(tmp,graph)
    host=Path(shutil.which("dotnet")).resolve().parent
    cfg=tmp/"user config";data=tmp/"user data";app=data/"applications";app.mkdir(parents=True)
    for old in ("egm-paper-review","egm-paper-test-hour","egm-paper-symbol-explorer"):
        (app/(old+".desktop")).write_text("existing entry: "+old)
    old_entries={p.name:p.read_bytes() for p in app.iterdir()}
    home=tmp/"home";home.mkdir()
    state=tmp/"state";runtime=tmp/"run";runtime.mkdir(mode=0o700)
    os.mknod(runtime/"wayland-test",stat.S_IFSOCK|0o600)
    launch_env=dict(os.environ,HOME=str(home),XDG_CONFIG_HOME=str(cfg),XDG_DATA_HOME=str(data),XDG_STATE_HOME=str(state),
                    XDG_RUNTIME_DIR=str(runtime),WAYLAND_DISPLAY="wayland-test")
    launch_env.pop("LD_LIBRARY_PATH",None)
    saved=tmp/"external.sha256";saved.write_text(digest(bound)+"\n")
    installer=[sys.executable,"-I","-B",ROOT/"ops/omarchy_paper_launcher.py","install","--strategies","--checkout",ROOT,
               "--dotnet",host,"--evidence",staged_dir,"--saved-pin",saved]
    launcher=[sys.executable,"-B",ROOT/"ops/omarchy_paper_hour.py",staged_dir,digest(bound),"--strategies"]
    assert json.loads(run(*launcher,env=launch_env))["selectedStrategy"] is None
    stripped=trace.replace(STRATEGIES_PASS.encode()+b"\n",b"",1)
    assert stripped!=trace
    forged=bound.replace(digest(trace).encode(),digest(stripped).encode(),1)
    (staged_dir/"suites.log").write_bytes(stripped);(staged_dir/pub.STRATEGIES_MANIFEST).write_bytes(forged)
    saved.write_text(digest(forged)+"\n")
    assert b"required Strategies GTK guard" in run(*installer,env=launch_env,code=1)
    assert run(*launcher[:-2],digest(forged),"--strategies","--gtk",env=launch_env,code=1)
    assert not cfg.exists() and not state.exists() and set(x.name for x in app.iterdir())==set(old_entries)
    (staged_dir/"suites.log").write_bytes(trace);(staged_dir/pub.STRATEGIES_MANIFEST).write_bytes(bound)
    saved.write_text(digest(bound)+"\n")
    assert b"EGM Strategies TEST" in run(*installer,env=launch_env)
    opened=app/(STRATEGIES_ID+".desktop");assert " launch-strategies " in opened.read_text()
    assert all((app/name).read_bytes()==content for name,content in old_entries.items())
    if shutil.which("desktop-file-validate"):assert not run("desktop-file-validate",opened,env=launch_env)
    if shutil.which("gio"):
        assert not run("gio","launch",opened,env=launch_env)
        until=time.monotonic()+15
        while True:
            finished=[p for p in (state/STRATEGIES_ID).glob("launch-*.log") if b"EGM Strategies exit: " in p.read_bytes()]
            if finished:break
            assert time.monotonic()<until
            time.sleep(.025)
        assert len(finished)==1 and stat.S_IMODE(finished[0].stat().st_mode)==0o600
        assert b"EGM Strategies exit: 3\n" in finished[0].read_bytes()
    automated=fake(tmp/"bounded public gtk",shutil.which("cc"),*flags,"-DSTRATEGIES_AUTOTEST")
    assert not run(*launcher,"--gtk",env=automated)
print("PASS: actual Strategies roster first, row-selected separate Detail, causal timeline, visible native cap bars and explicit new launcher.")
print(STRATEGIES_PASS)
