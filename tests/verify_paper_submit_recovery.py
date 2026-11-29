#!/usr/bin/env python3
"""Actual Linux client SIGKILL/read-only recovery against a separate native fixture endpoint."""
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_snapshot_pipe import FIX, RISK

REPLAY,DLL,REPORT=(Path(x).resolve() for x in sys.argv[1:])
ROOT=Path(__file__).resolve().parents[1]
HELPER=ROOT/"ops"/"rehearse_native_submit_recovery.py"
QUOTES,SCENARIO,POLICY=(FIX/x for x in ("synthetic-quotes.jsonl","synthetic-risk-scenario.json","synthetic-risk-policy.json"))
OPTION=[QUOTES,"--scenario",SCENARIO,"--policy",POLICY]
EXPECTED="6d5958d3faec69267069b7d10b281949d355102e4fb5415d93d963186380d4d4"
OPEN="0aa70a4132470287dc9d810fc48a505af77abf372d002028136317c067cec138"
OLD_AUTHORED="3c64aa3a6aecba563e21c407f11018efe2de5481f71425ad17e321fdcda644ae"
TIMEOUT=15


def sha(b):
    return sha256(b).hexdigest()


def args():
    return [sys.executable,"-B",HELPER,REPLAY,DLL]


def invoke(*cmd,input=None,env=None):
    return subprocess.run(cmd,input=input,capture_output=True,timeout=TIMEOUT,env=env)


def require_old(checkpoint):
    p=invoke("dotnet",REPLAY,"synthetic-submission-history",FIX/"synthetic-submission-history-v1.json")
    assert (p.returncode,p.stderr,sha(p.stdout))==(0,b"",OLD_AUTHORED),p
    old=json.loads(p.stdout)
    assert not old["ordersGenerated"] and not old["submissionAllowed"] and not old["retryAllowed"]
    c=invoke("dotnet",REPLAY,"engine-checkpoint",*OPTION,"--after-actions","1","--max-quote-age-ms","250")
    assert (c.returncode,c.stderr,sha(c.stdout))==(0,b"",OPEN),c
    checkpoint.write_bytes(c.stdout)
    native=invoke("dotnet",REPLAY,"engine-resume",*OPTION,"--checkpoint",checkpoint,
                  "--restart-epoch","synthetic-client-restart","--max-quote-age-ms","250")
    assert native.returncode==0 and not native.stderr and b"\n" in native.stdout
    result=json.loads(native.stdout)
    assert result["finalRiskReportSha256"].encode()==RISK
    same_intent=result["suffix"][0]["snapshot"]["state"]
    assert same_intent["lastAction"]["id"]=="C1" and same_intent["workingOrderId"]=="B" and same_intent["contingentBuyUnits"]==4


def verify_native_boundary(work,checkpoint):
    native=["dotnet",DLL,"authority",QUOTES,SCENARIO,POLICY,checkpoint]
    # A semantically valid fixture in the wrong time scope cannot even start.
    for path,idx in ((QUOTES,3),(SCENARIO,4),(POLICY,5),(checkpoint,6)):
        mutated=work/f"wrong {idx}"
        mutated.write_bytes(path.read_bytes()+b" ")
        command=native[:]
        command[idx]=mutated
        out=invoke(*command,input=b"")
        assert out.returncode==1 and not out.stdout and b"authority refused" in out.stderr
    for raw in (b"",b"{truncated",b"x"*4096+b"\n",b'{"operation":"lookup"}\n'):
        out=invoke(*native,input=raw)
        assert out.returncode==1 and b"authority refused" in out.stderr
        assert len(out.stdout.splitlines())==1 and json.loads(out.stdout)["kind"]=="authorityReady"
        assert json.loads(out.stdout)["dispatchNativeCalls"]==0

    # Blocked/silent fresh recovery of a bad prepared file never issues a private query.
    store=work/"private attempted state"
    store.mkdir()
    store.chmod(0o700)
    bad=store/"attempt"
    bad.write_bytes(b"{}")
    bad.chmod(0o600)
    p=invoke(sys.executable,"-I",HELPER,"--recovery-client",bad,"0"*64,input=b"")
    assert p.returncode==1 and not p.stdout and b"rehearsal refused" in p.stderr
    bad.unlink()
    os.mkfifo(bad,0o600)
    p=invoke(sys.executable,"-I",HELPER,"--recovery-client",bad,"0"*64,input=b"")
    assert p.returncode==1 and not p.stdout
    bad.unlink()
    bad.symlink_to(checkpoint)
    p=invoke(sys.executable,"-I",HELPER,"--recovery-client",bad,OPEN,input=b"")
    assert p.returncode==1 and not p.stdout


