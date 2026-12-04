"""Opt-in Linux PTY, real native stop, and saved outcome process cuts."""

import argparse
import base64
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"ops"))
from local_paper_stop_guard import Console, old_cases, sha, snapshot
import local_paper_stop as control
from paper_clocked_pilot import runtime_inventory

OPERATOR = ROOT/"ops/local_paper_stop.py"
INSPECTOR = ROOT/"ops/inspect_local_stop_case.py"
HELPERS = ROOT/"ops"
GUARD_MARK = b"TEST CUT"


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")+b"\n"


def native_line(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")+b"\n"


def record(case, phase):
    return json.loads((case/(phase+".json")).read_bytes())


def raw_line(obj, key="nativeLine"):
    raw = base64.b64decode(obj[key], validate=True)
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1
    return raw


def edit(case, phase, change):
    # Attacker rehashes the full suffix to make validation test semantics,
    # not just a superficial mismatch against one unchanged SHA-256.
    previous = None
    for name in ("reservation", "opening", "intent", "terminal"):
        path = case/(name+".json")
        if not path.exists():
            continue
        obj = json.loads(path.read_bytes())
        if name == phase:
            change(obj)
        obj["previousEnvelopeSha256"] = previous
        raw = canonical(obj)
        path.write_bytes(raw)
        previous = sha(raw)


def edit_wire(container, field, mutate):
    body = container["body"]
    obj = json.loads(raw_line(body, field))
    mutate(obj)
    raw = native_line(obj)
    body[field] = base64.b64encode(raw).decode("ascii")
    body[field+"Sha256"] = sha(raw)


def reached_preview(c):
    c.until(rb"Current revision 2: entries open.*Buy B partially filled, cancel not pending.")
    c.until(rb"Choose pause or drain")


def choose(c, mode):
    reached_preview(c)
    mode = mode.encode("ascii")
    c.write(mode+b"\n")
    nonce = c.until(rb"Type "+mode+rb" ([a-f0-9]{12}) to confirm")[1]
    c.write(mode+b" "+nonce+b"\n")
    return nonce


def kill_held(c):
    c.until(GUARD_MARK)
    os.kill(c.pid, signal.SIGKILL)
    return c.wait(-signal.SIGKILL)


def compare_independent(case, branch, oracle):
    before = json.loads(raw_line(record(case, "opening")["body"]))
    intent = record(case, "intent")["body"]
    terminal = record(case, "terminal")["body"]
    command = raw_line(intent, "ipcLine")
    after = json.loads(raw_line(terminal))
    exact = oracle[branch]
    assert before["actions"] == [snapshot(x) for x in exact["nativeActions"][:2]]
    assert after["actions"] == [snapshot(x) for x in exact["nativeActions"][2:]]
    assert after["terminalFrame"] == exact["terminalFrame"]
    assert after["riskSha256"] == exact["nativeRiskReportSha256"]
    assert before["nonce"] == json.loads(command)["nonce"] == after["nonce"]
    assert intent["ipcLineSha256"] == sha(command) != after["commandSha256"]
    assert intent["nativeCommandSha256"] == after["commandSha256"] == sha(command[:-1])
    assert terminal["observer"] == dict(exitCode=0, stdoutEof=True, stderrEof=True,
                                         stderrBytes=0, stderrSha256=sha(b""))
    return before, after


def snapshot_directory(path):
    return {item.name: (item.stat().st_mode, item.stat().st_mtime_ns, item.read_bytes())
            for item in path.iterdir()}


def reservation_pin_guard():
    """Run the recorder up to its first Popen. Never run a native child."""
    import local_paper_stop_case as cases

    class Cut(Exception):
        pass

    def recorder(target, *, cut="launch", record_case=True, acknowledge=True):
        arguments = [str(OPERATOR), "unused-build", "a"*64, "/unused/dotnet", "b"*64, "c"*64]
        if record_case:
            arguments.extend(["--record", str(target)])
        if acknowledge:
            arguments.append("--print-reservation-sha")
        publish = cases.publish
        boundary = None

        def stop_at(name):
            nonlocal boundary
            assert name == cut
            # Read the underlying file at the boundary, before Python flushes at exit.
            boundary = os.pread(stdout.fileno(), 8192, 0)
            raise Cut

        def published(fd, phase, raw):
            publish(fd, phase, raw)
            if cut == "published":
                assert phase == "reservation"
                stop_at("published")

        def launch(*args, **kwargs):
            stop_at("launch")

        # Stand in only for external preflight prerequisites and cut at Popen.
        # The real recorder, private writer, staging and reader all run.
        with TemporaryFile("w+") as stdout, TemporaryFile("w+") as stderr, \
                redirect_stdout(stdout), redirect_stderr(stderr), patch.object(sys, "argv", arguments), \
                patch.object(control, "foreground_terminal", return_value=1), \
                patch.object(control, "ready_runtime"), patch.object(control, "inputs", return_value={}), \
                patch.object(cases, "publish", published), patch.object(subprocess, "Popen", launch):
            try:
                result = control.main()
            except Cut:
                return boundary
            except SystemExit as error:
                result = error.code
            assert result == 2 and boundary is None
            stdout.seek(0)
            stderr.seek(0)
            assert stderr.read() and not stdout.read()
            return None

    def inspect(target, *args, refused=False):
        result = subprocess.run([sys.executable, "-EB", str(INSPECTOR), str(target), *args],
                                capture_output=True, check=False, timeout=5)
        if refused:
            assert result.returncode == 2 and not result.stdout and b"outcome unavailable" in result.stderr
        else:
            assert result.returncode == 0 and not result.stderr
        return result.stdout

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        a, b = root/"A", root/"B"
        option = "--expected-reservation-sha"
        pins = []
        for target in (a, b):
            output = recorder(target)
            assert [item.name for item in target.iterdir()] == ["reservation.json"]
            obj = record(target, "reservation")
            digest = sha((target/"reservation.json").read_bytes())
            prefix = f"Local Stop Case {obj['caseId']} reserved. This does not establish child start.\n"
            assert output == (prefix + f"Local Stop Case reservation envelope SHA-256: {digest}\n").encode()
            before = snapshot_directory(target)
            plain = inspect(target)
            message = f"Reservation bytes match the supplied SHA-256: {digest}.\n".encode()
            pinned = inspect(target, option, digest)
            assert pinned.count(message) == 1 and pinned.replace(message, b"") == plain
            assert b"No recorded conclusion" in plain and b"No saved opening exposure" in plain
            assert snapshot_directory(target) == before
            pins.append(digest)
        assert pins[0] != pins[1]
        inspect(a, option, pins[1], refused=True)
        inspect(b, option, pins[0], refused=True)
        inspect(a, option, pins[0], "--expected-terminal-sha", pins[0], refused=True)
        assert recorder(a) is None  # Occupied target: no reservation acknowledgment.
        assert recorder(a, record_case=False) is None  # Explicit flag requires --record.

        silent = root/"silent"
        assert recorder(silent, cut="published") == b""
        assert (silent/"reservation.json").is_file()
        default = root/"default"
        expected = recorder(default, acknowledge=False)
        case_id = record(default, "reservation")["caseId"]
        assert expected == f"Local Stop Case {case_id} reserved. This does not establish child start.\n".encode()
        assert recorder(default, record_case=False, acknowledge=False) == b""

        case_id = record(a, "reservation")["caseId"]
        edit(a, "reservation", lambda value: value["body"].update(buildInventorySha256="d"*64))
        assert record(a, "reservation")["caseId"] == case_id
        inspect(a, option, pins[0], refused=True)
        inspect(a, option, sha((a/"reservation.json").read_bytes()))

        # Known empty-write terminal for digest-domain checks only. This reader
        # fixture uses the real envelope writer and makes no native policy claim.
        with cases.reserve(root/"closed", "a"*64, "b"*64, "c"*64) as saved:
            start = saved.previous
            end = saved.no_send()
        closed = root/"closed"
        assert end == sha((closed/"terminal.json").read_bytes()) != start
        plain_end = inspect(closed, "--expected-terminal-sha", end)
        both = inspect(closed, option, start, "--expected-terminal-sha", end)
        assert b"Matches supplied independent terminal pin" in both
        assert both.replace(f"Reservation bytes match the supplied SHA-256: {start}.\n".encode(), b"") == plain_end
        inspect(closed, option, end, "--expected-terminal-sha", start, refused=True)
        inspect(closed, option, start, "--expected-terminal-sha", start, refused=True)
        edit(closed, "terminal", lambda value: value["body"].update(ownedChildReaped=False))
        inspect(closed, option, start, "--expected-terminal-sha", sha((closed/"terminal.json").read_bytes()),
                refused=True)
        (b/"opening.json").write_bytes(b"{}\n")
        (b/"opening.json").chmod(0o600)
        inspect(b, option, pins[1], refused=True)
    print("PASS reservation acknowledgment before Popen, pre-ack cut, default output, independent pins and refusals")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("dotnet", type=Path)
    parser.add_argument("proof", type=Path)
    args = parser.parse_args()
    host, build, out = args.dotnet.resolve(strict=True), args.build.resolve(strict=True), args.proof.resolve()
    assert not out.is_relative_to(ROOT)
    os.umask(0o077)
    out.mkdir(mode=0o700)
    native_pin = sha("".join(f"{sha((build/n).read_bytes())}  {n}\n" for n in control.MEMBERS).encode())
    cli_args = [str(build), native_pin, str(host), sha(host.read_bytes()), runtime_inventory(host)]
    oracle = old_cases(host, build)

    spy = out/"read-only-spy.py"
    spy.write_text(f'''import os, sys, subprocess
sys.path.insert(0, {str(HELPERS)!r})
import inspect_local_stop_case as inspect
def refused(*a,**kw):
    raise AssertionError("inspector attempted child or terminal access")
subprocess.Popen = os.fork = os.system = os.isatty = os.tcgetpgrp = refused
open_real = os.open
allowed = {set(("reservation.json", "opening.json", "intent.json", "terminal.json"))!r}
def read_only(path, flags, *a, **kw):
    assert flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC) == 0
    if "dir_fd" in kw:
        assert os.fspath(path) in allowed or flags & os.O_DIRECTORY
    else:
        assert os.fspath(path) == "/"
    return open_real(path, flags, *a, **kw)
os.open = read_only
raise SystemExit(inspect.main())
''')

    def inspect(case, pin=None, *, reservation=None, code=0, spy_process=False):
        env = {"PATH": str(out/"empty-path"), "HOME": str(out), "LANG": "C", "LC_ALL": "C"}
        cmd = [sys.executable, "-EB", str(spy if spy_process else INSPECTOR), str(case)]
        if pin is not None:
            cmd += ["--expected-terminal-sha", pin]
        if reservation is not None:
            cmd += ["--expected-reservation-sha", reservation]
        result = subprocess.run(cmd, cwd=out, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=4)
        assert result.returncode == code, (case, result)
        if code:
            assert not result.stdout and b"outcome unavailable" in result.stderr
            return result.stderr
        assert not result.stderr and b"synthetic paper only" in result.stdout
        return result.stdout

    def open_pty(case, hook=None, *, acknowledge=False):
        options = ["--print-reservation-sha"] if acknowledge else []
        if hook is None:
            return Console([str(OPERATOR), *cli_args, "--record", str(case), *options])
        return Console([str(script), hook, str(out/(case.name+"-trace")), *cli_args, "--record", str(case), *options])

    cases = {}
    for mode in ("pause", "drain"):
        case = out/mode
        cases[mode] = case
        with open_pty(case, acknowledge=True) as c:
            challenge = choose(c, mode)
            result = c.wait(0)
        final = sha((case/"terminal.json").read_bytes())
        assert re.search(rb"Local Stop Case terminal envelope SHA-256: ([a-f0-9]{64})", result)[1].decode() == final
        start = sha((case/"reservation.json").read_bytes())
        assert result.count(f"reservation envelope SHA-256: {start}".encode()) == 1
        assert f"Reservation bytes match the supplied SHA-256: {start}.".encode() in inspect(
            case, final, reservation=start, spy_process=True)
        compare_independent(case, mode, oracle)
        untouched = snapshot_directory(case)
        assert all(stat.S_IMODE(item[0]) == 0o600 and challenge not in item[2] for item in untouched.values())
        raw = inspect(case, final, spy_process=True)
        assert b"Matches supplied independent terminal pin" in raw
        assert (b"3 held, 1 reserved buy; B remains working; unresolved exposure" in raw) == (mode == "pause")
        assert (b"0 held, 0 reserved buy; no working order" in raw) == (mode == "drain")
        assert (b"cancellation requested" in raw) == (mode == "drain")
        assert b"F2 buy fill left 3 held and 1 reserved" in raw
        plain = inspect(case)
        assert b"Local recorded content only" in plain and b"Matches supplied" not in plain
        assert snapshot_directory(case) == untouched
        inspect(case, "0"*64, code=2)
        inspect(case, record(case,"intent")["body"]["ipcLineSha256"], code=2)
        inspect(case, record(case,"intent")["body"]["nativeCommandSha256"], code=2)
        inspect(case, json.loads(raw_line(record(case,"terminal")["body"]))["terminalFrame"]["snapshotSha256"], code=2)
        (out/(mode+"-inspected.txt")).write_bytes(raw)
    assert record(cases["pause"],"reservation")["caseId"] != record(cases["drain"],"reservation")["caseId"]
    # Exercise the genuine entry from a fresh helper tree with no .pyc files,
    # using neither -B nor a bytecode-disabling environment variable.
    fresh = out/"fresh reader helpers"/"ops"
    shutil.copytree(HELPERS, fresh, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    def helper_inventory():
        return {file.relative_to(fresh): (file.stat().st_mode, file.stat().st_mtime_ns,
                                         sha(file.read_bytes()) if file.is_file() else None)
                for file in fresh.rglob("*")}
    no_bytecode = helper_inventory()
    untouched_case = snapshot_directory(cases["drain"])
    for flags in (["-E"], []):
        args = [sys.executable, *flags, str(fresh/INSPECTOR.name), str(cases["drain"])]
        result = subprocess.run(args, cwd=out, stdin=subprocess.DEVNULL, capture_output=True, timeout=4,
                                env={"PATH": str(out/"empty-path"), "HOME": str(out), "LANG": "C"})
        assert result.returncode == 0 and not result.stderr
        assert result.stdout == inspect(cases["drain"])
        assert helper_inventory() == no_bytecode and snapshot_directory(cases["drain"]) == untouched_case
    # The exact old double-root alias wrote inside a dummy checkout because
    # / and // walk to the same POSIX directory but differ lexically.
    # Exercise both refusal paths only against this copied disposable helper.
    isolated = fresh.parent
    assert not (isolated/"dummy case").exists()
    script_text = r"""
from pathlib import Path
import sys
root = Path(sys.argv[1])
sys.path.insert(0, str(root/"ops"))
from local_paper_stop_case import read_case, reserve
target = root/"dummy case"
alias = Path("//"+str(target).lstrip("/"))
assert alias.anchor == "//"
for bad in (target, alias):
    try:
        with reserve(bad, *("a"*64 for _ in range(3))):
            raise AssertionError("reserve reached the inside of the dummy checkout")
    except ValueError:
        pass
assert not target.exists()
outside = Path("ordinary outside case")
with reserve(outside, *("a"*64 for _ in range(3))):
    pass
assert read_case(outside)["status"] == "notConcluded"
try:
    read_case(Path("//"+str(outside.absolute()).lstrip("/")))
except ValueError:
    pass
else:
    raise AssertionError("ambiguous POSIX root accepted by inspector")
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", script_text, str(isolated)],
                   cwd=out, check=True, timeout=4)
    assert not (isolated/"dummy case").exists() and helper_inventory() == no_bytecode
    legacy = out/"inspect"
    legacy.mkdir(mode=0o700)
    for name in control.MEMBERS:
        shutil.copyfile(build/name, legacy/name)
    legacy_wrapper = out/"legacy-build-named-inspect.py"
    legacy_wrapper.write_text(f"""import os,sys
sys.path.insert(0,{str(HELPERS)!r})
import local_paper_stop as c
os.chdir({str(out)!r})
raise SystemExit(c.main())
""")
    with Console([str(legacy_wrapper), "inspect", *cli_args[1:]]) as c:
        choose(c, "pause")
        preserved = c.wait(0)
        assert b"Pause applied once" in preserved and b"Local Stop Case" not in preserved
    assert set(p.name for p in legacy.iterdir()) == set(control.MEMBERS)
    print("PASS two real PTYs with independent native per-row oracle, closed wire and digest domains, fresh read-only inspection without -B and old syntax", flush=True)

    script = out/"owned-process-cuts.py"
    script.write_text(f'''import json, os, pty, signal, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, {str(HELPERS)!r})
import local_paper_stop as c
import local_paper_stop_case as s
mode, trace = sys.argv[1:3]
del sys.argv[1:3]
target = Path(trace)
original_publish = s.publish
real_link = os.link
real_write = os.write
real_child = subprocess.Popen
real_pipe = c.pipe_identity
real_read = c.read_pipe
command_fd = None
def marker(label, raw):
    target.with_name(target.name+"-"+label).write_bytes(raw)
def fence():
    print("TEST CUT", flush=True)
    signal.pause()
def spawn(args, *a, **kw):
    child = real_child(args, *a, **kw)
    marker("spawn", str(child.pid).encode())
    return child
def pipe(p):
    global command_fd
    identity = real_pipe(p)
    command_fd = identity[0]
    return identity
def write(fd, raw):
    if fd == command_fd:
        p = target.with_name(target.name+"-write")
        with p.open("ab") as f:
            f.write(raw)
    return real_write(fd, raw)
def read(*a, **kw):
    data = real_read(*a, **kw)
    if mode == "bad-opening" and kw.get("opening"):
        data = json.loads(data)
        data["current"]["workingOrder"]["cancelPending"] = 0
        return c.wire(data)
    if not kw.get("opening"):
        marker("actual-native-terminal", data+b"\\n")
        if mode == "after-apply":
            fence()
        if mode == "bad-final":
            obj = json.loads(data)
            obj["terminal"]["held"] = False
            return c.wire(obj)
    return data
def publish(fd, phase, raw):
    if phase == "terminal" and mode in ("before-publication", "after-publication"):
        def staged(*a, **kw):
            if mode == "before-publication":
                fence()
            real_link(*a, **kw)
            fence()
        os.link = staged
        try:
            original_publish(fd, phase, raw)
        finally:
            os.link = real_link
        return
    original_publish(fd, phase, raw)
    if phase == "intent":
        if mode == "before-write":
            fence()
        if mode == "intent-uncertain":
            raise OSError("test-only observer loss after the intent publication")
        if mode == "expired":
            time.sleep(2.2)
        if mode == "tty-moved":
            master, slave = pty.openpty()
            os.dup2(slave, 1)
            os.close(slave)
    if phase == "reservation" and mode == "reservation-only":
        fence()
    if phase == "terminal" and mode == "final-uncertain":
        raise OSError("test-only observer loss after the final publication")
s.publish = publish
c.subprocess.Popen = spawn
c.pipe_identity = pipe
os.write = write
c.read_pipe = read
if mode == "expired":
    c.DECISION_SECONDS = 2
raise SystemExit(c.main())
''')

    rzero = out/"reservation-only"
    with open_pty(rzero, "reservation-only") as c:
        output = kill_held(c)
        assert b"Choose pause or drain" not in output
    local = inspect(rzero)
    assert b"No recorded conclusion" in local and b"No saved opening exposure" in local
    assert not (out/"reservation-only-trace-spawn").exists()

    live = out/"waiting"
    with open_pty(live, "recorded") as c:
        reached_preview(c)
        waiting = inspect(live)
        assert b"No recorded conclusion" in waiting and b"2 held, 2 reserved" in waiting
        # A second actual PTY may not create or run another child for the selected case.
        with Console([str(script), "race", str(out/"second-race"), *cli_args, "--record", str(live)]) as contender:
            result = contender.wait(2)
            assert b"unconfirmed" in result and b"Choose pause or drain" not in result
        assert not (out/"second-race-spawn").exists()
        c.write(b"\x04")
        output = c.wait(2)
        assert b"Control not sent" in output
    found = inspect(live)
    assert b"original local supervisor recorded no command write" in found
    assert not (out/"waiting-trace-write").exists()
    assert "intent" not in [p.stem for p in live.iterdir()]

    for mode in ("expired", "tty-moved", "intent-uncertain", "final-uncertain", "bad-final"):
        case = out/mode
        with open_pty(case, mode) as c:
            choose(c, "drain")
            output = c.wait(2)
        saved = inspect(case)
        assert (b"original local supervisor recorded no command write" in saved) == (mode in ("expired", "tty-moved"))
        assert (b"terminal envelope" in output) == (mode in ("expired",))  # moved stdout cannot acknowledge to old tty
        assert (b"may have been sent. Outcome unknown" in saved) == (mode in ("intent-uncertain", "bad-final"))
        assert (b"0 held, 0 reserved" in saved) == (mode == "final-uncertain")
        assert (out/(mode+"-trace-write")).exists() == (mode in ("bad-final", "final-uncertain"))
        if output.find(b"unconfirmed") >= 0:
            assert b"Control not sent" not in output
        if mode in ("bad-final", "final-uncertain"):
            real = json.loads((out/(mode+"-trace-actual-native-terminal")).read_bytes())
            assert real["terminalFrame"] == oracle["drain"]["terminalFrame"]
    bad_open = out/"bad-opening"
    with open_pty(bad_open, "bad-opening") as c:
        refused = c.wait(2)
        assert b"Choose pause or drain" not in refused
    assert not (bad_open/"opening.json").exists() and not (out/"bad-opening-trace-write").exists()
    assert b"original local supervisor recorded no command write" in inspect(bad_open)
    assert b"No saved opening exposure" in inspect(bad_open)
    print("PASS persistent RO, explicit no write after invalid opening/EOF/real expiry/foreground change, contention and uncertain storage", flush=True)

    unknown_remainders = []
    for mode in ("before-write", "after-apply", "before-publication", "after-publication"):
        case = out/mode
        with open_pty(case, mode) as c:
            choose(c,"drain")
            killed = kill_held(c)
            assert b"terminal envelope SHA-256" not in killed
            assert b"Drain applied" not in killed
        seen = inspect(case, spy_process=True)
        start = sha((case/"reservation.json").read_bytes())
        pinned = inspect(case, reservation=start, spy_process=True)
        assert pinned.replace(f"Reservation bytes match the supplied SHA-256: {start}.\n".encode(), b"") == seen
        if mode == "after-publication":
            assert os.path.samefile(case/"terminal.json", case/".terminal.pending")
            assert b"recorded synthetic Drain applied" in seen
            assert b"Local recorded content only" in seen
        else:
            assert b"Drain may have been sent. Outcome unknown" in seen
            assert b"2 held, 2 reserved" in seen and b"0 held" not in seen
            assert not (case/"terminal.json").exists()
            unknown_remainders.append(seen.splitlines()[1:])
        if mode == "before-publication":
            assert (case/".terminal.pending").is_file()
        write_path = out/(mode+"-trace-write")
        native_path = out/(mode+"-trace-actual-native-terminal")
        assert write_path.exists() == native_path.exists() == (mode != "before-write")
        if native_path.exists():
            actual = json.loads(native_path.read_bytes())
            command = write_path.read_bytes()
            assert command == raw_line(record(case,"intent")["body"],"ipcLine")
            assert actual["nonce"] == json.loads(command)["nonce"]
            assert actual["commandSha256"] == sha(command[:-1])
            assert actual["terminalFrame"] == oracle["drain"]["terminalFrame"]
        pristine = snapshot_directory(case)
        with Console([str(script), "no-redrive", str(out/(mode+"-retry")), *cli_args,
                      "--record", str(case)]) as c:
            refusal = c.wait(2)
            assert b"Local Stop Case publication unconfirmed" in refusal
        assert not (out/(mode+"-retry-spawn")).exists()
        assert snapshot_directory(case) == pristine
        (out/(mode+"-inspected.txt")).write_bytes(seen)
    assert len(unknown_remainders) == 3 and all(x == unknown_remainders[0] for x in unknown_remainders)
    print("PASS SIGKILL before wire and after true same-child application both stay unknown; pending and committed cuts, no redrive", flush=True)

    def clone(name, from_case=cases["drain"]):
        return Path(shutil.copytree(from_case, out/name))

    absent = out/"absent"
    absent.mkdir(mode=0o700)
    (absent/".reservation.pending").write_bytes(b"uncommitted")
    inspect(absent, code=2)
    for name, phase, mutate in (
        ("bool-schema", "terminal", lambda v: v.update(schemaVersion=True)),
        ("float-exit", "terminal", lambda v: v["body"]["observer"].update(exitCode=0.0)),
        ("missing-eof", "terminal", lambda v: v["body"]["observer"].update(stderrEof=False)),
        ("bool-held", "terminal", lambda v: edit_wire(v, "nativeLine", lambda d: d["terminal"].update(held=False))),
        ("number-cancel-pending", "opening", lambda v: edit_wire(v, "nativeLine", lambda d: d["current"]["workingOrder"].update(cancelPending=0))),
        ("wrong-choice", "intent", lambda v: v["body"].update(action="pause")),
        ("wrong-command-digest", "intent", lambda v: v["body"].update(nativeCommandSha256=v["body"]["ipcLineSha256"])),
        ("wrong-head", "opening", lambda v: edit_wire(v, "nativeLine", lambda d: d["frame"].update(snapshotSha256="1"*64))),
        ("different-native-order", "opening", lambda v: edit_wire(v, "nativeLine", lambda d: d.update(kind=d.pop("kind")))),
        ("different-custody", "reservation", lambda v: v["body"].update(launchObserved=True)),
        ("spliced-nonce", "opening", lambda v: edit_wire(v, "nativeLine",
            lambda d: d.update(nonce=json.loads(raw_line(record(cases["pause"],"opening")["body"]))["nonce"]))),
    ):
        copy = clone(name)
        edit(copy, phase, mutate)
        inspect(copy, sha((copy/"terminal.json").read_bytes()), code=2, spy_process=True)

    copy = clone("spliced-opening")
    shutil.copyfile(cases["pause"]/"opening.json", copy/"opening.json")
    edit(copy, "terminal", lambda v: None)
    inspect(copy, code=2)
    copy = clone("missing-intent-recorded")
    (copy/"intent.json").unlink()
    edit(copy, "terminal", lambda v: None)
    inspect(copy, code=2)
    copy = clone("wrong-parent")
    (copy/"terminal.json").write_bytes(canonical(record(copy,"terminal") | {"previousEnvelopeSha256":"1"*64}))
    inspect(copy, code=2)
    copy = clone("duplicate-json")
    leaf = copy/"terminal.json"
    leaf.write_bytes(leaf.read_bytes().replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1'))
    inspect(copy, code=2)
    for mode in ("symlink","fifo","hardlink","oversized","extra","bad-mode","unlinked-pending","noncanonical"):
        copy = clone(mode)
        member = copy/"terminal.json"
        expected = member.read_bytes()
        if mode in ("symlink","fifo","hardlink"):
            member.unlink()
        if mode == "symlink":
            member.symlink_to(cases["drain"]/"terminal.json")
        elif mode == "fifo":
            os.mkfifo(member,0o600)
        elif mode == "hardlink":
            os.link(cases["drain"]/"terminal.json",member)
        elif mode == "oversized":
            member.write_bytes(b"x"*(40*1024+1))
        elif mode == "extra":
            (copy/"another.json").write_bytes(b"{}\n")
        elif mode == "bad-mode":
            member.chmod(0o644)
        elif mode == "unlinked-pending":
            (copy/".terminal.pending").write_bytes(expected)
        else:
            member.write_bytes(b" "+expected)
        inspect(copy, code=2)
        if mode == "hardlink":
            member.unlink()  # Restore link count on the original unchanged test output.
    alias = out/"case-link"
    alias.symlink_to(cases["drain"], target_is_directory=True)
    inspect(alias, code=2)
    print("PASS invalid phase chains, native aliases/canonical bytes, independent wrong pins, local nonregular/extra paths refuse", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--reservation-pin"]:
        reservation_pin_guard()
    else:
        main()
