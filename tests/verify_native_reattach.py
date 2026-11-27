"""Exercise the native feed's explicit handoff using two actual anonymous pipes without a display."""
from array import array
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
import termios
import time
from tempfile import TemporaryDirectory

from verify_snapshot_pipe import FIX, TIMEOUT, check, enc, framed

def verify(replay, preview, work):
    opts = [FIX/"synthetic-quotes.jsonl", "--scenario", FIX/"synthetic-risk-scenario.json",
            "--policy", FIX/"synthetic-risk-policy.json", "--max-quote-age-ms", "250"]
    producer = subprocess.run(["dotnet", replay, "snapshot-pipe", *opts], capture_output=True, timeout=TIMEOUT)
    check(producer.returncode == 0, producer)
    frames = []
    data = producer.stdout
    while data:
        n = struct.unpack_from(">I", data)[0]
        check(0 < n <= 2048 and len(data) >= n + 4, "Unbounded or incomplete producer frame")
        frames.append(json.loads(data[4:4+n]))
        data = data[4+n:]
    check(len(frames) == 13, "Unexpected producer length")

    first, later = frames[4], frames[5]
    base = first["snapshot"]
    env = dict(os.environ, XDG_RUNTIME_DIR=str(work), TZ="UTC")
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
        env.pop(key, None)

    def command(initial_fd, replacement_fd, option=None):
        return ["dotnet", preview, "--native-reattach-plan", base["runId"], base["epoch"],
                str(initial_fd), str(replacement_fd), *([option] if option else [])]

    @contextmanager
    def launch(replacement, option=None):
        initial, writer = os.pipe()
        try:
            with subprocess.Popen(command(initial, replacement, option), env=env,
                                  pass_fds=(initial,replacement), stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0) as client:
                os.close(initial); initial = None
                with os.fdopen(writer, "wb", buffering=0) as initial_writer:
                    writer = None
                    try:
                        yield client, initial_writer
                    finally:
                        if client.poll() is None:
                            client.kill(); client.wait(timeout=TIMEOUT)
        finally:
            if initial is not None: os.close(initial)
            if writer is not None: os.close(writer)

    def cursor(report, status, frame):
        original = frame["snapshot"]
        want = dict(status=status, runId=original["runId"], epoch=original["epoch"],
                    revision=original["revision"], snapshotSha256=frame["snapshotSha256"])
        check(report["value"]["projection"]["cursor"] == report["plan"]["cursor"] == want, report)
        roles = [win["role"] for win in report["plan"]["initialWindows"]]
        check(roles == ["explorer","paper","detail","liveDisabled"] and not report["plan"]["controlsAvailable"], report)
        body = report["plan"]["initialWindows"][1]["body"]
        exposure = original["state"]
        check(f'Held units: {exposure["heldUnits"]}' in body and
              f'Reserved buy units: {exposure["contingentBuyUnits"]}' in body and
              "Potential units: 4 / cap 4" in body, report)

    def queue(fd):
        b = array("i", [0])
        fcntl.ioctl(fd, termios.FIONREAD, b, True)
        return b[0]

    def take(client, stage):
        check(select.select([client.stdout], [], [], TIMEOUT)[0], f"Missing {stage} on preview stdout")
        raw = client.stdout.readline()
        check(raw, f"Preview ended before {stage}")
        value = json.loads(raw)
        check(value["stage"] == stage, value)
        return value

    def foreign(frame, **changes):
        snap = dict(frame["snapshot"], **changes)
        return framed(dict(snapshot=snap, snapshotSha256=sha256(enc(snap)).hexdigest()))

    def do_case(option=None, negative=None):
        read, write = os.pipe()
        try:
            with launch(read, option) as (client, start_writer):
                try:
                    # Leave stdin empty and open until the reader confirms it is waiting.
                    initial = take(client, "initial")
                    check(initial["rejected"] and initial["value"]["readPending"], initial)
                    early = framed(frames[3]) + framed(first) if negative is None else negative[0]
                    check(os.write(write, early) == len(early) and queue(read) == len(early),
                          "Preview consumed an unauthorized replacement before initial EOF")
                    start_writer.write(framed(first)); start_writer.close()
                    ended = take(client, "firstEnd")
                    check(ended["value"]["endReason"] == "endOfStream", ended)
                    cursor(ended, "staleLastKnown", first)
                    if option == "--no-attach":
                        check(client.wait(timeout=TIMEOUT) == 0 and queue(read) == len(early),
                              "EOF triggered an automatic reattach")
                        check(not client.stderr.read(), "Idle preview stderr")
                        return {"firstEnd": ended, "replacementUnread": True}
                    armed = take(client, "armed")
                    check(armed["rejected"] and armed["value"]["version"] == ended["value"]["version"] + 1 and
                          not armed["value"]["frames"], armed)
                    cursor(armed, "staleLastKnown", first)
                    if negative is not None:
                        os.close(write); write = None
                        bad = take(client, "replacement")
                        cursor(bad, "staleLastKnown", first)
                        check(bad["value"]["endReason"] == negative[1] and take(client, "secondEnd")["value"] == bad["value"],
                              (bad, negative[1]))
                        check(client.wait(timeout=TIMEOUT) == 1 and not client.stderr.read(), "Bad frame accepted")
                        return bad
                    deadline = time.monotonic() + TIMEOUT
                    while queue(read):
                        check(time.monotonic() < deadline, "Old and identical frames did not drain")
                        time.sleep(.005)
                    check(not select.select([client.stdout], [], [], .1)[0],
                          "A lower or identical revision signaled progress")
                    check(os.write(write, framed(later)) == len(framed(later)), "Partial fixture write")
                    progress = take(client, "replacement")
                    check(progress["value"]["readPending"] and progress["value"]["endReason"] is None and
                          progress["value"]["frames"] == 3, progress)
                    cursor(progress, "validatedSnapshot", later)
                    if option == "--close-check":
                        final = take(client, "closed")
                        check(final["value"]["endReason"] == "cancelled", final)
                    else:
                        os.close(write); write = None
                        final = take(client, "secondEnd")
                        check(final["value"]["endReason"] == "endOfStream", final)
                    cursor(final, "staleLastKnown", later)
                    check(final["value"]["version"] == progress["value"]["version"] + 1, final)
                    check(client.wait(timeout=TIMEOUT) == 0 and not client.stderr.read(),
                          "Pipeline did not complete while expected")
                    return dict(firstEnd=ended, armed=armed, replacement=progress, final=final)
                finally:
                    if client.poll() is None:
                        client.kill(); client.wait(timeout=TIMEOUT)
        finally:
            os.close(read)
            if write is not None: os.close(write)

    check(base["state"]["heldUnits"] == 2 and base["state"]["contingentBuyUnits"] == 2 and
          later["snapshot"]["state"]["heldUnits"] == 3 and later["snapshot"]["state"]["contingentBuyUnits"] == 1,
          "Fixture no longer exercises the held plus reserved transition")
    unused = do_case("--no-attach")
    attached = do_case()
    cancelled = do_case("--close-check")
    state = dict(base["state"], heldUnits=1, contingentBuyUnits=3)
    errors = {
        "wrongEpoch": do_case(negative=(foreign(later, epoch="unapproved-next-epoch"), "resetRequired")),
        "wrongRun": do_case(negative=(foreign(later, runId="a" * 64), "resetRequired")),
        "conflict": do_case(negative=(foreign(first, state=state), "invalid")),
        "partial": do_case(negative=(framed(later)[:-1], "truncatedPayload")),
    }

    # The child must release both its owned handle and the original inherited copy.
    # Drop our read copy immediately and require actual EPIPE before child exit.
    def broken_before_exit(fail_initial):
        r, w = os.pipe()
        try:
            with launch(r, "--release-check") as (child, start_writer):
                os.close(r); r = None
                try:
                    take(child, "initial")
                    if not fail_initial:
                        bad = foreign(later, epoch="unapproved-next-epoch")
                        check(os.write(w, bad) == len(bad), "Short write for rejected replacement")
                    initial = (struct.pack(">I", 2049)
                               if fail_initial else framed(first))
                    start_writer.write(initial)
                    if not fail_initial: start_writer.close()
                    ended = take(child, "firstEnd")
                    if fail_initial:
                        check(ended["value"]["endReason"] == "invalidSize", ended)
                    else:
                        take(child, "armed")
                        take(child, "replacement")
                        ended = take(child, "secondEnd")
                        cursor(ended, "staleLastKnown", first)
                        check(ended["value"]["endReason"] == "resetRequired", ended)
                    check(child.poll() is None, "Rejection was observed only after the viewer exited")
                    def require_broken_pipe(writer, label):
                        try:
                            os.write(writer, b"x")
                        except BrokenPipeError:
                            pass
                        else:
                            raise AssertionError(f"Rejected viewer retained an inherited {label} read descriptor")
                        check(child.poll() is None, f"The viewer exited before {label} EPIPE was confirmed")
                    if fail_initial:
                        require_broken_pipe(start_writer.fileno(), "initial")
                    require_broken_pipe(w, "replacement")
                    check(child.wait(timeout=TIMEOUT) == 1 and not child.stderr.read(), "Unexpected process termination")
                finally:
                    if child.poll() is None:
                        child.kill(); child.wait(timeout=TIMEOUT)
        finally:
            if r is not None: os.close(r)
            os.close(w)
        return True

    rejected_released = broken_before_exit(False)
    dormant_released = broken_before_exit(True)

    # The epoch is selected before either source; an unapproved first frame cannot bootstrap the cursor.
    r, w = os.pipe()
    try:
        with launch(r, "--no-attach") as (p, start_writer):
            start_writer.write(foreign(first, epoch="unapproved-initial-epoch")); start_writer.close()
            take(p, "initial")
            end = take(p, "firstEnd")
            check(end["value"]["endReason"] == "resetRequired" and end["plan"]["cursor"]["status"] == "noSnapshot" and
                  p.wait(timeout=TIMEOUT) == 1 and not p.stderr.read(), end)
    finally:
        os.close(r); os.close(w)

    r, w = os.pipe()
    other, other_w = os.pipe()
    alias = os.dup(r)
    named = work/"not-an-anonymous-pipe"
    os.mkfifo(named, 0o600)
    named_fd = os.open(named, os.O_RDONLY | os.O_NONBLOCK)
    regular = os.open(FIX/"synthetic-quotes.jsonl", os.O_RDONLY)
    pin = os.open(f"/proc/self/fd/{r}", os.O_PATH)
    try:
        nil = subprocess.DEVNULL
        for first_fd, fd, stdin, inherited in [(r, 0, nil, (r,)), (r, w, nil, (r,w)),
                (r, r, nil, (r,)), (r, alias, nil, (r,alias)), (r, named_fd, nil, (r,named_fd)),
                (r, regular, nil, (r,regular)), (r, pin, nil, (r,pin)), (regular, r, nil, (regular,r)),
                (r, 1_000_000_000, nil, (r,)), (2, r, nil, (r,)), (r, other, r, (r,other)),
                (r, other, other, (r,other)), (r, other, regular, (r,other))]:
            got = subprocess.run(command(first_fd, fd), stdin=stdin, pass_fds=inherited, env=env, capture_output=True, timeout=TIMEOUT)
            check(got.returncode == 1 and not got.stdout and not got.stderr, ("Unsuitable descriptor not quietly refused", got))
        # Prequeue valid bytes and require preset-diagnostic alias rejection to leave
        # both pipes untouched even if stdout/stderr themselves are protocol writers.
        start = framed(first)
        next_frame = framed(later)
        os.write(w, start)
        os.write(other_w, next_frame)
        for cli, standard_in, out, err, inherited in [
                (command(r,other), nil, w, subprocess.PIPE, (r,other)),
                (command(r,other), nil, subprocess.PIPE, other_w, (r,other)),
                (command(r,other), nil, subprocess.PIPE, subprocess.PIPE, (r,other,alias)),
                (command(r,other), nil, subprocess.PIPE, subprocess.PIPE, (r,other,w)),
                (command(r,other), r, subprocess.PIPE, other_w, (r,other)),
                (command(r,other), other, w, subprocess.PIPE, (r,other)),
                (command("bad",other), nil, w, other_w, (r,other)),
                (command(r,other)[:-1], nil, w, other_w, (r,other)),
                (command(r,0), nil, w, other_w, (r,other))]:
            got = subprocess.run(cli, stdin=standard_in, stdout=out, stderr=err, pass_fds=inherited,
                                 env=env, timeout=TIMEOUT)
            check(got.returncode == 1 and not got.stdout and not got.stderr and
                  queue(r) == len(start) and queue(other) == len(next_frame), ("Startup refusal altered pipe bytes", got))
        no_gui = subprocess.run(["dotnet",preview,"--gtk-local-reattach",base["runId"],base["epoch"],str(r),str(other)],
                                stdin=subprocess.DEVNULL, pass_fds=(r,other), capture_output=True, timeout=TIMEOUT, env=env)
        check(no_gui.returncode == 3 and b"no GTK initialization" in no_gui.stderr, no_gui)
    finally:
        for fd in (r,w,other,other_w,alias,named_fd,regular,pin): os.close(fd)

    return dict(schemaVersion=1, kind="nativeLocalReattachment", unused=unused,
                attached=attached, cancelled=cancelled, rejected=errors,
                rejectedReleased=rejected_released, dormantReleased=dormant_released)

if __name__ == "__main__":
    replay, preview = map(lambda s: Path(s).resolve(strict=True), sys.argv[1:3])
    with TemporaryDirectory() as d:
        result = verify(replay, preview, Path(d))
    evidence = enc(result) + b"\n"
    if len(sys.argv) > 3:
        with Path(sys.argv[3]).open("xb") as out: out.write(evidence)
    print("PASS: explicit local reattachment preserved stale risk, rejected invalid replacements, and stopped with an open writer; SHA-256", sha256(evidence).hexdigest())
