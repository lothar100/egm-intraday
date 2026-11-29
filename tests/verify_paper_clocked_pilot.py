"""Real short native pilot, portable verification, and process/journal fault frontiers."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
RELEASE,REPORT=(Path(p).resolve() for p in sys.argv[1:])
SCRIPT=ROOT/"ops/paper_clocked_pilot.py"
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/"ops"))
import paper_clocked_pilot as pilot

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def call(*a,ok=True):
    r=subprocess.run([sys.executable,"-I",SCRIPT,*map(str,a)],capture_output=True,timeout=14)
    assert (r.returncode,r.stderr)==(0,b"") if ok else (r.returncode,r.stdout)==(1,b""), r
    return json.loads(r.stdout) if ok else None

def wait(path,worker):
    until=time.monotonic()+10
    while not path.exists():
        assert worker.poll() is None and time.monotonic()<until, (path,worker.poll())
        time.sleep(.005)

def stop(proc,sig):
    proc.send_signal(sig)
    a,b=proc.communicate(timeout=6)
    assert proc.returncode==-sig and not a,(proc.returncode,b)

def trial(folder,*args):
    folder.mkdir()
    return ["run",plan,planpin,RELEASE,host,folder,*args]

# Inject observation stops only in a private test child. All ordinary stages
# before/after the fault still call the actual supervisor and native .NET.
HARNESS = """
import os,signal,sys
from pathlib import Path
import paper_clocked_pilot as a
mode=sys.argv.pop(1);mark=Path(sys.argv.pop(1));sys.argv[0]="pilot"
if mode=="child":
    old=a.native.wait4
    def hook(pid,flags):
        if not mark.exists():
            try: exe=Path(os.readlink(f"/proc/{pid}/exe"))
            except OSError: exe=None
            if exe==Path(sys.argv[-2]):
                os.kill(pid,signal.SIGSTOP)
                mark.write_text(str(pid))
        return old(pid,flags)
    a.native.wait4=hook
else:
    old=a.publish
    def at(fd,p,n,raw,authorize=None):
        if mode=="before" and n=="slot-0.json":
            mark.touch();os.kill(os.getpid(),signal.SIGSTOP)
        output=old(fd,p,n,raw,authorize)
        if mode=="after" and n=="slot-0.json":
            mark.touch();os.kill(os.getpid(),signal.SIGSTOP)
        if mode in ("final-after-stop","final-after-kill") and n=="completed.json":
            mark.touch();os.kill(os.getpid(),signal.SIGSTOP)
        return output
    a.publish=at
    if mode=="final-pending":
        assert not mark.exists()
        original=a.os.fsync
        armed=False
        def save(fd,p,n,raw,authorize=None):
            global armed
            if n=="completed.json":
                armed=True
            return at(fd,p,n,raw,authorize)
        def fence(fd):
            value=original(fd)
            if armed and not mark.exists():
                mark.touch();os.kill(os.getpid(),signal.SIGSTOP)
            return value
        a.publish=save;a.os.fsync=fence
