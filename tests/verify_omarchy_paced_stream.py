"""Verify the public one-command launcher starts and owns genuine paced native children."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_current_stream_advisory import EXPECTED, semantic
from verify_native_reattach_gtk import TITLES, queued

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "ops/omarchy_demo.py"
MANAGED = ("synthetic-same-run-paper", "snapshot-pipe")
HEAD, GTK = "--native-advisory-reattach-plan", "--gtk-local-advisory-reattach"
RUN = "d5b71ddd10f71fbfca862035d9c7de73bb35027f0cb8be0791596168cdee8cf3"
EPOCH = "incremental-fixture-epoch"
REPORT_SHA = "31251cfbc37b20ac2bd8b380b16427a8f5fc246eec4169540d4065e18a7a8619"
FRAME_SHA = (
    "e9d3939ec1f75c8264a7364a31350982acd6f68177eb26fcc983e5aa13552437",
    "ef2dcb816dd64a654d770fb51a4931e1a0931696df5d0e61a1c81357612794aa",
    "f1f3cef7b175140f3c52983c236a9a0e8c7be814ce1af996d5f6f8521f37f15d",
    "198ca38eb965ecca2385b3dacd76ed64bacfd5c959d60cdbca9964e3326dda74",
    "b94c7cafdfb7814649461ad57ee88c7b662ce52d67cc9f8980cbeb98d6aa7dff",
)
PROBE_DOTNET = """#!/usr/bin/env python3
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

mode = sys.argv[2]
args = sys.argv[3:]
bad = os.environ.get("EGM_PACED_PROBE_FAILURE")
real = os.environ["EGM_PACED_REAL_DOTNET"]
work = Path.cwd()
assert work.name.startswith("egm-omarchy-paced-")
assert stat.S_IMODE(work.stat().st_mode) == 0o700
record = {"mode": mode, "pid": os.getpid(), "work": str(work)}
assert Path(sys.argv[1]).parent.parent == work
assert os.readlink("/proc/self/fd/0") == "/dev/null"
if mode in ("--native-advisory-reattach-plan", "--gtk-local-advisory-reattach"):
    ids = list(map(int, args[2:4]))
    assert len(set(ids)) == 2 and min(ids) > 2
    keys = {(os.fstat(fd).st_dev, os.fstat(fd).st_ino) for fd in ids}
    assert len(keys) == 2 and all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in ids)
    assert all(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY for fd in ids)
    owned = set()
    for item in os.listdir("/proc/self/fd"):
        try:
            fd = int(item)
            m = os.fstat(fd)
        except OSError as ex:
            if ex.errno != errno.EBADF:
                raise
            continue
        if fd > 2:
            owned.add(fd)
        if (m.st_dev, m.st_ino) in keys:
            assert fd in ids
    assert owned == set(ids)
    report = Path(args[-1])
    assert report.parent == work
    record["report"] = hashlib.sha256(report.read_bytes()).hexdigest()
else:
    assert mode in ("synthetic-same-run-paper", "snapshot-pipe")
    expected = (args[:4] if mode == "synthetic-same-run-paper" else args[0:1]+args[2:3]+args[4:5])
    assert all(Path(path).parent == work for path in expected)
    record["inputs"] = [Path(path).name for path in expected]
with open(os.environ["EGM_PACED_PROBE_LOG"], "a") as trace:
    trace.write(json.dumps(record) + "\\n")
if bad == "hover-report" and mode == "synthetic-same-run-paper":
    time.sleep(45)
elif bad == "huge-report" and mode == "synthetic-same-run-paper":
    while True:
        os.write(1, b"x" * 65536)
elif bad == "huge-report-stderr" and mode == "synthetic-same-run-paper":
    while True:
        os.write(2, b"x" * 65536)
elif ((bad == "report-tail" and mode == "synthetic-same-run-paper") or
    (bad in ("stream-tail", "stream-truncated", "stream-diagnostic") and mode == "snapshot-pipe")):
    actual = subprocess.run([real, *sys.argv[1:]], capture_output=True, timeout=5)
    assert actual.returncode == 0 and actual.stdout
    raw, error = actual.stdout, actual.stderr
    if bad.endswith("-tail"):
        raw = raw[:-1] + bytes([raw[-1] ^ 1])
    if bad == "stream-truncated":
        raw = raw[:-1]
    if bad == "stream-diagnostic":
        error += b"extra diagnostic\\n"
    sys.stdout.buffer.write(raw)
    sys.stderr.buffer.write(error)
    sys.exit(0)
elif bad == "observer-row-limit" and mode == "--native-advisory-reattach-plan":
    os.write(1, b"x" * 17000)
    time.sleep(45)
elif bad == "observer-truncated" and mode == "--native-advisory-reattach-plan":
    sys.stdout.write('{"stage":"initial"')
    sys.exit(0)
