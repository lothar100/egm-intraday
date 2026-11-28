"""Publish or inspect one local, source-free historical synthetic retained artifact."""
import argparse
import fcntl
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from portable_paper_checkpoint import bounded, canonical, pin, require, sha, stage_release, strict_json

ARTIFACT = "retained-history.json"
LOCK = "publisher.lock"
LIMIT = 16 << 10


class PublicationUncertain(Exception):
    pass


def directory_fd(store):
    fd = os.open(store, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK)
    s = os.fstat(fd)
    if s.st_uid != os.getuid() or s.st_mode & 0o077:
        os.close(fd)
        raise ValueError("Expected an existing private user-owned retained store.")
    return fd


def private_fd(name, flags, directory):
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
    s = os.fstat(fd)
    if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077 or s.st_nlink != 1:
        os.close(fd)
        raise ValueError("Expected a private regular retained member without hard links.")
    return fd


def committed(directory, independent):
    require(pin(independent, 64), "Supply the independently retained exact artifact digest.")
    with os.fdopen(private_fd(ARTIFACT, os.O_RDONLY, directory), "rb") as f:
        value = f.read(LIMIT + 1)
    require(0 < len(value) <= LIMIT and sha(value) == independent,
            "Committed historical artifact does not match the independently retained exact artifact pin.")
    return value


def verified(stage, raw, head, expected_history, filename):
    require(head in (5, 6) and pin(expected_history, 64),
            "Supply one exact known head and an independently retained ordered history digest.")
    # The native inspector has no source inputs. It gets the exact captured bytes to be accepted.
    path = stage / filename
    with path.open("xb") as f:
        f.write(raw)
    args = ["dotnet", str(stage / "Egm.Replay.dll"), "synthetic-retained-artifact-inspect",
            str(path), str(head), expected_history]
    result = subprocess.run(args, cwd=stage, timeout=15, stdin=subprocess.DEVNULL, capture_output=True,
                            check=False, env=dict(os.environ, TZ="UTC", LC_ALL="C", DOTNET_EnableDiagnostics="0",
                                                  DOTNET_CLI_TELEMETRY_OPTOUT="1"))
    require(result.returncode == 0 and not result.stderr and 0 < len(result.stdout) <= LIMIT and
            result.stdout.endswith(b"\n"),
            "Native source-free verification did not accept the entire pinned ordered chain.")
    item = strict_json(result.stdout)
    require(isinstance(item, dict) and type(item.get("schemaVersion")) is int and item["schemaVersion"] == 1 and
            item.get("kind") == "syntheticHistoricalRetainedArtifactInspection" and
            item.get("historicalOnly") is True and item.get("syntheticOnly") is True and
            all(item.get(k) is False for k in ("current", "controlsAvailable", "nativeReplayed")) and
            item.get("historySha256") == expected_history and item.get("head", {}).get("revision") == head and
            len(item.get("history", ())) == head - 3,
            "Native source-free evidence returned an unexpected scope.")
    return item


def inspect(store, head, expected_artifact, expected_history, release, expected_release):
    directory = directory_fd(store)
    try:
        raw = committed(directory, expected_artifact)
        with TemporaryDirectory(prefix="egm-retained-inspect-") as directory_:
            stage = Path(directory_)
            stage_release(release, expected_release, stage)
            item = verified(stage, raw, head, expected_history, "captured.json")
        return canonical(dict(schemaVersion=1, kind="verifiedSyntheticHistoricalRetainedFile",
                              artifactSha256=expected_artifact, releaseSha256=expected_release, inspection=item))
    finally:
        os.close(directory)


def publish(store, capture, head, expected_artifact, expected_history, release, expected_release,
            previous_artifact=None, previous_history=None, boundary=None):
    """boundary is an internal process-loss test hook, never exposed as a CLI option."""
    require(pin(expected_artifact, 64), "Supply the independently retained exact artifact digest.")
    require((head == 5 and previous_artifact is None and previous_history is None) or
            (head == 6 and pin(previous_artifact, 64) and pin(previous_history, 64)),
            "Head 5 needs an empty store; head 6 needs independently retained exact prior pins.")
    raw = bounded(capture, LIMIT)
    require(sha(raw) == expected_artifact, "Candidate bytes do not match the independent artifact pin.")
    directory = directory_fd(store)
    pending = None
    attempted_replace = False
    try:
        lock = private_fd(LOCK, os.O_RDWR | os.O_CREAT, directory)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with TemporaryDirectory(prefix="egm-retained-publish-") as directory_:
                stage = Path(directory_)
                stage_release(release, expected_release, stage)
                candidate = verified(stage, raw, head, expected_history, "candidate.json")
                if head == 5:
                    try:
                        os.stat(ARTIFACT, dir_fd=directory, follow_symlinks=False)
                    except FileNotFoundError:
                        pass
                    else:
                        raise ValueError("Head 5 requires no previously published retained head.")
                else:
                    prior = committed(directory, previous_artifact)
                    predecessor = verified(stage, prior, 5, previous_history, "prior.json")
                    require(predecessor["floor"] == candidate["floor"] and
                            predecessor["history"] == candidate["history"][:2],
                            "New artifact is not a verified continuation of the exact prior chain.")
            pending = ".retained-pending-" + secrets.token_hex(12)
            with os.fdopen(private_fd(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY, directory), "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            if boundary is not None:
                boundary("beforeReplace")
            attempted_replace = True
            os.replace(pending, ARTIFACT, src_dir_fd=directory, dst_dir_fd=directory)
            pending = None
            if boundary is not None:
                boundary("afterReplace")
            os.fsync(directory)
            return canonical(dict(schemaVersion=1, kind="publishedSyntheticHistoricalRetainedFile",
                                  artifactSha256=expected_artifact, releaseSha256=expected_release,
                                  historySha256=expected_history, head=head, historicalOnly=True,
                                  current=False, controlsAvailable=False))
        finally:
            if pending is not None:
                try:
                    os.unlink(pending, dir_fd=directory)
                except FileNotFoundError:
                    pass
            os.close(lock)
    except OSError as e:
        if attempted_replace:
            raise PublicationUncertain("A replace was attempted. Inspect with independently retained pins; no success receipt.") from e
        raise
    finally:
        os.close(directory)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    for key in ("publish", "inspect"):
        s = modes.add_parser(key)
        s.add_argument("store", type=Path)
        if key == "publish":
            s.add_argument("capture", type=Path)
        s.add_argument("head", type=int, choices=(5, 6))
        s.add_argument("artifact_sha256")
        s.add_argument("history_sha256")
        s.add_argument("release", type=Path)
        s.add_argument("release_sha256")
        if key == "publish":
            s.add_argument("--previous-artifact-sha256")
            s.add_argument("--previous-history-sha256")
    args = cli.parse_args()
    os.umask(0o077)
    try:
        if args.mode == "inspect":
            data = inspect(args.store, args.head, args.artifact_sha256, args.history_sha256, args.release, args.release_sha256)
        else:
            data = publish(args.store, args.capture, args.head, args.artifact_sha256, args.history_sha256, args.release,
                           args.release_sha256, args.previous_artifact_sha256, args.previous_history_sha256)
    except PublicationUncertain as e:
        print(f"Historical retained publication uncertain: {e}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as e:
        print(f"Historical retained artifact refused: {e}", file=sys.stderr)
        return 1
    try:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    except OSError:
        if args.mode == "publish":
            print("No usable receipt was delivered; a publication may already be visible. Inspect before retry.", file=sys.stderr)
        else:
            print("No usable inspection was delivered; no publication was attempted.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
