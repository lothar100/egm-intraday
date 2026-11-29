"""Own one verified, finite presentation stream, or open its pinned portable capsule."""
import argparse
import base64
import binascii
from contextlib import ExitStack, contextmanager
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
import re
import select
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time

FIXTURES = (
    ("synthetic-quotes.jsonl", 5105, "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"),
    ("synthetic-same-run-paper-v1.json", 449, "a29ba1aa4271aaebb5f40e36660bef0039128bbf0d4c5563218b0a92ab78742e"),
    ("synthetic-same-run-policy-v1.json", 224, "10fe325bf4c39b5db732108924d1c5f8e26d7a9aec0c0d3efc5c83fdcb4d5673"),
    ("synthetic-same-run-receipts-v1.json", 11078, "9045f1b7754db69c699d41ae1335aedbe864e73aa0cdc5e253e90fb82d45511e"),
)
EXPLORER_RUN = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747"
EXPLORER_FIXTURES = (
    FIXTURES[0],  # The same native quote tape is shared, not packaged twice.
    ("synthetic-risk-scenario.json", 1039, "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee"),
    ("synthetic-risk-policy.json", 224, "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057"),
)
EXPLORER_PIPE_DIAGNOSTIC = (b"Snapshot pipe completed at revision 12; risk SHA-256 "
                            b"86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025.\n")
SUITE_FIXTURES = FIXTURES + EXPLORER_FIXTURES[1:]
JOINT_RUN = "5d4ada4faa64891fffa54e8caecb80ed29bb5f181f6e7c9778066a24ecba9204"
JOINT_RISK = "66712625b03c1d060b0bf83fa1d3194b7a7bc1d5cc53a6c7d5a9a9d14f6ce4f8"
JOINT_FIXTURES = (
    FIXTURES[0],
    ("synthetic-joint-paper-v1.json", 569, "421b4c80eb1708213b6bad0e34a4322842baaef8c16c9e9cb96102b6597c166c"),
    ("synthetic-joint-policy-v1.json", 224, "ec215b80f280ac1cb6e2656176cc8eab5bd09d9cc5f31b5b3fab97bc38cb7a7f"),
    ("synthetic-joint-receipts-v1.json", 2739, "affee5e9f6861c5bf3cdbaac06f110397154b69785dc00f58d58cd84b54b9186"),
)
JOINT_WIRE = (3175, "5c61047ae1141ad8280def9555ff251b95a6e42578ba7da2291caafd71159b31")
JOINT_REPORT = (11432, "3532c4a0d8a2b8002da309daa4c57be4547fe8d4aa87d095b719cda61bbaf3f8")
JOINT_LINES = (2, 3, 7)
JOINT_PIPE_DIAGNOSTIC = f"Snapshot pipe completed at revision 4; risk SHA-256 {JOINT_RISK}.\n".encode("ascii")

REPORT_LENGTH = 11441
REPORT_SHA = "31251cfbc37b20ac2bd8b380b16427a8f5fc246eec4169540d4065e18a7a8619"
STREAM_LENGTH = 3175
STREAM_SHA = "0a2b77bb1b03e5097d1aecd4df2afe53be953cbfa2871424ead95572388c43a5"
DIAGNOSTIC = (b"Snapshot pipe completed at revision 4; risk SHA-256 "
              b"408abe28905ad91c740e860843cc9e4e7ffd88fda4c08e8f54b9a31329d358e5.\n")
RUN = "d5b71ddd10f71fbfca862035d9c7de73bb35027f0cb8be0791596168cdee8cf3"
EPOCH = "incremental-fixture-epoch"
PHASE_LIMIT = 15
POLL = 0.05
INTERVAL = 1.5  # Presentation delivery, not an engine, market-data, or model clock.
ROLES = ("explorer", "paper", "detail", "liveDisabled")
CAPSULE_KIND = "egmOfflineOmarchyPacedDemo"
SUITE_CAPSULE_KIND = "egmOfflineOmarchyDemoSuite"
JOINT_CAPSULE_KIND = "egmOfflineOmarchyJointPaper"
CAPSULE_LIMIT = 5 * 1024 * 1024
DECODED_LIMIT = 3 * 1024 * 1024
# Slot name, old guarded-run manifest path, private runtime basename, byte ceiling.
# The two Snapshot slots are separately pinned; identical names are not interchangeability.
BUILD_SLOTS = tuple(
    (key + "-" + kind, f"{prefix}/bin/{app}/release/{name}", app, name, limit)
    for key, prefix, app, ceiling in (
        ("replay", "build", "Egm.Replay", 2 * 1024 * 1024),
        ("preview", "preview-build", "Egm.Omarchy.Preview", 1024 * 1024),
    )
    for kind, name, limit in (
        ("assembly", f"{app}.dll", ceiling),
        ("deps", f"{app}.deps.json", 16 * 1024),
        ("runtime", f"{app}.runtimeconfig.json", 16 * 1024),
        ("snapshot", "Egm.Snapshot.dll", 256 * 1024),
    )
)
MEMBER_LIMITS = tuple((slot, limit) for slot, _, _, _, limit in BUILD_SLOTS) + tuple(
    (name, length) for name, length, _ in FIXTURES)
SUITE_MEMBER_LIMITS = MEMBER_LIMITS + tuple((name, length) for name, length, _ in EXPLORER_FIXTURES[1:])
JOINT_MEMBER_LIMITS = tuple((slot, limit) for slot, _, _, _, limit in BUILD_SLOTS) + tuple(
    (name, length) for name, length, _ in JOINT_FIXTURES)


