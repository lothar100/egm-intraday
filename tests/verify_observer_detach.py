"""Exercise a deliberately paused Linux observer without changing the paper authority."""
from contextlib import contextmanager
import fcntl
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify_snapshot_pipe import FIX, RISK, TIMEOUT, check, enc, sha


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import observe_snapshot_detach as detached


@contextmanager
def pipe(flags=os.O_NONBLOCK):
    reader, writer = os.pipe2(flags | os.O_CLOEXEC)
    try:
        yield reader, writer
    finally:
        os.close(reader)
        os.close(writer)


def drain(reader):
    chunks = []
    while True:
        try:
            data = os.read(reader, 8192)
        except BlockingIOError:  # The caller may still own a writer, but relay and producer have exited.
            break
        if not data:
            break
        chunks.append(data)
    return b"".join(chunks)


def split_frames(data):
    frames = []
    while data:
        check(len(data) >= 4, "Torn length")
        size, = struct.unpack(">I", data[:4])
        check(0 < size <= 2048 and len(data) >= size + 4, "Torn payload")
        frames.append(data[:size + 4])
        data = data[size + 4:]
    return frames


def verify(replay, preview, work, evidence):
    q, s, p = (FIX / f"synthetic-{name}" for name in ("quotes.jsonl", "risk-scenario.json", "risk-policy.json"))
    cli = [sys.executable, ROOT / "ops/observe_snapshot_detach.py", replay.parent]

    def engine(quotes=q, scenario=s, policy=p):
        return ["dotnet", replay, "snapshot-pipe", quotes, "--scenario", scenario, "--policy", policy,
                "--max-quote-age-ms", "250"]

    def run(cmd, fd=None, **kwargs):
        return subprocess.run(cmd, stdout=subprocess.PIPE if fd is None else fd, stderr=subprocess.PIPE,
                              timeout=TIMEOUT, **kwargs)

    control = run(engine())
    check(control.returncode == 0 and control.stderr == detached.TERMINAL_DIAGNOSTIC, control)
    want = split_frames(control.stdout)
    check(len(want) == 13, "Changed frozen fixture")

    def outcome(result, status, forwarded=None):
        check(result.returncode == 0 and result.stderr.startswith(control.stderr) and
              f"Observer relay: {status};".encode() in result.stderr and b"no observer acknowledgment." in result.stderr
              and (forwarded is None or f"forwarded {forwarded} of 13 frames".encode() in result.stderr), result)

    with pipe() as (reader, writer):
        # Conservative capacity: one whole page per framed write. Never depend on concurrent drain scheduling.
        required = len(want) * os.sysconf("SC_PAGE_SIZE")
        if fcntl.fcntl(writer, fcntl.F_GETPIPE_SZ) < required:
            check(fcntl.fcntl(writer, fcntl.F_SETPIPE_SZ, required) >= required, "Cannot reserve fast-path test pipe")
        before = fcntl.fcntl(writer, fcntl.F_GETFL)
        full = run(cli, writer)
        outcome(full, "notDetached", len(want))
        check(fcntl.fcntl(writer, fcntl.F_GETFL) == before and drain(reader) == control.stdout,
              "Relay changed caller OFD or the canonical output")

    with pipe() as (reader, writer):
        capacity = fcntl.fcntl(writer, fcntl.F_SETPIPE_SZ, 4096)
        check(capacity == 4096 and len(control.stdout) > capacity, "Fixture will not fill the stalled pipe")
        stalled = run(cli, writer)  # The only reader is still open and nothing reads it until run() returns.
        partial = drain(reader)
        observed = split_frames(partial)
        check(0 < len(observed) < len(want) and observed == want[:len(observed)], "Stall did not preserve a strict prefix")
        outcome(stalled, "detachedBackpressure", len(observed))
        last = json.loads(observed[-1][4:])
        view = run(["dotnet", preview, "--snapshot-stream", last["snapshot"]["runId"]], input=partial)
        doc = json.loads(view.stdout)
        check(view.returncode == 1 and b"lacked clean EOF after a completed state" in view.stderr and
              doc["endReason"] == "endOfStream" and
              doc["applied"] == len(observed) and doc["completeBeforeEnd"] is False and
              doc["cursor"]["status"] == "staleLastKnown" and
              doc["cursor"]["snapshotSha256"] == last["snapshotSha256"],
              "Incomplete observer prefix was mislabeled as successful completion")

    reader, writer = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    os.close(reader)
    try:
        outcome(run(cli, writer), "detachedClosed", 0)
    finally:
        os.close(writer)

    # No unsupported or shared diagnostic descriptor may start the producer.
    def wrong_descriptor(fd):
        result = run(cli, fd)
        check(result.returncode == 1 and b"Observer" in result.stderr and b"risk SHA-256" not in result.stderr, result)
    wrong_descriptor(None)  # subprocess.PIPE here is an ordinary blocking pipe.
    with (work / "file").open("wb") as file:
        wrong_descriptor(file)
    with pipe(os.O_NONBLOCK | os.O_DIRECT) as (_, writer):
        wrong_descriptor(writer)
    connection, peer = socket.socketpair()
    with connection, peer:
        wrong_descriptor(connection)
    with pipe() as (reader, writer):
        try:
            detached.relay(["never-launched"], reader)
        except ValueError as error:
            check("writable" in str(error), error)
        else:
            raise AssertionError("Read descriptor accepted")
        shared = subprocess.run(cli, stdout=writer, stderr=writer, timeout=TIMEOUT)
        check(shared.returncode == 1 and not drain(reader), "Shared diagnostic sink was accepted or polluted the pipe")

    # A real engine failure at the repinned trailing quote remains failure after the reader detaches.
    late_q, late_s, late_p = (work / name for name in ("quotes", "scenario", "policy"))
    tail = q.read_bytes() + b"{}\n"
    late_q.write_bytes(tail)
    late_s.write_bytes(enc(dict(json.loads(s.read_bytes()), quoteSha256=sha(tail))))
    late_p.write_bytes(enc(dict(json.loads(p.read_bytes()), quoteSha256=sha(tail),
                                 scenarioSha256=sha(late_s.read_bytes()))))
    failed_control = run(engine(late_q, late_s, late_p))
    check(failed_control.returncode == 1 and b"faulted after revision 11" in failed_control.stderr, failed_control)
    with pipe() as (reader, writer), (work / "diagnostics").open("wb") as error_file:
        fcntl.fcntl(writer, fcntl.F_SETPIPE_SZ, 4096)
        diagnostics = BytesIO()
        with patch.object(detached, "engine_command", return_value=engine(late_q, late_s, late_p)):
            check(detached.main(replay.parent, writer, error_file.fileno(), diagnostics) == 1,
                  "Observer detach masked genuine engine failure")
        result = diagnostics.getvalue()
        failed_prefix = split_frames(drain(reader))
        failed_all = split_frames(failed_control.stdout)
        check(result.startswith(failed_control.stderr) and b"detachedBackpressure" in result and RISK not in result and
              0 < len(failed_prefix) < len(failed_all) and failed_prefix == failed_all[:len(failed_prefix)], result)

    def stub(code):
        return [sys.executable, "-c", "import os,time\n" + code]

    def abort(code, message):
        children = []
        real_popen = subprocess.Popen
        def track(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            children.append(child)
            return child
        with pipe() as (_, writer):
            with patch.object(detached.subprocess, "Popen", side_effect=track):
                try:
                    detached.relay(stub(code), writer, timeout=0.75)
                except (ValueError, subprocess.TimeoutExpired) as error:
                    check(message in str(error), error)
                else:
                    raise AssertionError("Invalid stream passed")
        child, = children
        check(child.returncode is not None and child.stdout.closed and child.stderr.closed, "Producer was not closed")
        try:
            os.waitpid(child.pid, os.WNOHANG)
        except ChildProcessError:
            return
        raise AssertionError("Producer was not reaped")
    abort("os.write(1, b'\\x00\\x00\\x08\\x01')", "frame size or count")
    abort("os.write(1, b'\\x00\\x00\\x00\\x04a')", "Truncated producer frame")
    abort("os.write(1, b'\\x00\\x00\\x00\\x01a' * 1003)", "frame size or count")
    abort("os.write(2, b'x' * 4097)", "diagnostic limit")
    abort("os.close(1); os.close(2); time.sleep(10)", "timed out")

    # Atomic PIPE_BUF writes cannot tear in the supported configuration; an impossible short write is still hard failure.
    with pipe() as (_, writer), (work / "diagnostics").open("wb") as error_file:
        diagnostics = BytesIO()
        with patch.object(detached.os, "write", return_value=1) as fake:
            try:
                detached.main(replay.parent, writer, error_file.fileno(), diagnostics)
            except ValueError as error:
                check("transport failed" in str(error), error)
            else:
                raise AssertionError("Short write accepted")
        check(fake.call_count == 1 and diagnostics.getvalue().startswith(control.stderr) and
              b"transportTorn" in diagnostics.getvalue(), "Torn transport changed producer status or retried")

    if evidence:
        report = dict(kind="offlineObserverDetachEvidence", syntheticOnly=True, observerAcknowledgment=False,
                      producerRevision=12, producerRiskSha256=RISK.decode(), producerFrames=len(want),
                      pausedPipeCapacity=capacity, pausedObserverFrames=len(observed), pausedView="staleLastKnown",
                      pausedObserverComplete=False, closedObserverFrames=0, genuineLateFaultExit=1)
        with evidence.open("xb") as saved:
            saved.write(enc(report) + b"\n")
    print("PASS: detached actual stalled/closed observers; unchanged finite risk result, stale prefix, genuine late error")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), Path(temp),
               Path(sys.argv[3]) if len(sys.argv) > 3 else None)
