"""Own one verified, finite presentation stream for the existing Omarchy demo launcher."""
from contextlib import ExitStack, contextmanager
import json
import os
import select
import selectors
import signal
import subprocess
import sys
import time

FIXTURES = (
    ("synthetic-quotes.jsonl", 5105, "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"),
    ("synthetic-same-run-paper-v1.json", 449, "a29ba1aa4271aaebb5f40e36660bef0039128bbf0d4c5563218b0a92ab78742e"),
    ("synthetic-same-run-policy-v1.json", 224, "10fe325bf4c39b5db732108924d1c5f8e26d7a9aec0c0d3efc5c83fdcb4d5673"),
    ("synthetic-same-run-receipts-v1.json", 11078, "9045f1b7754db69c699d41ae1335aedbe864e73aa0cdc5e253e90fb82d45511e"),
)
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
