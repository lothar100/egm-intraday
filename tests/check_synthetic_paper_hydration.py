"""Opt-in no-IP local direct native hydration witness; never part of the ordinary offline roster."""
import csv
import hashlib
import json
import os
from pathlib import Path
import select
import shutil
import signal
import stat
import subprocess
import sys
import time

REF = Path(__file__).resolve().parent / "paper-hydration"
MANIFEST = "cbbef91341a005e3d62ef82ac61c80ad7f47ab0af8d5ff6cb2aabc5ffbf18ca6"
RUN = "f994bc4d58240c151606fe5e32ba063a7e125655f4fa29747e51114065f153c6"
OLD = "095c3833dc85f1a760d535704b5e1ae489c97d0e97b0f1f01fa05ba37fc1418b"
NEW = "c8e30b6e6a4590e6633bb13eb26f4a3fa7fd8cfae5bec04e8c86f41ca83832a6"
HEAD = "fenced-paper-head.json"
LOCK = ".fenced-paper.lock"
BASE = ("enrollment.json",)
WRITER = ("prefix-quotes.jsonl", "prefix-actions.json")
SUFFIX = ("suffix-quotes.jsonl", "suffix-actions.json", "conflict-only.json")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def corpus():
    raw = (REF / "complete-roles.tsv").read_bytes()
    assert sha(raw) == MANIFEST
    layout = {}
    for pin, size, name in csv.reader(raw.decode().splitlines(), delimiter="\t"):
        data = (REF / name).read_bytes()
        assert name not in layout and sha(data) == pin and len(data) == int(size)
        layout[name] = data
    assert len(layout) == 30
    assert layout["input/enrollment.json"] and sha(layout["input/enrollment.json"]) == RUN
    return layout


