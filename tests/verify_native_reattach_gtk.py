"""Drive actual managed GTK callbacks over real local pipes, without a desktop."""
from array import array
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import select
import shutil
import struct
import subprocess
import sys
import termios
import time
from tempfile import TemporaryDirectory

from verify_snapshot_pipe import FIX

TIMEOUT = 12
TITLES = [f"EGM | {role} | OFFLINE" for role in ("Explorer", "Paper", "Detail", "Live unavailable")]

def queued(fd):
    buffer = array("i", [0])
    fcntl.ioctl(fd, termios.FIONREAD, buffer, True)
    return buffer[0]

class Driver:
    def __init__(self, process, control):
        self.p, self.control, self.pending = process, control, b""

    def line(self, until):
        while b"\n" not in self.pending:
            delay = until - time.monotonic()
            assert delay > 0 and select.select([self.p.stdout], [], [], delay)[0], "GTK ABI emitted no complete response"
            block = os.read(self.p.stdout.fileno(), 65536)
            assert block, f"GTK ABI exited early: {self.p.poll()}, {self.p.stderr.read()!r}"
            self.pending += block
        line, self.pending = self.pending.split(b"\n", 1)
        return line.decode("utf-8")

    def call(self, command):
        self.control.write((command + "\n").encode())
        until = time.monotonic() + TIMEOUT
        rows = []
        while (line := self.line(until)) != "done":
            rows.append(line)
        return rows

    def dump(self):
        rows = {}
        for line in self.call("dump"):
            kind, id_, opened, written, presented, title, body = line.split(":")
            assert kind == "view"
            rows[int(id_)] = (opened == "1", int(written), int(presented),
                              bytes.fromhex(title).decode(), bytes.fromhex(body).decode())
        return rows

    def wait(self, pred):
        end = time.monotonic() + TIMEOUT
        while True:
            assert not self.call("tick")
            rows = self.dump()
            if pred(rows):
                return rows
            assert time.monotonic() < end, rows
            time.sleep(.005)

def produce(replay):
    data = subprocess.check_output(["dotnet", replay, "snapshot-pipe", FIX/"synthetic-quotes.jsonl",
                                    "--scenario", FIX/"synthetic-risk-scenario.json",
                                    "--policy", FIX/"synthetic-risk-policy.json",
                                    "--max-quote-age-ms", "250"], timeout=TIMEOUT)
    raw, docs = [], []
    while data:
        size = struct.unpack_from(">I", data)[0]
        assert 0 < size <= 2048 and len(data) >= 4 + size
        raw.append(data[:4 + size])
        docs.append(json.loads(raw[-1][4:]))
        data = data[size + 4:]
    assert len(raw) == 13
    return raw, docs

def witness(rows, frame, ids, fresh, reason=None):
    snap = frame["snapshot"]
    for i in ids:
        assert rows[i][0]
        body = rows[i][4]
        for line in (f'Selected run: {snap["runId"]}', f'Displayed run: {snap["runId"]}',
                     f'Epoch: {snap["epoch"]}', f'Revision: {snap["revision"]}',
                     "Validated recorded snapshot" if fresh else "Stale last-known snapshot"):
            assert line in body.splitlines(), (line, body)
        assert ([x for x in body.splitlines() if x.startswith("Local input ended:")] ==
                ([f"Local input ended: {reason}"] if reason else [])), body
        if rows[i][3] == TITLES[1]:
            assert f'Held units: {snap["state"]["heldUnits"]}' in body
            assert f'Reserved buy units: {snap["state"]["contingentBuyUnits"]}' in body
            assert "Potential units: 4 / cap 4" in body
    if rows[3][0]:
        assert rows[3][3] == TITLES[3]
        assert "Live view unavailable. No orders or market data." in rows[3][4]
        assert "Revision:" not in rows[3][4]