class CapsuleProfile(Enum):
    PACED = CAPSULE_KIND
    SUITE = SUITE_CAPSULE_KIND
    JOINT = JOINT_CAPSULE_KIND


def capsule_layout(*, suite=False, profile=None):
    # Legacy callers may still request the original two layouts using suite.
    # An explicitly supplied profile must be one unambiguous closed layout.
    if type(suite) is not bool or (profile is not None and (suite or type(profile) is not CapsuleProfile)):
        raise ValueError("unexpected portable capsule profile")
    if profile is None:
        profile = CapsuleProfile.SUITE if suite else CapsuleProfile.PACED
    layouts = {
        CapsuleProfile.PACED: (FIXTURES, MEMBER_LIMITS),
        CapsuleProfile.SUITE: (SUITE_FIXTURES, SUITE_MEMBER_LIMITS),
        CapsuleProfile.JOINT: (JOINT_FIXTURES, JOINT_MEMBER_LIMITS),
    }
    return profile, *layouts[profile]



class Cancelled(Exception):
    pass


@contextmanager
def cancellation():
    status = None

    def mark(sig, _):
        # Defer cancelling until ownership has been registered, including during Popen.
        nonlocal status
        if status is None:
            status = 128 + sig

    def check():
        if status is not None:
            raise Cancelled(status)

    old = {sig: signal.signal(sig, mark) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield check
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


class ChildIO:
    def __init__(self, child, selector, stdout_limit, check):
        self.child, self.selector, self.check = child, selector, check
        self.output, self.errors = bytearray(), bytearray()
        selector.register(child.stdout, selectors.EVENT_READ, (self.output, stdout_limit))
        selector.register(child.stderr, selectors.EVENT_READ, (self.errors, 8192))

    def pump(self, until=None):
        self.check()
        wait = POLL if until is None else min(POLL, max(0, until - time.monotonic()))
        for key, _ in self.selector.select(wait):
            buffer, limit = key.data
            chunk = os.read(key.fd, min(8192, limit - len(buffer) + 1))
            if not chunk:
                self.selector.unregister(key.fileobj)
            elif len(buffer) + len(chunk) > limit:
                raise ValueError("a paced-stream child exceeded its output bound")
            else:
                buffer.extend(chunk)
        self.check()

    def done(self):
        return self.child.poll() is not None and not self.selector.get_map()

    def wait_until(self, predicate, deadline=None):
        self.check()
        while not predicate():
            if deadline is not None and time.monotonic() >= deadline:
                raise ValueError("a paced-stream child timed out")
            self.pump(deadline)


@contextmanager
def owned_child(args, work, env, check, stdout_limit, descriptors=()):
    check()
    child = subprocess.Popen(args, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, start_new_session=True, close_fds=True,
                             pass_fds=descriptors)
    try:
        with selectors.DefaultSelector() as selector:
            yield ChildIO(child, selector, stdout_limit, check)
    finally:
        # The child alone owns its isolated session. No process-group/broadcast signal.
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        child.stdout.close()
        child.stderr.close()


def fixed_capture(dotnet, replay, args, work, env, check, size, digest, diagnostic, sha):
    with owned_child([dotnet, replay, *args], work, env, check, size) as io:
        io.wait_until(io.done, time.monotonic() + PHASE_LIMIT)
        if (io.child.returncode or io.errors != diagnostic or
                len(io.output) != size or sha(io.output) != digest):
            raise ValueError(f"fixed paced-stream proof did not verify: {args[0]}")
        return bytes(io.output)


def capture_proof(dotnet, replay, root, work, env, check, read_file, sha):
    inputs = []
    for name, size, digest in FIXTURES:
        check()
        raw = read_file(root / "fixtures" / name, size)
        if len(raw) != size or sha(raw) != digest:
            raise ValueError(f"fixed paced-stream input did not verify: {name}")
        path = work / name
        path.write_bytes(raw)
        inputs.append(path)
    quotes, scenario, policy, receipts = inputs
    report = fixed_capture(dotnet, replay, ["synthetic-same-run-paper", quotes, scenario, policy, receipts, "recorded"],
                           work, env, check, REPORT_LENGTH, REPORT_SHA, b"", sha)
    wire = fixed_capture(dotnet, replay, ["snapshot-pipe", quotes, "--scenario", scenario,
                                         "--policy", policy, "--max-quote-age-ms", "250"],
                         work, env, check, STREAM_LENGTH, STREAM_SHA, DIAGNOSTIC, sha)

    def unexpected():
        return ValueError("the pinned report and entire paced native stream do not agree")

    rows, start = [], 0
    for rev in range(5):
        if len(wire) - start < 4:
            raise unexpected()
        n = int.from_bytes(wire[start:start + 4], "big")
        end = start + 4 + n
        if not 0 < n <= 2048 or end > len(wire):
            raise unexpected()
        frame = json.loads(wire[start + 4:end])
        snapshot = frame["snapshot"]
        if (snapshot["runId"], snapshot["epoch"], snapshot["revision"], snapshot["state"]["complete"]) != (
                RUN, EPOCH, rev, rev == 4):
            raise unexpected()
        rows.append((wire[start:end], frame))
        start = end
    evidence = json.loads(report)
    if (start != len(wire) or len(evidence["candidates"]) != 3 or
            evidence["final"] != rows[-1][1] or
            any(action["prior"] != rows[i][1] or action["after"] != rows[i + 1][1]
                for i, action in enumerate(evidence["candidates"]))):
        raise unexpected()
    path = work / "advisory.json"
    path.write_bytes(report)
    return rows, path


def send(io, write, frame, deadline):
    rest = memoryview(frame)
    while rest:
        io.check()
        if io.child.poll() is not None:
            return False
        if time.monotonic() >= deadline:
            raise ValueError("paced native pipe did not accept a frame in time")
        try:
            rest = rest[os.write(write.fileno(), rest):]
        except BlockingIOError:
            io.pump(deadline)
        except BrokenPipeError:
            return False
    return True


def observe(io, initial, spare, frames):
    deadline = time.monotonic() + PHASE_LIMIT
    offset, version = 0, 0

    def ack(stage, frame, frames_seen, status, end):
        nonlocal offset, version

        def next_record():
            if len(io.output) - offset > 16 * 1024 and io.output.find(b"\n", offset, offset + 16 * 1024) == -1:
                raise ValueError("a paced observer record exceeded its row bound")
            return io.output.find(b"\n", offset) != -1 or io.done()

        io.wait_until(next_record, deadline)
        stop = io.output.find(b"\n", offset)
        if stop == -1:
            raise ValueError("native paced observer stopped before its expected record")
        row = json.loads(io.output[offset:stop])
        value, plan = row["value"], row["plan"]
        cursor = dict(status=status, runId=None, epoch=None, revision=None, snapshotSha256=None)
        if frame is not None:
            cursor.update(runId=RUN, epoch=EPOCH, revision=frame["snapshot"]["revision"],
                          snapshotSha256=frame["snapshotSha256"])
        projection = value["projection"]
        windows = plan["initialWindows"]
        if (row["stage"] != stage or value["version"] != version or value["frames"] != frames_seen or
                value.get("endReason") != end or
                projection.get("state") != (None if frame is None else frame["snapshot"]["state"]) or
                any(holder["selectedRunId"] != RUN or any(holder["cursor"].get(k) != v for k, v in cursor.items())
                    for holder in (projection, plan)) or
                plan["schemaVersion"] != 1 or plan["kind"] != "omarchyNativeWindowPlan" or
                plan["controlsAvailable"] is not False or tuple(w["role"] for w in windows) != ROLES or
                any("recordedForecast" in w or "recordedNativeRule" in w
                    for w in windows if w["role"] != "detail" or status != "validatedSnapshot" or
                        cursor["revision"] in (0, 4))):
            raise ValueError("native paced observer did not acknowledge the exact read-only cursor")
        offset = stop + 1
        version += 1

    ack("initial", None, 0, "noSnapshot", None)
    for i, (raw, frame) in enumerate(frames, 1):
        if not send(io, initial, raw, deadline):
            raise ValueError("native paced observer closed before the full stream")
        ack("update", frame, i, "validatedSnapshot", None)
    initial.close()
    spare.close()
    ack("end", frame, len(frames), "staleLastKnown", "endOfStream")
    ack("armed", frame, 0, "staleLastKnown", None)
    ack("end", frame, 0, "staleLastKnown", "endOfStream")
    io.wait_until(io.done, deadline)
    if io.child.returncode or io.errors or offset != len(io.output):
        raise ValueError("native paced observer did not finish cleanly")
    return bytes(io.output)


def play(io, initial, spare, frames):
    for i, (raw, _) in enumerate(frames):
        if not send(io, initial, raw, time.monotonic() + PHASE_LIMIT):
            # A clean last-window close can beat EOF or race with an inherited read closing.
            initial.close()
            spare.close()
            io.wait_until(io.done, time.monotonic() + PHASE_LIMIT)
            break
        if i == len(frames) - 1:
            break
        until = time.monotonic() + INTERVAL
        while io.child.poll() is None and time.monotonic() < until:
            io.pump(until)
        if io.child.poll() is not None:
            break
    initial.close()
    spare.close()
    # After finite delivery the user may leave the read-only stale windows open.
    io.wait_until(io.done)
    return io.child.returncode, bytes(io.errors)


def emit(fd, data, check):
    """Deliver a complete, already-validated result without trapping cancellation on pipe backpressure."""
    if not data:
        return
    blocking = os.get_blocking(fd)
    os.set_blocking(fd, False)
    try:
        poll = select.poll()  # Unlike epoll this also supports regular redirected output files.
        poll.register(fd, select.POLLOUT)
        rest = memoryview(data)
        deadline = time.monotonic() + PHASE_LIMIT
        while rest:
            check()
            wait = deadline - time.monotonic()
            if wait <= 0:
                raise ValueError("paced-stream result delivery timed out")
            try:
                written = os.write(fd, rest)
                if written <= 0:
                    raise OSError("paced-stream result consumer stopped accepting bytes")
                rest = rest[written:]
            except BlockingIOError:
                poll.poll(max(1, int(1000 * min(POLL, wait))))
        check()
    finally:
        os.set_blocking(fd, blocking)


def run(gtk, build_paths, root, work, env, read_file, sha, check):
    if not sys.platform.startswith("linux"):
        raise ValueError("the native paced stream requires local Linux")
    # The caller's trusted local runtime, checkout and tested build are the only executable inputs.
    dotnet = "dotnet"
    rows, proof = capture_proof(dotnet, build_paths["Egm.Replay"], root, work, env, check, read_file, sha)
    flag = "--gtk-local-advisory-reattach" if gtk else "--native-advisory-reattach-plan"
    with ExitStack() as fds:
        def attachment():
            read, write = os.pipe()
            owned_read = fds.enter_context(os.fdopen(read, "rb", buffering=0))
            owned_write = fds.enter_context(os.fdopen(write, "wb", buffering=0))
            if min(read, write) < 3:
                raise ValueError("the launcher needs ordinary stdin, stdout and stderr descriptors")
            os.set_blocking(write, False)
            return owned_read, owned_write

        initial, deliver = attachment()
        spare, empty = attachment()
        fd_pair = (initial.fileno(), spare.fileno())
        args = [dotnet, build_paths["Egm.Omarchy.Preview"], flag, RUN, EPOCH, *map(str, fd_pair), proof]
        with owned_child(args, work, env, check, 8192 if gtk else 96 * 1024, fd_pair) as io:
            initial.close()
            spare.close()
            if gtk:
                rc, diagnostics = play(io, deliver, empty, rows)
            else:
                transcript = observe(io, deliver, empty, rows)
    check()
    if gtk:
        return rc if rc >= 0 else 128 - rc, b"", diagnostics
    return 0, transcript, b""



def capture_explorer(replay, root, work, env, check):
    inputs = []
    for name, length, digest in EXPLORER_FIXTURES:
        check()
        raw = read_bounded(root / "fixtures" / name, length)
        if len(raw) != length or sha256(raw) != digest:
            raise ValueError("the independently fixed Explorer fixture did not match")
        target = work / name
        target.write_bytes(raw)
        inputs.append(target)
    quotes, scenario, policy = inputs
    age = ["--max-quote-age-ms", "250"]
    specs = (
        ("native.frames", ["snapshot-pipe", quotes, "--scenario", scenario, "--policy", policy, *age],
         8163, "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae", EXPLORER_PIPE_DIAGNOSTIC),
        ("native-quotes.json", ["recorded-quote-receipt", quotes, *age],
         2903, "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c", b""),
        ("native-quote-clock.json", ["recorded-quote-clock", quotes, *age],
         3348, "6f8b8c27ae81f288c491907b571e6e332631931f2ef53c7f1feb8cd2d3302e28", b""),
    )
    paths = []
    for name, args, length, digest, diagnostic in specs:
        raw = fixed_capture("dotnet", replay, args, work, env, check, length, digest, diagnostic, sha256)
        path = work / name
        path.write_bytes(raw)
        paths.append(path)
        if name == "native.frames":
            frames = unpack_explorer(raw)
    return paths, frames


def unpack_explorer(wire):
    frames = []
    for rev in range(13):
        n = int.from_bytes(wire[:4], "big")
        if not 0 < n <= 2048 or len(wire) < 4 + n:
            raise ValueError("incomplete framed Explorer fixture")
        raw, wire = wire[:4+n], wire[4+n:]
        frame = json.loads(raw[4:])
        snap = frame["snapshot"]
        if (snap["runId"], snap["epoch"], snap["revision"], snap["state"]["complete"]) != (EXPLORER_RUN, EPOCH, rev, rev == 12):
            raise ValueError("wrong frozen Explorer frame identity")
        frames.append((raw, frame))
    if wire:
        raise ValueError("unexpected Explorer fixture data after terminal frame")
    return frames


def observe_explorer(io, initial, spare, frames):
    deadline, offset, version = time.monotonic() + PHASE_LIMIT, 0, 0

    def read(stage, frame, count, status, end=None):
        nonlocal offset, version

        def line_available():
            if len(io.output) - offset > 20 * 1024 and io.output.find(b"\n", offset, offset+20*1024) < 0:
                raise ValueError("Explorer native observer row exceeded its cap")
            return io.output.find(b"\n", offset) >= 0 or io.done()

        io.wait_until(line_available, deadline)
        stop = io.output.find(b"\n", offset)
        if stop < 0:
            raise ValueError("Explorer native observer ended before its expected row")
        actual = json.loads(io.output[offset:stop])
        value, plan = actual["value"], actual["plan"]
        cursor = dict(status=status, runId=None, epoch=None, revision=None, snapshotSha256=None)
        state = None
        if frame is not None:
            cursor.update(runId=EXPLORER_RUN, epoch=EPOCH, revision=frame["snapshot"]["revision"],
                          snapshotSha256=frame["snapshotSha256"])
            state = frame["snapshot"]["state"]
        view = value["projection"]
        windows = plan["initialWindows"]
        active = state is not None and status == "validatedSnapshot" and not state["complete"] and state["lastAction"]
        plot = windows[0].get("recordedQuotes")
        cut = active["line"] if active else None
        if (actual["stage"] != stage or value["version"] != version or value["frames"] != count or
                value.get("endReason") != end or view.get("state") != state or
                any(x["selectedRunId"] != EXPLORER_RUN or x["cursor"] != cursor for x in (view, plan)) or
                plan["schemaVersion"] != 1 or plan["kind"] != "omarchyNativeWindowPlan" or
                plan["controlsAvailable"] is not False or tuple(x["role"] for x in windows) != ROLES or
                any("recordedForecast" in x or "recordedNativeRule" in x for x in windows) or
                any("recordedQuotes" in x for x in windows[1:]) or
                ((plot is not None) != (cut is not None)) or
                (plot is not None and (plot["lastLine"] != cut or len(plot["rows"]) != cut or
                                       len(plot["quoteClock"]["rows"]) != cut))):
            raise ValueError("native observer did not acknowledge the exact cut-bounded Explorer state")
        offset, version = stop+1, version+1

    read("initial", None, 0, "noSnapshot")
    for i, (raw, frame) in enumerate(frames, 1):
        if not send(io, initial, raw, deadline):
            raise ValueError("native observer did not take the fixed Explorer frame")
        read("update", frame, i, "validatedSnapshot")
    initial.close()
    spare.close()
    read("end", frame, len(frames), "staleLastKnown", "endOfStream")
    read("armed", frame, 0, "staleLastKnown")
    read("end", frame, 0, "staleLastKnown", "endOfStream")
    io.wait_until(io.done, deadline)
    if io.child.returncode or io.errors or offset != len(io.output):
        raise ValueError("native Explorer observer did not finish cleanly")
    return bytes(io.output)


def present_explorer(preview, paths, frames, gtk, work, env, check):
    with ExitStack() as fds:
        def own_pipe():
            inp, out = os.pipe()
            read = fds.enter_context(os.fdopen(inp, "rb", buffering=0))
            write = fds.enter_context(os.fdopen(out, "wb", buffering=0))
            if min(inp, out) <= 2:
                raise ValueError("expected normal stdin, stdout, and stderr descriptors")
            os.set_blocking(out, False)
            return read, write

        one, send_one = own_pipe()
        two, empty = own_pipe()
        passed = (one.fileno(), two.fileno())
        flag = "--gtk-explorer-history" if gtk else "--native-explorer-history-plan"
        argv = ["dotnet", preview, flag, *map(str, passed), *paths]
        with owned_child(argv, work, env, check, 8192 if gtk else 192*1024, passed) as io:
            one.close()
            two.close()
            if gtk:
                status, diagnostic = play(io, send_one, empty, frames)
                return status if status >= 0 else 128-status, b"", diagnostic
            return 0, observe_explorer(io, send_one, empty, frames), b""


def run_explorer(gtk, build_paths, root, work, env, check):
    if not sys.platform.startswith("linux"):
        raise ValueError("the native Explorer stream requires local Linux")
    paths, frames = capture_explorer(build_paths["Egm.Replay"], root, work, env, check)
    return present_explorer(build_paths["Egm.Omarchy.Preview"], paths, frames, gtk, work, env, check)


def capture_joint(replay, root, work, env, check):
    captures = []
    raw_tape = None
    for name, size, pin in JOINT_FIXTURES:
        check()
        data = read_bounded(root/"fixtures"/name, size)
        if len(data) != size or sha256(data) != pin:
            raise ValueError("independently pinned joint fixture did not match")
        target = work/name
        target.write_bytes(data)
        captures.append(target)
        if raw_tape is None:
            raw_tape = data.splitlines()
    q, s, p, r = captures
    age = ["--max-quote-age-ms", "250"]
    phases = (
        ("native.frames", ["snapshot-pipe", q, "--scenario", s, "--policy", p, *age], *JOINT_WIRE, JOINT_PIPE_DIAGNOSTIC),
        ("native-quotes.json", ["recorded-quote-receipt", q, *age], 2903,
         "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c", b""),
        ("native-quote-clock.json", ["recorded-quote-clock", q, *age], 3348,
         "6f8b8c27ae81f288c491907b571e6e332631931f2ef53c7f1feb8cd2d3302e28", b""),
        ("joint.json", ["synthetic-joint-same-run-paper", q, s, p, r], *JOINT_REPORT, b""),
    )
    paths, payloads = [], []
    for name, args, size, pin, diag in phases:
        data = fixed_capture("dotnet", replay, args, work, env, check, size, pin, diag, sha256)
        dest = work/name
        dest.write_bytes(data)
        paths.append(dest)
        payloads.append(data)

    stream, qproof, clock, advisory = payloads
    frames = []
    for revision in range(5):
        n = int.from_bytes(stream[:4], "big")
        if not 0 < n <= 2048 or len(stream) < n+4:
            raise ValueError("bounded joint native framing did not match")
        body, stream = stream[:n+4], stream[n+4:]
        frame = json.loads(body[4:])
        v = frame["snapshot"]
        if (v["runId"], v["epoch"], v["revision"], v["state"]["complete"]) != (JOINT_RUN, EPOCH, revision, revision == 4):
            raise ValueError("different joint native identity")
        frames.append((body, frame))
    artifact = json.loads(advisory)
    quote_rows, clock_rows = (json.loads(doc)["rows"] for doc in (qproof, clock))
    if stream or artifact["final"] != frames[4][1] or len(artifact["candidates"]) != len(JOINT_LINES):
        raise ValueError("joint proof did not use the exact complete native stream")
    for i, (row, line) in enumerate(zip(artifact["candidates"], JOINT_LINES, strict=True)):
        quote = row["input"]["quote"]
        if (row["prior"] != frames[i][1] or row["after"] != frames[i+1][1] or
                frames[i+1][1]["snapshot"]["state"]["lastAction"]["line"] != line or
                quote_rows[line-1]["result"] != "ready" or clock_rows[line-1]["line"] != line or
                quote["line"] != line or quote["lineSha256"] != sha256(raw_tape[line-1])):
            raise ValueError("joint quote and forecast evidence do not bind this exact native action")
    return paths, frames


def observe_joint(io, first, spare, frames):
    deadline, offset, version = time.monotonic()+PHASE_LIMIT, 0, 0

    def verify(stage, frame, count, status, end=None):
        nonlocal offset, version
        limit = 20*1024

        def ready():
            newline = io.output.find(b"\n", offset)
            if newline >= offset+limit or len(io.output)-offset > limit and newline < 0:
                raise ValueError("joint observation exceeds the bounded row size")
            return newline >= 0 or io.done()

        io.wait_until(ready, deadline)
        stop = io.output.find(b"\n", offset)
        if stop < 0:
            raise ValueError("joint observer stopped before the expected acknowledgment")
        row = json.loads(io.output[offset:stop])
        value, plan = row["value"], row["plan"]
        cursor = dict(status=status, runId=None, epoch=None, revision=None, snapshotSha256=None)
        state = None
        if frame is not None:
            revision = frame["snapshot"]["revision"]
            cursor.update(runId=JOINT_RUN, epoch=EPOCH, revision=revision, snapshotSha256=frame["snapshotSha256"])
            state = frame["snapshot"]["state"]
        v = value["projection"]
        if (row["stage"] != stage or value["version"] != version or value["frames"] != count or
                value.get("endReason") != end or v.get("state") != state or
                any(x["selectedRunId"] != JOINT_RUN or x["cursor"] != cursor for x in (v, plan)) or
                plan["schemaVersion"] != 1 or plan["kind"] != "omarchyNativeWindowPlan" or
                plan["controlsAvailable"] is not False or tuple(w["role"] for w in plan["initialWindows"]) != ROLES):
            raise ValueError("joint observer did not confirm the exact read-only cursor")
        explorer, paper, detail, live = plan["initialWindows"]
        if (any("recordedQuotes" in w for w in (paper,detail,live)) or
            any("recordedForecast" in w or "recordedNativeRule" in w for w in (explorer,paper,live))):
            raise ValueError("joint observer exposed evidence in the wrong role")
        if stage == "update" and cursor["revision"] in (1,2,3):
            cut = JOINT_LINES[cursor["revision"]-1]
            plot = explorer["recordedQuotes"]
            bars = detail["recordedForecast"]["rows"]
            rule = detail["recordedNativeRule"].get("percent")
            if (plot["lastLine"] != cut or len(plot["rows"]) != cut or len(plot["quoteClock"]["rows"]) != cut or
                    rule != {2:0,3:100,7:None}[cut] or len(bars) != (0 if cut == 3 else 3)):
                raise ValueError("joint observer projected mismatched chart or advisory evidence")
        elif "recordedQuotes" in explorer or "recordedForecast" in detail or "recordedNativeRule" in detail:
            raise ValueError("stale or terminal joint evidence was not cleared")
        offset, version = stop+1, version+1

    verify("initial", None, 0, "noSnapshot")
    for count,(wire,frame) in enumerate(frames,1):
        if not send(io,first,wire,deadline):
            raise ValueError("joint observer did not receive the pinned frame")
        verify("update",frame,count,"validatedSnapshot")
    first.close()
    spare.close()
    verify("end",frame,len(frames),"staleLastKnown","endOfStream")
    verify("armed",frame,0,"staleLastKnown")
    verify("end",frame,0,"staleLastKnown","endOfStream")
    io.wait_until(io.done,deadline)
    if io.child.returncode or io.errors or offset != len(io.output):
        raise ValueError("joint observer did not complete cleanly")
    return bytes(io.output)


def present_joint(preview, work, env, check, paths, frames, gui):
    with ExitStack() as owned:
        def pipe():
            r,w = os.pipe()
            rp = owned.enter_context(os.fdopen(r,"rb",buffering=0))
            wp = owned.enter_context(os.fdopen(w,"wb",buffering=0))
            if min(r,w) < 3:
                raise ValueError("the launcher needs ordinary stdin, stdout and stderr descriptors")
            os.set_blocking(w,False)
            return rp,wp
        a,first = pipe()
        b,spare = pipe()
        descriptors = (a.fileno(),b.fileno())
        mode = "--gtk-joint-paper" if gui else "--native-joint-paper-plan"
        argv = ["dotnet",preview,mode,*map(str,descriptors),*paths]
        with owned_child(argv,work,env,check,8192 if gui else 144*1024,descriptors) as io:
            a.close()
            b.close()
            if gui:
                code, diagnostic = play(io,first,spare,frames)
                return code if code >= 0 else 128-code,b"",diagnostic
            return 0,observe_joint(io,first,spare,frames),b""



def verify_joint_review(raw, frames):
    # Headless presentation is one bounded complete object, not a transport trace.
    if raw.count(b"\n") != 1 or not raw.endswith(b"\n"):
        raise ValueError("historical Joint review returned incomplete framing")
    report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    if (type(report) is not dict or set(report) != {"schemaVersion", "kind", "historicalOnly",
            "controlsAvailable", "initialRevision", "revisions"} or
            type(report["schemaVersion"]) is not int or report["schemaVersion"] != 1 or
            report["kind"] != "omarchyJointHistoricalReview" or report["historicalOnly"] is not True or
            report["controlsAvailable"] is not False or type(report["initialRevision"]) is not int or
            report["initialRevision"] != 0 or type(report["revisions"]) is not list or len(report["revisions"]) != 5):
        raise ValueError("historical Joint review returned a different archive")
    for i, (row, (_, frame)) in enumerate(zip(report["revisions"], frames, strict=True)):
        if (type(row) is not dict or set(row) != {"revision", "previousRevision", "nextRevision", "plan"} or
                type(row["revision"]) is not int or row["revision"] != i or
                any(type(row[k]) is not type(v) or row[k] != v for k,v in (
                    ("previousRevision", i-1 if i else None), ("nextRevision", i+1 if i < 4 else None)))):
            raise ValueError("historical Joint review returned different navigation boundaries")
        plan = row["plan"]
        cursor = dict(status="selectedHistoricalFixture", runId=JOINT_RUN, epoch=EPOCH, revision=i,
                      snapshotSha256=frame["snapshotSha256"])
        if (type(plan) is not dict or plan["kind"] != "omarchyNativeWindowPlan" or
                type(plan["schemaVersion"]) is not int or plan["schemaVersion"] != 1 or
                plan["cursor"] != cursor or plan["selectedRunId"] != JOINT_RUN or plan["controlsAvailable"] is not False or
                tuple(w["role"] for w in plan["initialWindows"]) != ROLES):
            raise ValueError("historical Joint review returned a different selected cut")
        explorer, paper, detail, live = plan["initialWindows"]
        marker = f"Recorded Joint review · read only · r{i}\n"
        if (any(not w["body"].startswith(marker) for w in (explorer,paper,detail,live)) or
                any("recordedQuotes" in w for w in (paper,detail,live)) or
                any("recordedForecast" in w or "recordedNativeRule" in w for w in (explorer,paper,live))):
            raise ValueError("historical Joint evidence went to an unexpected view")
        if i in (1,2,3):
            cut = JOINT_LINES[i-1]
            plot = explorer["recordedQuotes"]
            weights = detail["recordedForecast"]["rows"]
            rule = detail["recordedNativeRule"]["percent"]
            expected_rule = {1:0,2:100,3:None}[i]
            if (plot["lastLine"] != cut or len(plot["rows"]) != cut or len(plot["quoteClock"]["rows"]) != cut or
                    type(rule) is not type(expected_rule) or rule != expected_rule or tuple(w["barText"] for w in weights) !=
                    {1:("50%","50%","0%"),2:(),3:("33.3333%","33.3334%","33.3333%")}[i]):
                raise ValueError("historical Joint evidence did not use the exact cut")
        elif "recordedQuotes" in explorer or "recordedForecast" in detail or "recordedNativeRule" in detail:
            raise ValueError("historical Joint terminal or genesis did not clear charts and bars")


def present_joint_review(preview, work, env, check, paths, frames, gtk):
    mode = "--gtk-joint-review" if gtk else "--native-joint-review-plan"
    with owned_child(["dotnet",preview,mode,*paths],work,env,check,8192 if gtk else 96*1024) as io:
        # An interactive local view has no playback timeout. A headless proof must finish.
        io.wait_until(io.done, None if gtk else time.monotonic()+PHASE_LIMIT)
        code = io.child.returncode
        if gtk:
            if io.output or code == 0 and io.errors:
                raise ValueError("historical Joint GTK produced unexpected output")
            return (code if code >= 0 else 128-code), b"", bytes(io.errors)
        if code or io.errors:
            raise ValueError("historical Joint headless proof did not complete")
        output = bytes(io.output)
        verify_joint_review(output, frames)
        return 0, output, b""


def run_joint(gtk, build_paths, root, work, env, check, *, review=False):
    if not sys.platform.startswith("linux"):
        raise ValueError("joint preview requires local Linux")
    paths, frames = capture_joint(build_paths["Egm.Replay"], root, work, env, check)
    if review:
        return present_joint_review(build_paths["Egm.Omarchy.Preview"], work, env, check, paths, frames, gtk)
    return present_joint(build_paths["Egm.Omarchy.Preview"], work, env, check, paths, frames, gtk)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def hex_pin(value, length=64):
    return isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{length}}}", value) is not None


