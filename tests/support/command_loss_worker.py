"""Private Linux test worker for one fictional request and its joint state/receipt."""
import base64
import fcntl
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops"))
from portable_paper_checkpoint import require, stage_release, strict_json
from retained_history_artifact import directory_fd, private_fd

SLOT = "joint-state.json"
LOCK = ".command-lab.lock"
LIMIT = 4096


class CommitUncertain(Exception):
    pass


def plan(host, release, release_pin, trust, requests, scope, case, cut, raw):
    with TemporaryDirectory(prefix="egm-command-loss-build-") as fname:
        stage = Path(fname)
        stage_release(release, release_pin, stage)
        result = subprocess.run(["dotnet", str(host), str(stage / "Egm.Replay.dll"),
                                 str(trust), str(requests), scope, case, cut],
                                input=raw, capture_output=True, cwd=stage, timeout=20, check=False)
    require(result.returncode == 0 and not result.stderr and 0 < len(result.stdout) <= 4 * LIMIT,
            "Native exact fixture or committed joint state did not verify")
    decoded = strict_json(result.stdout)
    require(type(decoded) is dict and set(decoded) == {"output", "replacement"},
            "Invalid private lab plan")
    output = base64.b64decode(decoded["output"], validate=True)
    replacement = (base64.b64decode(decoded["replacement"], validate=True)
                   if decoded["replacement"] is not None else None)
    require(0 < len(output) <= LIMIT and (replacement is None or 0 < len(replacement) <= LIMIT),
            "Invalid private plan byte length")
    return output, replacement


def publish(directory, proposed, stop):
    pending = ".command-pending-" + secrets.token_hex(12)
    attempted = False
    created = False
    try:
        fd = private_fd(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, directory)
        created = True
        with os.fdopen(fd, "wb") as out:
            out.write(proposed)
            out.flush()
            os.fsync(out.fileno())
        if stop == "before-replace":
            os.kill(os.getpid(), signal.SIGSTOP)
        attempted = True
        os.replace(pending, SLOT, src_dir_fd=directory, dst_dir_fd=directory)
        pending = None
        os.fsync(directory)
        if stop == "after-sync":
            os.kill(os.getpid(), signal.SIGSTOP)
    except OSError as exc:
        if attempted:
            raise CommitUncertain from exc
        raise
    finally:
        if created and pending is not None:
            try:
                os.unlink(pending, dir_fd=directory)
            except FileNotFoundError:
                pass


def apply(host, release, pin, trust, requests, path, scope, case, cut, stop):
    # Only this test supervisor selects the trusted frozen observer cut. There is no caller
    # authority clock and no supported user-facing entry point. Each side of a test is its
    # own controlled lab execution, not a service accepting arbitrarily replayed clock claims.
    if cut == "enroll":
        require(stop == "none", "Enrollment is not a kill boundary")
        output, proposed = plan(host, release, pin, trust, requests, scope, case, cut, b"")
        require(proposed is not None, "Missing genesis")
        path.mkdir(mode=0o700)
        directory = directory_fd(path)
        try:
            os.close(private_fd(LOCK, os.O_WRONLY | os.O_CREAT | os.O_EXCL, directory))
            publish(directory, proposed, "none")
        finally:
            os.close(directory)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        return output

    directory = directory_fd(path)
    try:
        lock = private_fd(LOCK, os.O_RDWR, directory)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with os.fdopen(private_fd(SLOT, os.O_RDONLY, directory), "rb") as source:
                raw = source.read(LIMIT + 1)
            require(0 < len(raw) <= LIMIT, "Missing or oversized jointly committed state")
            output, proposed = plan(host, release, pin, trust, requests, scope, case, cut, raw)
            if proposed is not None:
                publish(directory, proposed, stop)
            elif strict_json(output).get("receipt") is not None:
                # Never acknowledge a replayed receipt before the committed name is synced.
                os.fsync(directory)
            return output
        finally:
            os.close(lock)
    finally:
        os.close(directory)


def main():
    os.umask(0o077)
    try:
        host, release, pin, trust, requests, store, scope, case, cut, stop = sys.argv[1:]
        require(stop in ("none", "before-replace", "after-sync"), "Invalid process-loss boundary")
        output = apply(Path(host), Path(release), pin, Path(trust), Path(requests),
                       Path(store), scope, case, cut, stop)
    except CommitUncertain:
        print("Fictional state/receipt publication attempted; its durability is unconfirmed.", file=sys.stderr)
        return 1
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Fictional command-loss worker refused the experiment. No usable receipt.", file=sys.stderr)
        return 1
    try:
        sys.stdout.buffer.write(output + b"\n")
        sys.stdout.buffer.flush()
        return 0
    except OSError:
        # Durable fictional state is never rolled back on response-delivery failure.
        sys.stdout = open(os.devnull, "w")
        print("Fictional worker could not deliver its response; no usable receipt.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
