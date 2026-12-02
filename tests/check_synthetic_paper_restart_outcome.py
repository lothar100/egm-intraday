"""Owned same-host synthetic-only restart receipt witness; not an ordered-suite entry."""
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import runpy
import select
import shutil
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
REF = HERE / "paper-restart-outcome"
WATCH = runpy.run_path(str(HERE / "check_synthetic_paper_recovery_status.py"))
CHECKED = WATCH["run_checked"]
MANIFEST = "5c466a2d81060e9871ca79f9ecbff8805bbb97cab10ee8fb3aa13d6eb35a0da8"
PROTOCOL = "bae148f3074c758b7a2fa79d8e4d6f48e3382d0d5a59229cd18251d846c8e569"
OLD = "095c3833dc85f1a760d535704b5e1ae489c97d0e97b0f1f01fa05ba37fc1418b"
R8 = "c8e30b6e6a4590e6633bb13eb26f4a3fa7fd8cfae5bec04e8c86f41ca83832a6"
OLD_RUN = "f994bc4d58240c151606fe5e32ba063a7e125655f4fa29747e51114065f153c6"
OLD_SCOPE = [OLD_RUN, "demo-book-v1", "paper-owner-v1", "synthetic", "DEMO",
             "paper-authority-writer-v1", 1, 5]