def canonical_capsule(value):
    return (json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def read_bounded(path, ceiling):
    if not sys.platform.startswith("linux"):
        raise ValueError("the portable demo requires local Linux")
    # Inspect the opened inode without opening a FIFO/device for I/O. Open only that
    # captured regular inode for reading, never the caller's pathname a second time.
    anchor = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        observed = os.fstat(anchor)
        if not stat.S_ISREG(observed.st_mode) or not 0 < observed.st_size <= ceiling:
            raise ValueError("expected a bounded regular file for the portable demo")

        def version(info):
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

        fd = os.open(f"/proc/self/fd/{anchor}", os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK)
        try:
            if version(os.fstat(fd)) != version(observed):
                raise ValueError("portable demo input changed before capture")
            with os.fdopen(fd, "rb", closefd=False) as resource:
                data = resource.read(ceiling + 1)
            final = os.fstat(fd)
        finally:
            os.close(fd)
    finally:
        os.close(anchor)
    if len(data) != observed.st_size or len(data) > ceiling or version(final) != version(observed):
        raise ValueError("portable demo input changed during capture or exceeded its byte limit")
    return data

def build_manifest(contents):
    return "".join(f"{sha256(contents[slot])}  {relative}\n"
                   for slot, relative, _, _, _ in BUILD_SLOTS).encode("ascii")


def unique_object(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate portable demo fields")
    return row


def read_capsule(path, expected_capsule, expected_build, check, *, suite=False, profile=None):
    profile, fixtures, limits = capsule_layout(suite=suite, profile=profile)
    kind = profile.value
    if not hex_pin(expected_capsule) or not hex_pin(expected_build):
        raise ValueError("supply the independently retained capsule and tested build SHA-256 values")
    raw = read_bounded(path, CAPSULE_LIMIT)
    check()
    if sha256(raw) != expected_capsule:
        raise ValueError("portable capsule does not match the retained SHA-256")
    obj = json.loads(raw.decode("ascii"), object_pairs_hook=unique_object)
    if (type(obj) is not dict or set(obj) != {"kind", "schemaVersion", "sourceCommit", "sourceTree",
                                             "buildManifestSha256", "members"} or
            obj["kind"] != kind or type(obj["schemaVersion"]) is not int or obj["schemaVersion"] != 1 or
            not hex_pin(obj["sourceCommit"], 40) or not hex_pin(obj["sourceTree"], 40) or
            obj["buildManifestSha256"] != expected_build or
            type(obj["members"]) is not list or len(obj["members"]) != len(limits)):
        raise ValueError("unexpected portable capsule identity or shape")
    contents = {}
    remaining = DECODED_LIMIT
    for entry, (name, ceiling) in zip(obj["members"], limits):
        check()
        if (type(entry) is not dict or set(entry) != {"name", "bytes", "sha256", "data"} or
                entry["name"] != name or type(entry["bytes"]) is not int or
                not 0 < entry["bytes"] <= min(ceiling, remaining) or not hex_pin(entry["sha256"]) or
                not isinstance(entry["data"], str) or len(entry["data"]) != 4 * ((entry["bytes"] + 2) // 3)):
            raise ValueError("unexpected portable capsule member, order or byte length")
        try:
            received = base64.b64decode(entry["data"], validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError("invalid portable capsule Base64") from error
        if (len(received) != entry["bytes"] or sha256(received) != entry["sha256"] or
                base64.b64encode(received).decode("ascii") != entry["data"]):
            raise ValueError("portable capsule member content did not verify")
        contents[name] = received
        remaining -= len(received)
    if canonical_capsule(obj) != raw:
        raise ValueError("portable capsule must use its fixed canonical encoding")
    if sha256(build_manifest(contents)) != expected_build:
        raise ValueError("portable executables do not match the independently retained tested build")
    for name, length, digest in fixtures:
        if len(contents[name]) != length or sha256(contents[name]) != digest:
            raise ValueError("portable capsule contains a different fixed fixture")
    check()
    return contents


def materialize_capsule(root, contents, *, suite=False, profile=None):
    _, fixtures, _ = capsule_layout(suite=suite, profile=profile)
    for _, _, app, _, _ in BUILD_SLOTS:
        (root / app).mkdir(mode=0o700, exist_ok=True)
    for slot, _, app, name, _ in BUILD_SLOTS:
        (root / app / name).write_bytes(contents[slot])
    (root / "fixtures").mkdir(mode=0o700)
    for name, _, _ in fixtures:
        (root / "fixtures" / name).write_bytes(contents[name])
    return {app: root / app / f"{app}.dll" for _, _, app, _, _ in BUILD_SLOTS}


def open_capsule(args):
    profile, work_name = {
        "open": (CapsuleProfile.PACED, "egm-omarchy-paced-capsule"),
        "open-suite": (CapsuleProfile.SUITE, "egm-omarchy-suite-capsule"),
        "open-joint": (CapsuleProfile.JOINT, "egm-omarchy-joint-capsule"),
    }[args.operation]
    # The host and native library environment still belong to the trusted recipient.
    # Do not let ambient managed startup hooks/dependency overlays extend the pinned assemblies.
    inherited = {k: v for k, v in os.environ.items()
                 if not k.upper().startswith(("DOTNET_", "COREHOST_", "CORECLR_", "COMPLUS_", "COR_"))}
    env = dict(inherited, TZ="UTC", LC_ALL="C", DOTNET_EnableDiagnostics="0",
               DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
    try:
        with cancellation() as check:
            try:
                contents = read_capsule(args.capsule, args.capsule_sha256, args.build_sha256, check, profile=profile)
                with tempfile.TemporaryDirectory(prefix="egm-omarchy-capsule-") as private:
                    stage = Path(private)
                    work = stage / work_name
                    work.mkdir(mode=0o700)
                    build = materialize_capsule(work, contents, profile=profile)
                    if profile is CapsuleProfile.SUITE and args.demo == "explorer":
                        code, output, diagnostics = run_explorer(args.gtk, build, work, work, env, check)
                    elif profile is CapsuleProfile.JOINT:
                        code, output, diagnostics = run_joint(args.gtk, build, work, work, env, check, review=args.review)
                    else:
                        code, output, diagnostics = run(args.gtk, build, work, work, env, read_bounded, sha256, check)
                check()
                emit(sys.stdout.fileno(), output, check)
                try:
                    emit(sys.stderr.fileno(), diagnostics, check)
                except (OSError, ValueError):
                    if code == 0:
                        raise
                check()
                return code
            except (OSError, ValueError, KeyError, TypeError, RecursionError, subprocess.TimeoutExpired) as error:
                try:
                    message = (b"Portable Omarchy joint demo refused: could not verify or present the sealed capsule.\n"
                               if profile is CapsuleProfile.JOINT else
                               f"Portable Omarchy demo refused: {error}\n".encode("utf-8", errors="replace"))
                    emit(sys.stderr.fileno(), message, check)
                except (OSError, ValueError):
                    pass
                check()
                return 1
    except Cancelled as error:
        return error.args[0]


def capsule_cli():
    parser = argparse.ArgumentParser(description="Read a locally verified, portable synthetic paper demo.")
    sub = parser.add_subparsers(dest="operation", required=True)
    view = sub.add_parser("open", help="verify and open a portable demo capsule")
    suite = sub.add_parser("open-suite", help="verify a complete portable suite and open one explicitly selected demo")
    suite.add_argument("demo", choices=("paced", "explorer"))
    joint = sub.add_parser("open-joint", allow_abbrev=False, help="verify and open the combined Explorer and Detail paper demo")
    joint.add_argument("--review", action="store_true", help="select recorded Joint cuts manually (without a feed)")
    for command in (view, suite, joint):
        command.add_argument("capsule", type=Path)
        command.add_argument("capsule_sha256", help="independently retained hash of the complete capsule")
        command.add_argument("build_sha256", help="independently retained hash of the exact tested build manifest")
        command.add_argument("--gtk", action="store_true", help="explicitly open Wayland/GTK windows instead of headless output")
    return open_capsule(parser.parse_args())


if __name__ == "__main__":
    sys.exit(capsule_cli())
