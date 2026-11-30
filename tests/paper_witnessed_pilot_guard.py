"""Drive real isolated native children and bounded independent witness entrypoints."""
import argparse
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
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/"ops"))
import paper_witnessed_pilot as v

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("release",type=Path)
parser.add_argument("report",type=Path)
parser.add_argument("--sampled-only",action="store_true")
opt=parser.parse_args()
R,OUT=opt.release.resolve(strict=True),opt.report.resolve()
SCRIPT=ROOT/"ops/paper_witnessed_pilot.py";PY=sys.executable
HOST=Path(shutil.which("dotnet")).resolve()
SAMPLE="sampled-120s" if opt.sampled_only else "diagnostic-8s"


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def args(*a):return [PY,"-I",str(SCRIPT),*map(str,a)]


def exec_command(*a):
    return subprocess.run(args(*a),capture_output=True,timeout=15)


def call(*a,ok=True):
    proc=exec_command(*a)
    assert ((proc.returncode,proc.stderr)==(0,b"") if ok else (proc.returncode,proc.stdout)==(1,b"")),proc
    return json.loads(proc.stdout) if ok else None


def private(path):
    path.mkdir(mode=0o700)
    return path


def wait(marker,p,seconds=13):
    limit=time.monotonic()+seconds
    while not marker.exists():
        assert p.poll() is None and time.monotonic()<limit,(marker,p.poll())
        time.sleep(.015)


def finish(p,code=0):
    out,err=p.communicate(timeout=16);assert p.returncode==code,(p.returncode,out,err)
    if not code:
        assert not err
        return json.loads(out)
    assert not out


HARNESS="""
import os,signal,struct,sys
import paper_witnessed_pilot as a
old=a.write
which=sys.argv.pop(1)
def die(d,name,obj,authorize=None):
    if name==a.CANDIDATE and which=="before":
        def refuse():
            os.kill(os.getpid(),signal.SIGTERM)
            authorize()
        return old(d,name,obj,refuse)
    x=old(d,name,obj,authorize)
    if name==a.CANDIDATE and which=="after":
        os.kill(os.getpid(),signal.SIGTERM)
    if name==a.REGISTRATION and which=="uncertain-register":
        os.kill(os.getpid(),signal.SIGKILL)
    return x
if which=="no-birth-mask":
    real=a.statx_call
    def no_birth(fd,buf):
        real(fd,buf)
        struct.pack_into("=I",buf,0,struct.unpack_from("=I",buf)[0]&~a.STATX_BTIME)
    a.statx_call=no_birth
a.write=die
sys.exit(a.main())
"""


def harness(which,*oper):
    return [PY,"-B","-c",HARNESS,which,*map(str,oper)],dict(os.environ,PYTHONPATH=str(ROOT/"ops"))


