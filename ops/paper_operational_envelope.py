"""A finite Linux paper-child supervisor, not a hosting or uptime test."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import selectors
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from paper_evaluation_queue import directory
from portable_paper_checkpoint import BUILD, BUILD_LIMIT, MEMBERS, FINAL_RISK, RUN, sha, pin, strict_json

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = "synthetic-paper-operational-envelope-v1"
ORIGIN = "incremental-fixture-epoch"
RESTORED = "operational-envelope-restored"
STAGES = ("uninterrupted", "checkpoint", "resumed")
RESULT = "receipt.json"
BASE_MEMBERS = ("plan.json", "input-inventory.json", "semantic.json", "measurements.json")
PLAN_CAP, META_CAP = 4096, 64 << 10
DIAG = f"Snapshot pipe completed at revision 12; risk SHA-256 {FINAL_RISK}.\n".encode("ascii")
ORACLES = (
    (8163, "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae", DIAG),
    (299, MEMBERS[-1][3], b""),
    (5742, "8b7e72a3bf7206c03bad8e2ad0fa74424e781afcfeb7b71742672f7dd24c5e5f", DIAG),
)
ENV = dict(TZ="UTC", LANG="C", LC_ALL="C", DOTNET_EnableDiagnostics="0",
           DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1", DOTNET_MULTILEVEL_LOOKUP="0")
SUPERVISOR_STOPS = ("wallDeadline", "stdoutByteLimit", "stderrByteLimit", "combinedByteLimit", "interrupted")
OTHER_STOPS = ("nativeChildNonzero", "semanticMismatch", "retainedPayloadLimit", "stagedPayloadLimit", "childLaunchFailed")


def require(predicate, reason="Invalid or unavailable finite rehearsal evidence."):
    if not predicate:
        raise ValueError(reason)


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def wire(value):
    return compact(value) + b"\n"


def absolute(p):
    return p if p.is_absolute() else Path.cwd() / p


def fields(obj, names):
    return type(obj) is dict and set(obj) == set(names.split())


def integer(n, low, high):
    return type(n) is int and low <= n <= high


def read_at(parent, name, limit, *, empty=False, executable=False):
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        start = os.fstat(stream.fileno())
        require(stat.S_ISREG(start.st_mode) and start.st_nlink == 1 and
                (not executable or start.st_mode & 0o111) and (0 if empty else 1) <= start.st_size <= limit)
        raw = stream.read(limit + 1)
        finish = os.fstat(stream.fileno())
        require(len(raw) == start.st_size and
                (start.st_size,start.st_mtime_ns,start.st_ctime_ns,start.st_nlink) ==
                (finish.st_size,finish.st_mtime_ns,finish.st_ctime_ns,finish.st_nlink))
    return raw


def capture(path, limit, *, executable=False):
    with directory(absolute(path).parent) as parent:
        return read_at(parent, path.name, limit, executable=executable)


def check_plan(raw):
    doc = strict_json(raw)
    require(fields(doc, "schemaVersion protocol purpose trials childWallMs stdoutBytes stderrBytes combinedStreamBytes "
                       "stagedPayloadBytes retainedPayloadBytes trustedRuntimeHostSha256"))
    require(type(doc["schemaVersion"]) is int and doc["schemaVersion"] == 1 and doc["protocol"] == PROTOCOL and
            doc["purpose"] == "syntheticTestOnly" and
            integer(doc["trials"], 1, 2) and integer(doc["childWallMs"], 1, 60_000) and
            integer(doc["stdoutBytes"], 0, 32 << 10) and integer(doc["stderrBytes"], 0, 8 << 10) and
            integer(doc["combinedStreamBytes"], 0, 40 << 10) and integer(doc["stagedPayloadBytes"], 0, 24 << 20) and
            integer(doc["retainedPayloadBytes"], 0, 240 << 10) and pin(doc["trustedRuntimeHostSha256"], 64))
    return doc


def release_pin(inventory):
    manifest = "".join(f"{inventory[name]['sha256']}  {name}\n" for name in BUILD).encode("ascii")
    return sha(manifest)


def payloads(release, expected):
    require(pin(expected, 64), "Supply a previously retained Release pin.")
    with directory(absolute(release)) as parent:
        blobs = {n: read_at(parent, n, BUILD_LIMIT) for n in BUILD}
    with directory(ROOT / "fixtures") as fixtures:
        for _, name, size, digest in MEMBERS[:-1]:
            raw = read_at(fixtures, name, size)
            require(len(raw) == size and sha(raw) == digest, "Wrong frozen native fixture.")
            blobs[name] = raw
    inventory = {name: dict(byteCount=len(raw), sha256=sha(raw)) for name,raw in blobs.items()}
    require(release_pin(inventory) == expected, "Pinned tested Release does not match.")
    return blobs, inventory


@contextmanager
def observed_signals():
    seen = None

    def mark(sig, _):
        nonlocal seen
        if seen is None:
            seen = sig

    saved = {sig: signal.signal(sig, mark) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield lambda: seen
    finally:
        for sig,handler in saved.items():
            signal.signal(sig, handler)


@dataclass(frozen=True)
class ChildResult:
    stdout: bytes
    stderr: bytes
    stop: str | None
    signal: int | None
    sentinel: bool
    exit_code: int
    wall_ns: int
    supervisor_ns: int
    user_us: int
    system_us: int
    rss_kib: int


def wait4(pid, flags):
    while True:
        try:
            return os.wait4(pid, flags)
        except InterruptedError:
            continue


class LaunchFailed(OSError):
    pass


def measure_child(args, cwd, environment, limits, stopped, *, before_exec=None):
    """Own only this child PID. Do not call Popen.poll/wait/communicate."""
    start = time.monotonic_ns()
    deadline = start + limits["childWallMs"] * 1_000_000
    out = {"stdout": bytearray(), "stderr": bytearray()}
    limits_by_name = {"stdout": limits["stdoutBytes"], "stderr": limits["stderrBytes"]}
    stop = request_signal = None
    sentinel = False
    reaped = None
    reaped_at = None
    try:
        child = subprocess.Popen(args, cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                                 close_fds=True, bufsize=0, preexec_fn=before_exec)
    except OSError as exc:
        raise LaunchFailed() from exc

    def check_clock():
        nonlocal stop,request_signal
        if stop is None:
            request_signal = stopped()
            if request_signal is not None:
                stop = "interrupted"
            elif time.monotonic_ns() >= deadline:
                stop = "wallDeadline"

    try:
        with selectors.DefaultSelector() as selector:
            for rank,(name,stream) in enumerate((("stdout",child.stdout),("stderr",child.stderr))):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, (rank,name))
            while True:
                check_clock()
                if stop is not None:
                    break
                if reaped is None:
                    observation = wait4(child.pid, os.WNOHANG)
                    if observation[0]:
                        reaped = observation
                        reaped_at = time.monotonic_ns()
                        child.returncode = os.waitstatus_to_exitcode(reaped[1])
                if reaped is not None and not selector.get_map():
                    check_clock()
                    break
                timeout = max(0, min(0.02, (deadline - time.monotonic_ns()) / 1e9))
                # Equal-ready streams each get one bounded read before the
                # next poll, with stdout as a fixed simultaneous-stop order.
                for key,_ in sorted(selector.select(timeout), key=lambda item: item[0].data[0]):
                    check_clock()
                    if stop is not None:
                        break
                    _,name = key.data
                    individual = limits_by_name[name] - len(out[name])
                    combined = limits["combinedStreamBytes"] - sum(map(len,out.values()))
                    allowed = min(individual, combined)
                    try:
                        chunk = os.read(key.fd, min(8192, allowed + 1))
                    except BlockingIOError:
                        continue
                    if not chunk:
                        selector.unregister(key.fileobj)
                    else:
                        out[name].extend(chunk[:allowed])
                        if len(chunk) > allowed:
                            sentinel = True
                            stop = name + "ByteLimit" if individual <= combined else "combinedByteLimit"
                    check_clock()
                    if stop is not None:
                        break
    finally:
        if reaped is None:
            # Even if already exited, an unreaped PID cannot be reused.
            try:
                os.kill(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            reaped = wait4(child.pid, 0)
            reaped_at = time.monotonic_ns()
            child.returncode = os.waitstatus_to_exitcode(reaped[1])
        child.stdout.close()
        child.stderr.close()

    usage = reaped[2]
    return ChildResult(bytes(out["stdout"]), bytes(out["stderr"]), stop, request_signal, sentinel,
                       child.returncode, reaped_at - start, time.monotonic_ns() - start, round(usage.ru_utime * 1_000_000),
                       round(usage.ru_stime * 1_000_000), usage.ru_maxrss)


def frames(raw, first, last, epoch):
    decoded = []
    i = 0
    while i < len(raw):
        require(len(raw)-i >= 4 and len(decoded) <= last-first)
        n = struct.unpack_from(">I",raw,i)[0]
        i += 4
        require(1 <= n <= 2048 and i+n <= len(raw))
        payload = raw[i:i+n]
        frame = strict_json(payload)
        require(fields(frame,"snapshot snapshotSha256") and compact(frame) == payload)
        state = frame["snapshot"]
        rev = first+len(decoded)
        require(fields(state,"schemaVersion runId epoch revision state") and state["schemaVersion"] == 1 and
                state["runId"] == RUN and state["epoch"] == epoch and state["revision"] == rev and
                state["state"]["complete"] is (rev == 12) and sha(compact(state)) == frame["snapshotSha256"])
        decoded.append(frame)
        i += n
    require(len(decoded) == last-first+1)
    return decoded


def stage_proof(index, stdout, stderr, prior):
    size,digest,diagnostic = ORACLES[index]
    require(len(stdout) == size and sha(stdout) == digest and stderr == diagnostic,
            "Native transcript did not match the independently retained fixture oracle.")
    if index == 0:
        return frames(stdout,0,12,ORIGIN)
    if index == 1:
        c = strict_json(stdout)
        require(wire(c) == stdout and c["runId"] == RUN and c["afterActions"] == 4 and c["quoteLineRead"] == 4 and
                c["verificationEpoch"] == ORIGIN and c["snapshotSha256"] == prior[4]["snapshotSha256"])
        return c
    restored = frames(stdout,4,12,RESTORED)
    for a,b in zip(prior[4:],restored,strict=True):
        rebind = dict(a["snapshot"],epoch=RESTORED)
        require(b == dict(snapshot=rebind,snapshotSha256=sha(compact(rebind))))
    at,next_action = (f["snapshot"]["state"] for f in restored[:2])
    require((at["heldUnits"],at["contingentBuyUnits"],at["workingOrderId"],
             at["lastAction"]["type"],at["lastAction"]["outcome"]) == (2,2,"B","requestCancel","accepted") and
            (next_action["heldUnits"],next_action["contingentBuyUnits"],next_action["lastAction"]["id"]) == (3,1,"F2"))
    return restored


def artifact(trial, index, stream):
    return f"trial-{trial}-{STAGES[index]}.{stream}"


def write_member(root, name, content):
    with (root / name).open("xb") as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())
    return dict(byteCount=len(content),sha256=sha(content))


def child_argv(dotnet, stage, index):
    q,s,p = (spec[1] for spec in MEMBERS[:-1])
    mode = ("snapshot-pipe","engine-checkpoint","snapshot-resume-pipe")[index]
    extra = ((),("--after-actions","4"),("--checkpoint",MEMBERS[-1][1],"--restart-epoch",RESTORED))[index]
    return [str(dotnet),str(stage/"Egm.Replay.dll"),mode,q,"--scenario",s,"--policy",p,*extra,"--max-quote-age-ms","250"]


def runtime_host(dotnet, expected):
    require(dotnet.is_absolute() and dotnet.name == "dotnet", "Supply the vetted absolute local runtime host.")
    raw = capture(dotnet,1 << 20,executable=True)
    require(raw.startswith(b"\x7fELF\x02\x01\x01") and sha(raw) == expected,
            "Local runtime host pin did not match.")


def new_destination(path):
    path = absolute(path)
    require(".." not in path.parts and path != ROOT and ROOT not in path.parents)
    with directory(path.parent) as parent:
        os.mkdir(path.name,0o700,dir_fd=parent)
    return path


def record_child(r, trial, index, kept):
    return dict(trial=trial,stage=STAGES[index],childExitCode=r.exit_code,childWallNs=r.wall_ns,
                supervisorElapsedNs=r.supervisor_ns,
                userCpuMicros=r.user_us,systemCpuMicros=r.system_us,linuxPeakRssKiB=r.rss_kib,
                stdoutObservedBytes=len(r.stdout),stderrObservedBytes=len(r.stderr),
                capProbeByteObserved=r.sentinel,streamsRetained=kept,supervisorStop=r.stop,interruptionSignal=r.signal)


def stop_record(reason,trial,index):
    return dict(reason=reason,trial=trial,stage=STAGES[index])


def semantic_bytes(plan,verified,stop):
    done = stop is None
    return wire(dict(schemaVersion=1,protocol=PROTOCOL,status="completed" if done else "incomplete",
        syntheticOnly=True, continuousUptimeVerified=False, dayLongRehearsalVerified=False, liveLatencyMeasured=False,
        operationalQualification="notRun",
        fixture=dict(physicalQuoteRows=23, authoredActions=11, receiptSpan100nsTicks=18_000_000),
        trialsRequested=plan["trials"], verifiedStages=verified, firstStop=stop,
        frozenTerminalRiskSha256=FINAL_RISK if done else None, nativeResumeEquivalenceVerified=done))


def finite_run(dotnet, plan_file, plan_sha, release, release_sha, dest, stopped):
    require(sys.platform.startswith("linux") and hasattr(os,"wait4"))
    plan_raw = capture(plan_file,PLAN_CAP)
    require(pin(plan_sha,64) and sha(plan_raw) == plan_sha, "Expected independently pinned run plan.")
    plan = check_plan(plan_raw)
    runtime_host(dotnet,plan["trustedRuntimeHostSha256"])
    blobs,inventory = payloads(release,release_sha)
    root = new_destination(dest)
    members = {"plan.json":write_member(root,"plan.json",plan_raw),
               "input-inventory.json":write_member(root,"input-inventory.json",wire(inventory))}
    staged_input = sum(map(len,blobs.values()))
    staged_start = staged_peak = retained = 0
    observed, verified = [], []
    stop = None
    stop_signal = None

    if staged_input > plan["stagedPayloadBytes"]:
        stop = stop_record("stagedPayloadLimit",1,0)
    else:
        with tempfile.TemporaryDirectory(prefix="paper-operational-") as scratch:
            stage = Path(scratch)
            for name,data in blobs.items():
                (stage/name).write_bytes(data)
            staged_start = staged_peak = staged_input
            checkpoint_file = stage / MEMBERS[-1][1]
            for trial in range(1,plan["trials"]+1):
                checkpoint_file.unlink(missing_ok=True)
                full = None
                for index in range(len(STAGES)):
                    stop_signal = stopped()
                    if stop_signal is not None:
                        stop = stop_record("interrupted",trial,index)
                        break
                    try:
                        result = measure_child(child_argv(dotnet,stage,index),stage,ENV,plan,stopped)
                    except LaunchFailed:
                        stop = stop_record("childLaunchFailed",trial,index)
                        break
                    if result.stop is not None:
                        observed.append(record_child(result,trial,index,False))
                        stop = stop_record(result.stop,trial,index)
                        stop_signal = result.signal
                        break
                    if result.exit_code:
                        observed.append(record_child(result,trial,index,False))
                        stop = stop_record("nativeChildNonzero",trial,index)
                        break
                    try:
                        proof = stage_proof(index,result.stdout,result.stderr,full)
                    except (ValueError,KeyError,TypeError):
                        observed.append(record_child(result,trial,index,False))
                        stop = stop_record("semanticMismatch",trial,index)
                        break
                    if retained + len(result.stdout) + len(result.stderr) > plan["retainedPayloadBytes"]:
                        observed.append(record_child(result,trial,index,False))
                        stop = stop_record("retainedPayloadLimit",trial,index)
                        break
                    # Retain only checked, pinned fixture output. Unexpected
                    # child text, prefixes and the over-cap probe are not exported.
                    for name,data in (("stdout",result.stdout),("stderr",result.stderr)):
                        member = artifact(trial,index,name)
                        members[member] = write_member(root,member,data)
                        retained += len(data)
                    observed.append(record_child(result,trial,index,True))
                    verified.append(dict(trial=trial,stage=STAGES[index],stdoutSha256=sha(result.stdout),
                                         stderrSha256=sha(result.stderr)))
                    if index == 0:
                        full = proof
                    elif index == 1:
                        if staged_input + len(result.stdout) > plan["stagedPayloadBytes"]:
                            stop = stop_record("stagedPayloadLimit",trial,index+1)
                            break
                        with checkpoint_file.open("xb") as checkpoint:
                            checkpoint.write(result.stdout)
                        staged_peak = staged_input + len(result.stdout)
                if stop is not None:
                    break
    if stop is None and stopped() is not None:
        stop_signal = stopped()
        stop = dict(reason="interrupted",trial=plan["trials"],stage="finalize")
    status = "completed" if stop is None else "incomplete"
    semantic = semantic_bytes(plan,verified,stop)
    measurements = wire(dict(schemaVersion=1,scope="direct-linux-child-only",empirical=True,
        memoryMetric="linux-wait4-maxrss-kib-per-child-not-additive",stagedInputLogicalBytes=staged_start,
        stagedPeakLogicalBytes=staged_peak,stagedAfterCleanupLogicalBytes=0,
        retainedChildPayloadLogicalBytes=retained,capturedReleaseAndFixtureLogicalBytes=staged_input,
        interruptedSignal=stop_signal,children=observed))
    for name,data in (("semantic.json",semantic),("measurements.json",measurements)):
        require(len(data)<=META_CAP)
        members[name] = write_member(root,name,data)
    receipt = wire(dict(schemaVersion=1,protocol=PROTOCOL,status=status,planSha256=plan_sha,releaseSha256=release_sha,
                        files=members))
    require(len(receipt)<=META_CAP)
    runtime_host(dotnet,plan["trustedRuntimeHostSha256"])
    with directory(root) as fd:
        require(not (status == "completed" and stopped() is not None),
                "Interrupted before final evidence publication.")
        # A verifier never treats the pending file, or any other partial
        # member, as a finalized receipt. Directory belongs to this run only.
        write_member(root,"receipt.pending",receipt)
        try:
            require(not (status == "completed" and stopped() is not None),
                    "Interrupted before final evidence publication.")
            os.link("receipt.pending",RESULT,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
            try:
                os.unlink("receipt.pending",dir_fd=fd)
                os.fsync(fd)
            except OSError:
                os.unlink(RESULT,dir_fd=fd)
                raise
        finally:
            (root/"receipt.pending").unlink(missing_ok=True)
    return status,stop_signal,sha(receipt)


def reconstruct(plan, inventory, measured, claimed, contents):
    input_names = set(BUILD) | {spec[1] for spec in MEMBERS[:-1]}
    require(type(inventory) is dict and set(inventory) == input_names)
    for name,entry in inventory.items():
        require(fields(entry,"byteCount sha256") and integer(entry["byteCount"],1,BUILD_LIMIT) and pin(entry["sha256"],64))
    for _,name,count,digest in MEMBERS[:-1]:
        require(inventory[name] == dict(byteCount=count,sha256=digest))
    captured = sum(entry["byteCount"] for entry in inventory.values())
    require(fields(measured,"schemaVersion scope empirical memoryMetric stagedInputLogicalBytes stagedPeakLogicalBytes "
        "stagedAfterCleanupLogicalBytes retainedChildPayloadLogicalBytes capturedReleaseAndFixtureLogicalBytes "
        "interruptedSignal children"))
    require(integer(measured["schemaVersion"],1,1) and measured["scope"]=="direct-linux-child-only" and
            measured["empirical"] is True and measured["memoryMetric"]=="linux-wait4-maxrss-kib-per-child-not-additive")
    for key in ("stagedInputLogicalBytes","stagedPeakLogicalBytes","stagedAfterCleanupLogicalBytes",
                "retainedChildPayloadLogicalBytes","capturedReleaseAndFixtureLogicalBytes"):
        require(integer(measured[key],0,24 << 20))
    require(type(measured["children"]) is list and len(measured["children"])<=plan["trials"]*3 and
            all(type(row) is dict for row in measured["children"]))
    signal_seen = measured["interruptedSignal"]
    require(signal_seen is None or integer(signal_seen,2,2) or integer(signal_seen,15,15))
    attempted = iter(measured["children"])
    exhausted = object()
    seen = list(BASE_MEMBERS)
    proof_rows = []
    retain = 0
    start = peak = captured if captured <= plan["stagedPayloadBytes"] else 0
    stop = None if start else stop_record("stagedPayloadLimit",1,0)
    reported_stop = claimed.get("firstStop")

    for trial in range(1,plan["trials"]+1):
        if stop is not None:
            break
        plain = None
        for index,stage in enumerate(STAGES):
            m = next(attempted,exhausted)
            if m is exhausted:
                require(type(reported_stop) is dict and reported_stop.get("reason") in ("interrupted","childLaunchFailed"))
                stop = stop_record(reported_stop["reason"],trial,index)
                break
            require(fields(m,"trial stage childExitCode childWallNs supervisorElapsedNs userCpuMicros systemCpuMicros "
                            "linuxPeakRssKiB stdoutObservedBytes stderrObservedBytes capProbeByteObserved "
                            "streamsRetained supervisorStop interruptionSignal"))
            require(integer(m["trial"],trial,trial) and m["stage"]==stage and
                    integer(m["childExitCode"],-64,255) and integer(m["childWallNs"],0,1 << 63) and
                    integer(m["supervisorElapsedNs"],m["childWallNs"],1 << 63))
            for k in ("userCpuMicros","systemCpuMicros","linuxPeakRssKiB"):
                require(integer(m[k],0,1 << 63))
            out,err=m["stdoutObservedBytes"],m["stderrObservedBytes"]
            per=m["supervisorStop"]
            require(integer(out,0,plan["stdoutBytes"]) and integer(err,0,plan["stderrBytes"]) and
                    out+err<=plan["combinedStreamBytes"] and type(m["streamsRetained"]) is bool and
                    type(m["capProbeByteObserved"]) is bool and (per is None or per in SUPERVISOR_STOPS))
            probe = per in ("stdoutByteLimit","stderrByteLimit","combinedByteLimit")
            require(probe == m["capProbeByteObserved"])
            require((per!="stdoutByteLimit" or out==plan["stdoutBytes"]) and
                    (per!="stderrByteLimit" or err==plan["stderrBytes"]) and
                    (per!="combinedByteLimit" or out+err==plan["combinedStreamBytes"] and
                        (out<plan["stdoutBytes"] or err<plan["stderrBytes"])) and
                    (per!="wallDeadline" or m["supervisorElapsedNs"]>=plan["childWallMs"]*1_000_000) and
                    # Normal termination is sampled before the loop's final
                    # deadline check. Cleanup and a halted child's reap may
                    # occur later and are deliberately not constrained here.
                    (per is not None or m["childWallNs"]<plan["childWallMs"]*1_000_000))
            require((per=="interrupted" and signal_seen in (2,15) and type(m["interruptionSignal"]) is int and
                     m["interruptionSignal"]==signal_seen) or (per!="interrupted" and m["interruptionSignal"] is None))
            if not m["streamsRetained"]:
                if per is not None:
                    reason = per
                elif m["childExitCode"]:
                    reason = "nativeChildNonzero"
                else:
                    require(type(reported_stop) is dict and reported_stop.get("reason") in ("semanticMismatch","retainedPayloadLimit"))
                    # A failed or over-budget stage intentionally does not
                    # export arbitrary child output. This is a bounded
                    # supervisor observation, never native success evidence.
                    reason = reported_stop["reason"]
                    if reason == "retainedPayloadLimit":
                        exact_size,_,known_err = ORACLES[index]
                        require(out == exact_size and err == len(known_err) and retain+out+err>plan["retainedPayloadBytes"])
                stop = stop_record(reason,trial,index)
                break
            require(per is None and m["childExitCode"]==0)
            names = [artifact(trial,index,s) for s in ("stdout","stderr")]
            require(all(n in contents for n in names))
            stdout,stderr = (contents[n] for n in names)
            require(len(stdout)==out and len(stderr)==err)
            retain += out+err
            require(retain<=plan["retainedPayloadBytes"])
            native = stage_proof(index,stdout,stderr,plain)
            seen += names
            proof_rows.append(dict(trial=trial,stage=stage,stdoutSha256=sha(stdout),stderrSha256=sha(stderr)))
            if index==0:
                plain=native
            if index==1:
                if start+out>plan["stagedPayloadBytes"]:
                    stop=stop_record("stagedPayloadLimit",trial,index+1)
                    break
                peak=start+out
    require(next(attempted,exhausted) is exhausted)
    if stop is None and signal_seen is not None:
        stop=dict(reason="interrupted",trial=plan["trials"],stage="finalize")
    require((stop is not None and stop["reason"]=="interrupted") == (signal_seen is not None))
    require(set(seen)==set(contents) and
            (measured["stagedInputLogicalBytes"],measured["stagedPeakLogicalBytes"],
             measured["stagedAfterCleanupLogicalBytes"],measured["retainedChildPayloadLogicalBytes"],
             measured["capturedReleaseAndFixtureLogicalBytes"])==(start,peak,0,retain,captured))
    return semantic_bytes(plan,proof_rows,stop), "completed" if stop is None else "incomplete"


def verify(dest, plan_sha, release_sha, receipt_sha):
    require(pin(plan_sha,64) and pin(release_sha,64) and pin(receipt_sha,64),
            "Supply independently retained plan, Release and receipt pins.")
    root = absolute(dest)
    possible = set(BASE_MEMBERS) | {artifact(t,i,s) for t in range(1,3) for i in range(3) for s in ("stdout","stderr")}
    with directory(root) as fd:
        require(stat.S_IMODE(os.fstat(fd).st_mode)==0o700, "Expected a private evidence directory.")
        receipt_raw = read_at(fd,RESULT,META_CAP)
        require(sha(receipt_raw)==receipt_sha)
        receipt = strict_json(receipt_raw)
        require(fields(receipt,"schemaVersion protocol status planSha256 releaseSha256 files") and
                integer(receipt["schemaVersion"],1,1) and receipt["protocol"]==PROTOCOL and
                receipt["planSha256"]==plan_sha and receipt["releaseSha256"]==release_sha and wire(receipt)==receipt_raw)
        table = receipt["files"]
        require(type(table) is dict and set(BASE_MEMBERS)<=set(table)<=possible)
        # Bounded inventory; reject the first unexpected entry rather than
        # materializing an untrusted directory listing.
        with os.scandir(fd) as entries:
            seen=set()
            for e in entries:
                require(e.name==RESULT or e.name in table)
                seen.add(e.name)
        require(seen==set(table)|{RESULT})
        contents={}
        for name,row in table.items():
            require(fields(row,"byteCount sha256") and integer(row["byteCount"],0,META_CAP) and pin(row["sha256"],64))
            ceiling = PLAN_CAP if name=="plan.json" else META_CAP if name in BASE_MEMBERS else 32 << 10
            raw=read_at(fd,name,ceiling,empty=name.endswith(".stderr"))
            require(len(raw)==row["byteCount"] and sha(raw)==row["sha256"])
            contents[name]=raw
    require(sha(contents["plan.json"])==plan_sha)
    plan=check_plan(contents["plan.json"])
    inventory,claimed,measured=(strict_json(contents[n]) for n in BASE_MEMBERS[1:])
    require(type(claimed) is dict and wire(inventory)==contents["input-inventory.json"] and
            wire(measured)==contents["measurements.json"])
    semantics,status=reconstruct(plan,inventory,measured,claimed,contents)
    require(release_pin(inventory)==release_sha and semantics==contents["semantic.json"] and status==receipt["status"])
    return status


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    command=parser.add_subparsers(dest="operation",required=True)
    run=command.add_parser("run")
    run.add_argument("plan",type=Path)
    run.add_argument("plan_sha")
    run.add_argument("release",type=Path)
    run.add_argument("release_sha")
    run.add_argument("dotnet",type=Path)
    run.add_argument("new_output",type=Path)
    read=command.add_parser("verify")
    read.add_argument("output",type=Path)
    read.add_argument("plan_sha")
    read.add_argument("release_sha")
    read.add_argument("receipt_sha")
    args=parser.parse_args()
    os.umask(0o077)
    try:
        if args.operation=="verify":
            status=verify(args.output,args.plan_sha,args.release_sha,args.receipt_sha)
            sys.stdout.buffer.write(wire(dict(status=status,artifactVerified=True,empiricalValuesRecreated=False)))
            return 0
        with observed_signals() as stopped:
            status,interrupted,receipt=finite_run(args.dotnet,args.plan,args.plan_sha,args.release,args.release_sha,
                                                 args.new_output,stopped)
            sys.stdout.buffer.write(wire(dict(status=status,receiptSha256=receipt)))
            sys.stdout.buffer.flush()
            later=stopped()
            return 128+(interrupted or later) if interrupted or later else (0 if status=="completed" else 1)
    except (ValueError,OSError,TypeError,KeyError,IndexError,RecursionError):
        print("Finite paper operational envelope refused or could not finalize evidence.",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