def eventually(fn,p=None):
    end=time.monotonic()+TIMEOUT
    while time.monotonic()<end:
        value=fn()
        if value:
            return value
        if p is not None:
            assert p.poll() is None,"process exited before observing its tested boundary"
        time.sleep(.003)
    raise AssertionError("timed out waiting for the owned pipe/process boundary")


def test_complete_query_transport(work,checkpoint):
    store=work/"independent reply stream controls"
    store.mkdir()
    store.chmod(0o700)
    attempted=store/"last-prepared-attempt"
    children=[]
    def launch(*command):
        p=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
        children.append(p)
        return p
    def line(p,wait=10):
        assert select.select([p.stdout],[],[],wait)[0]
        return json.loads(p.stdout.readline(4096))
    def wire(value):
        return json.dumps(value,separators=(",",":")).encode()+b"\n"
    native=launch("dotnet",DLL,"authority",QUOTES,SCENARIO,POLICY,checkpoint)
    try:
        open_state=line(native)
        original=launch(sys.executable,"-I",HELPER,"--original-client",attempted,open_state["authorityInstance"])
        request=line(original)
        original_request_sha=sha(attempted.read_bytes())
        assert request["attemptSha256"]==original_request_sha
        native.stdin.write(wire(request))
        barrier=line(native)
        assert barrier["dispatchNativeCalls"]==1 and barrier["workingOrder"]["outstanding"]==4
        assert original.poll() is None and not select.select([original.stdout],[],[],0)[0]
        original.kill()
        assert original.wait(timeout=10)==-signal.SIGKILL and not original.stdout.read() and not original.stderr.read()
        assert native.poll() is None

        def lookup():
            p=launch(sys.executable,"-I",HELPER,"--recovery-client",attempted,original_request_sha)
            query=line(p)
            assert query["operation"]=="lookup" and query["attemptSha256"]==original_request_sha
            native.stdin.write(wire(query))
            response=line(native)
            assert response["lookupNonce"]==query["lookupNonce"] and response["nativeFrame"]==barrier["nativeFrame"]
            assert response["workingOrder"]==barrier["workingOrder"]
            return p,response

        def outcome(p,matched):
            observed=line(p)
            assert observed==dict(kind="clientRecoveryOutcome",state="matchedSyntheticWorkingOrder" if matched else "unknown",
                                  heldUnits=0 if matched else None,workingBuyLeaves=4 if matched else None,
                                  entryFrozen=True,retryAllowed=False)
            assert p.wait(timeout=10)==0 and not p.stderr.read() and not p.stdout.read()

        p,current=lookup()
        p.stdin.write(wire(current))
        assert not select.select([p.stdout],[],[],.20)[0]  # canonical row alone is not the terminal proof
        p.stdin.close()
        outcome(p,True)

        extra_cases=(
            lambda x:wire(x),
            lambda _:wire(dict(kind="lookupUnknown",dispatchNativeCalls=1)),
            lambda x:wire(x|dict(workingOrder=x["workingOrder"]|dict(outstanding=0))),
            lambda _:b'{"truncated":',
            lambda _:b" ",
        )
        for i,extra in enumerate(extra_cases):
            p,current=lookup()
            if i%2==0:
                p.stdin.write(wire(current)+extra(current))  # often already buffered alongside the first row
            else:
                p.stdin.write(wire(current))
                assert not select.select([p.stdout],[],[],.15)[0]
                p.stdin.write(extra(current))  # actual later tail before EOF
            p.stdin.close()
            outcome(p,False)

        p,current=lookup()
        t0=time.monotonic()
        # The first row arrives late but still within the original deadline.
        # The absence of EOF gets the remaining time, never a new full timeout.
        time.sleep(6.0)
        p.stdin.write(wire(current))
        outcome(p,False)
        assert 6.1<time.monotonic()-t0<11.5 and not p.stdin.closed
        p.stdin.close()

        native.stdin.close()
        terminal=line(native)
        assert terminal["dispatchNativeCalls"]==1 and terminal["lookupReads"]==7
        assert terminal["nativeFrame"]==barrier["nativeFrame"] and native.wait(timeout=10)==0
        assert not native.stdout.read() and not native.stderr.read()
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
            for stream in (child.stdin,child.stdout,child.stderr):
                stream.close()


