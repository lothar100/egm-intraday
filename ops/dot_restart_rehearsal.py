"""Finite synthetic checkpoint publication, inspection and resume without a service or port."""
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
CUT = 4
AGE = "250"
FINAL = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
FIXTURES = {
    "synthetic-quotes.jsonl": "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e",
    "synthetic-risk-scenario.json": "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee",
    "synthetic-risk-policy.json": "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057",
}
BUILD = ["Egm.Replay.dll", "Egm.Snapshot.dll", "Egm.Replay.deps.json", "Egm.Replay.runtimeconfig.json"]
RECORD = "checkpoint-envelope.json"
ENVELOPE_LIMIT = 8192


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def strict_json(raw):
    def object_pairs(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "Duplicate JSON field")
        return obj
    return json.loads(raw, object_pairs_hook=object_pairs)


def canonical(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True).encode() + b"\n"


def bounded(path, limit):
    require(stat.S_ISREG(path.lstat().st_mode), f"Expected a local regular file: {path.name}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        require(stat.S_ISREG(os.fstat(f.fileno()).st_mode), f"Expected a local regular file: {path.name}")
        data = f.read(limit + 1)
    require(0 < len(data) <= limit, f"Invalid byte count: {path.name}")
    return data


def file_sha(path, limit):
    return sha(bounded(path, limit))


def fingerprints(folder):
    require(all(file_sha(ROOT / "fixtures" / name, 1 << 20) == h for name, h in FIXTURES.items()),
            "This rehearsal accepts only the frozen synthetic inputs")
    return {name: file_sha(folder / name, 5 << 20) for name in BUILD}


def invoke(folder, mode, extra):
    q, s, p = [ROOT / "fixtures" / name for name in FIXTURES]
    process = subprocess.run(["dotnet", folder / BUILD[0], mode, q, "--scenario", s, "--policy", p,
                              *extra, "--max-quote-age-ms", AGE], capture_output=True, timeout=10,
                             env=dict(os.environ, TZ="UTC", LANG="C", DOTNET_EnableDiagnostics="0",
                                      DOTNET_CLI_TELEMETRY_OPTOUT="1"))
    require(process.returncode == 0 and not process.stderr,
            f"Finite {mode} process failed (exit {process.returncode})")
    require(0 < len(process.stdout) <= (4096 if mode == "engine-checkpoint" else 2 << 20),
            "Unexpected output size")
    return process.stdout


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(state, raw):
    # A separately reserved private directory makes publication no-clobber. Rename is same-filesystem.
    state.mkdir(mode=0o700)
    pending = state / ".checkpoint-envelope.pending"
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    pending.rename(state / RECORD)
    sync_dir(state)
    sync_dir(state.parent)


def prepare(state, folder, source_commit):
    require(re.fullmatch("[a-f0-9]{40}", source_commit), "Supply the verified source commit as a 40-digit SHA")
    require(not state.exists() and not state.is_symlink(), "Choose a new state directory")
    build = fingerprints(folder)
    receipt = invoke(folder, "engine-checkpoint", ["--after-actions", str(CUT)])
    obj = strict_json(receipt)
    require(obj["kind"] == "incrementalEngineCheckpoint" and type(obj["schemaVersion"]) is int and
            obj["schemaVersion"] == 1 and
            obj["afterActions"] == CUT and obj["quoteLineRead"] == 4 and receipt.endswith(b"\n"),
            "Unexpected incremental checkpoint")
    envelope = canonical(dict(schemaVersion=1, kind="dotOfflineCheckpointHandoff", declaredSourceCommit=source_commit,
                              frozenInputs=FIXTURES, buildSha256=build, checkpointSha256=sha(receipt),
                              checkpointBase64=base64.b64encode(receipt).decode()))
    require(len(envelope) <= ENVELOPE_LIMIT, "Envelope exceeds its byte limit")
    publish(state, envelope)
    print(canonical(dict(stage="checkpointCommittedAndChildExited", checkpointEnvelopeSha256=sha(envelope),
                         engineRunning=False, exposureStatus="staleUnresolved", terminalStateVerified=False)).decode(), end="")


def load_handoff(state, folder, expected_sha):
    require(re.fullmatch("[a-f0-9]{64}", expected_sha), "Supply the envelope SHA saved outside the state directory")
    raw = bounded(state / RECORD, ENVELOPE_LIMIT)
    require(sha(raw) == expected_sha, "Retained envelope digest mismatch")
    obj = strict_json(raw)
    require(set(obj) == {"schemaVersion", "kind", "declaredSourceCommit", "frozenInputs", "buildSha256",
                         "checkpointSha256", "checkpointBase64"} and type(obj["schemaVersion"]) is int and
            obj["schemaVersion"] == 1 and
            obj["kind"] == "dotOfflineCheckpointHandoff" and obj["frozenInputs"] == FIXTURES and
            re.fullmatch("[a-f0-9]{40}", obj["declaredSourceCommit"]), "Malformed envelope")
    require(obj["buildSha256"] == fingerprints(folder), "Tested build bytes differ")
    receipt = base64.b64decode(obj["checkpointBase64"], validate=True)
    require(0 < len(receipt) <= 4096 and sha(receipt) == obj["checkpointSha256"], "Checkpoint receipt mismatch")
    return raw, obj, receipt


def inspect(state, folder, expected_sha):
    raw, obj, receipt = load_handoff(state, folder, expected_sha)
    ck = strict_json(receipt)
    require(type(ck["afterActions"]) is int and ck["afterActions"] == CUT and
            type(ck["quoteLineRead"]) is int and ck["quoteLineRead"] == 4,
            "Inspection requires the frozen cut and quote line")
    with tempfile.TemporaryDirectory(prefix="egm-dot-inspect-") as td:
        path = Path(td) / "receipt.json"
        path.write_bytes(receipt)
        result = strict_json(invoke(folder, "engine-inspect-checkpoint", ["--checkpoint", path]))
    frame = result["checkpoint"]
    snapshot = frame["snapshot"]
    projection = snapshot["state"]
    require(result["kind"] == "incrementalEngineCheckpointInspection" and result["schemaVersion"] == 1 and
            result["status"] == "checkpointNotCurrent" and result["current"] is False and
            result["readOnly"] is True and result["terminalStateVerified"] is False and
            result["afterActions"] == ck["afterActions"] == snapshot["revision"] == CUT and
            result["quoteLineRead"] == ck["quoteLineRead"] == 4 and frame["snapshotSha256"] == ck["snapshotSha256"] and
            snapshot["runId"] == ck["runId"] and snapshot["epoch"] == ck["verificationEpoch"] and
            projection["complete"] is False, "Inspection did not match the frozen checkpoint")
    require(bounded(state / RECORD, ENVELOPE_LIMIT) == raw, "Retained envelope changed during inspection")
    print(canonical(dict(schemaVersion=1, kind="dotOfflineCheckpointInspection", syntheticOnly=True,
                         status="staleUnresolved", current=False, readOnly=True, terminalStateVerified=False,
                         declaredSourceCommit=obj["declaredSourceCommit"], recordedBuildSha256=obj["buildSha256"],
                         checkpointEnvelopeSha256=sha(raw), checkpointSha256=sha(receipt),
                         checkpointRevision=CUT, quoteLineRead=result["quoteLineRead"], checkpoint=frame)).decode(), end="")


def resume(state, folder, expected_sha):
    raw, obj, receipt = load_handoff(state, folder, expected_sha)
    # Never repair or modify the retained envelope. Only the private temp receipt is handed to the engine.
    with tempfile.TemporaryDirectory(prefix="egm-dot-resume-") as td:
        path = Path(td) / "receipt.json"
        path.write_bytes(receipt)
        recovered = strict_json(invoke(folder, "engine-resume", ["--checkpoint", path,
                                "--restart-epoch", "dot-offline-restored"]))
    checkpoint = recovered["checkpoint"]
    restored = recovered["restored"]["snapshot"]
    after_first_fill = recovered["suffix"][0]["snapshot"]["state"]
    final = recovered["suffix"][-1]["snapshot"]
    opened = restored["state"]
    require(recovered["runStatus"] == "completed" and recovered["afterActions"] == CUT and
            restored["revision"] == CUT and restored["epoch"] == "dot-offline-restored" and
            checkpoint["snapshotSha256"] == strict_json(receipt)["snapshotSha256"] and
            checkpoint["snapshot"]["epoch"] != restored["epoch"] and
            (opened["heldUnits"], opened["contingentBuyUnits"], opened["workingOrderId"]) == (2, 2, "B") and
            opened["lastAction"]["type"] == "requestCancel" and opened["lastAction"]["outcome"] == "accepted" and
            (after_first_fill["heldUnits"], after_first_fill["contingentBuyUnits"],
             after_first_fill["workingOrderId"]) == (3, 1, "B") and
            after_first_fill["lastAction"]["type"] == "fill" and after_first_fill["lastAction"]["outcome"] == "accepted" and
            final["revision"] == 12 and final["state"]["complete"] and
            (final["state"]["heldUnits"], final["state"]["contingentBuyUnits"], final["state"]["potentialUnits"],
             final["state"]["workingOrderId"]) == (0, 0, 0, None) and
            recovered["finalRiskReportSha256"] == FINAL, "Restored state did not match the frozen paper run")
    require(bounded(state / RECORD, ENVELOPE_LIMIT) == raw, "Retained envelope changed during recovery")
    print(canonical(dict(stage="freshProcessCompleted", declaredSourceCommit=obj["declaredSourceCommit"],
                         checkpointEnvelopeSha256=sha(raw), checkpointSha256=sha(receipt), checkpointRevision=CUT,
                         restoredHeldUnits=2, restoredReservedBuyUnits=2, restoredWorkingOrder="B",
                         heldAfterFirstFill=3, reservedBuyUnitsAfterFirstFill=1,
                         finalRevision=final["revision"], finalRiskReportSha256=FINAL, engineRunning=False)).decode(), end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for name, argument in [("checkpoint", "source_commit"), ("inspect", "expected_sha256"), ("resume", "expected_sha256")]:
        sub = commands.add_parser(name)
        sub.add_argument("state_dir", type=Path)
        sub.add_argument("release_dir", type=Path, help="Directory holding the previously verified Release DLLs")
        sub.add_argument(argument)
    args = parser.parse_args()
    try:
        if args.mode == "checkpoint":
            prepare(args.state_dir, args.release_dir, args.source_commit)
        elif args.mode == "inspect":
            inspect(args.state_dir, args.release_dir, args.expected_sha256)
        else:
            resume(args.state_dir, args.release_dir, args.expected_sha256)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
        print(f"Offline host rehearsal failed: {e}", file=sys.stderr)
        raise SystemExit(1)