def lf(obj):
    return (json.dumps(obj, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def read_one(raw):
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1
    return json.loads(raw)


def read_owned_pid(pid):
    s = Path(f"/proc/{pid}/stat").read_text()
    n = s.index(")")
    row = s[n+2:].split()
    return {"pid": int(s.split(" ", 1)[0]), "kernelState":row[0], "startTicks": int(row[19])}


def main():
    dotnet, authority, out = [Path(x).resolve() for x in sys.argv[1:]]
    assert authority.name == "PaperHydrationAuthority.dll" and dotnet.name == "dotnet"
    layout = corpus()
    out.mkdir(mode=0o700)
    os.umask(0o077)
    expected5 = layout["oracle/committed-r5.json"]
    expected8 = layout["oracle/committed-r8.json"]
    assert sha(expected5)==OLD and sha(expected8)==NEW
    known = read_one(layout["oracle/edge-oracle.json"])

    def artifact(name, result, stdout, stderr):
        (out/(name+".status")).write_text(f"{result}\n")
        (out/(name+".stdout")).write_bytes(stdout)
        (out/(name+".stderr")).write_bytes(stderr)

    def prepare(label, roles, folder="input"):
        p = out/label
        p.mkdir(mode=0o700)
        for n in roles:
            (p/n).write_bytes(layout[f"{folder}/{n}"])
        return p

    def makestore(label):
        p=out/label
        p.mkdir(mode=0o700)
        s=p/"hydration-book"
        s.mkdir(mode=0o700)
        return s

    def args(*cmd):
        return [str(dotnet),str(authority),*map(str,cmd)]

    def run(name,*cmd,cwd=out,expect=0):
        child=subprocess.Popen(args(*cmd),cwd=cwd,text=False,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            identity=read_owned_pid(child.pid)
            stdout,stderr=child.communicate(timeout=10)
        finally:
            if child.poll() is None:
                child.kill(); child.wait(timeout=5)
        artifact(name,child.returncode,stdout,stderr)
        (out/(name+".owned-pid.json")).write_bytes(lf({**identity,"physicalExit":child.returncode,"dualEOF":True}))
        assert child.returncode==expect,(name,child.returncode,stderr)
        if expect==0:
            assert stderr==b"",(name,stderr)
            return read_one(stdout),identity
        assert stdout==b"",(name,stdout)
        return stderr,identity

    def record_body(s,expect):
        assert sorted(p.name for p in s.iterdir())==[LOCK,HEAD]
        final=s/HEAD
        st=final.lstat()
        assert stat.S_ISREG(st.st_mode) and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600
        assert final.read_bytes()==expect
        lock=s/LOCK
        st2=lock.lstat()
        assert stat.S_ISREG(st2.st_mode) and st2.st_nlink==1 and stat.S_IMODE(st2.st_mode)==0o600 and st2.st_size==0
        return (st.st_dev,st.st_ino),(st2.st_dev,st2.st_ino)

    refroot=prepare("reference-ingress",BASE+WRITER)
    refstate=makestore("reference")
    reference,_=run("reference","initial",refroot,refstate,cwd=refroot)
    assert reference["headSha256"]==OLD and reference["nativeApply"]==5 and reference["gates"]==known["prefix"]
    assert [[x[0],x[1],x[5],x[6],x[7]] for x in reference["native"]]==known["oldOrdersPhases"]
    assert reference["state"]["entryControl"]=="paused"
    record_body(refstate,expected5)
    (out/"reference-committed-r5.json").write_bytes((refstate/HEAD).read_bytes())

    # A different actual worker computes, syncs and atomically publishes its
    # complete state. It pauses itself at the authenticated test-only boundary
    # before stdout, not at an inferred sleep or while it is halfway writing.
    wroot=prepare("writer-ingress",BASE+WRITER)
    wstate=makestore("writer")
    worker=subprocess.Popen(args("stop-after-commit",wroot,wstate),cwd=wroot,
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        deadline=time.monotonic()+8
        stopped=None
        while time.monotonic()<deadline:
            result=os.waitpid(worker.pid,os.WNOHANG|os.WUNTRACED)
            if result[0]:
                assert result[0]==worker.pid and os.WIFSTOPPED(result[1]) and os.WSTOPSIG(result[1])==signal.SIGSTOP, result
                stopped=read_owned_pid(worker.pid)
                break
            time.sleep(0.01)
        assert stopped is not None and stopped["kernelState"] in ("T","t")
        ready,_,_ =select.select([worker.stderr],[],[],max(0,deadline-time.monotonic()))
        assert ready
        marker=worker.stderr.readline(1024)
        assert read_one(marker)=={"kind":"committedBeforeAck","value":{"headSha256":OLD,"nativeApply":5}}
        assert not select.select([worker.stdout],[],[],0)[0]
        pre_head, pre_lock=record_body(wstate,expected5)
        worker.kill()
        wout, werr=worker.communicate(timeout=5)
        artifact("worker-stopped",worker.returncode,wout,marker+werr)
        assert worker.returncode==-signal.SIGKILL and wout==werr==b""
        assert record_body(wstate,expected5)==(pre_head,pre_lock)
    finally:
        if worker.poll() is None:
            worker.kill();worker.wait(timeout=5)
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    (out/"owned-process-loss.json").write_bytes(lf({"owner":stopped,"boot":boot,
        "afterCommitBeforeAck":True,"stopSignal":int(signal.SIGSTOP),"exitSignal":int(signal.SIGKILL),
        "actualExit":worker.returncode,"publicAcknowledgement":False,"stdoutEOF":True,"stderrEOF":True,"headSha256":OLD}))
    (out/"worker-committed-r5.json").write_bytes((wstate/HEAD).read_bytes())

    # Remove exact staging copies owned by the supervisor before start. The
    # fresh process sees only one independent root and does not inherit a
    # pipe or file descriptor from the writer.
    for path in (wroot,refroot):
        for basename in BASE+WRITER:
            (path/basename).unlink()
        path.rmdir()
    rroot=prepare("restarted-ingress",BASE+SUFFIX)
    assert {x.name for x in rroot.iterdir()}==set(BASE+SUFFIX)
    h,id0=run("historical-only","inspect",wstate,RUN,OLD,cwd=rroot)
    assert id0["pid"]!=stopped["pid"] and h["historicalApply"]==0 and h["current"] is False
    assert h["index"]==5 and h["state"]==reference["state"]
    assert h["fills"]==read_one(expected5)["fills"]

    comparator=prepare("gate-ingress",tuple(x.split("/",1)[-1] for x in layout if x.startswith("controls/")),folder="controls")
    clamp=read_one(layout["oracle/gate-comparison-expected.json"])["rows"]
    for name,decision,gate,native_count in clamp:
        report,_=run("gate-"+name,"gate",comparator,wstate,RUN,OLD,name,cwd=comparator)
        assert report["market"]==name and report["nativeApply"]==native_count and report["actualGate"]==gate
        assert report["unchangedHeadSha256"]==OLD
        assert report["native"]==([known["nativeAfterRestore"][0][:-1]] if decision=="duplicate" else [])
        assert record_body(wstate,expected5)==(pre_head,pre_lock)
    stderr,_=run("valid-native-conflict","conflict",rroot,wstate,RUN,OLD,cwd=rroot,expect=1)
    v=read_one(stderr)
    assert v["kind"]=="nativeConflict" and v["value"]=={"historicalApply":0,"nativeApply":1,
        "native":[known["conflictNative"][0][:-1]],"actualFills":2,"headSha256":OLD}
    assert record_body(wstate,expected5)==(pre_head,pre_lock)

    resumed,pid=run("restored-authority","resume",rroot,wstate,RUN,OLD,cwd=rroot)
    assert pid["pid"]!=stopped["pid"] and resumed["historicalApply"]==0 and resumed["continuedNativeApply"]==3
    assert resumed["historicalAtLoad"]==reference["state"]
    assert [resumed["historicalAtLoad"][k] for k in ("held","reserved","workingOrder","cancelPending","fillCount","entryControl")] == known["frameAfterLoad"][1:-1]
    assert resumed["originalFills"]==read_one(expected5)["fills"]
    assert resumed["gates"]==known["suffix"] and resumed["native"]==[x[:-1] for x in known["nativeAfterRestore"]]
    assert resumed["headSha256"]==NEW and resumed["operationalPermission"] is False
    assert resumed["state"]["held"]==3 and resumed["state"]["reserved"]==0 and resumed["state"]["workingOrder"] is None
    post_head,post_lock=record_body(wstate,expected8)
    assert pre_head!=post_head and pre_lock==post_lock
    (out/"restarted-committed-r8.json").write_bytes((wstate/HEAD).read_bytes())
    (out/"store-inodes.json").write_bytes(lf({"beforeHead":pre_head,"afterHead":post_head,"stableLock":post_lock}))
    h2,_=run("terminal-historical","inspect",wstate,RUN,NEW,cwd=rroot)
    assert h2["index"]==8 and h2["state"]==resumed["state"] and h2["fills"]==h["fills"] and h2["current"] is False
    wrong_roles=(
        ("wrong-old-after-r8",("resume",rroot,wstate,RUN,OLD)),
        ("wrong-run",("resume",rroot,wstate,"0"*64,NEW)),
        ("missing-store",("resume",rroot,makestore("empty"),RUN,OLD)),
        ("wrong-new-before-r8",("resume",rroot,refstate,RUN,NEW)),
    )
    for name,route in wrong_roles:
        stderr,_=run(name,*route,cwd=rroot,expect=1)
        assert stderr==b"Synthetic paper hydration declined; no verified current authority.\n"

    fault_names=sorted(x.split("/",1)[-1] for x in layout if x.startswith("faults/"))
    froot=prepare("closed-faults",fault_names,folder="faults")
    rejected,_=run("closed-codec-negatives","closed-codec-negatives",froot,cwd=rroot)
    assert rejected=={"kind":"paperHydrationClosedCodecDiagnostics","declined":fault_names,
        "nativeApply":0,"nativeControl":0,"storageWrites":0}
    for idx,name in enumerate(fault_names):
        stage=makestore(f"outer-refusal-{idx:02d}")
        (stage/LOCK).write_bytes(b"")
        bad=layout["faults/"+name]
        (stage/HEAD).write_bytes(bad)
        stderr,_=run(f"outer-refusal-{idx:02d}","resume",rroot,stage,RUN,OLD,cwd=rroot,expect=1)
        assert stderr==b"Synthetic paper hydration declined; no verified current authority.\n"
        assert (stage/HEAD).read_bytes()==bad
    assert record_body(wstate,expected8)==(post_head,post_lock)
    (out/"summary.json").write_bytes(lf({"schemaVersion":1,"syntheticOnly":True,"headCap":4096,
        "sealedEnrollmentSha256":RUN,"initialCommittedSha256":OLD,"finalCommittedSha256":NEW,
        "firstWriterApply":5,"physicalChildLoss":True,"actualOldPrefixAvailable":False,"historicalApply":0,
        "actualContinuationApply":3,"duplicateIndices":[5,1],"actualRetainedFillIds":["F1","F2"],
        "actualRecordedConfirmation":"A1","postConfirmation":{"held":3,"reserved":0,"working":None,"entryControl":"paused"},
        "offeredBeforeQuote":0,"offeredWhileStale":0,"disposableReadyApply":1,"actualConflictingApply":1,
        "parserNegatives":13,"outerNegatives":17,"actualNetworkObserved":False,"operationalPermission":False}))
    print("Synthetic hydration: same-run actual process stop/reap after atomic r5, old ingress absent, zero historical Apply; retained F1/F2, duplicate F2/C0, actual A1, 3 held / 0 reserved, 3 matched gate controls, 13 semantic / 17 outer refusals.")


if __name__ == "__main__":
    main()