INGRESS = ("enrollment.json", "suffix-quotes.jsonl", "suffix-actions.json")
LOCK = ".fenced-paper.lock"
HEAD = "fenced-paper-head.json"
CASE = "restart-attempt"
BOOK = "hydration-book"
INTENT = "intent.json"
PREPARED = "prepared.json"
TERMINAL = "terminal.json"
STDOUT = "original-stdout.bin"
STDERR = "original-stderr.bin"
RELEASE_FAULT = b"Synthetic paper restart release declined.\n"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def lf(value):
    return (json.dumps(value, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def data(raw):
    decoded = json.loads(raw)
    assert raw == lf(decoded)
    return decoded


def tsv(raw):
    return list(csv.DictReader(raw.decode().splitlines(), delimiter="\t"))


def checked_input():
    manifest = (REF / "exact-role-pins.tsv").read_bytes()
    assert sha(manifest) == MANIFEST
    roles = {}
    for digest, size, role in csv.reader(manifest.decode().splitlines(), delimiter="\t"):
        raw = (REF / role).read_bytes()
        assert role not in roles and len(raw) == int(size) and sha(raw) == digest
        roles[role] = raw
    assert set(roles) == {p.relative_to(REF).as_posix() for p in REF.rglob("*")
                          if p.is_file()} - {"exact-role-pins.tsv"}
    assert len(roles) == 16 and sha(roles["protocol.txt"]) == PROTOCOL
    assert sha(roles["input/original-committed-r5.json"]) == OLD
    assert sha(roles["reference/historical-committed-r8.json"]) == R8
    return roles


def fsync_dir(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def durable_once(directory, fixed_name, raw):
    assert len(raw) <= 4096 and "/" not in fixed_name
    target = directory / fixed_name
    # Only same-account private, newly staged fixture directories. Nothing
    # here writes or repairs a previously existing case member.
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    fsync_dir(directory)
    return sha(raw)


def process_tuple(pid, boot):
    s = Path(f"/proc/{pid}/stat").read_text()
    fields = s[s.rindex(")") + 2:].split()
    return (boot, pid, int(fields[19])), fields[0]


def inode(p):
    info = p.lstat()
    return info.st_dev, info.st_ino


def verify_held_lock(book):
    with (book / LOCK).open("rb") as independent:
        try:
            fcntl.flock(independent.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        fcntl.flock(independent.fileno(), fcntl.LOCK_UN)
        raise AssertionError("the controlled attempt did not hold its book fence")


def prepare_bytes(fd, deadline, max_bytes):
    result = bytearray()
    while len(result) < max_bytes:
        remain = deadline - time.monotonic()
        if remain <= 0 or not select.select([fd], [], [], remain)[0]:
            raise TimeoutError("prepared/marker line was not physically observed")
        b = os.read(fd, 1)
        if not b:
            raise ValueError("original stream ended before the required line")
        result.extend(b)
        if b == b"\n":
            return bytes(result)
    raise ValueError("original witness line bound")


def terminal_bytes(child, caps=(1024, 4096), time_limit=8):
    deadline = time.monotonic() + time_limit
    out_fd, err_fd = child.stdout.fileno(), child.stderr.fileno()
    roles = {out_fd: bytearray(), err_fd: bytearray()}
    max_by_fd = dict(zip(roles, caps))
    open_fds = set(roles)
    while open_fds:
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise TimeoutError("original stream closure deadline")
        ready, _, _ = select.select(list(open_fds), [], [], remaining)
        if not ready:
            raise TimeoutError("original stream did not close")
        for fd in ready:
            raw = os.read(fd, 1024)
            if len(raw) == 0:
                open_fds.remove(fd)
                continue
            roles[fd].extend(raw)
            if len(roles[fd]) > max_by_fd[fd]:
                raise ValueError("original pipe bound")
    rc = child.wait(timeout=max(0.1, deadline-time.monotonic()))
    return bytes(roles[out_fd]), bytes(roles[err_fd]), rc


def waiter(child, deadline):
    while time.monotonic() < deadline:
        pid, status = os.waitpid(child.pid, os.WNOHANG | os.WUNTRACED)
        if pid:
            assert pid == child.pid and os.WIFSTOPPED(status) and os.WSTOPSIG(status) == signal.SIGSTOP
            return
        time.sleep(0.004)
    raise TimeoutError("original post-sync owned stop was not observed")


def close_release(child, raw):
    if raw:
        assert len(raw) <= 512 and os.write(child.stdin.fileno(), raw) == len(raw)
    child.stdin.close()


def prepared_body(p, intent, intent_pin, actual, expected_edges):
    assert list(p) == ["schemaVersion", "kind", "intentSha256", "nonce", "priorSha256", "nextSha256",
        "nextBytes", "nextGeneration", "nextRevision", "nextEpoch", "bootId", "pid",
        "startTicks", "historicalApply", "native"]
    assert (p["schemaVersion"], p["kind"], p["intentSha256"], p["nonce"], p["priorSha256"]) == (
        1, "syntheticPaperRestartPrepared", intent_pin, intent["nonce"], OLD)
    assert (p["bootId"], p["pid"], p["startTicks"]) == actual
    assert p["nextSha256"] != OLD and len(p["nextSha256"]) == 64 and 1 <= p["nextBytes"] <= 4096
    assert (p["nextGeneration"], p["nextRevision"], p["nextEpoch"], p["historicalApply"]) == (
        2, 8, "paper-authority-restarted-v1", 0)
    assert p["native"] == expected_edges


def edge_oracle(raw):
    content = []
    for row in tsv(raw):
        def number(k):
            return None if row[k] == "-" else int(row[k])
        def text(k):
            return None if row[k] == "-" else row[k]
        content.append([number("index"), text("type"), text("actionId"), text("orderId"), text("disposition"),
            text("reason"), number("originalIndex"), number("held"), number("reserved"), text("working"),
            text("cancelPending") == "true", number("quoteLine"), number("seq"), text("quoteLfSha")])
    return content


def simulate(command, row, roles, tree, guard, work, logs, boot):
    label = row["profile"]
    root = work / label
    root.mkdir()
    case, book, ingress = root / CASE, root / BOOK, root / "approved-ingress"
    for path in (case, book, ingress):
        path.mkdir()
    old = roles["input/original-committed-r5.json"]
    durable_once(book, HEAD, old)
    durable_once(book, LOCK, b"")
    old_id, lock_id = inode(book / HEAD), inode(book / LOCK)
    for name in INGRESS:
        durable_once(ingress, name, roles["input/"+name])
    assert set(q.name for q in ingress.iterdir()) == set(INGRESS)
    intent = dict(schemaVersion=1, kind="syntheticPaperRestartIntent", protocolSha256=PROTOCOL,
        nonce=row["nonce"], mode=row["mode"], scope=OLD_SCOPE, priorSha256=OLD,
        ingress=[sha(roles["input/"+name]) for name in INGRESS],
        sourceTree=tree, hostSha256=sha(Path(command[0]).read_bytes()),
        authoritySha256=sha(Path(command[1]).read_bytes()), guardSha256=guard)
    intent_raw = lf(intent)
    intent_pin = durable_once(case, INTENT, intent_raw)
    intent_stamp = time.monotonic_ns()
    argv = list(map(str, (*command, "hydrate-restart-attempt", ingress, book, case, intent_pin)))
    started = time.monotonic()
    child = subprocess.Popen(argv, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stdout = stderr = prep_raw = release_raw = marker = b""
    receipt = {"intentSha256": intent_pin, "intentDurableMonotonicNs": intent_stamp, "argv": argv}
    try:
        actual, _ = process_tuple(child.pid, boot)
        receipt["ownedProcess"] = actual
        prep_raw = prepare_bytes(child.stderr.fileno(), started+8, 2048)
        p = data(prep_raw)
        prepared_body(p, intent, intent_pin, actual, edge_oracle(roles["expected/native.tsv"]))
        assert process_tuple(child.pid, boot)[0] == actual
        assert child.poll() is None and inode(book / LOCK) == lock_id
        verify_held_lock(book)
        assert not select.select([child.stdout], [], [], 0)[0]
        assert inode(book / HEAD) == old_id and (book / HEAD).read_bytes() == old
        prep_pin = durable_once(case, PREPARED, prep_raw)
        receipt["preparedSha256"] = prep_pin
        receipt["preparedDurableMonotonicNs"] = time.monotonic_ns()
        # This pin is independently retained in the owner's own process
        # before release, and separately written to its private evidence.
        durable_once(logs, label + ".pre-held.json", lf(receipt))
        switches = row["release"]
        if switches == "no":
            assert process_tuple(child.pid, boot)[0] == actual
            child.kill()  # exactly the single owned terminal witness
        else:
            release = dict(schemaVersion=1, kind="syntheticPaperRestartRelease",
                           intentSha256=intent_pin, preparedSha256=prep_pin, nonce=intent["nonce"])
            if switches == "canonicalWithNonceFromOtherAttempt":
                release["nonce"] = "0e30a224000000000000000000000003"
            release_raw = lf(release)
            if switches == "canonicalTokenMissingFinalLF":
                release_raw = release_raw[:-1]
            if switches == "canonicalTokenFollowedBySecondLF":
                release_raw += b"\n"
            if switches == "emptyEOF":
                release_raw = b""
            receipt["releaseMonotonicNs"] = time.monotonic_ns()
            assert receipt["releaseMonotonicNs"] >= receipt["preparedDurableMonotonicNs"]
            close_release(child, release_raw)
        if row["mode"] == "stopAfterCommit":
            after = time.monotonic()+8
            marker = prepare_bytes(child.stderr.fileno(), after, 1024)
            assert data(marker) == dict(schemaVersion=1, kind="syntheticPaperRestartPostCommit",
                intentSha256=intent_pin, preparedSha256=prep_pin, nonce=intent["nonce"], nextSha256=p["nextSha256"])
            waiter(child, after)
            observed, kernel_state = process_tuple(child.pid, boot)
            assert observed == actual and kernel_state in "Tt" and child.poll() is None
            assert not select.select([child.stdout], [], [], 0)[0]
            verify_held_lock(book)
            assert sha((book / HEAD).read_bytes()) == p["nextSha256"] and inode(book / HEAD) != old_id
            receipt["stoppedBeforeAck"] = True
            child.kill()
        stdout, stderr_tail, rc = terminal_bytes(child)
        stderr = prep_raw+marker+stderr_tail
        receipt.update(actualExit=rc, stdoutEof=True, stderrEof=True,
            resultMonotonicNs=time.monotonic_ns(), stdout=[len(stdout),sha(stdout)], stderr=[len(stderr),sha(stderr)])
    except BaseException:
        # Keep the bytes physically captured so far as an incomplete private
        # observation, never as a terminal. Clean up only the owned child.
        durable_once(logs,label+".incomplete.json",lf(receipt))
        for key, blob in [("prep",prep_raw),("release",release_raw),("marker",marker),("stdout",stdout),("stderr",stderr)]:
            durable_once(logs,label+".incomplete-"+key,blob)
        raise
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=3)
        if not child.stdin.closed:
            child.stdin.close()
        child.stdout.close(); child.stderr.close()

    assert rc == int(row["actualWaitExit"])
    assert inode(book / LOCK) == lock_id
    current = (book / HEAD).read_bytes()
    if row["readSelectedBook"] == "r8":
        assert current == roles["reference/historical-committed-r8.json"]
        assert (len(current),sha(current))==(p["nextBytes"],p["nextSha256"])
        assert inode(book / HEAD) != old_id
    else:
        assert current == old and inode(book / HEAD) == old_id
    ack_pin = "none"
    if row["ownerDisposition"] == "ownedCleanBothEOF":
        assert stdout == lf(dict(schemaVersion=1, kind="syntheticPaperRestartAck", intentSha256=intent_pin,
            preparedSha256=prep_pin, nonce=intent["nonce"], priorSha256=OLD, nextSha256=p["nextSha256"], nextBytes=p["nextBytes"]))
        assert stderr == prep_raw and rc==0
        durable_once(case, STDOUT, stdout)
        durable_once(case, STDERR, stderr)
        terminal = dict(schemaVersion=1, kind="syntheticPaperRestartOriginalTerminal",
            intentSha256=intent_pin, preparedSha256=prep_pin, nonce=intent["nonce"],
            bootId=actual[0],pid=actual[1],startTicks=actual[2],waitExit=rc,stdoutEof=True,stderrEof=True,
            stdout=receipt["stdout"],stderr=receipt["stderr"])
        ack_pin = durable_once(case, TERMINAL, lf(terminal))
    else:
        assert stdout == b"" and stderr == prep_raw + (RELEASE_FAULT if rc==1 else marker)
    for name, raw in (("stdout",stdout),("stderr",stderr),("release",release_raw),
                      ("owner.json",lf(receipt)),("book.raw",current),("intent.raw",intent_raw),("prepared.raw",prep_raw)):
        durable_once(logs, label+"."+name, raw)
    if ack_pin!="none":
        durable_once(logs,label+".terminal.raw",(case/TERMINAL).read_bytes())
    # Remove only the exact owned staging leafs before independent inspection.
    for file in INGRESS:
        (ingress/file).unlink()
    ingress.rmdir()
    return root, intent_pin, prep_pin, ack_pin


def inspection(command, label, root, pins, report, logs, roles, opens):
    assert not (root/"approved-ingress").exists()
    CHECKED(label, [*map(str,command), "inspect-restart-outcome", str(root/BOOK), str(root/CASE), *pins],
            root, logs, roles["expected/report-"+report+".txt"], b"", 0, opens)


def paths(*roles):
    return [f"{CASE}/{name}" for name in roles]


BOOK_OPEN = [f"{BOOK}/{LOCK}",f"{BOOK}/{HEAD}"]
BASE_OPEN = paths(INTENT, PREPARED)+BOOK_OPEN
def main():
    dotnet, dll, empty_feed, out = (Path(s).resolve() for s in sys.argv[1:])
    tree = os.environ["EGM_RESTART_EXACT_SOURCE_TREE"]
    guard = os.environ["EGM_RESTART_GUARD_SHA256"]
    assert len(tree)==40 and len(guard)==64 and empty_feed.is_file()
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    os.umask(0o077)
    out.mkdir(mode=0o700)
    work, logs = out/"work", out/"observed"
    work.mkdir(); logs.mkdir()
    roles = checked_input()
    rows = tsv(roles["expected/enrollment-plans.tsv"])
    assert len(rows)==7 and len({x["nonce"] for x in rows})==7
    command = (dotnet,dll)
    actual = {}
    for row in rows:
        label = row["profile"]
        root,*pins = actual[label] = simulate(command,row,roles,tree,guard,work,logs,boot)
        report = ("prior-unconfirmed" if row["readSelectedBook"]=="r5" else
                  "new-ack" if row["originalAck"]=="verified" else "new-no-ack")
        extra = paths(TERMINAL, STDOUT, STDERR) if report=="new-ack" else []
        inspection(command,"after-"+label,root,pins,report,logs,roles,BASE_OPEN+extra)

    check_comparisons(command,tree,guard,actual,roles,work,logs,empty_feed,boot)
    out_counts = dict(ownedAttempts=7, inMemoryNativeApply=21, measuredSavedSuccessors=2,
                      verifiedOriginalAcknowledgements=1, readOnlyComparisons=19, recoveryNativeApply=0)
    durable_once(logs,"summary.json",lf(out_counts))
    print("Paper restart outcome: 7 native attempts / 21 staged Apply / 2 saved successors / 1 original ACK / 19 verifier controls.")
    print("Before-release r5 and post-sync-no-ACK r8 are distinct actual saved states; all inspections no child, write or retry.")


def typed_bridge(command, empty_feed, evidence, p, i, intent_pin, bad_book, out):
    """Same codec authorizes syntax, new production lineage refuses semantics."""
    work = evidence / "typed-proof"
    work.mkdir()
    (work / "Probe.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework><OutputType>Exe</OutputType><Nullable>enable</Nullable><TreatWarningsAsErrors>true</TreatWarningsAsErrors></PropertyGroup></Project>\n')
    (work / "Program.cs").write_text(r"""
using System;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Text.Json;

static void Need(bool value)
{
    if (!value) throw new Exception("Scoped restart proof failed.");
}
const BindingFlags Hidden = BindingFlags.Static | BindingFlags.NonPublic;
var assembly = Assembly.LoadFrom(args[0]);
var app = assembly.GetType("HydrationAuthority")!;
var codec = assembly.GetType("Egm.Replay.HydrationWire")!.GetMethod("Decode", Hidden)!;
var decode = app.GetMethod("ParseRestart", Hidden)!;
var intentType = app.GetNestedType("RestartIntent", BindingFlags.NonPublic)!;
var intent = decode.MakeGenericMethod(intentType).Invoke(null, [File.ReadAllBytes(args[1]),2048])!;
var prepare = app.GetMethod("ReadRestartPrepared", Hidden)!;
var inspect = app.GetMethod("InspectPreparedSuccessor", Hidden)!;
var prep = prepare.Invoke(null, [File.ReadAllBytes(args[2]),intent,args[3]])!;
var candidate = File.ReadAllBytes(args[4]);
var observed = Convert.ToHexStringLower(SHA256.HashData(candidate));
Need(observed == args[5]);
var parsed = codec.Invoke(null,[candidate,2])!;
var prior = (string?)parsed.GetType().GetProperty("PredecessorSha256")!.GetValue(parsed);
Need(prior == new string('0',64));
try { _ = inspect.Invoke(null,[candidate,prep]); }
catch (TargetInvocationException e) when (e.InnerException is InvalidDataException)
{
    Console.WriteLine("Correct rebound raw hash and existing native shape admitted; successor rejected solely by typed predecessor.");
    return;
}
throw new Exception("Wrong prior was allowed.");
""")
    proof_input = evidence / "typed-input"
    proof_input.mkdir()
    changed = dict(p)
    changed["nextSha256"] = sha(bad_book)
    changed["nextBytes"] = len(bad_book)
    good = {
        "intent.json": i, "prepared.json": lf(changed), "head.json": bad_book,
    }
    for name, raw in good.items():
        durable_once(proof_input, name, raw)
    build = work / "artifacts"
    stages = (
        ("restore", (command[0],"restore",work/"Probe.csproj","--configfile",empty_feed,"-p:ArtifactsPath="+str(build),
                     "-p:NuGetAudit=false","-p:RestoreIgnoreFailedSources=false","-m:1","-nr:false")),
        ("build", (command[0],"build",work/"Probe.csproj","--no-restore","-c","Release","--artifacts-path",build,
                   "-p:UseSharedCompilation=false","--warnaserror","-m:1","-nr:false")),
        ("raw", (command[0],build/"bin/Probe/release/Probe.dll",command[1],proof_input/"intent.json",
                 proof_input/"prepared.json",intent_pin,proof_input/"head.json",sha(bad_book))),
    )
    for label, call in stages:
        child = subprocess.Popen(call, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=work)
        try:
            stdout, stderr, rc = terminal_bytes(child, caps=(8192,4096), time_limit=20)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)
            child.stdout.close()
            child.stderr.close()
        durable_once(out,"i09-"+label+".stderr",stderr)
        durable_once(out,"i09-"+label+".stdout",stdout)
        durable_once(out,"i09-"+label+".status",f"{rc}\n".encode())
        assert rc==0 and stderr==b"", (label,stdout,stderr)
        if label=="raw":
            assert stdout == b"Correct rebound raw hash and existing native shape admitted; successor rejected solely by typed predecessor.\n"


def check_comparisons(command,tree,guard,actual,roles,work,logs,feed,boot):
    rows = tsv(roles["expected/inspection-faults.tsv"])
    assert len(rows)==19
    prepared_original = (actual["pre-release"][0]/CASE/PREPARED).read_bytes()
    for n, control in enumerate(rows,1):
        number=f"I{n:02d}"
        assert control["id"]==number
        base, ip, pp, tp=actual[control["profile"]]
        report=control["expectedOutput"]
        root=work/number
        shutil.copytree(base,root)
        case, book=root/CASE,root/BOOK
        intent, prepared=case/INTENT,case/PREPARED
        terminal=case/TERMINAL
        opens=list(BASE_OPEN)
        lock=None
        if n==1:
            intent.unlink()
            opens=[]
            tp="none"
        elif n==2:
            pp="none"
            opens=paths(INTENT)
            tp="none"
        elif n==3:
            pp="0"*64
            opens=paths(INTENT, PREPARED)
            tp="none"
        elif n==4:
            prepared.unlink()
            pp=durable_once(case,PREPARED,prepared_original)
            assert pp==actual["pre-release"][2] and data(prepared_original)["nextSha256"]==R8
            opens=paths(INTENT, PREPARED)
            tp="none"
        elif n in (5,7):
            content=data(intent.read_bytes())
            if n==5:
                content["scope"][2]=None
            else:
                content["ingress"][2]="0"*64
            intent.unlink()
            ip=durable_once(case,INTENT,lf(content))
            opens=paths(INTENT)
            tp="none"
        elif n==6:
            content=data(prepared.read_bytes())
            content["priorSha256"]="0"*64
            prepared.unlink()
            pp=durable_once(case,PREPARED,lf(content))
            opens=paths(INTENT, PREPARED)
            tp="none"
        elif n in (8,11):
            (book/HEAD).unlink()
            durable_once(book,HEAD,roles["input/original-committed-r5.json"])
            if n==8:
                tp="none"
            else:
                opens+=paths(TERMINAL, STDOUT, STDERR)
        elif n==9:
            actual_r8=roles["reference/historical-committed-r8.json"]
            corrupt=actual_r8.replace(OLD.encode(),b"0"*64,1)
            assert corrupt!=actual_r8 and len(corrupt)==len(actual_r8)
            # Only the pure production codec/lineage seam sees this rebound
            # control; no staged writer, store or intrusion reproduction.
            typed_bridge(command,feed,root,data(prepared.read_bytes()),intent.read_bytes(),ip,corrupt,logs)
            continue
        elif n==10:
            clean=actual["clean-ack"][0]/CASE
            for name in (TERMINAL,STDOUT,STDERR):
                durable_once(case,name,(clean/name).read_bytes())
            tp="none"
        elif n in (12,13,14,17,18):
            claim=data(terminal.read_bytes())
            if n==12:
                claim["stdoutEof"]=False
            elif n==13:
                claim["stderrEof"]=False
            elif n==14:
                claim["waitExit"]=1
            elif n==17:
                claim["nonce"]=data(prepared_original)["nonce"]
            else:
                claim["preparedSha256"]=actual["pre-release"][2]
            terminal.unlink()
            tp=durable_once(case,TERMINAL,lf(claim))
            opens+=paths(TERMINAL)
        elif n==15:
            (case/STDOUT).unlink()
            opens+=paths(TERMINAL)
        elif n==16:
            raw=(case/STDOUT).read_bytes()
            assert raw.endswith(b"\n")
            (case/STDOUT).unlink()
            durable_once(case,STDOUT,raw[:-1])
            opens+=paths(TERMINAL,STDOUT)
        elif n==19:
            lock=(book/LOCK).open("rb")
            fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            opens=paths(INTENT,PREPARED)+BOOK_OPEN[:1]
            tp="none"
        else:
            raise AssertionError(f"unexpected control {n}")
        try:
            inspection(command,number,root,(ip,pp,tp),report,logs,roles,opens)
        finally:
            if lock:
                fcntl.flock(lock.fileno(),fcntl.LOCK_UN)
                lock.close()


if __name__ == "__main__":
    main()
