"""Prove active synthetic capacity with real retained native children and independent byte oracles."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0,str(ROOT / "ops"))
import paper_active_roster as roster

RELEASE = Path(sys.argv[1]).resolve()
REPORT = Path(sys.argv[2])
HOST = Path(shutil.which("dotnet")).resolve()
CLI = ROOT / "ops/paper_active_roster.py"
F = ROOT / "fixtures"
BASE = F / "synthetic-risk-scenario.json"
QUOTES = F / "synthetic-quotes.jsonl"
BUILD_FILES = ("Egm.Replay.deps.json", "Egm.Replay.dll", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll")
COMPILED_OUTPUTS = (
    ("flat",4,11,8163,"2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae",(0,0,None)),
    ("buyWorking",5,11,8263,"25f5b7c3c79797780597cb66ac62abb31f03e64aa76acf9816cfd0654998554b",(0,5,"X")),
    ("cancelPending",4,4,3730,"8e489c4b9dea5c76ef4affa6efe92a877ce8a02bb5d9e71d99505be72e83948c",(2,2,"B")),
    ("heldOnly",4,6,4997,"65a2619e00995e325dde8bba07db0e842f17962754b2aceca0dbb32112f8d118",(3,0,None)),
    ("sellWorking",4,10,7532,"81e7424a3ccafd82ed823ef1dd2f3ee66cf5462135a23ca6354385f826a0dd83",(4,0,"S")),
)
FIXED_PLAN_SHA = (
    "5908541314c849ed66a5dd1e8df011046545d895508aca9a6de3b560f2816247",
    "0d533e14e9e71338fede69edc5fb2105c53ab8fff4c9e2a548bc2836791d0bea",
)
REAL_SPAWN = subprocess.Popen


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(o, ordered=True):
    return json.dumps(o,sort_keys=not ordered,separators=(",",":")).encode("ascii")+b"\n"


def frame_list(raw):
    frames = []
    at = 0
    while at < len(raw):
        length, = struct.unpack_from(">I",raw,at)
        assert 0 < length <= 2048 and at + 4 + length <= len(raw)
        frames.append(json.loads(raw[at+4:at+4+length]))
        at += 4 + length
    return frames


def independent_native(work):
    raw = BASE.read_bytes()
    phases = json.loads(raw)
    quote = sha(QUOTES.read_bytes())
    proofs = {}
    data = {}
    for name,cap,count,size,digest,final in COMPILED_OUTPUTS:
        scenario = work/f"{name}-reference.json"
        scenario.write_bytes(raw if count == 11 else wire(phases|{"actions":phases["actions"][:count]}))
        policy = work/f"{name}-policy.json"
        policy.write_bytes(wire(dict(schemaVersion=1,quoteSha256=quote,scenarioSha256=sha(scenario.read_bytes()),maxPotentialUnits=cap)))
        child = subprocess.run([HOST,"exec",RELEASE/"Egm.Replay.dll","snapshot-pipe",QUOTES,"--scenario",scenario,
                                "--policy",policy,"--max-quote-age-ms","250"], capture_output=True,
                               timeout=8, env={"TZ":"UTC","LC_ALL":"C","DOTNET_EnableDiagnostics":"0"})
        assert child.returncode == 0 and len(child.stdout) == size and sha(child.stdout) == digest, child.stderr
        frames = frame_list(child.stdout)
        assert len(frames)==count+2 and [f["snapshot"]["revision"] for f in frames] == list(range(count+2))
        expected = frames[-1]["snapshot"]
        assert expected["state"]["complete"] is True
        observed = expected["state"]
        assert tuple(observed[k] for k in ("heldUnits","contingentBuyUnits","workingOrderId")) == final
        risk = child.stderr.decode("ascii").split()[-1].removesuffix(".")
        assert len(risk) == 64 and child.stderr.startswith(f"Snapshot pipe completed at revision {count+1}; ".encode())
        proofs[name] = (dict(runId=expected["runId"],revision=count+1,snapshotSha256=frames[-1]["snapshotSha256"],
                            physicalEofVerified=True,ownedExitZeroVerified=True,heldUnits=final[0],contingentBuyUnits=final[1],
                            workingOrderId=final[2],byteCount=size,transcriptSha256=digest,riskSha256=risk),
                        (dict(runId=expected["runId"], revision=0, snapshotSha256=frames[0]["snapshotSha256"])))
        data[name] = child.stdout, child.stderr
    return proofs,data


def act(name, key):
    return dict(op="activate",profile=name,requestId=key)


def observe(name):
    return dict(op="observeGenesis",profile=name)


def settle(name):
    return dict(op="settle",profile=name)


def plan(work,name,steps,cap=1):
    f=work/f"{name}.json"
    f.write_bytes(wire(dict(schemaVersion=1,protocol="finite-active-synthetic-paper-roster-v1",maxOccupiedRuns=cap,steps=steps)))
    return f


def occupied(*items):
    return [dict(profile=a,status=b) for a,b in sorted(items)]


LIVE = "occupyingAwaitingTerminal"
OPEN = "terminalExposureRetained"
UNKNOWN = "indeterminateRetained"


@contextmanager
def replacement(popen=None, inspect=None):
    old = roster.Roster.inspect
    if popen is not None:
        roster.subprocess.Popen=popen
    if inspect is not None:
        roster.Roster.inspect=inspect
    try:
        yield
    finally:
        roster.subprocess.Popen=REAL_SPAWN
        roster.Roster.inspect=old


def verify(work):
    proofs, data = independent_native(work)
    assert len({v[0]["runId"] for v in proofs.values()}) == 5
    retained = "".join(f"{sha((RELEASE/name).read_bytes())}  {name}\n" for name in BUILD_FILES).encode("ascii")
    release_sha, host_sha = sha(retained), sha(HOST.read_bytes())
    assert (RELEASE/"Egm.Replay.dll").stat().st_size <= 2 << 20
    scratch = work/"controlled staging"
    scratch.mkdir(mode=0o700)
    os.environ["TMPDIR"] = str(scratch)
    # tempfile.tempdir may have been previously resolved by the full runner.
    import tempfile
    tempfile.tempdir = None
    env = {"TZ":"Pacific/Honolulu", "LC_ALL":"C","TMPDIR":str(scratch),"PATH":"/no path commands",
           "DOTNET_ROOT":"/wrong runtime","DOTNET_STARTUP_HOOKS":"/not a permitted hook","PYTHONHOME":"/wrong interpreter"}

    def args(f,pin=None,rp=release_sha,hp=host_sha, release=RELEASE):
        return (f,pin if pin is not None else sha(f.read_bytes()),release,rp,HOST,hp)
    def command(f,**changes):
        return [sys.executable,"-I",CLI,*args(f,**changes)]
    def call(f,**changes):
        return subprocess.run(command(f,**changes), env=env, cwd=work, capture_output=True,timeout=25)
    def direct(f,fun=lambda:None,wall=12,**changes):
        return roster.run(*args(f,**changes),fun,wall_seconds=wall)
    def birth_log(launched):
        def log(argv,**kwargs):
            assert argv[3] == "snapshot-pipe" and kwargs["pipesize"] == 4096
            assert kwargs["close_fds"] is True and kwargs["stdin"] == subprocess.DEVNULL
            assert all(k not in kwargs["env"] for k in ("PATH","DOTNET_ROOT","DOTNET_STARTUP_HOOKS"))
            p=REAL_SPAWN(argv,**kwargs)
            launched.append((argv[6].split(".")[0],p))
            return p
        return log
    def check_dead(launched):
        assert all(p.returncode is not None and p.stdout.closed and p.stderr.closed and
                   not Path(f"/proc/{p.pid}").exists() for _,p in launched)
        assert list(scratch.iterdir())==[]

    capsules=[]
    for cap in (1,2):
        fixture=F/f"synthetic-active-roster-cap-{cap}-v1.json"
        assert sha(fixture.read_bytes()) == FIXED_PLAN_SHA[cap-1]
        dry=call(fixture)
        assert dry.returncode == 0 and not dry.stderr,dry
        payload=json.loads(dry.stdout)
        assert payload["planSha256"]==FIXED_PLAN_SHA[cap-1] and payload["releaseSha256"]==release_sha
        assert payload["maxOccupiedRuns"]==cap and payload["syntheticOnly"] and not any(
            payload[k] for k in ("machineWide","promotionAllowed","accountAuthority","faulted"))
        expected = (["admitted","observedGenesis","occupiedCapacity","noAdmittedProfile","releasedVerifiedFixtureFlat",
                     "inertExactRetry","inertExactRetry","admitted","observedGenesis","terminalExposureRetained",
                     "occupiedCapacity","noAdmittedProfile","occupiedCapacity"] if cap == 1 else
                    ["admitted","observedGenesis","admitted","observedGenesis","releasedVerifiedFixtureFlat",
                     "inertExactRetry","inertExactRetry","profileAlreadyAdmitted","historicalGenesis","terminalExposureRetained",
                     "admitted","terminalExposureRetained","occupiedCapacity"])
        rows=payload["rows"]
        assert [row["outcome"] for row in rows]==expected
        assert rows[6]["originalIndex"]==3 and rows[6]["originalOutcome"]==("occupiedCapacity" if cap==1 else "admitted")
        assert rows[5]["originalIndex"]==1 and rows[5]["originalOutcome"]=="admitted"
        assert rows[9]["terminal"]==proofs["buyWorking"][0]
        assert rows[9]["after"]==occupied(("buyWorking",OPEN))
        assert rows[4]["terminal"]==proofs["flat"][0]
        assert rows[4]["after"]==(occupied() if cap==1 else occupied(("buyWorking",LIVE)))
        assert rows[8]["genesis"]==proofs["buyWorking"][1] and rows[1]["genesis"]==proofs["flat"][1]
        assert rows[12]["before"]==payload["finalOccupied"]
        if cap==2:
            assert rows[11]["terminal"]==proofs["heldOnly"][0]
        assert payload["ownedChildLaunches"]==cap+1 and payload["faults"]==[]

        launched=[]
        alive_pair=[]
        orig=roster.Roster.inspect
        def hold_measure(self,name,genesis):
            item=orig(self,name,genesis)
            if name=="buyWorking" and genesis and item["outcome"]=="observedGenesis":
                if cap==2:
                    assert [name for name,_ in launched]==["flat","buyWorking"]
                    assert all(p.poll() is None and Path(f"/proc/{p.pid}").exists() for _,p in launched)
                    alive_pair.append({p.pid for _,p in launched})
                else:
                    assert launched[0][1].returncode==0  # actual prior child reaped before candidate B birth
            return item
        with replacement(popen=birth_log(launched),inspect=hold_measure):
            answer,bad=direct(fixture)
        assert not bad and answer==dry.stdout
        assert [n for n,_ in launched]==(["flat","buyWorking"] if cap==1 else ["flat","buyWorking","heldOnly"])
        assert [len(x) for x in alive_pair]==([2] if cap==2 else [])
        check_dead(launched)
        capsules.append(payload)

    for name in ("cancelPending","heldOnly","sellWorking"):
        f=plan(work,name,[act(name,"first"),settle(name),act("flat","not-born"),settle("flat")])
        launched=[]
        with replacement(popen=birth_log(launched)):
            result,failed=direct(f)
        data_obj=json.loads(result)
        assert not failed and data_obj["rows"][1]["terminal"]==proofs[name][0]
        assert data_obj["finalOccupied"]==occupied((name,OPEN)) and data_obj["rows"][2]["outcome"]=="occupiedCapacity"
        assert [n for n,_ in launched]==[name]
        check_dead(launched)

    # Even after a process really exited 0, no implicit proof/release on a mere
    # genesis observation; the fixed full terminal remained unconsumed.
    f=plan(work,"already exited but not settled",[act("cancelPending","one"),observe("cancelPending"),
                                                     act("flat","no-start")])
    launched=[]
    orig=roster.Roster.inspect
    def natural_exit(self,name,genesis):
        row=orig(self,name,genesis)
        if genesis:
            assert row["outcome"]=="observedGenesis"
            assert self.runs[name].child.wait(timeout=3)==0
        return row
    with replacement(popen=birth_log(launched),inspect=natural_exit):
        result,failed=direct(f)
    obj=json.loads(result)
    assert failed and obj["rows"][-1]["outcome"]=="occupiedCapacity"
    assert obj["finalOccupied"]==occupied(("cancelPending",UNKNOWN))
    assert obj["faults"]==[dict(profile="cancelPending",reason="planEndedBeforeSettlement")]
    check_dead(launched)

    # Stronger clean-exit control: all native flat output really exists in its
    # larger test-only kernel pipe, but unconsumed flat proof cannot release.
    f=plan(work,"real clean exit still needs proof",[act("flat","one"),observe("flat"),act("buyWorking","early"),
                                                    settle("flat"),act("buyWorking","later"),settle("buyWorking")])
    launched=[]
    log=birth_log(launched)
    def roomy_flat(argv,**kwargs):
        if argv[6]=="flat.scenario.json":
            assert kwargs["pipesize"]==4096
            p=REAL_SPAWN(argv,**(kwargs | {"pipesize":8192}))
            launched.append(("flat",p))
            return p
        return log(argv,**kwargs)
    with replacement(popen=roomy_flat,inspect=natural_exit):
        result,failed=direct(f)
    obj=json.loads(result)
    assert not failed and obj["rows"][2]["outcome"]=="occupiedCapacity"
    assert obj["rows"][3]["terminal"]==proofs["flat"][0] and obj["rows"][3]["after"]==[]
    assert obj["rows"][4]["outcome"]=="admitted" and len(launched)==2
    check_dead(launched)

    # Genuine SIGKILL of an otherwise-live native after Genesis. Even under cap2
    # with another numerical slot free, do not birth B before settling known-dead A.
    f=plan(work,"nonzero observed at next frontier",[act("flat","one"),observe("flat"),
        act("buyWorking","no-birth"),settle("flat"),act("buyWorking","again")],cap=2)
    launched=[]
    def killed_before_next(self,name,genesis):
        row=orig(self,name,genesis)
        if genesis:
            assert row["outcome"]=="observedGenesis" and len(launched)==1
            p=launched[0][1]
            assert p.poll() is None
            p.kill()
            assert p.wait(timeout=2)==-signal.SIGKILL
        return row
    with replacement(popen=birth_log(launched),inspect=killed_before_next):
        result,failed=direct(f)
    obj=json.loads(result)
    assert failed and len(launched)==obj["ownedChildLaunches"]==1
    assert obj["rows"][2]["before"]==occupied(("flat",UNKNOWN))
    assert [r["outcome"] for r in obj["rows"][2:]]==["rosterIndeterminate",UNKNOWN,"rosterIndeterminate"]
    assert obj["rows"][3]["fault"]=="nonzeroChild" and "terminal" not in obj["rows"][3]
    assert obj["faults"]==[dict(profile="flat",reason="nonzeroChild")]
    check_dead(launched)

    flat_data,flat_stderr=data["flat"]
    wrong,_=data["buyWorking"]
    fault=plan(work,"full stream proof failures",[act("flat","start"),settle("flat"),act("buyWorking","try-next")],cap=2)
    wrong_first=plan(work,"wrong genesis",[act("flat","start"),observe("flat"),act("buyWorking","try-next")],cap=2)
    for label,payload,diag,exit_code,hang,expected_reason,chosen in [
        ("truncated",flat_data[:-1],flat_stderr,0,"none","nativeProofUnavailable",fault),
        ("extra byte",flat_data+b"x",flat_stderr,0,"none","stdoutLimit",fault),
        ("extra stderr",flat_data,flat_stderr+b"x",0,"none","stderrLimit",fault),
        ("nonzero despite complete clean input",flat_data,flat_stderr,7,"none","nonzeroChild",fault),
        ("correct prefix then no stdout EOF",flat_data,flat_stderr,0,"stdout","deadline",fault),
        ("correct stdout EOF but no stderr EOF",flat_data,flat_stderr,0,"stderr","deadline",fault),
        ("correct EOFs but worker still alive",flat_data,flat_stderr,0,"exit","deadline",fault),
        ("wrong first identity",wrong[:554],b"",0,"none","nativeProofUnavailable",wrong_first),
    ]:
        sp=work/(label+" data"); dp=work/(label+" diagnostic")
        sp.write_bytes(payload); dp.write_bytes(diag)
        launched=[]
        def fake(argv,**kwargs):
            assert argv[6]=="flat.scenario.json"  # later actual child must never even reach birth seam
            snippet="""from pathlib import Path