with tempfile.TemporaryDirectory(prefix="witness-readiness-") as tmp:
    d=Path(tmp);plan=d/"plan"
    releasepin=hashlib.sha256("".join(f"{sha(R/n)}  {n}\n" for n in v.N.BUILD).encode()).hexdigest()
    plan.write_bytes(v.wire(dict(schemaVersion=1,profile=v.short.MODE,releaseSha256=releasepin,runtimeSha256=v.short.runtime_inventory(HOST))))
    pp=sha(plan)
    owned=[]
    def roots(name):
        return tuple(private(d/(name+y)) for y in ("-journal","-exchange","-receipt","-retention"))
    def intend(name):
        j,x,r,t=roots(name)
        ip=call("intend",SAMPLE,pp,r,t)["intentionSha256"]
        return j,x,r,t,ip
    def operate(j,x,r,t,ip):
        return "run",plan,pp,R,HOST,j,x,r,t,ip
    def worker(j,x,r,t,ip,signal_when=None):
        options=operate(j,x,r,t,ip)
        cmd,env=harness(signal_when,*options) if signal_when else (args(*options),None)
        p=subprocess.Popen(cmd,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE);owned.append(p)
        return p
    def start(name,signal_when=None,register=True):
        j,x,r,t,ip=intend(name)
        p=worker(j,x,r,t,ip,signal_when)
        wait(j/"run.json",p)
        receipt=call("register",j,r,t,ip) if register else {}
        if register:
            assert receipt["registeredRunSha256"]==sha(j/"run.json") and receipt["registeredClaimSha256"]==sha(r/"claimed.json")
        return p,j,x,r,t,ip,receipt.get("registrationSha256")

    def witness(p,j,x,r,t,ip,gp,i):
        wait(j/v.slot(i-1),p,40)
        a=call("issue",j,x,r,t,ip,gp,i)["issuanceSha256"]
        wait(j/v.slot(i),p,40)
        b=call("ack",j,r,t,ip,gp,i,a)["witnessSha256"]
        return a,b

    try:
        began=time.monotonic_ns()
        p,j,x,r,t,ip,gp=start("normal")
        if not opt.sampled_only:
            wait(j/v.slot(1),p)
            call("register",j,r,t,ip,ok=False)
            call("issue",j,x,r,t,ip,"0"*64,2,ok=False)
            assert not (r/v.issue_name(2)).exists()
        one=witness(p,j,x,r,t,ip,gp,2)
        if not opt.sampled_only:
            call("ack",j,r,t,ip,gp,2,one[0],ok=False)
            other=private(d/"separate-journal")
            call(*operate(other,x,r,t,ip),ok=False);assert not list(other.iterdir())
        two=witness(p,j,x,r,t,ip,gp,4)
        c=finish(p);elapsed=time.monotonic_ns()-began;tip=c["completionSha256"]
        pins=[*one,*two]
        check=call("verify",j,r,t,ip,gp,tip,*pins)
        assert c["status"]=="sampledCandidateOnly" and check["status"]=="verifiedSparseObservation"
        assert c["registrationSha256"]==check["registrationSha256"]==gp
        assert check["crossInvocationCuts"]==[2,4] and check["profile"]==SAMPLE and check["witnessedGapNs"]>0
        assert not any(check[k] for k in ("dayLongQualified","continuousEngineVerified","hostPersistenceVerified","independentFinancialTrials"))
        seen=[json.loads((j/v.slot(i)).read_bytes()) for i in range(v.SLOTS)]
        assert all(len(o["native"]["stages"])==3 and o["native"]["ordinal"]==i for i,o in enumerate(seen))
        sampled_span=seen[-1]["native"]["start"]["monotonicNs"]-seen[0]["native"]["start"]["monotonicNs"]
        base=4*v.PROFILES[SAMPLE]
        assert elapsed>=base and base-v.short.PROFILE["latenessNs"]<=sampled_span<=base+v.short.PROFILE["latenessNs"]
        if opt.sampled_only:
            OUT.write_bytes(v.wire(dict(syntheticOnly=True,profile=SAMPLE,observedGridSpanNs=sampled_span,
                launcherElapsedNs=elapsed,independentWitnessGapNs=check["witnessedGapNs"],
                matchingRegistration=True,verifiedCuts=[2,4],nativeStages=15,dayLongQualified=False)))
        else:
            for at in range(len([ip,gp,tip,*pins])):
                incorrect=[ip,gp,tip,*pins];incorrect[at]="0"*64
                call("verify",j,r,t,*incorrect,ok=False)
            for orig in (j,r,t):
                copied=d/(orig.name+"-copy")
                shutil.copytree(orig,copied)
                substituted=[copied if z==orig else z for z in (j,r,t)]
                call("verify",*substituted,ip,gp,tip,*pins,ok=False)
            for orig in (j,r,t):
                moved=d/(orig.name+"-moved")
                orig.rename(moved);shutil.copytree(moved,orig)
                call("verify",j,r,t,ip,gp,tip,*pins,ok=False)
                shutil.rmtree(orig);moved.rename(orig)
            # A valid physical root is necessary, not sufficient: validate the
            # original independent pins, exact census and actual current files.
            moved_slot=d/"retained slot four"
            (j/v.slot(4)).rename(moved_slot)
            call("verify",j,r,t,ip,gp,tip,*pins,ok=False)
            moved_slot.rename(j/v.slot(4))
            for path,field in ((r/"claimed.json","runSha256"),(t/v.REGISTRATION,"claimSha256"),
                               (r/v.ack_name(4),"slotSha256")):
                raw=path.read_bytes();changed=json.loads(raw);changed[field]="0"*64
                path.write_bytes(v.wire(changed))
                call("verify",j,r,t,ip,gp,tip,*pins,ok=False)
                path.write_bytes(raw)
            assert call("verify",j,r,t,ip,gp,tip,*pins)==check

            # Missing native birth-time mask is a hard stop before any intention can be minted.
            bj,bx,br,bt=roots("no-btime")
            cmd,env=harness("no-birth-mask","intend",SAMPLE,pp,br,bt)
            missing=subprocess.run(cmd,env=env,capture_output=True,timeout=8)
            assert (missing.returncode,missing.stdout)==(1,b"") and not list(br.iterdir())
            os.chmod(br,0o755)
            call("intend",SAMPLE,pp,br,bt,ok=False);assert not list(br.iterdir())

            # Exact copy of an unopened intent and same-path physical replacement are not reusable.
            cj,cx,cr,ct,cip=intend("copied-unopened")
            foreign=d/"foreign unopened receipt";shutil.copytree(cr,foreign)
            assert (foreign/"intention.json").read_bytes()==(cr/"intention.json").read_bytes()
            call(*operate(cj,cx,foreign,ct,cip),ok=False)
            renamed=d/"old receipt inode";cr.rename(renamed);shutil.copytree(renamed,cr)
            assert sha(cr/"intention.json")==cip
            call(*operate(cj,cx,cr,ct,cip),ok=False)
            call(*operate(cj,cx,renamed,ct,cip),ok=False) # inode kept but pathname moved
            assert not list(cj.iterdir()) and not (cr/"claimed.json").exists() and not (renamed/"claimed.json").exists()

            # Two actual competing runner processes: only one can commit one real claim/header.
            a,ax,r,t,ip=intend("contenders");b=private(d/"competitor-journal");bx=private(d/"competitor-exchange")
            first=worker(a,ax,r,t,ip);second=worker(b,bx,r,t,ip)
            limit=time.monotonic()+3
            while first.poll() is None and second.poll() is None and time.monotonic()<limit:time.sleep(.01)
            assert (first.poll(),second.poll()) in ((None,1),(1,None))
            p,j,x,other,other_j=(first,a,ax,second,b) if first.poll() is None else (second,b,bx,first,a)
            finish(other,1);assert not list(other_j.iterdir())
            wait(j/"run.json",p)
            gp=call("register",j,r,t,ip)["registrationSha256"]
            one=witness(p,j,x,r,t,ip,gp,2);two=witness(p,j,x,r,t,ip,gp,4)
            assert call("verify",j,r,t,ip,gp,finish(p)["completionSha256"],*one,*two)["status"]=="verifiedSparseObservation"

            for case in ("late","no-registration","claim-changed","retention-copied","uncertain-register"):
                p,j,x,r,t,ip,gp=start(case,register=False)
                wait(j/v.slot(1),p)
                past=lambda:v.short.sample()["monotonicNs"]>=json.loads((j/"run.json").read_bytes())["native"]["clock"]["monotonicNs"]+4*v.NS+v.NS//8
                if case=="late":
                    while not past():time.sleep(.01)
                    call("register",j,r,t,ip,ok=False)
                elif case=="no-registration":call("issue",j,x,r,t,ip,"0"*64,2,ok=False)
                elif case=="claim-changed":
                    claim=r/"claimed.json";saved=json.loads(claim.read_bytes());saved["runSha256"]="0"*64;claim.write_bytes(v.wire(saved))
                    call("register",j,r,t,ip,ok=False)
                elif case=="retention-copied":
                    retained=d/"physical retention";t.rename(retained);shutil.copytree(retained,t)
                    call("register",j,r,t,ip,ok=False);call("register",j,r,retained,ip,ok=False)
                else:
                    cmd,env=harness(case,"register",j,r,t,ip)
                    lost=subprocess.run(cmd,env=env,capture_output=True,timeout=8)
                    assert (lost.returncode,lost.stdout)==(-signal.SIGKILL,b"") and (t/v.REGISTRATION).is_file()
                    call("register",j,r,t,ip,ok=False)
                finish(p,1);assert not (j/v.slot(2)).exists() and not (j/v.CANDIDATE).exists()

            p,j,x,r,t,ip,gp=start("late-ack")
            wait(j/v.slot(1),p)
            issued=call("issue",j,x,r,t,ip,gp,2)["issuanceSha256"]
            wait(j/v.slot(2),p)
            anchor=json.loads((j/"run.json").read_bytes())["native"]["clock"]["monotonicNs"]
            while time.monotonic_ns()<anchor+11*v.NS+v.NS//8:time.sleep(.01)
            call("ack",j,r,t,ip,gp,2,issued,ok=False)
            finish(p,1);assert not (r/v.ack_name(2)).exists() and not (j/v.CANDIDATE).exists()

            for case in ("wrongRun","wrongEpoch","wrongPredecessor","oldNonce","wrongRegistration","mailboxMoved"):
                p,j,x,r,t,ip,gp=start(case);wait(j/v.slot(1),p)
                if case=="mailboxMoved":
                    p.send_signal(signal.SIGSTOP);x.rename(d/"moved-exchange");private(x);p.send_signal(signal.SIGCONT)
                else:
                    h=json.loads((j/"run.json").read_bytes())
                    q=dict(kind="observerChallenge",nonce="ab"*16,profile=h["profile"],runSha256=sha(j/"run.json"),
                           previousSha256=sha(j/v.slot(1)),registrationSha256=gp,ordinal=2,clock=v.short.sample())
                    if case=="wrongRun":q["runSha256"]="0"*64
                    if case=="wrongPredecessor":q["previousSha256"]="0"*64
                    if case=="wrongEpoch":q["clock"]["bootId"]="00000000-0000-0000-0000-000000000000"
                    if case=="oldNonce":q["clock"]=h["native"]["clock"]
                    if case=="wrongRegistration":q["registrationSha256"]="0"*64
                    (x/v.issue_name(2)).write_bytes(v.wire(q))
                finish(p,1);assert not (j/v.slot(2)).exists() and not (j/v.CANDIDATE).exists()

            p,j,x,r,t,ip,gp=start("suspended");wait(j/v.slot(1),p)
            call("issue",j,x,r,t,ip,gp,2)
            p.send_signal(signal.SIGSTOP);time.sleep(2.7);p.send_signal(signal.SIGCONT)
            finish(p,1);assert not (j/v.slot(2)).exists()
            for stage in ("before","after"):
                p,j,x,r,t,ip,gp=start("signal-"+stage,stage)
                witness(p,j,x,r,t,ip,gp,2);witness(p,j,x,r,t,ip,gp,4)
                finish(p,1);assert (j/v.CANDIDATE).exists()==(stage=="after")

            OUT.write_bytes(v.wire(dict(syntheticOnly=True,diagnosticProfile=SAMPLE,verifiedCuts=[2,4],
                independentInvocations=True,nativeStages=15,physicalIntentionAndExternalRunRegistration=True,
                crossInvocationReadinessOnly=True,dayLongQualified=False)))
    finally:
        for worker_proc in owned:
            if worker_proc.poll() is None:
                worker_proc.kill();worker_proc.wait(timeout=8)
print("PASS: real independent witnesses, physical intent root/external registered claim, ordered native prefixes, missing/late and interrupted ownership fail closed.")
