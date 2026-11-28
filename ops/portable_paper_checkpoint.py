"""Pack and resume one fixed synthetic paper checkpoint from a data-only portable bundle."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ABI = "synthetic-paper-checkpoint-cut4-v1"
BUNDLE_LIMIT = 16 * 1024
BUILD_LIMIT = 5 * 1024 * 1024
BUILD = ("Egm.Replay.deps.json", "Egm.Replay.dll", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll")
# Bundle member roles never become filenames supplied by the archive.
MEMBERS = (
    ("quotes", "synthetic-quotes.jsonl", 5105, "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"),
    ("scenario", "synthetic-risk-scenario.json", 1039, "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee"),
    ("policy", "synthetic-risk-policy.json", 224, "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057"),
    ("checkpoint", "checkpoint.json", 299, "cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e"),
)
CHECKPOINT = MEMBERS[-1][3]
RESUME_BYTES = 6715
RESUME = "af18cf39edda214fd9f4895597429fc8df53ce44980c1f2bf3b22eb846e4883c"
FINAL_RISK = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
RUN = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747"
EPOCH = "incremental-restored-epoch"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pin(value, chars):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{" + str(chars) + "}", value) is not None


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"


def strict_json(raw):
    def pairs(entries):
        out = dict(entries)
        require(len(out) == len(entries), "Duplicate object field in portable evidence.")
        return out

    def unsupported(value):
        raise ValueError(f"Unsupported JSON token: {value}")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=unsupported)


def bounded(path, limit):
    # Validate and use the same captured bytes, not a separately verified then reopened file.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        require(stat.S_ISREG(os.fstat(source.fileno()).st_mode), f"Expected a regular file: {path.name}")
        data = source.read(limit + 1)
    require(0 < len(data) <= limit, f"Invalid byte size for {path.name}.")
    return data


def stage_release(release, expected_release, stage):
    require(pin(expected_release, 64), "Supply an independently retained verified Release SHA-256.")
    captured = {name: bounded(release / name, BUILD_LIMIT) for name in BUILD}
    manifest = "".join(f"{sha(captured[name])}  {name}\n" for name in BUILD).encode("ascii")
    require(sha(manifest) == expected_release, "Captured Release does not match the independent Release pin.")
    for name, data in captured.items():
        (stage / name).write_bytes(data)


def check_member(data, definition):
    role, _, expected_len, expected_sha = definition
    require(len(data) == expected_len and sha(data) == expected_sha, f"Wrong exact synthetic member: {role}.")


def stage_members(data, stage):
    for spec in MEMBERS:
        if spec[0] in data:
            member = data[spec[0]]
            check_member(member, spec)
            (stage / spec[1]).write_bytes(member)


def run(stage, restore=False):
    args = ["dotnet", str(stage / "Egm.Replay.dll"), "engine-resume" if restore else "engine-checkpoint",
            MEMBERS[0][1], "--scenario", MEMBERS[1][1], "--policy", MEMBERS[2][1]]
    if restore:
        args += ["--checkpoint", MEMBERS[3][1], "--restart-epoch", EPOCH]
    else:
        args += ["--after-actions", "4"]
    args += ["--max-quote-age-ms", "250"]
    # This is an already verified local build, not a sandbox for arbitrary executables.
    result = subprocess.run(args, cwd=stage, start_new_session=True, timeout=15, stdin=subprocess.DEVNULL,
                            capture_output=True, check=False,
                            env=dict(os.environ, TZ="UTC", LC_ALL="C", DOTNET_EnableDiagnostics="0",
                                     DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1"))
    require(result.returncode == 0 and not result.stderr, "Finite synthetic engine operation failed.")
    if restore:
        require(len(result.stdout) == RESUME_BYTES and sha(result.stdout) == RESUME,
                "Fresh restore did not match the known exact continuation.")
    else:
        check_member(result.stdout, MEMBERS[3])
    return result.stdout


def envelope(data, expected_release, source_commit):
    return canonical(dict(
        schemaVersion=1, protocol=ABI, syntheticOnly=True, sourceCommitDeclaration=source_commit,
        releaseSha256=expected_release,
        members=[dict(role=spec[0], byteCount=len(data[spec[0]]), sha256=sha(data[spec[0]]),
                      bytesBase64=base64.b64encode(data[spec[0]]).decode("ascii")) for spec in MEMBERS]))


def read_bundle(path, expected_bundle, expected_release):
    require(pin(expected_bundle, 64), "Supply the original independently retained bundle SHA-256.")
    require(pin(expected_release, 64), "Supply an independently retained verified Release SHA-256.")
    raw = bounded(path, BUNDLE_LIMIT)
    require(sha(raw) == expected_bundle, "Portable bundle does not match the independent bundle pin.")
    obj = strict_json(raw)
    require(type(obj) is dict and set(obj) == {"schemaVersion", "protocol", "syntheticOnly", "sourceCommitDeclaration",
                                                   "releaseSha256", "members"} and type(obj["schemaVersion"]) is int
            and obj["schemaVersion"] == 1 and obj["protocol"] == ABI and obj["syntheticOnly"] is True
            and pin(obj["sourceCommitDeclaration"], 40) and obj["releaseSha256"] == expected_release,
            "Wrong portable bundle contract or separate Release identity.")
    members = obj["members"]
    require(type(members) is list and len(members) == len(MEMBERS), "Portable bundle is missing a fixed member.")
    data = {}
    for src, spec in zip(members, MEMBERS, strict=True):
        role, _, size, digest = spec
        require(type(src) is dict and set(src) == {"role", "byteCount", "sha256", "bytesBase64"}
                and src["role"] == role and type(src["byteCount"]) is int and src["byteCount"] == size
                and src["sha256"] == digest and type(src["bytesBase64"]) is str
                and len(src["bytesBase64"]) == 4 * ((size + 2) // 3), "Invalid fixed portable member identity or shape.")
        decoded = base64.b64decode(src["bytesBase64"], validate=True)
        check_member(decoded, spec)
        data[role] = decoded
    require(envelope(data, expected_release, obj["sourceCommitDeclaration"]) == raw,
            "Portable checkpoint envelope is not canonical.")
    return data, obj["sourceCommitDeclaration"]


class PublicationUncertain(Exception):
    def __init__(self, stage):
        super().__init__(stage)
        self.stage = stage


def create_new(path, data):
    parent = path.parent.resolve(strict=True)
    require(path.name not in ("", ".", "..") and not (parent / path.name).is_relative_to(ROOT),
            "Choose a new bundle outside the source checkout.")
    target = parent / path.name
    require(not target.exists() and not target.is_symlink(), "The portable destination already exists.")
    fd, pending_name = tempfile.mkstemp(prefix=".paper-checkpoint-", dir=parent)
    pending = Path(pending_name)
    try:
        with os.fdopen(fd, "wb") as sink:
            sink.write(data)
            sink.flush()
            os.fsync(sink.fileno())
        # Same-directory create-new by hard link, not replacement. A racing winner is never overwritten.
        try:
            os.link(pending, target, follow_symlinks=False)
        except FileExistsError:
            raise ValueError("The portable destination already exists.") from None
        except OSError as error:
            # If the filesystem itself failed during publication, do not assert the name is absent.
            raise PublicationUncertain("exclusiveLink") from error
        stage = "pendingCleanup"
        try:
            pending.unlink()
            stage = "directoryOpen"
            directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                stage = "directorySync"
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError as error:
            # The name has been linked. Failure to confirm directory durability cannot be rolled back
            # safely by unlinking a visible final artifact or by publishing a replacement.
            raise PublicationUncertain(stage) from error
    finally:
        try:
            pending.unlink(missing_ok=True)
        except OSError:
            # Never mask the outcome of the failed publication with cleanup of the pending name.
            pass


def pack(output, release, release_sha, source_commit):
    require(pin(source_commit, 40), "Supply a declared source commit as exactly 40 lowercase hex digits.")
    with tempfile.TemporaryDirectory(prefix="egm-portable-pack-") as temporary:
        stage = Path(temporary)
        stage_release(release, release_sha, stage)
        members = {spec[0]: bounded(ROOT / "fixtures" / spec[1], spec[2]) for spec in MEMBERS[:-1]}
        stage_members(members, stage)
        members["checkpoint"] = run(stage)
    data = envelope(members, release_sha, source_commit)
    require(len(data) <= BUNDLE_LIMIT, "Portable checkpoint bundle byte limit.")
    create_new(output, data)
    return dict(schemaVersion=1, kind="portableSyntheticCheckpointPacked", syntheticOnly=True,
                dataOnly=True, bundleSha256=sha(data), bundleBytes=len(data), releaseSha256=release_sha,
                checkedCut=4, checkpointSha256=CHECKPOINT, complete=False, accountAuthority=False)


def resume(bundle, bundle_sha, release, release_sha):
    # This branch does not access ROOT, original fixtures, old process state or the old Release path.
    members, source_commit = read_bundle(bundle, bundle_sha, release_sha)
    with tempfile.TemporaryDirectory(prefix="egm-portable-resume-") as temporary:
        stage = Path(temporary)
        stage_release(release, release_sha, stage)
        stage_members(members, stage)
        # Resume from the original embedded receipt. No checkpoint-generation command runs here.
        raw = run(stage, restore=True)
    result = strict_json(raw)
    old = result["checkpoint"]
    first = result["restored"]
    next_frame = result["suffix"][0]
    final = result["suffix"][-1]
    require(result["runStatus"] == "completed" and result["runId"] == RUN and result["afterActions"] == 4
            and result["revision"] == 12 and result["finalRiskReportSha256"] == FINAL_RISK,
            "Unexpected terminal synthetic replay result.")
    return dict(schemaVersion=1, kind="portableSyntheticCheckpointResumed", syntheticOnly=True,
                bundleSha256=bundle_sha, releaseSha256=release_sha, sourceCommitDeclaration=source_commit,
                checkpointSha256=CHECKPOINT, resumeReportSha256=sha(raw), historicalOnly=True, accountAuthority=False,
                originalCheckpoint=old, restored=first, firstNextSnapshot=next_frame, terminal=final,
                finalRiskReportSha256=FINAL_RISK)


def deliver_receipt(result):
    # No Python success buffer may be flushed again at shutdown after an output error.
    # Short writes may already expose a prefix; a consumer needs one complete canonical LF receipt.
    pending = memoryview(canonical(result))
    fd = sys.stdout.fileno()
    while pending:
        written = os.write(fd, pending)
        if written <= 0:
            raise OSError("Receipt delivery made no progress.")
        pending = pending[written:]


def delivery_failed(mode, destination=None):
    if mode == "pack":
        report = dict(schemaVersion=1, kind="portableSyntheticCheckpointCommittedReceiptDeliveryFailed",
                      finalNameCreated=True, localDurabilityConfirmed=True, destinationName=destination,
                      usableReceiptDeliveryConfirmed=False,
                      nextAction="Do not overwrite this destination. Retry only to a new path with independent verification.")
    else:
        report = dict(schemaVersion=1, kind="portableSyntheticCheckpointResumeReceiptDeliveryFailed",
                      localReplayCompleted=True, publicationAttempted=False, bundleModified=False,
                      usableReceiptDeliveryConfirmed=False, nextAction="Repeat the read-only resume if a result is needed.")
    sys.stderr.buffer.write(canonical(report))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_subparsers(dest="mode", required=True)
    writer = modes.add_parser("pack")
    writer.add_argument("output", type=Path)
    writer.add_argument("release_dir", type=Path)
    writer.add_argument("release_sha256")
    writer.add_argument("declared_source_commit")
    reader = modes.add_parser("resume")
    reader.add_argument("bundle", type=Path)
    reader.add_argument("bundle_sha256")
    reader.add_argument("release_dir", type=Path)
    reader.add_argument("release_sha256")
    args = p.parse_args()
    try:
        if args.mode == "pack":
            result = pack(args.output, args.release_dir, args.release_sha256, args.declared_source_commit)
        else:
            result = resume(args.bundle, args.bundle_sha256, args.release_dir, args.release_sha256)
    except PublicationUncertain as error:
        sys.stderr.buffer.write(canonical(dict(
            schemaVersion=1, kind="portableSyntheticCheckpointPublicationUncertain", stage=error.stage,
            finalNameMayExist=True, durabilityConfirmed=False, successReceiptIssued=False,
            nextAction="Inspect the destination without modifying it. Retry only to a new path."
        )))
        return 1
    except (OSError, KeyError, TypeError, ValueError, subprocess.TimeoutExpired) as error:
        if args.mode == "pack":
            print(f"Portable paper checkpoint refused without publishing a new final name: {error}", file=sys.stderr)
        else:
            print(f"Portable paper checkpoint refused: {error}", file=sys.stderr)
        return 1
    # Operation and durability are decided before attempting to deliver its success acknowledgment.
    try:
        deliver_receipt(result)
    except (OSError, TypeError, ValueError):
        delivery_failed(args.mode, args.output.name if args.mode == "pack" else None)
        return 1
    except KeyboardInterrupt:
        delivery_failed(args.mode, args.output.name if args.mode == "pack" else None)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
