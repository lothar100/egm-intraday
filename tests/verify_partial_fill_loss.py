#!/usr/bin/env python3
"""Test-only producer Flush stop, real loss, independent captured F2, fresh locked reconciliation."""
import base64
import copy
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import signal
import struct
import subprocess
import sys
import tempfile
import time

root = Path.cwd()
replay = Path(sys.argv[1]).resolve()
reports = Path(sys.argv[2]).resolve()
test_project = root / "tests/hosts/PartialFillLossHost/PartialFillLossHost.csproj"
build_members = ("Egm.Replay.dll", "Egm.Replay.deps.json", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll")
tape_pins = {
    "synthetic-quotes.jsonl": "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e",
    "synthetic-risk-scenario.json": "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee",
    "synthetic-risk-policy.json": "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057",
}
r4_pin = "cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e"
epoch = "partial-fill-loss-fixture"
assert signal.SIGSTOP == 19 and signal.SIGKILL == 9  # Current Linux test ABI.

def sha(raw):
    return sha256(raw).hexdigest()

def wire(doc):
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=True).encode() + b"\n"

def run(argv, **opts):
    return subprocess.run(argv, check=False, capture_output=True, timeout=25, **opts)

def require_run(argv, **opts):
    r = run(argv, **opts)
    assert r.returncode == 0 and not r.stderr, (r.returncode, r.stdout, r.stderr)
    return r.stdout

def persist(path, raw):
    with path.open("xb") as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    assert path.read_bytes() == raw
    return sha(raw)

def evidence_dir(base, name):
    p = base / name
    p.mkdir(mode=0o700)
    return p

def frame(raw):
    return struct.pack(">I", len(raw)) + raw

def decode_frames(wire_bytes):
    frames = []
    cursor = 0
    while cursor < len(wire_bytes):
        if cursor + 4 > len(wire_bytes):
            raise ValueError("trailing partial frame header")
        n, = struct.unpack_from(">I", wire_bytes, cursor)
        cursor += 4
        if not 1 <= n <= 2048 or cursor + n > len(wire_bytes):
            raise ValueError("invalid or trailing partial frame")
        frames.append(wire_bytes[cursor:cursor+n])
        cursor += n
    return frames

def stopped_pipe(p, timeout=12):
    """Observe real stopped state for this child and retain every queued stdout/stderr byte."""
    files = {p.stdout.fileno(): bytearray(), p.stderr.fileno(): bytearray()}
    active = set(files)
    for fd in active:
        os.set_blocking(fd, False)
    deadline = time.monotonic()+timeout
    def drain(fd):
        while True:
            try:
                data = os.read(fd, 4096)
            except BlockingIOError:
                return
            if not data:
                active.discard(fd)
                return
            files[fd] += data
            if len(files[fd]) > 16384:
                raise ValueError("excess child output")
    while time.monotonic() < deadline:
        pid, status = os.waitpid(p.pid, os.WUNTRACED | os.WNOHANG)
        if pid:
            assert pid == p.pid
            if not os.WIFSTOPPED(status):
                p.returncode = os.waitstatus_to_exitcode(status)
                raise ValueError("HOLD: early child exit before test Flush stop")
            if os.WSTOPSIG(status) != signal.SIGSTOP:
                raise ValueError("HOLD: unexpected stop signal")
            for fd in list(active):
                drain(fd)
            return tuple(bytes(files[f.fileno()]) for f in (p.stdout,p.stderr)), os.WSTOPSIG(status)
        ready, _, _ = select.select(list(active), [], [], .02)
        for fd in ready:
            drain(fd)
    raise ValueError("HOLD: timeout before actual child Flush stop")

def cleanup(p):
    if p.returncode is None and p.poll() is None:
        p.kill()
    p.communicate(timeout=4)