def session(preview, env, raw, frames, malformed):
    base, advanced = frames[4], frames[5]
    assert [x["snapshot"]["revision"] for x in (base, advanced)] == [4, 5]
    assert [(x["snapshot"]["state"]["heldUnits"], x["snapshot"]["state"]["contingentBuyUnits"])
            for x in (base, advanced)] == [(2, 2), (3, 1)]
    initial, iw = os.pipe()
    replacement, rw = os.pipe()
    control, cw = os.pipe()
    with ExitStack() as files:
        iread, iwrite, rread, rwrite, cread, cwrite = [files.enter_context(os.fdopen(fd, mode, buffering=0)) for fd, mode in
                                     ((initial, "rb"), (iw, "wb"), (replacement, "rb"), (rw, "wb"), (control, "rb"), (cw, "wb"))]
        prequeued = raw[4]
        assert rwrite.write(prequeued) == len(prequeued)
        p = subprocess.Popen(["dotnet", preview, "--gtk-local-reattach", base["snapshot"]["runId"],
                              base["snapshot"]["epoch"], str(initial), str(replacement)],
                             env=dict(env, EGM_GTK_ABI_CONTROL_FD=str(control)),
                             pass_fds=(initial, replacement, control), bufsize=0,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with p:
            try:
                iread.close()
                cread.close()
                gui = Driver(p, cwrite)
                until = time.monotonic() + TIMEOUT
                assert [gui.line(until) for _ in range(4)] == ["backend:wayland", "init", "timer-install:50", "ready"]
                first = gui.dump()
                assert [first[i][3] for i in range(4)] == TITLES
                assert all(first[i][0] for i in range(4))
                assert queued(replacement) == len(prequeued)
                assert iwrite.write(raw[4]) == len(raw[4])
                ready = gui.wait(lambda r: "Revision: 4" in r[1][4])
                witness(ready, base, (0, 1, 2), True)
                # Calling the real menu while the original reader is still active must be inert.
                assert not gui.call("activate 0 Reattach read-only input")
                assert queued(replacement) == len(prequeued)
                iwrite.close()
                stale = gui.wait(lambda r: "endOfStream" in r[1][4])
                witness(stale, base, (0, 1, 2), False, "endOfStream")
                assert queued(replacement) == len(prequeued)
                assert not gui.call("close 2")
                assert not gui.call("activate 0 Reattach read-only input")
                armed = gui.wait(lambda r: queued(replacement) == 0 and "endOfStream" not in r[1][4])
                witness(armed, base, (0, 1), False)
                assert not armed[2][0] and armed[2][1] == stale[2][1]
                assert not gui.call("activate 1 Reattach read-only input")
                assert rwrite.write(raw[3]) == len(raw[3])
                after_repeat = gui.wait(lambda r: queued(replacement) == 0)
                assert {i: (r[0], r[2:]) for i, r in after_repeat.items()} == {
                    i: (r[0], r[2:]) for i, r in armed.items()
                }, "A second attach or lower/equal frames changed displayed data"
                witness(after_repeat, base, (0, 1), False)
                assert rwrite.write(raw[5]) == len(raw[5])
                fresh = gui.wait(lambda r: "Revision: 5" in r[1][4])
                witness(fresh, advanced, (0, 1), True)
                assert not fresh[2][0] and fresh[2][1] == armed[2][1]
                assert not gui.call("activate 0 Detail")
                reopened = gui.dump()
                assert len(reopened) == 5 and reopened[4][3] == TITLES[2]
                witness(reopened, advanced, (0, 1, 4), True)
                assert not gui.call("activate 1 Detail")
                shown = gui.dump()
                assert len(shown) == 5 and shown[4][2] == reopened[4][2] + 1
                if malformed:
                    assert rwrite.write(b"\0" * 4) == 4
                    terminal = gui.wait(lambda r: "invalidSize" in r[1][4])
                    witness(terminal, advanced, (0, 1, 4), False, "invalidSize")
                else:
                    # The replacement writer stays open and the reader has no next frame.
                    assert queued(replacement) == 0
                for id_ in (0, 1, 3):
                    assert not gui.call(f"close {id_}")
                    assert p.poll() is None
                assert gui.call("close 4") == ["quit"]
                assert not rwrite.closed and p.wait(timeout=TIMEOUT) == 0
                assert gui.line(time.monotonic() + TIMEOUT) == "timer-remove:23"
                assert not gui.pending and not p.stdout.read() and not p.stderr.read()
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=TIMEOUT)

if __name__ == "__main__":
    if not sys.platform.startswith("linux") or not (compiler := shutil.which("cc")):
        print("SKIP: native reattach ABI test requires Linux and a C compiler; no callback test performed.")
        sys.exit(0)
    replay, preview = [Path(p).resolve(strict=True) for p in sys.argv[1:3]]
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        src = Path(__file__).with_name("fake_native_reattach_gtk.c")
        shim = folder / "libgtk-3.so.0"
        subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
                        src, "-o", shim], check=True, capture_output=True, timeout=TIMEOUT)
        for name in ("libgdk-3.so.0", "libgobject-2.0.so.0", "libglib-2.0.so.0"):
            (folder/name).symlink_to(shim.name)
        env = dict(os.environ, LD_LIBRARY_PATH=str(folder), XDG_RUNTIME_DIR=str(folder), WAYLAND_DISPLAY="test-reattach-abi")
        env.pop("WAYLAND_SOCKET", None)
        env.pop("DISPLAY", None)
        raw, frames = produce(replay)
        for malformed in (True, False):
            session(preview, env, raw, frames, malformed)
    print("PASS: actual GTK reattach menu and view callbacks, real unread pipes, stale/fresh/reopen/invalid, close while writer open")
