"""Kill an actual local checkpoint writer at two controlled publication boundaries."""
import base64
import hashlib
import json
import os
from pathlib import Path
import selectors
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/dot_restart_rehearsal.py"
sys.path.insert(0, str(SCRIPT.parent))
import dot_restart_rehearsal as host

# This value is an uninterpreted declaration in the test; binaries and fixtures are pinned separately.
DECLARED_SOURCE = "13689f308b03f5654694f10384ffdce9b792c81c"
RECEIPT_SHA = "cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e"
FINAL_SHA = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
EVIDENCE_SHA = "8792876a8c1c4bc3459da758cf8bac4c693bc78e43a443251b0a4d7f33f76275"
PENDING = ".checkpoint-envelope.pending"
RECORD = "checkpoint-envelope.json"


def check(value, message):
    if not value:
        raise AssertionError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fault_child(stage, control, state, release):
    """Test-only barrier; the wrapper's real checkpoint child is already reaped by publish()."""
    def park():
        os.write(control, b"R")
        while True:
            signal.pause()

    sync_file = os.fsync

    def before_rename(fd):
        sync_file(fd)
        if stat.S_ISREG(os.fstat(fd).st_mode):
            park()

    if stage == "beforeRename":
        fault = patch.object(host.os, "fsync", before_rename)
    elif stage == "afterRenameBeforeDirectorySync":
        def stop_directory_sync(_):
            park()
        fault = patch.object(host, "sync_dir", stop_directory_sync)
    else:
        raise AssertionError("Invalid test barrier")
    with fault:
        host.prepare(state, release, DECLARED_SOURCE)
    raise AssertionError("Fault child bypassed the expected barrier")


def invoke(mode, release, state, token, *, env=None):
    return subprocess.run([sys.executable, "-B", SCRIPT, mode, state, release, token],
                          capture_output=True, timeout=15, env=env)


def accepted(process):
    check(process.returncode == 0 and not process.stderr and process.stdout.count(b"\n") == 1 and
          process.stdout.endswith(b"\n"), ("Expected successful host rehearsal", process.stderr))
    return json.loads(process.stdout)


def rejected(process, reason):
    check(process.returncode == 1 and not process.stdout and reason in process.stderr,
          ("Expected closed host rehearsal", reason, process.returncode, process.stderr))


def kill_writer(stage, state, release):
    read_fd, write_fd = os.pipe()
    try:
        command = [sys.executable, "-B", Path(__file__).resolve(), "--fault-child",
                   stage, str(write_fd), state, release]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              pass_fds=(write_fd,), start_new_session=True) as child:
            os.close(write_fd)
            write_fd = None
            caught = b""
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(read_fd, selectors.EVENT_READ)
                    if selector.select(12):
                        caught = os.read(read_fd, 1)
            finally:
                if child.poll() is None:
                    if caught == b"R":
                        child.kill()
                    else:
                        # Defensive cleanup of this test's own group on a failed setup, not the experiment.
                        try:
                            os.killpg(child.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                stdout, stderr = child.communicate(timeout=5)
            check(caught == b"R" and child.returncode == -signal.SIGKILL and not stdout and not stderr,
                  ("Writer never reached clean kill barrier", stage, child.returncode, stdout, stderr))
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)


def verify(release, evidence):
    previous_umask = os.umask(0o077)
    try:
        return run_cases(release, evidence)
    finally:
        os.umask(previous_umask)