def validate_capture(raw, err):
    frames = decode_frames(raw)
    if len(frames)!=2:
        raise ValueError("HOLD: expected exactly r4 and r5, no absent/trailing frame")
    q1, q2 = [json.loads(r) for r in frames]
    old, new = [q["snapshot"] for q in (q1,q2)]
    if (old["revision"],new["revision"]) != (4,5):
        raise ValueError("HOLD: wrong Flush stop ordinal")
    assert q1["snapshotSha256"] == sha(wire(old).rstrip(b"\n"))
    assert q2["snapshotSha256"] == sha(wire(new).rstrip(b"\n"))
    assert old["runId"]==new["runId"] and old["epoch"]==new["epoch"]==epoch
    for p,wanted in ((old,(2,2,"C2","requestCancel",4)),(new,(3,1,"F2","fill",7))):
        s=p["state"]; a=s["lastAction"]
        assert not s["complete"] and s["quoteSha256"]==tape_pins["synthetic-quotes.jsonl"]
        assert s["scenarioSha256"]==tape_pins["synthetic-risk-scenario.json"]
        assert (s["heldUnits"],s["contingentBuyUnits"],a["id"],a["type"],a["line"])==wanted
        assert s["potentialUnits"]==4 and s["maxPotentialUnits"]==4 and s["workingOrderId"]=="B"
        assert a["outcome"]=="accepted" and a["reason"] is None
    if err != f"test-r5-synchronous-flush-gate:{sha(frames[1])}\n".encode():
        raise ValueError("HOLD: absent or changed host gate attestation")
    return frames

