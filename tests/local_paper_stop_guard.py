"""Opt-in genuine PTY and native control admission proof."""
import argparse
from copy import deepcopy
import errno
import hashlib
import json
import os
from pathlib import Path
import pty
import re
import select
import signal
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"ops"))
import local_paper_stop as control
from paper_clocked_pilot import runtime_inventory


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def snapshot(v):
    c=v["paperState"]
    return dict(action=v["nativeAction"], nativeFill=v["nativeFillApplied"],
                quoteResult=v["quoteResult"],quoteSequence=v["quoteSequence"],
                state=dict(entryMode=c["entryMode"],held=c["heldUnits"],reservedBuy=c["reservedBuyUnits"],
                           workingOrder=c["workingOrder"]))


class Console:
    def __init__(self, args, env=None):
        self.pid,self.fd=pty.fork()
        if self.pid==0:
            os.execve(sys.executable,[sys.executable,"-EB",*args],dict(os.environ) if env is None else env)
        self.output=bytearray()
        self.reaped=False

    def __enter__(self):
        return self

    def __exit__(self,*_):
        os.close(self.fd)
        if not self.reaped:
            try: os.kill(self.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            os.waitpid(self.pid,0)

    def read(self):
        try:
            v=os.read(self.fd,4096)
        except OSError as err:
            if err.errno!=errno.EIO: raise
            v=b""
        self.output.extend(v)
        assert len(self.output)<32<<10
        return v

    def until(self, pattern, timeout=7):
        end=time.monotonic()+timeout
        while True:
            m=re.search(pattern,self.output)
            if m: return m
            t=end-time.monotonic()
            assert t>0 and select.select([self.fd],[],[],t)[0] and self.read(),self.output

    def write(self, raw):
        assert os.write(self.fd,raw)==len(raw)

    def wait(self, expected, timeout=10):
        end=time.monotonic()+timeout
        while True:
            t=end-time.monotonic()
            assert t>0 and select.select([self.fd],[],[],t)[0],self.output
            if not self.read(): break
        _,status=os.waitpid(self.pid,0);self.reaped=True
        assert os.waitstatus_to_exitcode(status)==expected,self.output
        return bytes(self.output)


def old_cases(host, build):
    f=ROOT/"fixtures"
    p=f/"synthetic-paper-controls"
    suffix=["primary-scenario","primary-policy","continuation-scenario","continuation-policy","trust","requests"]
    cmd=[host,build/"Egm.Replay.dll","synthetic-paper-controls",f/"synthetic-quotes.jsonl",
         *[p.with_name(p.name+"-"+n+".json") for n in suffix],
         "b47aba41321628b579b94bb852ff9334e45f64cf89d05bc58d094b2e796a5ea2"]
    r=subprocess.run(cmd,capture_output=True,timeout=12)
    assert r.returncode==0 and not r.stderr,r.stderr
    cases=json.loads(r.stdout)["cases"]
    assert [c["fixtureAction"] for c in cases[:2]]==["pause","drain"]
    return {c["fixtureAction"]:c for c in cases[:2]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("build",type=Path);p.add_argument("dotnet",type=Path);p.add_argument("proof",type=Path)
    args=p.parse_args()
    host,build,out=args.dotnet.resolve(strict=True),args.build.resolve(strict=True),args.proof.resolve()
    assert not out.is_relative_to(ROOT)
    out.mkdir(mode=0o700)
    fixtures=[ROOT/"fixtures"/k for k in control.FIXTURES]
    child_args=[host,build/(control.ASSEMBLY+".dll"),"local-paper-stop",*fixtures]
    manifest="".join(f"{sha((build/n).read_bytes())}  {n}\n" for n in control.MEMBERS).encode()
    (out/"trusted-five.sha256").write_bytes(manifest)
    build_pin=sha(manifest)
    arguments=[str(build),build_pin,str(host),sha(host.read_bytes()),runtime_inventory(host)]
    oracle=old_cases(host,build)

    def own(argv=child_args):
        return subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)

    last_nonce=None
    for mode in ("pause","drain"):
        with own() as child:
            raw=control.read_pipe(child,time.monotonic()+4,opening=True); got=json.loads(raw)
            assert got["frame"]["snapshot"]["revision"]==2 and len(got["actions"])==2
            assert got["nonce"]!=last_nonce
            last_nonce=got["nonce"]
            c=oracle[mode]
            assert got["actions"]==[snapshot(x) for x in c["nativeActions"][:2]]
            req=control.request(got["nonce"],mode)
            child.stdin.write(req+b"\n"); child.stdin.close()
            end=control.read_pipe(child,time.monotonic()+4); value=json.loads(end)
            assert value["actions"]==[snapshot(x) for x in c["nativeActions"][2:]]
            assert value["terminalFrame"]==c["terminalFrame"] and value["riskSha256"]==c["nativeRiskReportSha256"]
            assert value["actions"][1]["state"]["held"]==3 and value["actions"][1]["state"]["reservedBuy"]==1
            assert value["after"]["workingOrder"]["cancelPending"] is (mode=="drain")
            (out/(mode+"-native.txt")).write_bytes(raw+b"\n"+end+b"\n")
        with Console([str(ROOT/"ops/local_paper_stop.py"),*arguments]) as c:
            c.until(rb"Current revision 2: entries open.*Buy B partially filled, cancel not pending.")
            c.until(rb"Choose pause or drain")
            c.write(mode.encode()+b"\n")
            fresh=c.until(rb"Type "+mode.encode()+rb" ([a-f0-9]{12}) to confirm")
            c.write(mode.encode()+b" "+fresh[1]+b"\n")
            result=c.wait(0)
            assert (b"3 held and 1 reserved buy" in result) is (mode=="pause")
            assert (b"0 held and no working order" in result) is (mode=="drain")
            assert b"No brokerage flatness, confirmed protection, or service shutdown safety" in result
            (out/(mode+"-pty.txt")).write_bytes(result)
    print("PASS independent older native oracle checks every row; both real PTYs read current preview then choose opposite outcomes",flush=True)

    mutations={
        "no-command": lambda req,p:b"",
        "noncanonical": lambda req,p:b" "+req+b"\n",
        "wrong-revision": lambda req,p:req.replace(b'"revision":2',b'"revision":3')+b"\n",
        "wrong-mode": lambda req,p:req.replace(b'"expectedMode":"open"',b'"expectedMode":"paused"')+b"\n",
        "wrong-snapshot": lambda req,p:req.replace(control.HEAD.encode(),b"0"*64)+b"\n",
        "wrong-epoch": lambda req,p:req.replace(control.EPOCH.encode(),b"fake-epoch")+b"\n",
        "cross-launch":lambda req,p:req.replace(p["nonce"].encode(),last_nonce.encode())+b"\n",
        "unknown-operation": lambda req,p:req.replace(b'"action":"drain"',b'"action":"flatten"')+b"\n",
        "double":lambda req,p:req+b"\n"+req+b"\n",
        "oversize":lambda req,p:req+b"A"*800+b"\n",
        "partial":lambda req,p:req[:-8],
        "suffix":lambda req,p:req+b"\nX",
    }
    for name,m in mutations.items():
        with own() as child:
            r=control.read_pipe(child,time.monotonic()+4,opening=True);v=json.loads(r)
            raw=m(control.request(v["nonce"],"drain"),v)
            child.stdin.write(raw);child.stdin.close()
            assert child.wait(timeout=4)==1 and not child.stdout.read() and child.stderr.read(),name
    pths=list(child_args);pths[-1]=fixtures[0]
    with own(pths) as child:
        child.stdin.close()
        assert child.wait(timeout=4)==1 and not child.stdout.read()
    for fake in ("scope","nonce","current","action","held","quote"):
        pp=json.loads((out/"pause-native.txt").read_bytes().splitlines()[0]);t=json.loads((out/"pause-native.txt").read_bytes().splitlines()[1])
        req=control.request(pp["nonce"],"pause")
        if fake=="scope": pp["scope"]="other"
        if fake=="nonce": t["nonce"]="0"*32
        if fake=="current": pp["current"]["held"]=0
        if fake=="action": t["actions"][4]["action"]["reason"]=None
        if fake=="held": t["terminal"]["held"]=0
        if fake=="quote": t["actions"][5]["quoteResult"]="ready"
        try:
            control.preview(control.wire(pp))
            control.terminal(control.wire(t),pp,"pause",req)
        except ValueError:
            pass
        else:
            raise AssertionError(fake)
    print("PASS actual bounded native refusals: wrong head/mode/epoch, cross-launch, bad bytes/EOF and strict semantic observations",flush=True)

    with Console([str(ROOT/"ops/local_paper_stop.py"),*arguments]) as c:
        c.until(rb"Choose pause or drain")
        c.write(b"drain\ndrain aaaaaaaaaaaa\n")
        fresh=c.until(rb"Type drain ([a-f0-9]{12}) to confirm")
        assert fresh[1]!=b"aaaaaaaaaaaa"
        # Queued stale input cannot become the fresh challenge. EOF completes the refusal.
        c.write(b"\x04")
        bad=c.wait(2)
        assert b"Control not sent" in bad and b"Drain applied" not in bad
    noninteractive=subprocess.run([sys.executable,"-EB",ROOT/"ops/local_paper_stop.py",*arguments],
                                  input=b"drain\n",capture_output=True,timeout=4)
    assert noninteractive.returncode==2 and not noninteractive.stdout and b"Control not sent" in noninteractive.stderr

    # Actual child succeeds after real PTY selection; corrupt the returned terminal
    # at the observer boundary to prove it never presents success or redrives.
    hook=out/"corrupt_collected_terminal.py"
    hook.write_text(f'''import sys
sys.path.insert(0,{str(ROOT/"ops")!r})
import local_paper_stop as c
from pathlib import Path
original=c.read_pipe
def cut(*args,**kw):
    output=original(*args,**kw)
    if not kw.get("opening"):
        Path({str(out/"child-before-bad-collection")!r}).write_bytes(output)
        return output[:-1]
    return output
c.read_pipe=cut
raise SystemExit(c.main())
''')
    with Console([str(hook),*arguments]) as c:
        c.until(rb"Choose pause or drain")
        c.write(b"drain\n")
        fresh=c.until(rb"Type drain ([a-f0-9]{12}) to confirm")
        c.write(b"drain "+fresh[1]+b"\n")
        bad=c.wait(2)
        assert b"outcome unknown" in bad and b"no automatic retry or rollback" in bad and b"Drain applied" not in bad
    marker=json.loads((out/"child-before-bad-collection").read_bytes())
    assert marker["terminalFrame"]==oracle["drain"]["terminalFrame"]
    print("PASS paste-ahead/TTY EOF and no-TTY refusal; after real Apply, corrupted collection stays unknown",flush=True)

    typed_hook=out/"wrong_typed_operator_evidence.py"
    typed_hook.write_text(f"""import json,sys
sys.path.insert(0,{str(ROOT/"ops")!r})
import local_paper_stop as c
from pathlib import Path
phase=sys.argv.pop(1)
read=c.read_pipe
send=c.request
def trace_send(*args):
    Path({str(out/"typed-command-prepared")!r}).write_text(phase)
    return send(*args)
def typed(*args,**kw):
    actual=read(*args,**kw)
    opening=kw.get('opening')
    if (phase=='opening') != bool(opening):
        return actual
    row=json.loads(actual)
    if opening:
        assert row['current']['workingOrder']['cancelPending'] is False
        row['current']['workingOrder']['cancelPending']=0
    else:
        assert row['terminal']['held']==0 and type(row['terminal']['held']) is int
        Path({str(out/"typed-terminal-before-mutation")!r}).write_bytes(actual)
        row['terminal']['held']=False
    return c.wire(row)
c.read_pipe=typed
c.request=trace_send
raise SystemExit(c.main())
""")
    with Console([str(typed_hook),"opening",*arguments]) as c:
        result=c.wait(2)
        assert b"Control not sent" in result and b"Choose pause or drain" not in result
        assert not (out/"typed-command-prepared").exists()
    with Console([str(typed_hook),"terminal",*arguments]) as c:
        c.until(rb"Choose pause or drain")
        c.write(b"drain\n")
        fresh=c.until(rb"Type drain ([a-f0-9]{12}) to confirm")
        c.write(b"drain "+fresh[1]+b"\n")
        result=c.wait(2)
        assert b"outcome unknown" in result and b"no automatic retry or rollback" in result and b"Drain applied" not in result
    assert (out/"typed-command-prepared").read_text()=="terminal"
    earlier=json.loads((out/"typed-terminal-before-mutation").read_bytes())
    assert earlier["terminalFrame"]==oracle["drain"]["terminalFrame"]
    assert earlier["actions"]==[snapshot(x) for x in oracle["drain"]["nativeActions"][2:]]
    # Cover integer/float aliases as well as false/zero at nested observation sites.
    for typed_bad in (0,0.0,True):
        assert not control.typed_equal({"v":[typed_bad]},{"v":[False]})
    print("PASS genuine PTY rejects numeric cancelPending before preview and boolean held after genuine command stays unknown",flush=True)


    pty_hook=out/"split_terminal.py"
    pty_hook.write_text(f"""import os,sys
sys.path.insert(0,{str(ROOT/"ops")!r})
from pathlib import Path
import local_paper_stop as c
phase=sys.argv.pop(1)
other=int(sys.argv.pop(1))
assert os.isatty(other) and os.isatty(0)
assert os.fstat(other).st_rdev != os.fstat(0).st_rdev
if phase=='opening':
    os.dup2(other,1)
    real_inputs=c.inputs
    def trace(*args):
        Path({str(out/"wrong-tty-inputs-called")!r}).write_bytes(b'opened')
        return real_inputs(*args)
    c.inputs=trace
else:
    real_choose=c.choose
    def change_terminal(*args):
        selected=real_choose(*args)
        os.dup2(other,1)
        Path({str(out/"tty-change-after-confirmation")!r}).write_text(selected)
        return selected
    c.choose=change_terminal
raise SystemExit(c.main())
""")
    other_master,other_slave=pty.openpty()
    try:
        os.set_inheritable(other_slave,True)
        with Console([str(pty_hook),"opening",str(other_slave),*arguments]) as c:
            result=c.wait(2)
            assert b"Control not sent" in result and b"Choose pause or drain" not in result
        assert not (out/"wrong-tty-inputs-called").exists()
        assert not select.select([other_master],[],[],.05)[0]  # No untrusted preview on the other device.
        with Console([str(pty_hook),"admission",str(other_slave),*arguments]) as c:
            c.until(rb"Choose pause or drain")
            c.write(b"drain\n")
            fresh=c.until(rb"Type drain ([a-f0-9]{12}) to confirm")
            c.write(b"drain "+fresh[1]+b"\n")
            result=c.wait(2)
            assert b"Control not sent" in result and b"outcome unknown" not in result
        assert (out/"tty-change-after-confirmation").read_text()=="drain"
        assert not select.select([other_master],[],[],.05)[0]
    finally:
        os.close(other_slave)
        os.close(other_master)
    print("PASS actual two-PTY split rejected before launch and changed output terminal refused again after exact confirmation",flush=True)

    # No test clock override; keep the exact protocol deadline and withhold EOF.
    tick=time.monotonic()
    with own() as child:
        r=control.read_pipe(child,tick+4,opening=True);v=json.loads(r)
        child.stdin.write(control.request(v["nonce"],"drain")+b"\n");child.stdin.flush()
        # A timely canonical prefix without physical EOF must never apply on expiry.
        result=child.wait(timeout=23)
        assert time.monotonic()-tick>=18
        assert result==1 and not child.stdout.read() and child.stderr.read()
        child.stdin.close()
    print("PASS physical 20-second deadline with no EOF at the real native boundary",flush=True)


if __name__=="__main__":
    main()