def run_cases(release, evidence):
    with TemporaryDirectory(prefix="egm-local-publication-crash-") as td:
        root = Path(td)
        good = root / "independent-reference"
        before = accepted(invoke("checkpoint", release, good, DECLARED_SOURCE))
        check(before["stage"] == "checkpointCommittedAndChildExited" and not before["engineRunning"] and
              not before["terminalStateVerified"] and before["exposureStatus"] == "staleUnresolved",
              "Checkpoint alone must not report a completed engine or resolved position")
        # Use a successful independent control receipt. Never mint an expected digest from the crash path.
        expected = before["checkpointEnvelopeSha256"]
        trusted = (good / RECORD).read_bytes()
        check(sha(trusted) == expected and json.loads(trusted)["checkpointSha256"] == RECEIPT_SHA, "Control pin drift")
        check(stat.S_IMODE(good.stat().st_mode) == 0o700 and stat.S_IMODE((good / RECORD).stat().st_mode) == 0o600,
              "Control publication permissions changed")
        inspection = invoke("inspect", release, good, expected)
        historical = accepted(inspection)
        snapshot = historical["checkpoint"]["snapshot"]
        projection = snapshot["state"]
        check(historical["kind"] == "dotOfflineCheckpointInspection" and historical["syntheticOnly"] is True and
              historical["current"] is False and historical["readOnly"] is True and
              historical["terminalStateVerified"] is False and historical["status"] == "staleUnresolved" and
              historical["checkpointEnvelopeSha256"] == expected and historical["checkpointSha256"] == RECEIPT_SHA and
              historical["declaredSourceCommit"] == DECLARED_SOURCE and historical["quoteLineRead"] == 4 and
              historical["checkpointRevision"] == snapshot["revision"] == 4 and
              projection["complete"] is False and
              (projection["heldUnits"], projection["contingentBuyUnits"], projection["potentialUnits"],
               projection["maxPotentialUnits"], projection["workingOrderId"]) == (2, 2, 4, 4, "B") and
              projection["lastAction"]["type"] == "requestCancel" and projection["lastAction"]["outcome"] == "accepted",
              "Inspection lost pinned provenance or historical exposure")
        rejected(invoke("inspect", release, good, "0" * 64), b"Retained envelope digest mismatch")
        # The engine can mint a valid cut-5 receipt, but the host contract permits only cut 4.
        # Give this new, internally consistent envelope its own correct independent test pin.
        later = host.invoke(release, "engine-checkpoint", ["--after-actions", "5"])
        check(json.loads(later)["afterActions"] == 5, "Expected an authentic later cut")
        later_handoff = root / "later-handoff"
        later_handoff.mkdir(mode=0o700)
        later_envelope = host.canonical(dict(json.loads(trusted), checkpointSha256=sha(later),
                                             checkpointBase64=base64.b64encode(later).decode("ascii")))
        (later_handoff / RECORD).write_bytes(later_envelope)
        sentinel_bin = root / "sentinel-bin"
        sentinel_bin.mkdir(mode=0o700)
        sentinel = sentinel_bin / "dotnet"
        sentinel.write_text('#!/bin/sh\nprintf invoked > "$EGM_UNEXPECTED_CHILD"\nexit 88\n', encoding="utf-8")
        sentinel.chmod(0o700)
        marker = sentinel_bin / "dotnet-invoked"
        env = dict(os.environ, EGM_UNEXPECTED_CHILD=str(marker),
                   PATH=f"{sentinel_bin}{os.pathsep}{os.environ['PATH']}")
        rejected(invoke("inspect", release, later_handoff, sha(later_envelope), env=env),
                 b"Inspection requires the frozen cut and quote line")
        check(not marker.exists() and (later_handoff / RECORD).read_bytes() == later_envelope,
              "Out-of-contract checkpoint launched a child or altered retained bytes")
        line_mismatch = host.canonical(dict(json.loads(later), afterActions=host.CUT, quoteLineRead=5))
        wrong_line_envelope = host.canonical(dict(json.loads(trusted), checkpointSha256=sha(line_mismatch),
                                                  checkpointBase64=base64.b64encode(line_mismatch).decode("ascii")))
        (later_handoff / RECORD).write_bytes(wrong_line_envelope)
        rejected(invoke("inspect", release, later_handoff, sha(wrong_line_envelope), env=env),
                 b"Inspection requires the frozen cut and quote line")
        check(not marker.exists() and (later_handoff / RECORD).read_bytes() == wrong_line_envelope,
              "Wrong quote-line metadata launched a child or altered retained bytes")
        local_control = invoke("resume", release, good, expected)
        control_resume = accepted(local_control)
        after_resume = invoke("inspect", release, good, expected)
        check(accepted(after_resume) == historical and after_resume.stdout == inspection.stdout and
              list(good.iterdir()) == [good / RECORD] and (good / RECORD).read_bytes() == trusted,
              "Resume rewrote the historical view or inspection wrote into the state directory")
        # A retained build can be relocated byte for byte; a new build is not assumed equivalent.
        relocated = root / "relocated-release"
        relocated.mkdir()
        original = {name: (release / name).read_bytes() for name in host.BUILD}
        check(historical["recordedBuildSha256"] == {name: sha(data) for name, data in original.items()},
              "Historical inspection did not identify exact Release bytes")
        for name, data in original.items():
            with (relocated / name).open("xb") as file:
                file.write(data)
        copied_resume = invoke("resume", relocated, good, expected)
        check(accepted(copied_resume) == control_resume and copied_resume.stdout == local_control.stdout,
              "Exact Release copies changed the verified resume acknowledgment")
        runtime = relocated / "Egm.Replay.runtimeconfig.json"
        runtime.write_bytes(original[runtime.name] + b"\n")
        rejected(invoke("resume", relocated, good, expected), b"Tested build bytes differ")
        rejected(invoke("inspect", relocated, good, expected), b"Tested build bytes differ")
        check((good / RECORD).read_bytes() == trusted and
              all((release / name).read_bytes() == data for name, data in original.items()),
              "Relocation or rejection modified trusted inputs")
        reopened = invoke("resume", release, good, expected)
        check(accepted(reopened) == control_resume and reopened.stdout == local_control.stdout,
              "The original Release could not resume after rejecting changed copies")
        rejected(invoke("checkpoint", release, good, DECLARED_SOURCE), b"Choose a new state directory")
        check((good / RECORD).read_bytes() == trusted, "Duplicate prepare clobbered prior good state")

        pending = root / "killed-before-rename"
        kill_writer("beforeRename", pending, release)
        check(list(pending.iterdir()) == [pending / PENDING] and (pending / PENDING).read_bytes() == trusted,
              "An actual pre-rename kill did not leave precisely the closed pending file")
        rejected(invoke("resume", release, pending, expected), RECORD.encode())
        rejected(invoke("inspect", release, pending, expected), RECORD.encode())
        rejected(invoke("checkpoint", release, pending, DECLARED_SOURCE), b"Choose a new state directory")
        check(not (pending / RECORD).exists() and (pending / PENDING).read_bytes() == trusted,
              "Failed recovery promoted/repaired pending-only bytes")

        visible = root / "killed-after-rename"
        kill_writer("afterRenameBeforeDirectorySync", visible, release)
        check(list(visible.iterdir()) == [visible / RECORD] and (visible / RECORD).read_bytes() == trusted,
              "Same running host did not retain the already renamed expected bytes")
        rejected(invoke("resume", release, visible, "0" * 64), b"Retained envelope digest mismatch")
        # Observability of a name on this still-running OS is not a durable commit acknowledgement.
        recovered = accepted(invoke("resume", release, visible, expected))
        check(recovered == control_resume and (visible / RECORD).read_bytes() == trusted and
              (good / RECORD).read_bytes() == trusted, "Pinned fresh-process resume changed state or handoff")
        check(recovered["stage"] == "freshProcessCompleted" and recovered["checkpointRevision"] == 4 and
              (recovered["restoredHeldUnits"], recovered["restoredReservedBuyUnits"], recovered["restoredWorkingOrder"],
               recovered["heldAfterFirstFill"], recovered["reservedBuyUnitsAfterFirstFill"]) == (2, 2, "B", 3, 1) and
              recovered["finalRevision"] == 12 and recovered["finalRiskReportSha256"] == FINAL_SHA and
              not recovered["engineRunning"], "Resume hid the cancel-pending fill or claimed a running service")

        # Bounded ordinary files only. In particular, an untrusted FIFO must never wait for a producer.
        bad = root / "bad-entry"
        bad.mkdir()
        path = bad / RECORD
        path.symlink_to(good / RECORD)
        rejected(invoke("resume", release, bad, expected), b"Expected a local regular file")
        path.unlink()
        os.mkfifo(path, mode=0o600)
        rejected(invoke("resume", release, bad, expected), b"Expected a local regular file")
        path.unlink()
        path.write_bytes(trusted[:-1])
        rejected(invoke("resume", release, bad, expected), b"Retained envelope digest mismatch")
        corrupted = (json.dumps(dict(json.loads(trusted), checkpointSha256="0" * 64),
                                separators=(",", ":")) + "\n").encode()
        path.write_bytes(corrupted)
        rejected(invoke("inspect", release, bad, sha(corrupted)), b"Checkpoint receipt mismatch")
        path.write_bytes(trusted.ljust(host.ENVELOPE_LIMIT + 1, b" "))
        rejected(invoke("resume", release, bad, expected), b"Invalid byte count")

    result = dict(schemaVersion=1, kind="syntheticDotPublicationCrashRehearsal", syntheticOnly=True,
                  crashScope="localWriterProcessOnly", interruptedWriterAcknowledged=False,
                  cleanCheckpointWasStaleUnresolved=True, beforeRename="pendingOnlyRejected",
                  afterRenameBeforeDirectorySync="visibleUnacknowledged", independentPinRequired=True,
                  badFileTypesRejected=True, pendingNotPromoted=True, previousReceiptUnmodified=True,
                  checkpointReceiptSha256=RECEIPT_SHA, checkpointRevision=4, restoredHeldUnits=2,
                  restoredReservedBuyUnits=2, heldAfterCancelPendingFill=3, reservedAfterCancelPendingFill=1,
                  finalRevision=12, finalRiskReportSha256=FINAL_SHA, engineRunning=False,
                  osCrashOrPowerLossDurabilityVerified=False, automaticRestartVerified=False)
    raw = (json.dumps(result, separators=(",", ":")) + "\n").encode()
    check(sha(raw) == EVIDENCE_SHA, "Deterministic process-kill evidence drifted")
    if evidence:
        with (evidence / "dot-publication-crash.json").open("xb") as file:
            file.write(raw)
    print("Publication process-kill evidence SHA-256 " + sha(raw))
    print("PASS: SIGKILL publication, pinned historical inspection, pending fail-closed and cancel-pending resume parity")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fault-child"]:
        fault_child(sys.argv[2], int(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]))
    else:
        verify(Path(sys.argv[1]).resolve(strict=True).parent, Path(sys.argv[2]) if len(sys.argv) > 2 else None)
