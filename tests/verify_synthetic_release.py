#!/usr/bin/env python3
"""Real local process/lock/commit/open checks for one synthetic aggregate disclosure."""
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

# Unlike asserting operation order from a receipt, the external driver wraps completed system
# calls in a fresh process, logs their order, and can SIGSTOP the process exactly at a boundary.
DRIVER = r"""
import errno, fcntl, os, runpy, signal, sys
from pathlib import Path
script = Path(sys.argv[1])
sys.argv = sys.argv[1:]
sys.path.insert(0, str(script.parent))
watch_source = Path(os.environ['EGM_SPY_AGGREGATE'])
watch_store = Path(os.environ['EGM_SPY_STORE'])
log_path = os.environ['EGM_SPY_EVENTS']
stop_on = os.environ.get('EGM_SPY_STOP','')
fail_on = os.environ.get('EGM_SPY_FAIL','')
raw_open, raw_link, raw_sync, raw_write = os.open, os.link, os.fsync, os.write
consumed_linked = False
raw_flock = fcntl.flock

def mark(name):
    f = raw_open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        raw_write(f, (name+'\n').encode('ascii'))
    finally:
        os.close(f)
    if stop_on == name:
        os.kill(os.getpid(), signal.SIGSTOP)

def watched_open(name, *args, **kwargs):
    f = raw_open(name, *args, **kwargs)
    if isinstance(name, (str, Path)) and Path(name).absolute() == watch_source:
        mark('aggregateOpened')
    return f

def watched_link(source, target, *args, **kwargs):
    global consumed_linked
    path = Path(target)
    if path.parent == watch_store and path.name == '0001-consumed.json':
        mark('beforeConsumeLink')
    result = raw_link(source, target, *args, **kwargs)
    if path.parent == watch_store and path.name == '0001-consumed.json':
        consumed_linked = True
        mark('consumedLinked')
    if path.parent == watch_store and path.name == '0000-enrollment.json':
        mark('enrollmentLinked')
    return result

def watched_sync(fd):
    try:
        path = Path(os.readlink('/proc/self/fd/'+str(fd)))
    except OSError:
        path = None
    step = None
    if path == watch_store/'0000-enrollment.json':
        step = 'enrollmentFileSynced'
    elif path == watch_store/'0001-consumed.json':
        step = 'consumedFileSynced'
    elif path == watch_store:
        step = 'storeAfterConsumeSynced' if consumed_linked else 'storeSynced'
    elif path == watch_store.parent:
        step = 'parentAfterConsumeSynced' if consumed_linked else 'parentSynced'
    elif path is not None and path.parent == watch_store and path.name.startswith('.pending-'):
        step = 'stageFileSynced'
    if step is not None and fail_on == step:
        mark('failed-'+step)
        raise OSError(errno.EIO, 'injected test I/O failure')
    out = raw_sync(fd)
    if step:
        mark(step)
    return out

def watched_write(fd, data):
    if fd == 1:
        mark('aboutToDeliver')
    out = raw_write(fd, data)
    if fd == 1:
        mark('stdoutDelivered')
    return out

def watched_flock(fd, operation):
    path = Path(os.readlink('/proc/self/fd/'+str(fd)))
    watched = path == watch_store/'.writer.lock'
    kind = 'shared' if operation == fcntl.LOCK_SH else 'exclusive'
    if watched:
        mark(kind+'LockWaiting')
    result = raw_flock(fd, operation)
    if watched:
        mark(kind+'LockAcquired')
    return result

os.open, os.link, os.fsync, os.write = watched_open, watched_link, watched_sync, watched_write
fcntl.flock = watched_flock
runpy.run_path(str(script), run_name='__main__')
"""

root = Path.cwd()
app = root / "ops/synthetic_aggregate_release.py"
enrollment_src = root / "fixtures/synthetic-release-enrollment-v1.json"
aggregate_src = root / "fixtures/synthetic-release-aggregate-v1.json"
commit_name = "0001-consumed.json"
enroll_name = "0000-enrollment.json"
destination = Path(sys.argv[1])
enroll_pin = "3867c53d5ff47e081a2a05f7de95f252dfee32d8aefcf87db215129779438a9b"
aggregate_pin = "086d475dc9b046d55a175b053832ee938c1ec074b8cf68d9085d0a0879943e41"

def sha(raw):
    return sha256(raw).hexdigest()

