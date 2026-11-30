"""Opt in to a per-user desktop launcher for the verified Joint paper review."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import sys

ID="egm-paper-review"
HOUR_ID="egm-paper-test-hour"
EXPLORER_ID="egm-paper-symbol-explorer"
EXPLORER_MANIFEST="paper-hour-explorer-build.sha256"
EXPLORER_REPORT="1ce59761c7b4b958f83bc2f85c9f1870523d3574231f37396c48df588a009ae4"
EXPLORER_PASS="Verified Symbol Explorer guard: "+EXPLORER_REPORT
STRATEGIES_ID="egm-strategies-test"
STRATEGIES_MANIFEST="strategies-timeline-build.sha256"
STRATEGIES_REPORT="b294f397252bf44897f8dae8e214a46f715697d8a7fcf7a5b628e37cbadd2bad"
STRATEGIES_PASS="Verified Strategies GTK guard: "+STRATEGIES_REPORT
NOTIFICATIONS_MANIFEST="strategies-notifications-build.sha256"
NOTIFICATIONS_LEAF="reports/strategy-notifications.json"
NOTIFICATIONS_REPORT="26c508c8c057da0eeabd95a3f2e954ff980120cef3882e8a58488c28ceb2d778"
NOTIFICATIONS_PASS="Verified Strategies notifications guard: "+NOTIFICATIONS_REPORT
PNL_ID="egm-strategies-pnl-test"
PNL_MANIFEST="strategies-pnl-build.sha256"
PNL_LEAF="reports/strategy-pnl.jsonl"
PNL_REPORT="8aaf1bfb47417d8b0d525013328990dbfe0c0d98cbfbfee3ba72a643bd7873b6"
PNL_PASS="Verified Strategies P&L guard: "+PNL_REPORT
PNL_LIMIT=1<<18
HOUR_OWNERS_REPORT="be3166094a6ce4935b26f7a5839b8d51b624002ebd57a34dc92646da9cf9f813"
HOUR_OWNERS_PASS="Verified Hour owner evidence guard: "+HOUR_OWNERS_REPORT
THIS=Path(__file__).resolve()
PIN=re.compile(r"[0-9a-f]{64}\n\Z")
MARKER=re.compile(r"PASS: ([1-9][0-9]{0,2}) synthetic suites; no real-market, brokerage, service or desktop verification\.\n\Z")
SECTION=re.compile(r"^== (verify_[a-z0-9_]+) ==$",re.M)
TERMINAL="Focused native evidence: pinned exact recipes, true SDK-less reuse, scoped preflight, bounded delivery."
# Complete manual-review roster pins from the actual four preceding published
# offline generations. Nothing inferred from a supplied older manifest.
MANUAL_ROSTERS={
    140:"9f211ad97fd28ae6af33c1f131037994281035b4733e538ab64b45d829038772",
    141:"b6a359dba443eaf50f1ebd29bfa84ba05fa5a1f2d779f82b1ef9c37b8699f5ae",
    142:"03d6723372625935c63847c0831c8bda80600595de346acc301b61f98f745974",
    143:"7fa62e8248424fa33f32c6dd72ac490b951d75cdd19bacf2f45e9dc9a5ac45e3",
}
ERROR="EGM paper launcher refused"
UID=os.getuid()


def need(x,msg):
    if not x:raise ValueError(msg)


def abs_path(p):
    p=Path(p)
    need(p.is_absolute() and ".." not in p.parts and p.anchor=="/" and not any(ord(c)<32 or ord(c)==127 for c in str(p)),"Use ordinary absolute paths without control characters.")
    return p


def canonical(p,kind="directory"):
    p=abs_path(p)
    need(p.resolve(strict=True)==p,"Use a canonical path with no symlinks.")
    st=p.stat(follow_symlinks=False)
    need((stat.S_ISDIR if kind=="directory" else stat.S_ISREG)(st.st_mode),f"Expected a regular {kind}.")
    return p


def read(p,limit,private=False,*,dir_fd=None):
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,dir_fd=dir_fd)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and 0<s.st_size<=limit,"Expected a bounded ordinary input file.")
        if private:need(s.st_uid==UID and stat.S_IMODE(s.st_mode)==0o600,"Launcher config must be user-owned mode 0600.")
        payload=f.read(limit+1);end=os.fstat(f.fileno())
        need(len(payload)==s.st_size and (s.st_size,s.st_mtime_ns,s.st_ctime_ns)==(end.st_size,end.st_mtime_ns,end.st_ctime_ns),
             "An input changed during verification.")
    return payload


def require_transcript(checkout,evidence,*,hour=False,symbols=False,strategies=False,notifications=False,pnl=False,owners=False):
    complete=MARKER.fullmatch(read(evidence/"PASS",160).decode("ascii"))
    need(complete,"Evidence has no complete offline PASS marker.")
    runner=read(checkout/"tests/run_offline.sh",80<<10).decode("utf-8")
    match=re.search(r"^suite=\(\n([\s\w]+?)^\)\n",runner,re.M)
    expected=match.group(1).split() if match else []
    transcript=read(evidence/"suites.log",512<<10)
    names=transcript.decode("utf-8")
    markers=list(SECTION.finditer(names)); listed=[m[1] for m in markers]
    roster=hashlib.sha256(("\n".join(listed)+"\n").encode("ascii")).hexdigest()
    old_manual=not (hour or symbols or strategies or pnl or owners) and MANUAL_ROSTERS.get(len(listed))==roster
    need(expected and expected[-1]=="verify_offline_focus" and len(expected)==len(set(expected)) and
         (listed==expected or old_manual) and int(complete[1])==len(listed) and names[markers[-1].end():].strip()==TERMINAL and
         all(names[m.end():markers[i+1].start() if i+1<len(markers) else len(names)].strip()
             for i,m in enumerate(markers)),"Offline suite transcript is missing, truncated, duplicated, or from another guard.")
    if symbols or strategies or pnl or owners:
        i=listed.index("verify_paper_hour")
        section=names[markers[i].end():markers[i+1].start()].strip().splitlines()
        if symbols:
            need(section and section[-1]==EXPLORER_PASS and names.count(EXPLORER_PASS)==1,
                 "This completed offline transcript does not contain the required Symbol Explorer guard.")
        elif owners:
            need(section.count(HOUR_OWNERS_PASS)==1 and names.count(HOUR_OWNERS_PASS)==1,
                 "This completed offline transcript does not contain the required Hour owner evidence guard.")
        else:
            need(section.count(STRATEGIES_PASS)==1 and names.count(STRATEGIES_PASS)==1,
                 "This completed offline transcript does not contain the required Strategies GTK guard.")
            if notifications:
                need(section.count(NOTIFICATIONS_PASS)==1 and names.count(NOTIFICATIONS_PASS)==1 and
                     section.index(NOTIFICATIONS_PASS)>section.index(STRATEGIES_PASS),
                     "This completed offline transcript does not contain the required Strategies notifications guard.")
            if pnl:
                need(notifications and section.count(PNL_PASS)==1 and names.count(PNL_PASS)==1 and
                     section.index(PNL_PASS)>section.index(NOTIFICATIONS_PASS),
                     "This completed offline transcript does not contain the required Strategies P&L guard.")
    return hashlib.sha256(transcript).hexdigest()


def selected_strategies_build(evidence,pin):
    # A retained original Strategies pin keeps that exact, no-notification
    # scene even when a newer proof is present. Never silently upgrade it.
    try:
        former=read(evidence/STRATEGIES_MANIFEST,4096)
    except FileNotFoundError:
        former=None
    if former is not None and hashlib.sha256(former).hexdigest()==pin:
        return former,False
    newer=read(evidence/NOTIFICATIONS_MANIFEST,4096)
    need(hashlib.sha256(newer).hexdigest()==pin,"The saved pin does not match the Strategies notifications build manifest.")
    return newer,True


def require_tested(checkout,evidence,saved_pin,*,hour=False,symbols=False,strategies=False,pnl=False):
    raw=read(saved_pin,65).decode("ascii")
    need(PIN.fullmatch(raw),"Saved build pin must contain a single lowercase SHA-256 and newline.")
    pin=raw[:-1]
    notifications=False
    if pnl:
        manifest=read(evidence/PNL_MANIFEST,4096)
        notifications=True
    elif strategies:
        manifest,notifications=selected_strategies_build(evidence,pin)
    else:
        filename=EXPLORER_MANIFEST if symbols else "paper-hour-build.sha256" if hour else "demo-build.sha256"
        manifest=read(evidence/filename,4096)
    trace=require_transcript(checkout,evidence,hour=hour,symbols=symbols,strategies=strategies,notifications=notifications,pnl=pnl)
    need(hashlib.sha256(manifest).hexdigest()==pin,
         "The independently saved build pin does not match the offline build manifest.")
    if symbols or strategies or pnl:
        expected,leaf,limit=(STRATEGIES_REPORT,"reports/strategy-timeline.json",1<<17) if strategies or pnl else (
            EXPLORER_REPORT,"reports/symbol-explorer.json",2048)
        suffix=f"{expected}  {leaf}\n"
        if notifications:
            need(hashlib.sha256(read(evidence/NOTIFICATIONS_LEAF,2048)).hexdigest()==NOTIFICATIONS_REPORT,
                 "The saved manifest does not bind the verified notifications report.")
            suffix+=f"{NOTIFICATIONS_REPORT}  {NOTIFICATIONS_LEAF}\n"
        if pnl:
            need(hashlib.sha256(read(evidence/PNL_LEAF,PNL_LIMIT)).hexdigest()==PNL_REPORT,
                 "The saved manifest does not bind the verified Strategies P&L report.")
            suffix+=f"{PNL_REPORT}  {PNL_LEAF}\n"
        suffix=(suffix+f"{trace}  suites.log\n").encode("ascii")
        need(manifest.endswith(suffix) and hashlib.sha256(read(evidence/leaf,limit)).hexdigest()==expected,
             "The saved manifest does not bind the verified report and complete offline transcript.")
    return pin


def home_and_xdg():
    home=canonical(os.environ.get("HOME",""))
    roots=[]
    for var,fallback in (("XDG_CONFIG_HOME",".config"),("XDG_DATA_HOME",".local/share"),("XDG_STATE_HOME",".local/state")):
        v=os.environ.get(var)
        roots.append(abs_path(v) if v else home/fallback)
    return home,*roots


DIR=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC


def stable(path,fd):
    a=os.fstat(fd);b=path.stat(follow_symlinks=False)
    need(stat.S_ISDIR(b.st_mode) and (a.st_dev,a.st_ino)==(b.st_dev,b.st_ino) and path.resolve(strict=True)==path,
         "An XDG directory changed during setup.")


@contextmanager
def tree_dir(path,create):
    path=abs_path(path);prefix=Path("/");fd=os.open(prefix,DIR)
    try:
        for part in path.parts[1:]:
            stable(prefix,fd)
            try:child=os.open(part,DIR,dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    yield None
                    return
                stable(prefix,fd)
                try:os.mkdir(part,0o700,dir_fd=fd)
                except FileExistsError:pass
                child=os.open(part,DIR,dir_fd=fd)
            os.close(fd);fd=child;prefix/=part
        stable(path,fd)
        st=os.fstat(fd)
        need(st.st_uid==UID and not st.st_mode&0o022,"Use a user-owned XDG directory that others cannot write.")
        yield (path,fd)
    finally:
        os.close(fd)


def clean_destinations(*paths):
    for p in paths:
        with tree_dir(p,False):
            pass


def valid_paths(checkout,evidence,saved_pin,dotnet):
    c,e,s,d=(canonical(checkout),canonical(evidence),canonical(saved_pin,"file"),canonical(dotnet))
    need(not s.is_relative_to(e),"Keep the independently saved build pin outside the evidence directory.")
    need(":" not in str(d),"The .NET root cannot contain a colon.")
    binary=canonical(d/"dotnet","file")
    need(os.access(binary,os.X_OK),".NET host is not executable.")
    canonical(c/"ops/omarchy_joint_paper.py","file")
    return c,e,s,d


def desktop_arg(path):
    s=str(abs_path(path))
    # Exec quotes and special characters are interpreted after desktop-string escaping.
    s=s.replace("%","%%")
    s="".join("\\"+c if c in ('"',"\\","`","$") else c for c in s)
    return '"'+s.replace("\\","\\\\")+'"'


def profile(hour=False,symbols=False,strategies=False,pnl=False):
    if pnl:return PNL_ID,"EGM Strategies P&L TEST","Open the sealed TEST strategy timeline with synthetic profit and loss","launch-strategies-pnl"
    if strategies:return STRATEGIES_ID,"EGM Strategies TEST","Open the short sealed TEST strategy timeline","launch-strategies"
    if symbols:return EXPLORER_ID,"EGM Paper Explorer TEST","Browse the fictional stock and crypto charts in the recorded paper hour","launch-symbols"
    if hour:return HOUR_ID,"EGM Paper Test Hour","Watch a one-hour recorded synthetic paper session","launch-hour"
    return ID,"EGM Paper Review","Open the four read-only synthetic paper review windows","launch"


def desktop(py,config,*,hour=False,symbols=False,strategies=False,pnl=False):
    _,title,comment,cmd=profile(hour,symbols,strategies,pnl)
    return ("[Desktop Entry]\nType=Application\nName="+title+"\n"
            "Comment="+comment+"\n"
            "Terminal=false\nCategories=Utility;\nExec="+desktop_arg(py)+" -I -B "+desktop_arg(THIS)
            +" "+cmd+" "+desktop_arg(config)+"\n").encode("utf-8")


def compatibility(where,name,expected,mode):
    path,fd=where;stable(path,fd)
    try: existing=read(name,16384,private=mode==0o600,dir_fd=fd)
    except FileNotFoundError:return False
    need(existing==expected and os.stat(name,dir_fd=fd,follow_symlinks=False).st_uid==UID,
         "An existing launcher or config differs; move it yourself before installing.")
    return True


def publish(where,name,raw,mode):
    path,fd=where;stable(path,fd)
    temp=".egm-install-"+secrets.token_hex(12)
    f=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,mode,dir_fd=fd)
    try:
        with os.fdopen(f,"wb") as out:
            os.fchmod(out.fileno(),mode);out.write(raw);out.flush();os.fsync(out.fileno())
        stable(path,fd)
        os.link(temp,name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
    finally:
        os.unlink(temp,dir_fd=fd)
    os.fsync(fd);stable(path,fd)


def install(checkout,evidence,saved_pin,dotnet,*,hour=False,symbols=False,strategies=False,pnl=False):
    parts=valid_paths(checkout,evidence,saved_pin,dotnet)
    require_tested(*parts[:3],hour=hour,symbols=symbols,strategies=strategies,pnl=pnl)
    if hour or symbols or strategies or pnl:canonical(parts[0]/"ops/omarchy_paper_hour.py","file")
    _,config,data,_=home_and_xdg()
    name,title,_,_=profile(hour,symbols,strategies,pnl)
    cfg_folder=config/name;desktop_folder=data/"applications"
    clean_destinations(cfg_folder,desktop_folder)
    cfg=cfg_folder/"launch.json";target=desktop_folder/(name+".desktop")
    py=Path(sys.executable).resolve(strict=True)
    conf=(json.dumps(dict(zip(("checkout","evidence","pin","dotnet"),map(str,parts))),
          ensure_ascii=True,separators=(",",":"))+"\n").encode("ascii")
    blob=desktop(py,cfg,hour=hour,symbols=symbols,strategies=strategies,pnl=pnl)
    with tree_dir(cfg_folder,True) as c, tree_dir(desktop_folder,True) as t:
        need((os.fstat(c[1]).st_dev,os.fstat(c[1]).st_ino)!=(os.fstat(t[1]).st_dev,os.fstat(t[1]).st_ino),
             "Config and desktop directories must be separate.")
        a=compatibility(c,cfg.name,conf,0o600);b=compatibility(t,target.name,blob,0o644)
        stable(*c);stable(*t)
        if not a:publish(c,cfg.name,conf,0o600)
        stable(*c);stable(*t)
        if not b:publish(t,target.name,blob,0o644)
    print(f"{title} is available in your launcher. Desktop entry: {target}")
    return 0


def config_args(config):
    def no_duplicates(items):
        d=dict(items);need(len(d)==len(items),"Duplicate launcher configuration field.");return d
    v=json.loads(read(canonical(config,"file"),8192,private=True),object_pairs_hook=no_duplicates)
    need(type(v) is dict and set(v)=={"checkout","evidence","pin","dotnet"} and all(type(x) is str for x in v.values()),
         "Invalid launcher configuration.")
    return valid_paths(*(v[k] for k in ("checkout","evidence","pin","dotnet")))


def session(dotnet,home,config_root):
    raw_runtime=os.environ.get("XDG_RUNTIME_DIR")
    need(raw_runtime,"XDG_RUNTIME_DIR is not set. Launch from your native Wayland session.")
    try:
        runtime=canonical(raw_runtime)
        r=runtime.stat()
    except (OSError,ValueError):
        raise ValueError("XDG_RUNTIME_DIR is not an accessible canonical directory for your Wayland session.") from None
    need(r.st_uid==UID and not r.st_mode&0o077,"XDG_RUNTIME_DIR must be private and owned by your user.")
    display=os.environ.get("WAYLAND_DISPLAY","")
    need(display,"WAYLAND_DISPLAY is not set. Launch from your native Wayland session.")
    need(not any(ord(c)<32 or ord(c)==127 for c in display),"WAYLAND_DISPLAY is not a valid native display socket name.")
    p=Path(display);p=runtime/p if not p.is_absolute() else p
    need(p.parent==runtime and p.name not in ("",".","..") and not p.is_symlink(),
         "Use the Wayland display socket in your current XDG_RUNTIME_DIR.")
    try:
        s=p.stat(follow_symlinks=False)
    except FileNotFoundError:
        raise ValueError("The named WAYLAND_DISPLAY socket does not exist in XDG_RUNTIME_DIR.") from None
    except OSError:
        raise ValueError("The named WAYLAND_DISPLAY socket cannot be inspected.") from None
    need(stat.S_ISSOCK(s.st_mode) and s.st_uid==UID,"WAYLAND_DISPLAY must name an owned local Wayland socket.")
    env=dict(PATH=str(dotnet)+":/usr/bin:/bin",HOME=str(home),LANG=os.environ.get("LANG") or "C.UTF-8",
             XDG_RUNTIME_DIR=str(runtime),WAYLAND_DISPLAY=display)
    if os.environ.get("XDG_CONFIG_HOME"):
        with tree_dir(config_root,False) as c:
            need(c,"XDG_CONFIG_HOME is not an available user-owned directory.")
            stable(*c)
            env["XDG_CONFIG_HOME"]=str(c[0])
    return env


def log_stream(state,*,hour=False,symbols=False,strategies=False,pnl=False):
    p=state/profile(hour,symbols,strategies,pnl)[0]
    clean_destinations(p)
    with tree_dir(p,True) as where:
        path,parent=where
        need(stat.S_IMODE(os.fstat(parent).st_mode)==0o700,"Launcher log directory must be mode 0700.")
        name="launch-"+secrets.token_hex(12)+".log"
        stable(path,parent)
        fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=parent)
        try:
            os.fchmod(fd,0o600);stable(path,parent)
            return os.fdopen(fd,"wb",0)
        except BaseException:
            os.close(fd)
            raise


def launch(config,*,hour=False,symbols=False,strategies=False,pnl=False):
    home,config_root,_,state=home_and_xdg()
    with log_stream(state,hour=hour,symbols=symbols,strategies=strategies,pnl=pnl) as log:
        child=None; first_signal=None
        def forward(sig,_):
            nonlocal first_signal
            if first_signal is None:first_signal=sig
            if child is not None:
                try:child.send_signal(sig)
                except ProcessLookupError:pass
        old={s:signal.signal(s,forward) for s in (signal.SIGINT,signal.SIGTERM)}
        def status(rc):
            label="EGM Strategies P&L" if pnl else "EGM Strategies" if strategies else "EGM paper Explorer" if symbols else "EGM paper review"
            log.write(f"{label} exit: {rc}\n".encode("ascii"))
            return rc
        try:
            c,e,s,d=config_args(config)
            pin=require_tested(c,e,s,hour=hour,symbols=symbols,strategies=strategies,pnl=pnl)
            env=session(d,home,config_root)
            if hour or symbols or strategies or pnl:
                route=canonical(c/"ops/omarchy_paper_hour.py","file")
                argv=[sys.executable,"-E","-s","-B",str(route),str(e),pin,"--gtk"]
                if symbols:argv.append("--symbols")
                if strategies:argv.append("--strategies")
                if pnl:argv.append("--strategies-pnl")
            else:
                argv=[sys.executable,"-E","-s","-B",str(c/"ops/omarchy_joint_paper.py"),str(e),pin,"--review","--gtk"]
            if first_signal:return status(128+first_signal)
            child=subprocess.Popen(argv,cwd=c,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log)
            if first_signal:forward(first_signal,None)
            rc=child.wait()
            if rc<0:rc=128-rc
            return status(rc)
        except (OSError,ValueError,TypeError) as error:
            # Do not dump the inherited environment or full application arguments.
            log.write((ERROR+": "+(str(error) if isinstance(error,ValueError) else repr(error.strerror))+"\n").encode("utf-8"))
            return status(2)
        finally:
            for sig,handler in old.items():signal.signal(sig,handler)


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    s=p.add_subparsers(dest="command",required=True)
    i=s.add_parser("install",allow_abbrev=False)
    for x in ("checkout","evidence","saved-pin","dotnet"):i.add_argument("--"+x,type=Path,required=True)
    mode=i.add_mutually_exclusive_group()
    mode.add_argument("--hour",action="store_true",help="install separate EGM Paper Test Hour launcher")
    mode.add_argument("--symbols",action="store_true",help="install separate EGM Paper Explorer TEST launcher")
    mode.add_argument("--strategies",action="store_true",help="install separate EGM Strategies TEST launcher")
    mode.add_argument("--strategies-pnl",action="store_true",help="install separate EGM Strategies P&L TEST launcher")
    for command in ("launch","launch-hour","launch-symbols","launch-strategies","launch-strategies-pnl"):
        s.add_parser(command,allow_abbrev=False).add_argument("config",type=Path)
    a=p.parse_args()
    try:
        if a.command=="install":return install(a.checkout,a.evidence,a.saved_pin,a.dotnet,hour=a.hour,symbols=a.symbols,
            strategies=a.strategies,pnl=a.strategies_pnl)
        return launch(a.config,hour=a.command=="launch-hour",symbols=a.command=="launch-symbols",strategies=a.command=="launch-strategies",
                      pnl=a.command=="launch-strategies-pnl")
    except (OSError,ValueError,TypeError) as e:
        print(f"{ERROR}: {e}",file=sys.stderr);return 2 if a.command!="install" else 1


if __name__=="__main__":
    sys.exit(main())
