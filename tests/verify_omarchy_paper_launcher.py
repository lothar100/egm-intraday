"""Desktop quoting, no-clobber and real existing pre-GTK Joint guard via the launcher."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE,REPORT=(Path(x).resolve() for x in sys.argv[1:])
PY=Path(sys.executable).resolve()
REAL=Path(shutil.which("dotnet")).resolve()
LAUNCH=ROOT/"ops/omarchy_paper_launcher.py"

def timewait(c):
    until=time.monotonic()+12
    while not c():
        assert time.monotonic()<until
        time.sleep(.025)

def invoke(*args,**vol):
    return subprocess.run(args,capture_output=True,timeout=12,**vol)

def digest(b):
    return hashlib.sha256(b).hexdigest()

with tempfile.TemporaryDirectory(prefix="egm-paper-launcher test - ") as tmp, tempfile.TemporaryDirectory(prefix="egm-wl-",dir="/tmp") as wl:
    d=Path(tmp);wayland=Path(wl);sock=None
    try:
        sock=socket.socket(socket.AF_UNIX);sock.bind(str(wayland/"wayland-proof"))
    except PermissionError:
        # The cloud sandbox itself may deny socket(). A native stub intercepts
        # only the GTK entry below; this node is not a simulated compositor.
        if sock is not None:sock.close();sock=None
        os.mknod(wayland/"wayland-proof",stat.S_IFSOCK|0o600)
    home=d/"home";home.mkdir()
    config=d/"cfg %f ' ` $ \" \\ name";data=d/"data";state=d/"state"
    checkout=d/"trusted checkout";checkout.mkdir()
    evidence=d/"offline evidence";evidence.mkdir()
    root=checkout/"ops";shutil.copytree(ROOT/"ops",root)
    shutil.copytree(ROOT/"fixtures",checkout/"fixtures")
    (checkout/"tests").mkdir();runner=(ROOT/"tests/run_offline.sh").read_bytes()
    (checkout/"tests/run_offline.sh").write_bytes(runner)
    manifest=(EVIDENCE/"demo-build.sha256").read_bytes()
    (evidence/"demo-build.sha256").write_bytes(manifest)
    for row in manifest.decode().splitlines():
        _,path=row.split("  ");dest=evidence/path;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(EVIDENCE/path,dest)
    localpin=d/"independent build.sha256";localpin.write_text(digest(manifest)+"\n")

    if (EVIDENCE/"PASS").is_file():
        shutil.copyfile(EVIDENCE/"PASS",evidence/"PASS")
        shutil.copyfile(EVIDENCE/"suites.log",evidence/"suites.log")
    else:
        # A guarded suite runs before the outer PASS is published. The genuine
        # completed-evidence input is separately exercised after guard completion.
        names=re.search(rb"^suite=\(\n([\s\w]+?)^\)\n",runner,re.M)[1].split()
        (evidence/"PASS").write_bytes(f"PASS: {len(names)} synthetic suites; no real-market, brokerage, service or desktop verification.\n".encode())
        (evidence/"suites.log").write_bytes(b"".join(b"== "+n+b" ==\nstructural harness; separately execute the actual native evidence below\n\n" for n in names[:-1])+
            b"== verify_offline_focus ==\nFocused native evidence: pinned exact recipes, true SDK-less reuse, scoped preflight, bounded delivery.\n")
    calls=d/"native-called.jsonl"
    shim=d/"selected dotnet";shim.mkdir();dotnet=shim/"dotnet"
    dotnet.write_text(f"""#!{PY}
import json,os,sys
with open({str(calls)!r},"a") as out: out.write(json.dumps(dict(args=sys.argv[1:],env=dict(os.environ)))+"\\n")
if "--gtk-joint-review" in sys.argv:
    print("Synthetic probe: Operation not permitted (errno 1)",file=sys.stderr)
    sys.exit(23)