import os,sys,time
sys.stdout.buffer.write(Path(sys.argv[1]).read_bytes())
sys.stdout.buffer.flush()
sys.stderr.buffer.write(Path(sys.argv[2]).read_bytes())
sys.stderr.buffer.flush()
mode=sys.argv[4]
if mode in ("stderr","exit"): os.close(1)
if mode in ("stdout","exit"): os.close(2)
if mode!="none": time.sleep(120)
raise SystemExit(int(sys.argv[3]))
"""
            p=REAL_SPAWN([sys.executable,"-I","-c",snippet,sp,dp,str(exit_code),hang],**kwargs)
            launched.append(("flat",p))
            return p
        with replacement(popen=fake):
            result,failed=direct(chosen,wall=.9)
        obj=json.loads(result)
        assert failed, label
        bad=obj["rows"][1]
        assert bad["outcome"]==UNKNOWN and bad["fault"]==expected_reason and "terminal" not in bad,(label,bad)
        assert obj["rows"][-1]["outcome"]=="rosterIndeterminate" and obj["finalOccupied"]==occupied(("flat",UNKNOWN))
        assert len(launched)==1 and obj["ownedChildLaunches"]==1
        assert obj["faults"]==[dict(profile="flat",reason=expected_reason)]
        check_dead(launched)

    # Reserve before attempting an actual launch; a local setup failure must
    # not imply the roster has positively reconciled the requested profile.
    actual_attempts=[]
    def missing_child(argv,**kwargs):
        actual_attempts.append(argv[6])
        raise OSError("test-only exec setup fault")
    with replacement(popen=missing_child):
        failed_raw,bad=direct(fault)
    setup=json.loads(failed_raw)
    assert bad and actual_attempts==["flat.scenario.json"] and setup["ownedChildLaunches"]==0
    assert setup["rows"][0]["outcome"]=="launchIndeterminate"
    assert setup["rows"][2]["outcome"]=="rosterIndeterminate" and setup["finalOccupied"]==occupied(("flat",UNKNOWN))

    # Parent-only cancellation after both genuine observed workers; cleanup owns
    # exactly those PIDs. An unrelated real child stays alive.
    cap_two = F/"synthetic-active-roster-cap-2-v1.json"
    for sig in (signal.SIGINT,signal.SIGTERM):
        launched=[]
        def stop_after_pair(self,name,genesis):
            item = orig(self,name,genesis)
            if name=="buyWorking" and genesis:
                assert item["outcome"]=="observedGenesis" and len(launched)==2
                assert all(p.poll() is None for _,p in launched)
                os.kill(os.getpid(),sig)
            return item
        with REAL_SPAWN([sys.executable,"-I","-c","import time; time.sleep(30)"]) as unowned:
            try:
                with roster.observed_signals() as stopped, replacement(popen=birth_log(launched),inspect=stop_after_pair):
                    try:
                        direct(cap_two,fun=stopped)
                    except roster.Interrupted:
                        assert stopped()==sig
                    else:
                        raise AssertionError("owned process cancellation ignored")
                assert unowned.poll() is None
                assert len(launched)==2
                check_dead(launched)
            finally:
                unowned.kill()
                unowned.wait()

    def no_spawn(*args,**kwargs):
        raise AssertionError("Refused plan or release started a child")
    malformed=[
        plan(work,"late bad op",[act("flat","first"),observe("flat"),settle("flat"),dict(op="drop",profile="flat")]),
        plan(work,"late corrupted retry",[act("flat","first"),settle("flat"),act("buyWorking","first")]),
        plan(work,"late unknown profile",[act("flat","first"),settle("flat"),act("future","never")]),
        plan(work,"early settle",[settle("flat"),act("flat","first")]),
        plan(work,"case alias",[act("flat","FIRST")]),
        plan(work,"boolean cap",[act("flat","first")],cap=True),
        plan(work,"too many",[act("flat","x")]*49),
        plan(work,"executable parameter",[act("flat","first") | {"executable":"/bin/false"}]),
    ]
    duplicate=work/"duplicate key.json"
    duplicate.write_bytes(cap_two.read_bytes().replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1',1))
    missing=work/"missing"
    swapped=work/"fake attrs"
    swapped.mkdir()
    for n in BUILD_FILES: shutil.copyfile(RELEASE/n,swapped/n)
    (swapped/"Egm.Replay.runtimeconfig.json").write_bytes(b"{}\n")
    under=[
        *[(f,{}) for f in [*malformed,duplicate,missing]],
        (cap_two,{"pin":"0"*64}), (cap_two,{"rp":"1"*64}),(cap_two,{"hp":"2"*64}),
        (cap_two,{"release":swapped}),
    ]
    for f,changes in under:
        r=call(f,**changes) if f!=missing else None
        if r is not None: assert (r.returncode,r.stdout,r.stderr)==(1,b"",roster.ISSUE),r
        with replacement(popen=no_spawn):
            try:
                direct(f,**changes)
            except (OSError,ValueError):
                pass
            else:
                raise AssertionError("Invalid input was not refused")
    # Both correct preflight bytes and a linked path are required, not a matching
    # wire hash first followed by opening a redirected input.
    linked=work/"linked plan"
    linked.symlink_to(cap_two)
    fifo=work/"no stdin"
    os.mkfifo(fifo)
    for target in (linked,fifo):
        r=call(target,pin=FIXED_PLAN_SHA[1])
        assert (r.returncode,r.stdout,r.stderr)==(1,b"",roster.ISSUE),r

    # Actual stalled result receiver, not child stdout. Child resources are gone
    # first, and cancellation is nonzero even after validated partial delivery.
    import array
    import fcntl
    import termios
    for sig in (signal.SIGINT,signal.SIGTERM):
        with REAL_SPAWN(command(cap_two),env=env,cwd=work,stdout=subprocess.PIPE,stderr=subprocess.PIPE,pipesize=4096) as p:
            pending=array.array("i",[0])
            until=time.monotonic()+9
            try:
                while time.monotonic()<until:
                    fcntl.ioctl(p.stdout.fileno(),termios.FIONREAD,pending,True)
                    if pending[0]==4096: break
                    assert p.poll() is None
                    time.sleep(.02)
                assert pending[0]==4096 and list(scratch.iterdir())==[]
                p.send_signal(sig)
                assert p.wait(timeout=5)==128+sig and not p.stderr.read()
                prefix=p.stdout.read()
                assert prefix and len(prefix)<len(wire(capsules[1],ordered=False))
                assert wire(capsules[1],ordered=False).startswith(prefix)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
    assert not list(scratch.iterdir())
    REPORT.write_bytes(wire(dict(schemaVersion=1,kind="syntheticActiveRosterComparison",capOne=capsules[0],capTwo=capsules[1]),ordered=False))


with TemporaryDirectory(prefix="verify-active-roster-") as where:
    verify(Path(where))
print("PASS: separate native active admission, actual clean terminal vs retained exposure, and bounded owned cleanup")