with tempfile.TemporaryDirectory() as wd:
    work=Path(wd).resolve()
    release=evidence_dir(work,"captured-release")
    fixtures=evidence_dir(work,"captured-fixture")
    engine=evidence_dir(work,"durable-engine")
    observer=evidence_dir(work,"independent-observer")
    build=evidence_dir(work,"host-build")
    for k, want in tape_pins.items():
        raw=(root/"fixtures"/k).read_bytes()
        assert sha(raw)==want
        p=fixtures/k
        p.write_bytes(raw)
        p.chmod(0o400)
    actual_release={}
    for name in build_members:
        raw=(replay.parent/name).read_bytes()
        (release/name).write_bytes(raw)
        (release/name).chmod(0o400)
        actual_release[name]=sha(raw)
    index_path=work/"independent-build-index.json"
    index_pin=persist(index_path,wire({"schemaVersion":1,"files":actual_release}))
    config=work/"NuGet.Config"
    config.write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>",encoding="utf-8")
    compilation=subprocess.run(["dotnet","build",test_project,"-c","Release","--artifacts-path",build,
                                "--configfile",config,"--warnaserror","-p:UseSharedCompilation=false",
                                f"-p:SnapshotReleaseDirectory={release}"],capture_output=True,check=False,timeout=70,
                               env={**os.environ,"DOTNET_NOLOGO":"1","DOTNET_GENERATE_ASPNET_CERTIFICATE":"false",
                                    "DOTNET_CLI_TELEMETRY_OPTOUT":"1",
                                    "DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE":"1"})
    assert compilation.returncode==0 and not compilation.stderr, (compilation.stdout,compilation.stderr)
    host=build/"bin/PartialFillLossHost/release/PartialFillLossHost.dll"
    assert sha((host.parent/"Egm.Snapshot.dll").read_bytes())==actual_release["Egm.Snapshot.dll"]
    assert host.is_file()
    fill_source=json.loads((fixtures/"synthetic-risk-scenario.json").read_bytes())["actions"][4]
    assert fill_source=={"line":7,"type":"fill","id":"F2","orderId":"B","units":1}
    r4=engine/"checkpoint-r4.json"
    args=(fixtures/"synthetic-quotes.jsonl","--scenario",fixtures/"synthetic-risk-scenario.json",
          "--policy",fixtures/"synthetic-risk-policy.json")
    expected_r4=require_run(["dotnet",release/"Egm.Replay.dll","engine-checkpoint",*args,"--after-actions","4","--max-quote-age-ms","250"],cwd=work)
    assert persist(r4,expected_r4)==r4_pin
    r4.chmod(0o400)
    shared_args=[str(x) for x in (release,index_path,index_pin,fixtures,r4,r4_pin)]

    gate=["dotnet",host,"gate",*shared_args,str(signal.SIGSTOP)]
    # Only the gate holds the stdout write end; the supervisor captures from the real OS read end.
    with subprocess.Popen(gate,cwd=work,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          start_new_session=True) as p:
        try:
            (stdout,stderr), sig = stopped_pipe(p)
            assert sig == signal.SIGSTOP
            old,f5=validate_capture(stdout,stderr)
            witness={
                "schemaVersion":1,"kind":"syntheticUncheckpointedFillWitness",
                "scope":{"gateId":"test-stream-flush-sigstop-v1","checkpointSha256":r4_pin,
                         "buildIndexSha256":index_pin,"quoteSha256":tape_pins["synthetic-quotes.jsonl"],
                         "scenarioSha256":tape_pins["synthetic-risk-scenario.json"],
                         "policySha256":tape_pins["synthetic-risk-policy.json"]},
                "restoredR4Frame":base64.b64encode(old).decode("ascii"),
                "observedR5Frame":base64.b64encode(f5).decode("ascii"),
            }
            witness_path=observer/"capture-before-kill.json"
            witness_raw=wire(witness)
            witness_pin=persist(witness_path,witness_raw)  # Confirm durable observer bytes BEFORE kill.
            assert p.poll() is None and r4.read_bytes()==expected_r4 and list(engine.iterdir())==[r4]
            assert not list(observer.glob("loss-after-kill.json"))
            p.kill()
            os.set_blocking(p.stdout.fileno(),True)
            os.set_blocking(p.stderr.fileno(),True)
            remainder, diagnostics=p.communicate(timeout=10)
            assert p.returncode == -signal.SIGKILL and remainder==diagnostics==b""
        finally:
            if p.returncode is None:
                cleanup(p)
    assert witness_path.read_bytes()==witness_raw and list(engine.iterdir())==[r4] and r4.read_bytes()==expected_r4
    loss={
        "schemaVersion":1,"kind":"syntheticFlushGateProcessLoss","witnessSha256":witness_pin,
        "stoppedAfterRevision":5,"stopSignal":int(sig),"exitSignal":-p.returncode,
        "sameChildStoppedAndReaped":True,"framedObservationCount":2,"noTrailingBytes":True,
        "checkpointWasByteIdentical":True,
    }
    loss_path=observer/"loss-after-kill.json"
    loss_pin=persist(loss_path,wire(loss))

    # Independently exercise supervisor refusal on bad child output/ordinal with real stops,
    # rather than trusting those conditions solely because a good verifier says so.
    stub_script=("import sys,base64,os,signal; "
                 "sys.stdout.buffer.write(base64.b64decode(sys.argv[1])); sys.stdout.flush(); "
                 "sys.stderr.write(sys.argv[2]); sys.stderr.flush(); os.kill(os.getpid(),signal.SIGSTOP)")
    for bad_wire, expected_error in ((frame(old),"exactly r4 and r5"),
                                     (frame(old)+frame(old),"wrong Flush stop ordinal"),
                                     (frame(old)+frame(f5)+frame(f5),"exactly r4 and r5"),
                                     (frame(old)+frame(f5)+b"\x00","partial frame header")):
        with subprocess.Popen([sys.executable,"-c",stub_script,base64.b64encode(bad_wire).decode("ascii"),
                               stderr.decode()],stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=work) as stub:
            try:
                (out,err),stop=stopped_pipe(stub)
                assert stop==signal.SIGSTOP
                try:
                    validate_capture(out,err)
                except ValueError as exc:
                    assert expected_error in str(exc), exc
                else:
                    raise AssertionError("Malformed captured child was accepted")
            finally:
                cleanup(stub)
    early=run([sys.executable,"-c","raise SystemExit(17)"])
    assert early.returncode==17
    with subprocess.Popen([sys.executable,"-c","raise SystemExit(17)"],
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=work) as stub:
        try:
            stopped_pipe(stub)
        except ValueError as error:
            assert "early child exit" in str(error)
        else:
            raise AssertionError("early exit must not be treated as stop")
    with subprocess.Popen([sys.executable,"-c","import time; time.sleep(30)"],
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=work) as stub:
        try:
            stopped_pipe(stub, timeout=.15)
        except ValueError as error:
            assert "timeout before actual child Flush stop" in str(error)
        else:
            raise AssertionError("live child without a stop must not qualify")
        finally:
            cleanup(stub)

    def reconcile(w=witness_path,wp=witness_pin,d=loss_path,dp=loss_pin, *, override=None):
        more=shared_args if override is None else override
        return run(["dotnet",host,"reconcile",*more,epoch,w,wp,d,dp],cwd=work)

    def locked(result, expected_status):
        assert result.returncode==0 and not result.stderr,(result.returncode,result.stdout,result.stderr)
        o=json.loads(result.stdout)
        assert o["kind"]=="syntheticPartialFillLossEvidence" and o["syntheticOnly"]
        assert o["checkpointSha256"]==r4_pin and o["witnessStatus"]==expected_status
        assert o["current"] is None and o["recoveryLock"] and not o["entryAuthorized"]
        assert not any(o[k] for k in ("serviceOrBrokerAuthorityVerified","cancellationAcknowledgmentVerified",
                                      "newlyCommittedEngineCheckpoint","nativeAdvancesBeyondDurablePrefix"))
        assert o["historicalDurableCheckpoint"]["revision"]==4
        assert o["historicalDurableCheckpoint"]["lastAction"]["type"]=="requestCancel"
        assert (o["historicalDurableCheckpoint"]["heldUnits"],o["historicalDurableCheckpoint"]["reservedBuyUnits"])==(2,2)
        return o

    correct=locked(reconcile(),"exactObservedUncheckpointedFill")
    assert correct["verifiedHistoricalProcessLoss"]
    seen=correct["historicalObservedUncheckpointedFill"]
    assert (seen["revision"],seen["heldUnits"],seen["reservedBuyUnits"],seen["workingOrderId"])==(5,3,1,"B")
    assert seen["lastAction"]["id"]=="F2" and seen["lastAction"]["line"]==7
    assert "cancelPending" not in seen
    assert reconcile().stdout==wire(correct) # fresh process, same exact fields and no source/clock rerating.
    for args,status in (({"w":"-"},"witnessMissing"),({"d":"-"},"witnessMissing"),
                        ({"w":observer/"missing.json"},"witnessMissing"),
                        ({"wp":"0"*64},"independentWitnessOrLossPinMismatch"),
                        ({"dp":"0"*64},"independentWitnessOrLossPinMismatch")):
        u=locked(reconcile(**args),status)
        assert u["historicalObservedUncheckpointedFill"] is None and not u["verifiedHistoricalProcessLoss"]

    def repin(case, changed_w, changed_d=None):
        w=observer/f"w-{case}.json"; wp=persist(w,wire(changed_w))
        d=observer/f"d-{case}.json"; modified={**loss,"witnessSha256":wp,**(changed_d or {})}
        return reconcile(w,wp,d,persist(d,wire(modified)))
    for k,v in (("stoppedAfterRevision",6),("stopSignal",18),("noTrailingBytes",False),("framedObservationCount",3)):
        lock=locked(repin(k,witness,{k:v}),"witnessOrLossProvenanceRejected")
        assert lock["historicalObservedUncheckpointedFill"] is None
    stale={**witness,"observedR5Frame":witness["restoredR4Frame"]}
    lock=locked(repin("stale",stale),"wrongOrStaleSuccessor")
    assert lock["historicalObservedUncheckpointedFill"] is None
    wrong=copy.deepcopy(witness)
    wrong["scope"]["quoteSha256"]="0"*64
    lock=locked(repin("other-scope",wrong),"witnessOrLossProvenanceRejected")
    assert lock["historicalObservedUncheckpointedFill"] is None
    wrong=copy.deepcopy(witness)
    frame_doc=json.loads(f5)
    frame_doc["snapshot"]["epoch"]="plausible-other-epoch"
    frame_doc["snapshotSha256"]=sha(wire(frame_doc["snapshot"]).rstrip(b"\n"))
    wrong["observedR5Frame"]=base64.b64encode(wire(frame_doc).rstrip(b"\n")).decode("ascii")
    lock=locked(repin("wrong-epoch",wrong),"wrongOrStaleSuccessor")
    assert lock["historicalObservedUncheckpointedFill"] is None
    corrupt_index=shared_args.copy()
    corrupt_index[2]="0"*64
    for override in (corrupt_index,[*shared_args[:-1],"0"*64]):
        r=reconcile(override=override)
        assert r.returncode==1 and not r.stdout and b"test host refused" in r.stderr,(r.returncode,r.stdout,r.stderr)
    bad_release=evidence_dir(work,"altered-release")
    for name in build_members:
        raw=(release/name).read_bytes()
        (bad_release/name).write_bytes(raw + (b"x" if name=="Egm.Snapshot.dll" else b""))
    tampered_deps=reconcile(override=[str(bad_release),*shared_args[1:]])
    assert tampered_deps.returncode==1 and not tampered_deps.stdout and b"Release member did not verify" in tampered_deps.stderr
    for name,value in actual_release.items():
        assert sha((release/name).read_bytes())==value
    for name,value in tape_pins.items():
        assert sha((fixtures/name).read_bytes())==value
    assert list(engine.iterdir())==[r4] and r4.read_bytes()==expected_r4
    reports.joinpath("synthetic-partial-fill-loss.json").write_bytes(wire(correct))

print("PASS: isolated real engine child stopped in synchronous r5 Flush and reaped, independent durable F2, "
      "r4 immutable, no trailing frames/advance or synthetic clearance.")