elif bad == "replace-proof" and mode == "--gtk-local-advisory-reattach":
    report.write_bytes(b"not the verified report\\n")
os.execv(real, [real, *sys.argv[1:]])
"""


def command(evidence, *options, launcher=LAUNCHER):
    return [sys.executable, str(launcher), "--paced-stream", *options, str(evidence)]


def launch(evidence, cwd, env, *options, launcher=LAUNCHER, timeout=23):
    return subprocess.run(command(evidence, *options, launcher=launcher), cwd=cwd, env=env,
                          capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout)


def expect_headless(result):
    assert result.returncode == 0 and not result.stderr, result
    rows = [json.loads(row) for row in result.stdout.splitlines()]
    marks = [
        ("initial", None, 0, "noSnapshot", None),
        *[("update", rev, rev+1, "validatedSnapshot", None) for rev in range(5)],
        ("end", 4, 5, "staleLastKnown", "endOfStream"),
        ("armed", 4, 0, "staleLastKnown", None),
        ("end", 4, 0, "staleLastKnown", "endOfStream"),
    ]
    assert len(rows) == 9 and result.stdout.endswith(b"\n")
    for version, (row, (stage, rev, count, status, reason)) in enumerate(zip(rows, marks)):
        value, plan = row["value"], row["plan"]
        assert row["stage"] == stage and (value["version"], value["frames"], value["endReason"]) == (version, count, reason)
        cursor = plan["cursor"]
        assert cursor == dict(status=status, runId=RUN if rev is not None else None,
                              epoch=EPOCH if rev is not None else None, revision=rev,
                              snapshotSha256=FRAME_SHA[rev] if rev is not None else None)
        assert value["projection"]["cursor"] == cursor
        semantic(plan, rev, EXPECTED[rev] if stage == "update" else EXPECTED[0])
    return rows


def records(log, modes):
    values = [json.loads(line) for line in log.read_text().splitlines()]
    log.unlink()
    assert tuple(value["mode"] for value in values) == modes, values
    assert len(set(value["work"] for value in values)) == 1
    assert not Path(values[0]["work"]).exists(), values
    for value in values:
        assert not Path(f"/proc/{value['pid']}").exists(), value
        if value["mode"] in (HEAD, GTK):
            assert value["report"] == REPORT_SHA
    return values


def probe(directory):
    real = str(Path(shutil.which("dotnet")).resolve())
    shim = directory / "dotnet"
    shim.write_text(PROBE_DOTNET)
    shim.chmod(0o700)
    log = directory / "started.jsonl"
    temp = directory / "launcher-temporary"
    temp.mkdir()
    env = dict(os.environ, PATH=f"{directory}{os.pathsep}{os.environ['PATH']}", TMPDIR=str(temp),
               EGM_PACED_REAL_DOTNET=real, EGM_PACED_PROBE_LOG=str(log))
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("WAYLAND_SOCKET", None)
    return env, log, temp


def refuse(result, message, code=1):
    assert result.returncode == code and not result.stdout and message in result.stderr, result


def fixture_gate(evidence, directory, env, log):
    checkout = directory / "alternate-checkout"
    (checkout/"ops").mkdir(parents=True)
    (checkout/"fixtures").mkdir()
    for script in (LAUNCHER, LAUNCHER.with_name("omarchy_paced_stream.py")):
        shutil.copyfile(script, checkout/"ops"/script.name)
    names = ("synthetic-quotes.jsonl", "synthetic-same-run-paper-v1.json", "synthetic-same-run-policy-v1.json",
             "synthetic-same-run-receipts-v1.json")
    for n in names:
        shutil.copyfile(ROOT/"fixtures"/n, checkout/"fixtures"/n)
    local = checkout/"ops"/LAUNCHER.name
    changed = checkout/"fixtures"/names[-1]
    data = changed.read_bytes()
    changed.write_bytes(bytes([data[0] ^ 1])+data[1:])
    refuse(launch(evidence, directory, env, "--gtk", launcher=local), b"input did not verify")
    assert not log.exists()
    changed.unlink()
    os.mkfifo(changed)
    refuse(launch(evidence, directory, env, "--gtk", launcher=local), b"regular demo evidence file")
    assert not log.exists() and not (checkout/"ops"/"__pycache__").exists()


def preparation(evidence, directory, env, log):
    expect_headless(launch(evidence, directory, env))
    values = records(log, (*MANAGED, HEAD))
    assert set(values[0]["inputs"]) == {"synthetic-quotes.jsonl", "synthetic-same-run-paper-v1.json",
                                       "synthetic-same-run-policy-v1.json", "synthetic-same-run-receipts-v1.json"}
    assert set(values[1]["inputs"]) == {"synthetic-quotes.jsonl", "synthetic-same-run-paper-v1.json",
                                       "synthetic-same-run-policy-v1.json"}
    refuse(launch(evidence, directory, env, "--gtk"), b"Native GTK needs a local Linux Wayland display", 3)
    records(log, (*MANAGED, GTK))
    refuse(launch(evidence, directory, env, "--withheld"), b"not available", 2)
    assert not log.exists()

    for failure, started, error in [
        ("report-tail", MANAGED[:1], b"proof did not verify"),
        ("huge-report", MANAGED[:1], b"exceeded its output bound"),
        ("huge-report-stderr", MANAGED[:1], b"exceeded its output bound"),
        ("stream-tail", MANAGED, b"proof did not verify"),
        ("stream-truncated", MANAGED, b"proof did not verify"),
        ("stream-diagnostic", MANAGED, b"proof did not verify"),
        ("hover-report", MANAGED[:1], b"timed out"),
    ]:
        refuse(launch(evidence, directory, dict(env, EGM_PACED_PROBE_FAILURE=failure), "--gtk"), error)
        records(log, started)
    for failure, error in [("observer-truncated", b"expected record"), ("observer-row-limit", b"row bound")]:
        refuse(launch(evidence, directory, dict(env, EGM_PACED_PROBE_FAILURE=failure)), error)
        records(log, (*MANAGED, HEAD))
    fixture_gate(evidence, directory, env, log)

    # A corrupted build must fail before the first producer.
    modified = directory/"corrupt-build"
    modified.mkdir()
    manifest = (evidence/"demo-build.sha256").read_text()
    (modified/"demo-build.sha256").write_text(manifest)
    for row in manifest.splitlines():
        relative = row.split("  ")[1]
        target = modified/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(evidence/relative, target)
    target.write_bytes(target.read_bytes()+b"illegal appended data")
    refuse(launch(modified, directory, env, "--gtk"), b"build identity mismatch")
    assert not log.exists()



def output_delivery(evidence, directory, env, log, temp):
    # Regular redirect verifies the same public transcript with no child artifacts left.
    path = directory/"redirected-observation.jsonl"
    with path.open("wb") as output:
        run = subprocess.run(command(evidence), cwd=directory, env=env, stdin=subprocess.DEVNULL,
                             stdout=output, stderr=subprocess.PIPE, timeout=8)
    expect_headless(subprocess.CompletedProcess(run.args, run.returncode, path.read_bytes(), run.stderr))
    records(log, (*MANAGED, HEAD))

    for signal_or_case in (signal.SIGINT, signal.SIGTERM, "resume", "timeout", "reader-closed"):
        read, write = os.pipe()
        pipe_size = fcntl.fcntl(write, fcntl.F_SETPIPE_SZ, 8192)
        assert pipe_size == 8192 and os.get_blocking(write)
        with os.fdopen(read, "rb", buffering=0) as reader, os.fdopen(write, "wb", buffering=0) as writer:
            p = subprocess.Popen(command(evidence), cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                 stdout=writer, stderr=subprocess.PIPE)
            try:
                until = time.monotonic()+8
                while queued(read) != pipe_size:
                    assert p.poll() is None and time.monotonic() < until
                    time.sleep(.01)
                # The true observer and all temp copies are already gone even with public stdout stalled.
                records(log, (*MANAGED, HEAD))
                assert not list(temp.iterdir())
                if isinstance(signal_or_case, signal.Signals):
                    p.send_signal(signal_or_case)
                    assert p.wait(timeout=3) == 128+signal_or_case
                    assert not p.stderr.read() and os.get_blocking(write) and queued(read) == pipe_size
                    writer.close()
                    assert len(reader.read()) == pipe_size
                elif signal_or_case == "resume":
                    # Resume a slow but healthy reader. Close only this test's copy of the writer.
                    time.sleep(.1)
                    writer.close()
                    complete = reader.read()
                    expect_headless(subprocess.CompletedProcess(p.args, p.wait(timeout=3), complete, p.stderr.read()))
                elif signal_or_case == "timeout":
                    assert p.wait(timeout=18) == 1
                    assert b"result delivery timed out" in p.stderr.read() and os.get_blocking(write)
                    assert queued(read) == pipe_size
                else:
                    reader.close()
                    assert p.wait(timeout=3) == 1
                    assert b"Broken pipe" in p.stderr.read() and os.get_blocking(write)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)
                p.stderr.close()

def native_env(directory, env, cc):
    lib = directory/"fake-gtk"
    lib.mkdir()
    file = lib/"libgtk-3.so.0"
    subprocess.run([cc, "-std=c11", "-Werror", "-Wall", "-Wextra", "-shared", "-fPIC", "-DSTREAM_ADVISORY",
                    "-DPACED_STREAM_DEMO", str(ROOT/"tests/fake_native_reattach_gtk.c"), "-o", str(file)],
                   capture_output=True, check=True, timeout=10)
    for n in ("libgdk-3.so.0", "libgobject-2.0.so.0", "libglib-2.0.so.0"):
        (lib/n).symlink_to(file.name)
    return dict(env, LD_LIBRARY_PATH=str(lib), XDG_RUNTIME_DIR=str(lib), WAYLAND_DISPLAY="test-paced")


def timeout_still_alive(p, path):
    until = time.monotonic()+8
    while not path.exists() or not path.read_text().endswith("\n"):
        assert p.poll() is None and time.monotonic() < until
        time.sleep(.02)


def cancel(evidence, directory, env, log, artifact, sig, *, preview):
    settings = dict(env, EGM_PACED_GTK_TEST_MODE="hold") if preview else dict(env, EGM_PACED_PROBE_FAILURE="hover-report")
    invocation = command(evidence, "--gtk") if preview else command(evidence)
    unrelated = subprocess.Popen(["sleep", "20"], stdin=subprocess.DEVNULL)
    p = subprocess.Popen(invocation, cwd=directory, env=settings, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        timeout_still_alive(p, artifact)
        p.send_signal(sig)
        out, err = p.communicate(timeout=8)
        assert p.returncode == 128+sig and not out and not err
        assert unrelated.poll() is None
        records(log, (*MANAGED, GTK) if preview else MANAGED[:1])
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(timeout=5)
        unrelated.terminate()
        unrelated.wait(timeout=5)


def native(evidence, directory, env, log):
    trace = directory/"native-window-trace"
    env = dict(env, EGM_PACED_GTK_TEST_TRACE=str(trace), EGM_PACED_GTK_TEST_MODE="normal")
    started = time.monotonic()
    result = launch(evidence, directory, env, "--gtk")
    assert result.returncode == 0 and not result.stdout and not result.stderr, result
    assert time.monotonic()-started >= 5.8
    actual_pid = records(log, (*MANAGED, GTK))[-1]["pid"]
    lines = trace.read_text().splitlines()
    assert lines[0] == f"ready:{actual_pid}" and lines[1:5] == [f"view:{name}:1" for name in TITLES]
    assert "reopened:detail" in lines and lines[-1] == "last-window-closed"
    marks = {}
    for line in lines:
        if line.startswith("sample:"):
            _, rev, stale, ms, *data = line.split(":")
            key = (int(rev), int(stale))
            assert key not in marks
            marks[key] = (int(ms), data)
    assert all((rev, 0) in marks for rev in range(4)) and (4, 1) in marks
    for rev, displays, abstain, note in [
        (0, ["-", "-", "-", "-"], "0", "0"),
        (1, ["50%", "50%", "0%", "0%"], "0", "0"),
        (2, ["-", "-", "-", "100%"], "1", "0"),
        (3, ["33.3333%", "33.3334%", "33.3333%", "-"], "0", "1"),
        (4, ["-", "-", "-", "-"], "0", "0"),
    ]:
        at, data = marks[(rev, int(rev == 4))]
        assert data == [*displays, abstain, note], (rev, data)
        if rev:
            assert at-marks[(rev-1, 0)][0] >= (450 if rev == 1 else 1250), marks
    trace.unlink()
    result = launch(evidence, directory, dict(env, EGM_PACED_GTK_TEST_MODE="early"), "--gtk")
    assert result.returncode == 0 and not result.stdout and not result.stderr, result
    records(log, (*MANAGED, GTK))
    assert "last-window-closed" in trace.read_text() and "sample:1:" not in trace.read_text()
    trace.unlink()
    refuse(launch(evidence, directory, dict(env, EGM_PACED_PROBE_FAILURE="replace-proof"), "--gtk"),
           b"could not be verified")
    records(log, (*MANAGED, GTK))
    assert not trace.exists()
    cancel(evidence, directory, env, log, trace, signal.SIGINT, preview=True)


def main(evidence):
    if not sys.platform.startswith("linux"):
        print("SKIP: paced-stream demo checks need Linux inherited native pipes.")
        return
    with TemporaryDirectory(prefix="omarchy-paced-test-") as tmp:
        directory = Path(tmp)
        env, log, temp = probe(directory)
        preparation(evidence, directory, env, log)
        output_delivery(evidence, directory, env, log, temp)
        cancel(evidence, directory, env, log, log, signal.SIGTERM, preview=False)
        if cc := shutil.which("cc"):
            native(evidence, directory, native_env(directory, env, cc), log)
        else:
            print("SKIP: paced-stream GTK callback checks need a local C compiler.")
        assert not list(temp.iterdir())
    print("PASS: one-command paced native paper stream, exact bars and terminal evidence, bounded child/FD ownership")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
