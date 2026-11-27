"""Opt-in Linux rehearsal: a stalled observer cannot block a finite synthetic engine."""
import argparse
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import selectors
import stat
import struct
import subprocess
import sys
import time

from dot_restart_rehearsal import TERMINAL_DIAGNOSTIC, child_environment, engine_command, fingerprints, require


FRAME_LIMIT = 2048
FRAME_COUNT_LIMIT = 1002
DIAGNOSTIC_LIMIT = 4096


@dataclass(frozen=True)
class Outcome:
    producer_exit: int
    producer_diagnostic: bytes
    received: int
    forwarded: int
    observer: str


class SharedDiagnosticSink(ValueError):
    pass


def validate_pipe(fd):
    info = os.fstat(fd)
    require(sys.platform == "linux" and stat.S_ISFIFO(info.st_mode) and
            re.fullmatch(r"pipe:\[[0-9]+\]", os.readlink(f"/proc/self/fd/{fd}")),
            "Observer output must be an anonymous Linux pipe")
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    require((flags & os.O_ACCMODE) == os.O_WRONLY and flags & os.O_NONBLOCK and not (flags & os.O_DIRECT) and
            os.fpathconf(fd, "PC_PIPE_BUF") >= FRAME_LIMIT + 4,
            "Observer requires an exclusive writable nonblocking ordinary pipe with sufficient PIPE_BUF")
    return info


def relay(command, observer_fd, timeout=10):
    validate_pipe(observer_fd)
    deadline = time.monotonic() + timeout

    def remaining():
        seconds = deadline - time.monotonic()
        require(seconds > 0, "Finite snapshot observer relay timed out")
        return seconds

    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=child_environment()) as child:
        try:
            frame = bytearray()
            need = 4
            diagnostics = bytearray()
            received = forwarded = 0
            observer = "notDetached"
            with selectors.DefaultSelector() as poll:
                poll.register(child.stdout, selectors.EVENT_READ)
                poll.register(child.stderr, selectors.EVENT_READ)
                while poll.get_map():
                    for key, _ in poll.select(remaining()):
                        if key.fileobj is child.stderr:
                            chunk = os.read(key.fd, min(8192, DIAGNOSTIC_LIMIT - len(diagnostics) + 1))
                            if not chunk:
                                poll.unregister(key.fileobj)
                                continue
                            diagnostics.extend(chunk)
                            require(len(diagnostics) <= DIAGNOSTIC_LIMIT, "Producer diagnostic limit")
                            continue
                        chunk = os.read(key.fd, need - len(frame))
                        if not chunk:
                            require(not frame, "Truncated producer frame")
                            poll.unregister(key.fileobj)
                            continue
                        frame.extend(chunk)
                        if len(frame) != need:
                            continue
                        if need == 4:
                            size, = struct.unpack(">I", frame)
                            require(0 < size <= FRAME_LIMIT and received < FRAME_COUNT_LIMIT,
                                    "Producer frame size or count limit")
                            need += size
                            continue
                        received += 1
                        if observer == "notDetached":
                            try:
                                written = os.write(observer_fd, frame)
                            except BlockingIOError:
                                observer = "detachedBackpressure"
                            except BrokenPipeError:
                                observer = "detachedClosed"
                            except OSError:
                                observer = "transportError"
                            else:
                                if written != len(frame):
                                    observer = "transportTorn"
                                else:
                                    forwarded += 1
                        frame.clear()
                        need = 4
            exit_code = child.wait(timeout=remaining())
            return Outcome(exit_code, bytes(diagnostics), received, forwarded, observer)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()


def main(release, observer_fd, diagnostic_fd, diagnostics):
    # Check this before any error can be written into the observer stream.
    output = os.fstat(observer_fd)
    diagnostic = os.fstat(diagnostic_fd)
    if (output.st_dev, output.st_ino) == (diagnostic.st_dev, diagnostic.st_ino):
        raise SharedDiagnosticSink("Diagnostics must not share the observer pipe")
    validate_pipe(observer_fd)
    fingerprints(release)  # Existing bounded frozen input and trusted local Release checks.
    result = relay(engine_command(release, "snapshot-pipe", []), observer_fd)
    diagnostics.write(result.producer_diagnostic)
    diagnostics.write((f"Observer relay: {result.observer}; forwarded {result.forwarded} of {result.received} frames; "
                       f"producer exit {result.producer_exit}; no observer acknowledgment.\n").encode("ascii"))
    if result.producer_exit:
        return result.producer_exit if result.producer_exit > 0 else 1
    require(result.observer not in ("transportError", "transportTorn"), "Observer transport failed")
    require(result.received == 13 and result.producer_diagnostic == TERMINAL_DIAGNOSTIC,
            "Producer did not complete the frozen fixture")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path, help="Previously verified trusted local Egm.Replay Release directory")
    args = parser.parse_args()
    try:
        raise SystemExit(main(args.release_dir, sys.stdout.fileno(), sys.stderr.fileno(), sys.stderr.buffer))
    except SharedDiagnosticSink:
        raise SystemExit(1)  # There is no separate channel on which to describe the invalid descriptor.
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Snapshot observer relay failed: {error}", file=sys.stderr)
        raise SystemExit(1)