def wire(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode() + b"\n"

assert sha(enrollment_src.read_bytes()) == enroll_pin and sha(aggregate_src.read_bytes()) == aggregate_pin
bound = json.loads(enrollment_src.read_bytes())
counts = json.loads(aggregate_src.read_bytes())
assert bound["aggregateSha256"] == aggregate_pin
assert bound["contextSha256"] == counts["contextSha256"] == sha(wire(["egm.synthetic-release-context.v1", bound["context"]]))
assert bound["context"]["chronologyFixtureSha256"] == sha((root / "fixtures/synthetic-split-calendar-v1.json").read_bytes())
assert {k:counts[k] for k in ("authoredSlots","resolvedSlots","unresolvedSlots")} == {
    "authoredSlots":7,"resolvedSlots":5,"unresolvedSlots":2}

def names(path):
    return {p.name for p in path.iterdir() if not p.name.startswith(".")}

def check_output(raw, request):
    expected = dict(schemaVersion=1,kind="syntheticAggregateReleaseReceipt",consumed=True,syntheticOnly=True,
                    requestId=request,enrollmentSha256=enroll_pin,contextSha256=bound["contextSha256"],
                    aggregateSha256=aggregate_pin,aggregate=counts)
    assert raw == wire(expected)

def check_status(raw, consumed):
    obj = json.loads(raw)
    assert obj == {
        "schemaVersion":1,"kind":"syntheticCandidateReleaseStatus","syntheticOnly":True,
        "enrollmentId":"illustrative-enrollment","enrollment":bound["context"],
        "state":"consumed" if consumed else "enrolledNotReleased",
        "actualHoldoutVerified":False,"actualRoleBoundaryVerified":False,
    }
    assert not any(s in raw for s in (b'aggregateSha256',b'authoredSlots',b'resolvedSlots',b'unresolvedSlots',b'requestId',
                                      aggregate_pin.encode(), counts["contextSha256"].encode()))

with tempfile.TemporaryDirectory() as td:
    work = Path(td).resolve()
    driver = work / "spy.py"
    driver.write_text(DRIVER, encoding="utf-8")
    serial = 0
    processes = []

    def copied(name, body=None):
        p = work / f"{name}.json"
        p.write_bytes(aggregate_src.read_bytes() if body is None else body)
        return p

    def launch(args, store, aggregate, *, stop="", fail="", stdout=subprocess.PIPE):
        global serial
        serial += 1
        log = work/f"spy-{serial:03}.txt"
        p = subprocess.Popen([sys.executable, str(driver), str(app), *map(str,args)],
                             cwd=work,stdout=stdout,stderr=subprocess.PIPE,
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE":"1",
                                  "EGM_SPY_AGGREGATE":str(aggregate), "EGM_SPY_STORE":str(store),
                                  "EGM_SPY_EVENTS":str(log), "EGM_SPY_STOP":stop,"EGM_SPY_FAIL":fail})
        processes.append(p)
        return p,log

    def read(log):
        return log.read_text(encoding="ascii").splitlines() if log.exists() else []

    def finish(p, log, expect=0):
        raw,err = p.communicate(timeout=10)
        assert p.returncode == expect, (p.returncode, raw, err, read(log))
        if expect:
            # SIGKILL boundaries are lost ACKs, not application refusals.
            assert not raw and (p.returncode == -signal.SIGKILL or b"Synthetic release" in err), (raw,err,read(log))
        else:
            assert raw.endswith(b"\n") and not err, (raw,err,read(log))
        return raw,err,read(log)

    def run(args, journal, source, expect=0, *, fail=""):
        return finish(*launch(args, journal, source, fail=fail), expect=expect)

    def wait_mark(p, log, wanted):
        end=time.monotonic()+8
        while wanted not in read(log):
            assert p.poll() is None and time.monotonic()<end, (wanted,p.poll(),read(log))
            time.sleep(.01)

    def check_order(trace, names):
        positions=[trace.index(name) for name in names]
        assert positions==sorted(positions) and len(set(positions))==len(positions), trace

    def init(journal, source):
        r,_,events=run(["enroll",journal,enroll_pin,enrollment_src],journal,source)
        check_status(r, False)
        assert names(journal)=={enroll_name}
        assert (journal/enroll_name).read_bytes()==enrollment_src.read_bytes()
        assert "aggregateOpened" not in events
        check_order(events, ["stageFileSynced","enrollmentLinked","storeSynced","parentSynced","aboutToDeliver"])
        return r

    def candidate_status(journal, source, consumed=False):
        r,_,events=run(["candidate-status",journal,enroll_pin],journal,source)
        check_status(r, consumed)
        assert "aggregateOpened" not in events
        return r

    def rel(journal, source, ident, pin=aggregate_pin, enrollment=enroll_pin):
        return ["release",journal,enrollment,ident,source,pin]

    try:
        source=copied("ordinary-input")
        absent=work/"absent"
        _,_,t=run(rel(absent, source, "release-once"),absent,source,1)
        assert "aggregateOpened" not in t and not absent.exists()

        main=work/"main"
        before=init(main,source)
        assert candidate_status(main,source)==before
        for args in (rel(main,source,"release-once",pin="0"*64),
                     rel(main,source,"release-once",enrollment="0"*64),
                     rel(main,source,"invalid request id")):
            _,_,t=run(args,main,source,1)
            assert "aggregateOpened" not in t and names(main)=={enroll_name}
        _,_,t=run(rel(main,source,"release-once"),main,source,1,fail="enrollmentFileSynced")
        assert "failed-enrollmentFileSynced" in t and "aggregateOpened" not in t and names(main)=={enroll_name}
        bad_source=copied("bad-input", b"{}\n")
        _,_,t=run(rel(main,bad_source,"release-once"),main,bad_source,1)
        assert t.count("aggregateOpened")==1 and "consumedLinked" not in t and names(main)=={enroll_name}
        check_order(t,["enrollmentFileSynced","storeSynced","parentSynced","aggregateOpened"])
        result,_,t=run(rel(main,source,"release-once"),main,source)
        check_order(t,["enrollmentFileSynced","storeSynced","parentSynced","aggregateOpened","stageFileSynced",
                       "beforeConsumeLink","consumedLinked","storeAfterConsumeSynced","parentAfterConsumeSynced",
                       "aboutToDeliver","stdoutDelivered"])
        assert t.count("aggregateOpened")==1 and names(main)=={enroll_name,commit_name}
        check_output(result,"release-once")
        assert result==(main/commit_name).read_bytes()
        after=candidate_status(main,source,True)
        source.unlink()
        repeated,_,t=run(rel(main,source,"release-once"),main,source)
        assert repeated==result and "aggregateOpened" not in t
        check_order(t,["enrollmentFileSynced","consumedFileSynced","storeSynced","parentSynced","aboutToDeliver"])
        new_source=copied("never-opened-loser")
        for args in (rel(main,new_source,"new-id"),rel(main,new_source,"release-once","a"*64),
                     ["enroll",main,enroll_pin,enrollment_src]):
            _,_,t=run(args,main,new_source,1)
            assert "aggregateOpened" not in t and (main/commit_name).read_bytes()==result
        destination.joinpath("synthetic-release-candidate-before.json").write_bytes(before)
        destination.joinpath("synthetic-release-candidate-after.json").write_bytes(after)
        destination.joinpath("synthetic-aggregate-release.json").write_bytes(result)

        # A previously linked but not acknowledged enrollment is not enough. A release syncs
        # that original verified enrollment and its directory before the first source-open.
        journal=work/"interrupted-enrollment"
        source=copied("after-enrollment-interrupt")
        p,log=launch(["enroll",journal,enroll_pin,enrollment_src],journal,source,stop="enrollmentLinked")
        wait_mark(p,log,"enrollmentLinked")
        assert "storeSynced" not in read(log)
        p.kill()
        finish(p,log,-signal.SIGKILL)
        result,_,t=run(rel(journal,source,"after-enroll-loss"),journal,source)
        check_output(result,"after-enroll-loss")
        check_order(t,["enrollmentFileSynced","storeSynced","parentSynced","aggregateOpened"])

        # Actual process loss before the hard link cannot publish or disclose.
        journal=work/"before-link"
        source=copied("before-link-source")
        init(journal,source)
        p,log=launch(rel(journal,source,"precommit"),journal,source,stop="beforeConsumeLink")
        wait_mark(p,log,"beforeConsumeLink")
        assert names(journal)=={enroll_name}
        assert any(f.name.startswith(".pending-") for f in journal.iterdir())
        candidate, clog = launch(["candidate-status",journal,enroll_pin],journal,source)
        wait_mark(candidate,clog,"sharedLockWaiting")
        assert candidate.poll() is None and "aboutToDeliver" not in read(clog)
        p.kill()
        _,_,t=finish(p,log,-signal.SIGKILL)
        precommit_view,_,view_trace=finish(candidate,clog)
        check_status(precommit_view, False)
        assert "aggregateOpened" not in view_trace
        check_order(t,["aggregateOpened","stageFileSynced","beforeConsumeLink"])
        assert "consumedLinked" not in t and "aboutToDeliver" not in t
        candidate_status(journal,source)
        final,_,t=run(rel(journal,source,"precommit"),journal,source)
        check_output(final,"precommit")
        assert names(journal)=={enroll_name,commit_name} and t.count("aggregateOpened")==1

        # Both post-link/pre-directory-sync and post-sync/pre-stdout losses retain one slot.
        for boundary in ("consumedLinked","aboutToDeliver"):
            journal=work/f"loss-{boundary}"
            source=copied(f"source-{boundary}")
            init(journal,source)
            p,log=launch(rel(journal,source,"original-request"),journal,source,stop=boundary)
            wait_mark(p,log,boundary)
            assert names(journal)=={enroll_name,commit_name}
            retained=(journal/commit_name).read_bytes()
            t=read(log)
            assert "stdoutDelivered" not in t
            if boundary=="consumedLinked":
                assert "storeAfterConsumeSynced" not in t
            else:
                check_order(t,["storeAfterConsumeSynced","parentAfterConsumeSynced","aboutToDeliver"])
            p.kill()
            finish(p,log,-signal.SIGKILL)
            source.unlink()
            result,_,t=run(rel(journal,source,"original-request"),journal,source)
            assert result==retained and "aggregateOpened" not in t
            check_order(t,["consumedFileSynced","storeSynced","parentSynced","aboutToDeliver"])
            check_output(result,"original-request")
            candidate_status(journal,source,True)

        # An actual race: the second process starts while the first is stalled holding the
        # exclusive stable lock. Distinct source paths detect any open by the losing process.
        journal=work/"racing"
        winner_src,losing_src=copied("winner-source"),copied("loser-source")
        init(journal,winner_src)
        first,flog=launch(rel(journal,winner_src,"winning-request"),journal,winner_src,stop="aggregateOpened")
        wait_mark(first,flog,"aggregateOpened")
        second,slog=launch(rel(journal,losing_src,"losing-request"),journal,losing_src)
        wait_mark(second,slog,"exclusiveLockWaiting")
        assert second.poll() is None and "aggregateOpened" not in read(slog)
        first.send_signal(signal.SIGCONT)
        result,_,t=finish(first,flog)
        check_output(result,"winning-request")
        assert t.count("aggregateOpened")==1
        _,_,t=finish(second,slog,1)
        assert "aggregateOpened" not in t and "consumedLinked" not in t
        assert names(journal)=={enroll_name,commit_name} and (journal/commit_name).read_bytes()==result

        # After a real successful hard link, test failed directory I/O separately from no
        # commit. Report no receipt and classify durability unknown; exact retry repairs it.
        journal=work/"failed-sync"
        source=copied("failed-sync-source")
        init(journal,source)
        _,err,t=run(rel(journal,source,"sync-original"),journal,source,1,fail="storeAfterConsumeSynced")
        assert b"publication uncertain" in err and "consumedLinked" in t and "aboutToDeliver" not in t
        assert names(journal)=={enroll_name,commit_name}
        retained=(journal/commit_name).read_bytes()
        source.unlink()
        result,_,t=run(rel(journal,source,"sync-original"),journal,source)
        assert result==retained and "aggregateOpened" not in t

        # Committed bytes can outlive a failed output sink. Linux /dev/full exercises a real
        # failed syscall, not inferred receipt delivery or an artificial stdout flag.
        if Path("/dev/full").exists():
            journal=work/"failed-output"
            source=copied("failed-output-source")
            init(journal,source)
            with open("/dev/full","wb",buffering=0) as sink:
                _,err,t=finish(*launch(rel(journal,source,"failed-output"),journal,source,stdout=sink),expect=1)
            assert b"committed; receipt delivery failed" in err
            check_order(t,["consumedLinked","storeAfterConsumeSynced","parentAfterConsumeSynced","aboutToDeliver"])
            assert "stdoutDelivered" not in t and names(journal)=={enroll_name,commit_name}
            result,_,t=run(rel(journal,source,"failed-output"),journal,source)
            assert "aggregateOpened" not in t and result==(journal/commit_name).read_bytes()
            check_output(result,"failed-output")
        # Corrupt committed artifacts do not become a reusable unconsumed slot.
        (main/commit_name).write_bytes(b'{}\n')
        for args in (rel(main,new_source,"release-once"),["candidate-status",main,enroll_pin]):
            _,_,t=run(args,main,new_source,1)
            assert "aggregateOpened" not in t and names(main)=={enroll_name,commit_name}
        journal=work/"corrupt-enrollment"
        init(journal,new_source)
        (journal/enroll_name).write_bytes(b'{}\n')
        _,_,t=run(rel(journal,new_source,"wrong-enrollment"),journal,new_source,1)
        assert "aggregateOpened" not in t and names(journal)=={enroll_name}
    finally:
        for p in processes:
            if p.poll() is None:
                p.kill()
                p.communicate(timeout=3)

print("PASS: one-slot synthetic release, real fsync/open/link/output ordering, candidate privacy, "
      "crash boundaries, failed fsync/stdout, one-open race and exact source-free retry.")