os.execv({str(REAL)!r},[{str(REAL)!r},*sys.argv[1:]])
""")
    dotnet.chmod(0o700)
    env=dict(os.environ,HOME=str(home),XDG_CONFIG_HOME=str(config),XDG_DATA_HOME=str(data),XDG_STATE_HOME=str(state),
             XDG_RUNTIME_DIR=str(wayland),WAYLAND_DISPLAY="wayland-proof",LANG="C.UTF-8",PYTHONPATH="/attacker",PYTHONHOME="/attacker",
             DOTNET_ROOT="/attacker",DOTNET_STARTUP_HOOKS="/attacker",GTK_MODULES="/attacker",GDK_BACKEND="x11",
             LD_LIBRARY_PATH="/attacker",GTK_THEME="untrusted:dark",GIO_EXTRA_MODULES="/attacker",DBUS_SESSION_BUS_ADDRESS="unix:path=/attacker")
    tool=root/LAUNCH.name
    installer=[PY,"-I","-B",tool,"install","--checkout",checkout,"--evidence",evidence,"--saved-pin",localpin,"--dotnet",shim]
    target=data/"applications/egm-paper-review.desktop";conf=config/"egm-paper-review/launch.json"
    untouched=d/"unrelated-target";untouched.mkdir()
    alias=d/"unrelated-alias";alias.symlink_to(untouched,target_is_directory=True)
    for var in ("XDG_CONFIG_HOME","XDG_DATA_HOME"):
        badenv=dict(env,**{var:str(alias/"section")})
        refuse=invoke(*installer,env=badenv)
        assert refuse.returncode==1 and not list(untouched.iterdir()) and not conf.exists() and not target.exists()
    refuse=invoke(PY,"-I","-B",tool,"launch",conf,env=dict(env,XDG_STATE_HOME=str(alias/"section")))
    assert refuse.returncode==2 and not list(untouched.iterdir())
    api=importlib.util.spec_from_file_location("paper_launch_test",tool)
    m=importlib.util.module_from_spec(api);api.loader.exec_module(m)
    move=d/"visible";moved=d/"moved";move.mkdir()
    with m.tree_dir(move,True) as saved:
        move.rename(moved);move.mkdir()
        try:
            m.publish(saved,"refuse",b"private payload",0o600)
        except ValueError:
            pass
        else:
            raise AssertionError("Installer wrote through a stale XDG directory descriptor")
        assert not list(move.iterdir()) and not list(moved.iterdir())
    inguard=evidence/"inside evidence.sha256";inguard.write_bytes(localpin.read_bytes())
    internal=installer.copy();internal[internal.index(localpin)]=inguard
    assert invoke(*internal,env=env).returncode==1 and not target.exists() and not conf.exists()
    bad=localpin.read_bytes()
    localpin.write_bytes(bad+b"\n");assert invoke(*installer,env=env).returncode==1 and not conf.exists()
    localpin.write_bytes(bad)
    unlinked=(evidence/"suites.log").read_bytes();(evidence/"suites.log").write_bytes(b"== verify_offline_focus ==\nPASS\n")
    assert invoke(*installer,env=env).returncode==1 and not conf.exists()
    (evidence/"suites.log").write_bytes(unlinked)
    target.parent.mkdir(parents=True);target.write_bytes(b"unrelated entry\n")
    assert invoke(*installer,env=env).returncode==1 and target.read_bytes()==b"unrelated entry\n" and not conf.exists()
    target.unlink()
    p=invoke(*installer,env=env);assert p.returncode==0,(p.stdout,p.stderr)
    mtimes=[x.stat().st_mtime_ns for x in (target,conf)]
    assert invoke(*installer,env=env).returncode==0 and [x.stat().st_mtime_ns for x in (target,conf)]==mtimes
    assert stat.S_IMODE(conf.stat().st_mode)==0o600
    validate=shutil.which("desktop-file-validate");gio=shutil.which("gio")
    if validate:
        r=invoke(validate,target);assert (r.returncode,r.stdout,r.stderr)==(0,b"",b""),(r.stdout,r.stderr)
    else: print("desktop-file-validate not installed; use this optional independent parser separately.")
    logs=state/"egm-paper-review"
    if gio:
        gio_env=dict(env);gio_env.pop("GTK_MODULES",None);gio_env.pop("LD_LIBRARY_PATH",None);gio_env.pop("GIO_EXTRA_MODULES",None)
        r=invoke(gio,"launch",target,env=gio_env);assert r.returncode==0,(r.stdout,r.stderr)
        timewait(lambda:logs.is_dir() and any(b"exit: 23" in p.read_bytes() for p in logs.glob("launch-*.log")))
    else: print("GIO not installed; direct integration still tests wrapper and supported argv.")
    calls.unlink(missing_ok=True)
    result=invoke(PY,"-I","-B",tool,"launch",conf,env=env);assert result.returncode==23,(result.returncode,result.stdout,result.stderr)
    touched=[json.loads(row) for row in calls.read_text().splitlines()]
    assert len(touched)==5 and [r["args"][1] for r in touched]==[
         "snapshot-pipe","recorded-quote-receipt","recorded-quote-clock","synthetic-joint-same-run-paper","--gtk-joint-review"],touched
    for row in touched:
        fixed=row["env"]
        assert fixed["PATH"]==str(shim)+":/usr/bin:/bin" and fixed["WAYLAND_DISPLAY"]=="wayland-proof"
        assert fixed["HOME"]==str(home) and fixed["XDG_RUNTIME_DIR"]==str(wayland) and fixed["XDG_CONFIG_HOME"]==str(config)
        assert not set(fixed)&{"DOTNET_ROOT","DOTNET_STARTUP_HOOKS","GIO_EXTRA_MODULES","LD_LIBRARY_PATH","GTK_MODULES","GTK_THEME","GDK_BACKEND","PYTHONPATH","PYTHONHOME","DBUS_SESSION_BUS_ADDRESS"}
    assert all(stat.S_IMODE(p.stat().st_mode)==0o600 for p in logs.iterdir())
    assert any(b"Operation not permitted (errno 1)" in p.read_bytes() for p in logs.iterdir())
    assert not any(b"/attacker" in p.read_bytes() for p in logs.iterdir())
    calls.unlink()
    for key, value, expected in [
        ("XDG_RUNTIME_DIR",None,b"XDG_RUNTIME_DIR is not set"),
        ("XDG_RUNTIME_DIR",str(wayland/"missing"),b"XDG_RUNTIME_DIR is not an accessible canonical directory"),
        ("WAYLAND_DISPLAY",None,b"WAYLAND_DISPLAY is not set"),
        ("WAYLAND_DISPLAY","nonexistent-display",b"named WAYLAND_DISPLAY socket does not exist"),
    ]:
        variant=dict(env)
        if value is None:variant.pop(key)
        else:variant[key]=value
        before=set(logs.iterdir())
        assert invoke(PY,"-I","-B",tool,"launch",conf,env=variant).returncode==2 and not calls.exists()
        change=set(logs.iterdir())-before
        assert len(change)==1
        data=change.pop().read_bytes();assert expected in data and b"EGM paper review exit: 2" in data
    (evidence/"PASS").write_bytes(b"PASS\n")
    assert invoke(PY,"-I","-B",tool,"launch",conf,env=env).returncode==2 and not calls.exists()
    if sock is not None:sock.close()

REPORT.write_bytes(b'{"syntheticOnly":true,"perUserLauncher":true,"nativeProofBeforePresenter":true,"systemInstall":false,"realDesktopTestByGuard":false}\n')
print("PASS: optional no-clobber desktop launcher, clean native-session argv/env, logged original native result.")