def test_cleanup_on_signal(work):
    # Fault inject a real STOP in one owned endpoint startup. This is a
    # supervisor-liveness test, separate from the real native positive path.
    tool=work/"fault injected PATH"
    tool.mkdir()
    runtime=shutil.which("dotnet")
    marker=work/"owned child PID"
    shim=tool/"dotnet"
    shim.write_text(f"#!{sys.executable}\n"+"""
import os, signal, sys
if sys.argv[1].endswith('Egm.PaperSubmitRecoveryEvidence.dll'):
    with open(os.environ['TEST_LINUX_OWNED_PID'],'x') as f:
        f.write(str(os.getpid()))
    os.kill(os.getpid(),signal.SIGSTOP)
real=os.environ['TEST_LINUX_TRUSTED_RUNTIME']
os.execv(real,[real,*sys.argv[1:]])
""")
    shim.chmod(0o700)
    env=dict(os.environ,PATH=str(tool)+os.pathsep+os.environ["PATH"],
             TEST_LINUX_OWNED_PID=str(marker),TEST_LINUX_TRUSTED_RUNTIME=runtime)
    with subprocess.Popen(args(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env) as parent:
        try:
            pid=eventually(lambda:int(marker.read_text()) if marker.exists() and marker.stat().st_size else None,parent)
            p=Path(f"/proc/{pid}")
            status=eventually(lambda:p.joinpath("status").read_text() if p.exists() else None,parent)
            assert os.getpid()!=pid and ("PPid:\t"+str(parent.pid)+"\n") in status
            eventually(lambda:"State:\tT " in p.joinpath("status").read_text(),parent)
            parent.send_signal(signal.SIGTERM)
            stdout,stderr=parent.communicate(timeout=TIMEOUT)
            assert (parent.returncode,stdout,stderr)==(143,b"",b"") and not p.exists()
        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait(timeout=TIMEOUT)


def test_busy_stdout_and_broken_sink(work):
    temporary=work/"observable private fixture scratch"
    temporary.mkdir(mode=0o700)
    env=dict(os.environ,TMPDIR=str(temporary))
    reader,writer=os.pipe()
    try:
        cap=fcntl.fcntl(writer,fcntl.F_SETPIPE_SZ,4096)
        assert cap>=4096
        sentinel=b"q"*cap
        assert os.write(writer,sentinel)==cap
        with subprocess.Popen(args(),stdout=writer,stderr=subprocess.PIPE,env=env) as parent:
            try:
                scratch=eventually(lambda:next(temporary.glob("paper-submit-client-loss-*"),None),parent)
                # The outer private fixture directory closes after all owned
                # children have been reaped and before report delivery.
                eventually(lambda:not scratch.exists(),parent)
                assert parent.poll() is None
                parent.send_signal(signal.SIGINT)
                assert parent.wait(timeout=TIMEOUT)==130 and not parent.stderr.read()
                assert os.read(reader,cap)==sentinel
                assert not select.select([reader],[],[],0)[0]
            finally:
                if parent.poll() is None:
                    parent.kill()
                    parent.wait(timeout=TIMEOUT)
    finally:
        os.close(reader)
        os.close(writer)
    reader,writer=os.pipe()
    try:
        os.close(reader)
        with subprocess.Popen(args(),stdout=writer,stderr=subprocess.PIPE) as parent:
            assert parent.wait(timeout=TIMEOUT)==1 and b"rehearsal refused" in parent.stderr.read()
    finally:
        os.close(writer)


def main(work):
    assert REPLAY.stat().st_size<2_097_152 and (DLL.parent/REPLAY.name).read_bytes()==REPLAY.read_bytes()
    checkpoint=work/"released native opening checkpoint"
    require_old(checkpoint)
    verify_native_boundary(work,checkpoint)
    test_complete_query_transport(work,checkpoint)
    a=invoke(*args())
    b=invoke(*args(),env=dict(os.environ,TZ="America/New_York"))
    assert (a.returncode,a.stderr,sha(a.stdout))==(0,b"",EXPECTED),a
    assert (b.returncode,b.stderr,b.stdout)==(0,b"",a.stdout),b
    result=json.loads(a.stdout)
    assert result["preparedPersistedBeforeOriginalDispatch"] and result["clientKilledBeforeAck"] and result["authorityAliveForFreshRecovery"]
    assert result["firstDispatchNativeCalls"]==1 and result["sameFrameOtherAuthorityNotCorrelated"]
    assert not any(result[k] for k in ("postAcceptAdvanceOccurred","nativeFillOccurred","retryAllowed",
                                       "externalEffects","durableEndpointObserved","brokerAccountVerified"))
    positive=[r for r in result["results"] if r["state"]=="matchedSyntheticWorkingOrder"]
    unknown=[r for r in result["results"] if r["state"]=="unknown"]
    assert len(positive)==2 and len(unknown)==11
    assert all(r["entryFrozen"] and not r["retryAllowed"] for r in result["results"])
    assert all((r["heldUnits"],r["workingBuyLeaves"])==(0,4) for r in positive)
    assert all(r["heldUnits"] is None and r["workingBuyLeaves"] is None for r in unknown)
    test_cleanup_on_signal(work)
    test_busy_stdout_and_broken_sink(work)
    REPORT.write_bytes(a.stdout)
    print("PASS: actual lost paper submit acknowledgment, surviving exact native working order, fresh read only, no retry or real account")


with TemporaryDirectory(prefix="native-lost-submit-offline-") as temp:
    main(Path(temp))