sys.exit(a.main())
"""
host=Path(shutil.which("dotnet")).resolve()
runtime=call("runtime-inventory",host)["runtimeSha256"]
releasepin=hashlib.sha256("".join(f"{sha(RELEASE/n)}  {n}\n" for n in pilot.native.BUILD).encode()).hexdigest()
with tempfile.TemporaryDirectory(prefix="paper-clocked-tests-") as tmp:
    d=Path(tmp);plan=d/"plan.json"
    plan.write_bytes(pilot.wire(dict(schemaVersion=1,profile=pilot.MODE,releaseSha256=releasepin,runtimeSha256=runtime)))
    planpin=sha(plan)
    complete=d/"complete"; opts=trial(complete)
    badplan=d/"wrongplan";badplan.write_bytes(plan.read_bytes().replace(runtime.encode(),b"0"*64))
    call("run",badplan,sha(badplan),RELEASE,host,complete,ok=False); assert not list(complete.iterdir())
    first=subprocess.Popen([sys.executable,"-I",SCRIPT,*map(str,opts)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    wait(complete/"run.json",first)
    # A live locked owner and then a dead owner with a committed header both refuse a second run.
    call(*opts,ok=False)
    raw,errors=first.communicate(timeout=10);assert first.returncode==0 and not errors, (raw,errors)
    finished=json.loads(raw); tip=finished["completionSha256"];assert finished["status"]=="shortPilotOnly" and not finished["dayLongQualified"]
    assert call("verify",complete,planpin,tip)==finished
    assert call("inspect-prefix",complete,planpin,finished["slots"][0],0)["status"]=="verifiedHistoricalPrefix"
    call(*opts,ok=False)
    assert finished["end"]["monotonicNs"]-json.loads((complete/"run.json").read_bytes())["clock"]["monotonicNs"]>=4*pilot.NS
    for mutation in ("suffix","boot","clock","resources","bytes"):
        copy=d/mutation;shutil.copytree(complete,copy)
        p=copy/"slot-2.json";r=json.loads(p.read_bytes())
        if mutation=="suffix":p.unlink()
        if mutation=="boot":r["start"]["bootId"]="00000000-0000-0000-0000-000000000000"
        if mutation=="clock":r["start"]["bootNs"]+=500_000_000
        if mutation=="resources":r["resources"]["stageHeadroomBytes"]=0
        if mutation=="bytes":r["stages"][1]["stdout"]="MQ=="
        if mutation!="suffix":
            p.write_bytes(pilot.wire(r))
            f=json.loads((copy/"completed.json").read_bytes());f["slots"][-1]=sha(p);(copy/"completed.json").write_bytes(pilot.wire(f))
            call("verify",copy,planpin,sha(copy/"completed.json"),ok=False)
        call("verify",copy,planpin,tip,ok=False)

    halted=d/"halted";h=subprocess.Popen([sys.executable,"-I",SCRIPT,*map(str,trial(halted))],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    wait(halted/"slot-0.json",h);h.send_signal(signal.SIGSTOP);time.sleep(2.6);h.send_signal(signal.SIGCONT)
    a,b=h.communicate(timeout=6);assert h.returncode==1 and not a and not (halted/"slot-1.json").exists()
    assert not (halted/"completed.json").exists()
    # Child becomes our adopted descendant on parent death. Explicitly reap it.
    assert ctypes.CDLL(None).prctl(36,1,0,0,0)==0
    for cut in ("before","after","child"):
        run=d/cut;marker=d/(cut+"-paused")
        argv=[sys.executable,"-c",HARNESS,cut,str(marker),*map(str,trial(run))]
        proc=subprocess.Popen(argv,env=dict(os.environ,PYTHONPATH=str(ROOT/"ops")),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        wait(marker,proc)
        if cut=="child":
            child=int(marker.read_text());assert Path(os.readlink(f"/proc/{child}/exe"))==host
        stop(proc,signal.SIGKILL)
        if cut=="child":
            end=time.monotonic()+5
            while True:
                retired,status=os.waitpid(child,os.WNOHANG)
                if retired:break
                assert time.monotonic()<end
                time.sleep(.01)
            assert os.WIFSIGNALED(status) and os.WTERMSIG(status)==signal.SIGKILL
        call("run",plan,planpin,RELEASE,host,run,ok=False)
        assert not (run/"completed.json").exists() and (run/"slot-0.json").exists()==(cut=="after")
        if cut=="after":
            assert not call("inspect-prefix",run,planpin,sha(run/"slot-0.json"),0)["completionAsserted"]
    # Stop while real pending-file fsync has returned (no authorization);
    # stop or kill after the true completion link and directory fsync.
    for stage in ("final-pending","final-after-stop","final-after-kill"):
        result=d/stage; hit=d/(stage+"-paused")
        runner=subprocess.Popen([sys.executable,"-c",HARNESS,stage,str(hit),*map(str,trial(result))],
                    env=dict(os.environ,PYTHONPATH=str(ROOT/"ops")),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        wait(hit,runner)
        if stage=="final-pending":
            assert len(list(result.glob(".pending-*")))==1 and not (result/"completed.json").exists()
        else:
            assert (result/"completed.json").is_file() and not list(result.glob(".pending-*"))
        if stage=="final-after-kill":
            stop(runner,signal.SIGKILL)
        else:
            runner.send_signal(signal.SIGTERM);runner.send_signal(signal.SIGCONT)
            a,b=runner.communicate(timeout=6)
            assert runner.returncode==1 and not a and b==(pilot.FAIL+"\n").encode()
        assert (result/"completed.json").exists()==(stage!="final-pending")
        assert not list(result.glob(".pending-*"))
        call("verify",result,planpin,tip,ok=False)  # Prior independent pin is not this run's receipt.
    # Destination identity: after a real committed cut, stop the writer, replace
    # the visible directory, then resume. Neither name may acquire another slot.
    gone=d/"moved"; visible=d/"visible"
    p=subprocess.Popen([sys.executable,"-I",SCRIPT,*map(str,trial(visible))],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    wait(visible/"slot-0.json",p);p.send_signal(signal.SIGSTOP);visible.rename(gone);visible.mkdir();p.send_signal(signal.SIGCONT)
    out,err=p.communicate(timeout=7)
    assert p.returncode==1 and not out and not list(visible.iterdir()) and not (gone/"slot-1.json").exists()
    REPORT.write_bytes(pilot.wire(dict(schemaVersion=1,shortPilotOnly=True,realSlots=3,nativeChildren=9,
        lockContendersRefused=True,cutKillTests=3,finalCommitSignalCases=3,nativeChildParentDeathVerified=True,oldPrefixNotResumed=True,
        hostOperationsQualification="notRun",repeatFixturePerformanceEvidence=False)))
print("PASS: real short native observation, kill/frontiers and exact historical pins; not a 24-hour qualification.")
