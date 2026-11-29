"""Use real kernel locks, process interleaving and the actual native one-step path."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import selectors
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"fixtures"
QUOTE,SCENARIO,POLICY=(FIX/x for x in ("synthetic-quotes.jsonl","synthetic-risk-scenario.json","synthetic-risk-policy.json"))
HOST=ROOT/"tests/hosts/FencedPaperSpy/FencedPaperSpy.csproj"
CLI="synthetic-fenced-paper"
LOCK=".fenced-paper.lock"
HEAD="fenced-paper-head.json"
CHECKPOINT="cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e"
ORIGINAL="incremental-fixture-epoch"
NEW="fenced-paper-fixture-epoch-2"
GOLDEN="52368a7fcb67e164fe7ba77f35d983ce290d25f66659638c97f37f498e7ded56"
TIMEOUT=15


def sha(data):
    return hashlib.sha256(data).hexdigest()


def compact(x):
    return json.dumps(x,separators=(",",":"),ensure_ascii=True).encode()


def raw(x):
    return compact(x)+b"\n"


def run(args, **kw):
    return subprocess.run(list(map(str,args)),stdin=subprocess.DEVNULL,capture_output=True,timeout=TIMEOUT,**kw)


def call(dll, *args):
    r=run(["dotnet",dll,*args])
    assert r.returncode==0 and not r.stderr and r.stdout.endswith(b"\n"),r
    return r.stdout


def command(dll,op,base,extra=()):
    return run(["dotnet",dll,CLI,op,*base,*extra])


def good(result,op):
    assert result.returncode==0 and not result.stderr and result.stdout.endswith(b"\n"),result
    return result_data(json.loads(result.stdout),op)


def result_data(r,op):
    assert r["schemaVersion"]==1 and r["kind"]=="syntheticFencedPaperReceipt" and r["operation"]==op
    assert r["checkpointReceiptSha256"]==CHECKPOINT and len(r["committedHeadSha256"])==64
    assert r["historicalOnly"] is r["syntheticOnly"] is True
    assert not any(r[k] for k in ("automaticRecovery","tradingAuthority","controlsAvailable"))
    assert r["recoveryRequired"] == (r["status"]=="stepIndeterminate")
    assert sha(compact(r["frame"]["snapshot"]))==r["frame"]["snapshotSha256"]
    assert r["frame"]["snapshot"]["state"]["complete"] is False
    if op!="step":
        assert r["nativeStep"] is None
    return r


def refused(result,text=None,code=1):
    assert result.returncode==code and not result.stdout and result.stderr,result
    if text: assert text in result.stderr,result
    assert b"private fence input" not in result.stderr,result


def tuple_(result):
    f=result["frame"]; s=f["snapshot"]
    return [str(result["generation"]),s["runId"],s["epoch"],str(s["revision"]),f["snapshotSha256"]]


def box(root,tag,checkpoint):
    d=root/tag
    d.mkdir(mode=0o700)
    return d,[d,QUOTE,SCENARIO,POLICY,checkpoint,CHECKPOINT]


def build_host(root):
    artifacts=root/"host-build"
    feed=root/"nuget.config"
    feed.write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    for command_ in (["restore",HOST,"--artifacts-path",artifacts,"--configfile",feed,"-p:NuGetAudit=false"],
                     ["build",HOST,"--artifacts-path",artifacts,"--no-restore","-c","Release","--warnaserror",
                      "-p:UseSharedCompilation=false"]):
        r=subprocess.run(list(map(str,["dotnet",*command_])),stdin=subprocess.DEVNULL,
                         capture_output=True,timeout=35,check=False)
        assert r.returncode==0,r.stdout+r.stderr
    return artifacts/"bin/FencedPaperSpy/release/FencedPaperSpy.dll"


def engine(dll,root):
    ck=root/"source-checkpoint.json"
    fixture=["--scenario",SCENARIO,"--policy",POLICY]
    ck.write_bytes(call(dll,"engine-checkpoint",QUOTE,*fixture,"--after-actions","4","--max-quote-age-ms","250"))
    assert sha(ck.read_bytes())==CHECKPOINT
    inspection=json.loads(call(dll,"engine-inspect-checkpoint",QUOTE,*fixture,"--checkpoint",ck,"--max-quote-age-ms","250"))
    assert inspection["afterActions"]==4 and inspection["quoteLineRead"]==4 and not inspection["current"]
    # Independent comparison through the existing resume report, including
    # exact before/rebound and first native F2, not this new route's own pins.
    resumed=json.loads(call(dll,"engine-resume",QUOTE,*fixture,"--checkpoint",ck,"--restart-epoch",NEW,"--max-quote-age-ms","250"))
    assert resumed["checkpoint"]==inspection["checkpoint"] and resumed["suffix"][0]["snapshot"]["revision"]==5
    return ck,inspection["checkpoint"],resumed["restored"],resumed["suffix"][0]


@contextmanager
def worker(exe,dll,behave,base,tuple_head):
    with subprocess.Popen(list(map(str,["dotnet",exe,dll,behave,"step",*base,*tuple_head])),
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0) as p:
        try: yield p
        finally:
            if p.poll() is None:
                p.kill(); p.wait(timeout=TIMEOUT)


def observe(p,*phases):
    # Read an exact event record from the actual child without relying on a
    # clock delay. A private stdin byte releases a paused hook when desired.
    with selectors.DefaultSelector() as s:
        s.register(p.stderr,selectors.EVENT_READ)
        for phase in phases:
            assert s.select(TIMEOUT),f"native process did not reach {phase}"
            assert p.stderr.readline()==f"hook:{phase}\n".encode()


def release(p):
    p.stdin.write(b"release\n")
    p.stdin.flush()


def watched_result(p, code):
    stdout,stderr=p.communicate(timeout=TIMEOUT)
    assert p.returncode==code,(p.returncode,stdout,stderr)
    return stdout,stderr


def state(store,r):
    data=(store/HEAD).read_bytes()
    assert sha(data)==r["committedHeadSha256"]
    v=json.loads(data)
    assert data==raw(v)
    assert v==dict(schemaVersion=1,kind="syntheticFencedPaperHead",generation=r["generation"],status=r["status"],
                  checkpointReceiptSha256=CHECKPOINT,frame=r["frame"])
    return data


def inode(p):
    s=p.stat(follow_symlinks=False)
    assert stat.S_ISREG(s.st_mode) and s.st_mode & 0o777==0o600 and s.st_nlink==1 and s.st_uid==os.getuid()
    return s.st_dev,s.st_ino


def race(dll,host,root,initial):
    ck,r4,rebound,r5=initial
    store,b=box(root,"paper-race",ck)
    seed_r=command(dll,"seed",b)
    seed=good(seed_r,"seed")
    assert seed["generation"]==1 and seed["frame"]==r4 and seed["status"]=="readyForSingleFixtureStep"
    state(store,seed)
    lock=inode(store/LOCK)
    old=tuple_(seed)
    assert good(command(dll,"inspect",b,old),"inspect")["frame"]==r4

    with worker(host,dll,"pause:preparedBeforeFence",b,old) as a:
        observe(a,"preparedBeforeFence")
        assert a.poll() is None
        claim_r=command(dll,"claim",b,[*old,NEW])
        claim=good(claim_r,"claim")
        assert claim["generation"]==2 and claim["frame"]==rebound and claim["status"]==seed["status"]
        assert dict(rebound["snapshot"],epoch=ORIGINAL)==r4["snapshot"]
        successor=tuple_(claim)
        state(store,claim)
        refused(command(dll,"claim",b,[*successor,NEW]),b"generation-one")
        with worker(host,dll,"pause:beforeNativeAdvance",b,successor) as active:
            observe(active,"preparedBeforeFence","beforeNativeAdvance")
            assert active.poll() is None
            sent=(store/HEAD).read_bytes()
            expected_sentinel=dict(claim,status="stepIndeterminate",committedHeadSha256=sha(sent))
            assert state(store,expected_sentinel)==sent and json.loads(sent)["frame"]==rebound

            # Independent kernel observer and separate actual CLI processes.
            with (store/LOCK).open("rb") as another:
                try:
                    fcntl.flock(another,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    raise AssertionError("the actual Advance boundary had no owned kernel fence")
            for op,expected in (("step",successor),("inspect",successor),("claim",[*old,NEW])):
                refused(command(dll,op,b,expected),b"paper fence busy")
            assert (store/HEAD).read_bytes()==sent
            release(active)
            step_raw,fires=watched_result(active,0)
            assert fires==b"hook:afterNativeAdvance\n"
            step=result_data(json.loads(step_raw),"step")
        assert a.poll() is None
        release(a)
        no_output,stale=watched_result(a,1)
        assert not no_output and stale.startswith(b"failure:stale generation")
        assert b"beforeNativeAdvance" not in stale and b"afterNativeAdvance" not in stale

    assert inode(store/LOCK)==lock
    assert step["generation"]==2 and step["frame"]==r5 and step["status"]=="singleFixtureStepCommitted"
    assert step["nativeStep"]==dict(actionIndex=5,actionId="F2",orderId="B",quoteLine=7,quoteSequence=5,
                                    filledUnits=1,unitPrice=100.05,heldUnits=3,reservedBuyUnits=1)
    native=r5["snapshot"]["state"]
    assert native["heldUnits"]==3 and native["contingentBuyUnits"]==1 and native["workingOrderId"]=="B"
    committed=state(store,step)
    inspected_raw=command(dll,"inspect",b,tuple_(step))
    assert good(inspected_raw,"inspect")["status"]==step["status"]
    assert (store/HEAD).read_bytes()==committed
    refused(command(dll,"step",b,successor),b"stale generation")
    for op,expected in (("step",tuple_(step)),("claim",[*tuple_(step),NEW]),("seed",[])):
        refused(command(dll,op,b,expected))
    assert inode(store/LOCK)==lock and (store/HEAD).read_bytes()==committed
    return b"".join((seed_r.stdout,claim_r.stdout,step_raw,inspected_raw.stdout))


def failures(dll,host,root,initial):
    ck,r4,_,r5=initial
    for policy in ("fail:beforeNativeAdvance","fail:afterNativeAdvance","pause:afterNativeAdvance"):
        dir_,b=box(root,"fixture-"+policy.replace(":","-").lower(),ck)
        seeded=good(command(dll,"seed",b),"seed")
        prior=tuple_(seeded)
        with worker(host,dll,policy,b,prior) as child:
            observe(child,"preparedBeforeFence","beforeNativeAdvance")
            if "afterNativeAdvance" in policy:
                observe(child,"afterNativeAdvance")
            if policy.startswith("pause:"):
                assert child.poll() is None
                child.kill()
                out,log=watched_result(child,-9)
                assert not log
            else:
                out,log=watched_result(child,1)
                assert log==b"failure:Injected test-only step failure\n"
            assert not out
        view=good(command(dll,"inspect",b,prior),"inspect")
        assert view["frame"]==r4 and view["status"]=="stepIndeterminate"
        assert view["recoveryRequired"] is True
        exact=state(dir_,view)
        for op,params in (("step",prior),("claim",[*prior,NEW]),("seed",[])):
            refused(command(dll,op,b,params))
        assert (dir_/HEAD).read_bytes()==exact

    # Generation one can run the same one authorized step; generation two is
    # meaningful because its CAS fences a different stale process, not because
    # generation one is artificially unable to advance.
    d,b=box(root,"uncontended-generation-one",ck)
    origin=good(command(dll,"seed",b),"seed")
    step=good(command(dll,"step",b,tuple_(origin)),"step")
    expected=dict(r5["snapshot"],epoch=ORIGINAL)
    assert step["generation"]==1 and step["frame"]["snapshot"]==expected
    assert step["frame"]["snapshotSha256"]==sha(compact(expected))
    state(d,step)


def adversaries(dll,root,initial):
    ck,r4,_,_=initial
    d,b=box(root,"invalid-evidence",ck)
    empty=command(dll,"inspect",b,["1",r4["snapshot"]["runId"],ORIGINAL,"4",r4["snapshotSha256"]])
    refused(empty)
    assert list(d.iterdir())==[]
    seed=good(command(dll,"seed",b),"seed")
    exact=state(d,seed)
    stable=inode(d/LOCK)
    current=tuple_(seed)
    replacements=("2","0"*64,NEW,"5","0"*64)
    for i, value in enumerate(replacements):
        bad=list(current); bad[i]=value
        refused(command(dll,"step",b,bad),b"stale generation")
        refused(command(dll,"inspect",b,bad),b"stale generation")
    refused(command(dll,"claim",b,[*current,"business-epoch"]))
    refused(command(dll,"step",b,["01",*current[1:]]))
    refused(run(["dotnet",dll,CLI,"step"]),b"Usage:",code=2)
    assert (d/HEAD).read_bytes()==exact

    node=json.loads(exact)
    frame=node["frame"]
    frame["snapshot"]["state"].update(heldUnits=3,contingentBuyUnits=1)
    frame["snapshotSha256"]=sha(compact(frame["snapshot"]))
    changed=raw(node)
    for substitute in (changed,exact[:-1],b"{}\n",exact+b"null\n",b" " * 4097,
                       exact.replace(b'"generation":1',b'"generation":1,"generation":1')):
        (d/HEAD).write_bytes(substitute)
        candidate=[*current[:-1],frame["snapshotSha256"]] if substitute==changed else current
        refused(command(dll,"inspect",b,candidate))
        refused(command(dll,"step",b,candidate))
        assert (d/HEAD).read_bytes()==substitute
    (d/HEAD).write_bytes(exact)
    corrupt=root/"fake-receipt"
    corrupt.write_bytes(ck.read_bytes().replace(b'"afterActions":4',b'"afterActions":5'))
    for bad in ([*b[:4],corrupt,CHECKPOINT],[*b[:4],corrupt,sha(corrupt.read_bytes())]):
        refused(command(dll,"step",bad,current))
    assert inode(d/LOCK)==stable and (d/HEAD).read_bytes()==exact

    good_name=root/"moved-record"
    (d/HEAD).rename(good_name)
    os.mkfifo(d/HEAD,0o600)
    refused(command(dll,"step",b,current))
    (d/HEAD).unlink(); (d/HEAD).symlink_to(good_name)
    refused(command(dll,"step",b,current))
    (d/HEAD).unlink(); os.link(good_name,d/HEAD)
    refused(command(dll,"step",b,current))
    (d/HEAD).unlink(); good_name.rename(d/HEAD)
    link=root/"store-link"; link.symlink_to(d,target_is_directory=True)
    refused(command(dll,"inspect",[link,*b[1:]],current))
    outer=root/"permissive"; outer.mkdir(); outer.chmod(0o755)
    refused(command(dll,"seed",[outer,*b[1:]]))
    # Unknown orphan is never promoted or used as a mutable head.
    (d/".fenced-pending-foreign").write_bytes(exact)
    (d/HEAD).unlink()
    refused(command(dll,"inspect",b,current)); refused(command(dll,"seed",b))
    assert not (d/HEAD).exists() and inode(d/LOCK)==stable


def main(dll,out):
    with TemporaryDirectory(prefix="egm-actual-paper-fence-") as tmp:
        root=Path(tmp)
        native=engine(dll,root)
        host=build_host(root)
        report=race(dll,host,root,native)
        failures(dll,host,root,native)
        adversaries(dll,root,native)
        assert sha(report)==GOLDEN,sha(report)
        out.write_bytes(report)
    print("PASS cooperative native paper fence: stale live worker never calls Advance; stable kernel lock, one F2, and conservative indeterminate recovery")


if __name__=="__main__":
    main(*map(Path,sys.argv[1:]))
