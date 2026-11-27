"""Verify one retained handoff feeding the real paper-only headless reader."""
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify_snapshot_pipe import check, sha, TIMEOUT

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import dot_restart_rehearsal as host


def verify(release, preview, work, evidence):
    tool = ROOT / "ops/dot_restart_rehearsal.py"
    state = work / "retained"
    source = "1" * 40
    env = dict(os.environ, TZ="America/New_York", LANG="C")

    def call(args, **kwargs):
        return subprocess.run(args, capture_output=True, timeout=TIMEOUT, **kwargs)

    manifest = call(["sha256sum", "Egm.Omarchy.Preview.deps.json", "Egm.Omarchy.Preview.dll",
                     "Egm.Omarchy.Preview.runtimeconfig.json", "Egm.Snapshot.dll"], cwd=preview)
    check(manifest.returncode == 0 and not manifest.stderr and len(manifest.stdout.splitlines()) == 4, manifest)
    preview_pin = sha(manifest.stdout)
    prepared = call([sys.executable, tool, "checkpoint", state, release, source])
    check(prepared.returncode == 0 and not prepared.stderr, prepared)
    envelope_pin = json.loads(prepared.stdout)["checkpointEnvelopeSha256"]
    saved = (state / host.RECORD).read_bytes()
    envelope = json.loads(saved)
    check(sha(saved) == envelope_pin and sha(base64.b64decode(envelope["checkpointBase64"])) == host.VIEW_RECEIPT, envelope)

    def view(path=state, reader=preview, pin=envelope_pin, bundle=preview_pin, engine=release, **options):
        return call([sys.executable, tool, "resume-view", path, engine, reader, pin, bundle], **options)

    result = view()
    check(result.returncode == 0 and not result.stderr and result.stdout.count(b"\n") == 1, result)
    report = json.loads(result.stdout)
    follow = view(env=env)
    check(follow.returncode == 0 and not follow.stderr and follow.stdout == result.stdout, follow)
    observer = report["observer"]
    check(report == dict(schemaVersion=1, kind="dotOfflineRestartView", syntheticOnly=True, readOnly=True,
                         current=False, engineRunning=False, status="staleLastKnown", declaredSourceCommit=source,
                         checkpointEnvelopeSha256=envelope_pin, checkpointSha256=host.VIEW_RECEIPT,
                         checkpointRevision=4, engineBuildSha256=envelope["buildSha256"],
                         previewBundleSha256=preview_pin,
                         previewBuildSha256={name.decode(): digest.decode() for digest, name in
                                             (line.split(b"  ", 1) for line in manifest.stdout.splitlines())},
                         producer=dict(finalRevision=12, finalRiskReportSha256=host.FINAL),
                         observerSha256=host.VIEW_REPORT, observer=observer), report)
    direct_evidence = evidence / "snapshot-resume-pipe.json" if evidence else None
    if direct_evidence and direct_evidence.is_file():
        direct_raw = direct_evidence.read_bytes()
    else:
        receipt = work / "receipt.json"
        receipt.write_bytes(base64.b64decode(envelope["checkpointBase64"]))
        raw_pipe = call(host.engine_command(release, "snapshot-resume-pipe",
                                            ["--checkpoint", receipt, "--restart-epoch", "pipe-restored"]))
        check(raw_pipe.returncode == 0 and raw_pipe.stderr == host.TERMINAL_DIAGNOSTIC, raw_pipe)
        direct = call(["dotnet", preview / "Egm.Omarchy.Preview.dll", "--snapshot-stream",
                       json.loads(receipt.read_bytes())["runId"]], input=raw_pipe.stdout)
        check(direct.returncode == 0 and not direct.stderr, direct)
        direct_raw = direct.stdout
    check(observer == json.loads(direct_raw) and sha(direct_raw) == host.VIEW_REPORT and
          observer["frames"] == observer["applied"] == 9 and observer["cursor"]["revision"] == 12 and
          observer["cursor"]["status"] == "staleLastKnown" and observer["completeBeforeEnd"] is True and
          observer["views"][-1]["status"] == "unavailable", observer)

    def bad(result, text):
        check(result.returncode == 1 and not result.stdout and text in result.stderr, result)

    bad(view(pin="0" * 64), b"Retained envelope digest mismatch")
    bad(view(bundle="0" * 64), b"Tested preview bundle bytes differ")
    pending = work / "pending-only"
    pending.mkdir()
    (pending / ".checkpoint-envelope.pending").write_bytes(saved)
    bad(view(path=pending), host.RECORD.encode())
    bogus_preview = work / "changed-preview"
    bogus_preview.mkdir()
    for name in host.PREVIEW_BUILD:
        shutil.copyfile(preview / name, bogus_preview / name)
    (bogus_preview / "Egm.Snapshot.dll").write_bytes(b"other release bytes\n")
    bad(view(reader=bogus_preview), b"Tested preview bundle bytes differ")
    bogus_engine = work / "changed-engine"
    bogus_engine.mkdir()
    for name in host.BUILD:
        shutil.copyfile(release / name, bogus_engine / name)
    (bogus_engine / "Egm.Snapshot.dll").write_bytes(b"other release bytes\n")
    bad(view(engine=bogus_engine), b"Tested build bytes differ")

    # Use a genuine checkpoint for cut 5. Its receipt and newly pinned envelope are internally valid.
    wrong = call(host.engine_command(release, "engine-checkpoint", ["--after-actions", "5"]))
    check(wrong.returncode == 0 and not wrong.stderr, wrong)
    wrong_state = work / "wrong-cut"
    wrong_state.mkdir()
    wrong_envelope = host.canonical(dict(envelope, checkpointBase64=base64.b64encode(wrong.stdout).decode(),
                                         checkpointSha256=sha(wrong.stdout)))
    (wrong_state / host.RECORD).write_bytes(wrong_envelope)
    with patch.object(host, "run_view_pipe", side_effect=AssertionError("invalid preflight started children")):
        try:
            host.resume_view(wrong_state, release, preview, sha(wrong_envelope), preview_pin)
        except ValueError as error:
            check("exact frozen cut-4 receipt" in str(error), error)
        else:
            raise AssertionError("Off-cut envelope passed")
    bad(view(path=wrong_state, pin=sha(wrong_envelope)), b"exact frozen cut-4 receipt")

    def script(code):
        return [sys.executable, "-c", f"import os, sys, time\n{code}"]

    accepted = (0, 0, host.TERMINAL_DIAGNOSTIC, direct_raw, b"")
    fault_pairs = [
        ((7, *accepted[1:]), "Producer did not independently verify"),
        ((0, 8, *accepted[2:]), "Viewer did not independently verify"),
        ((0, 0, b"Observer pipe unavailable\n" + accepted[2], *accepted[3:]), "Producer did not independently verify"),
        ((0, 0, *accepted[2:-1], b"viewer diagnostic\n"), "Viewer did not independently verify"),
        ((0, 0, accepted[2], direct_raw[:-1], b""), "Viewer did not independently verify"),
    ]

    def require_failure(text, operation):
        output = StringIO()
        with redirect_stdout(output):
            try:
                operation()
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                check(text in str(error) and not output.getvalue(), (text, error, output.getvalue()))
            else:
                raise AssertionError(f"Expected failure: {text}")

    # Local stand-in children deliberately give the executables different statuses and outputs.
    for pair, expected in fault_pairs:
        pe, ve, pd, out, vd = pair
        with patch.object(host, "run_view_pipe", return_value=host.run_view_pipe(
                script(f"os.write(2, {pd!r}); sys.exit({pe})"),
                script(f"sys.stdin.buffer.read(); os.write(1, {out!r}); os.write(2, {vd!r}); sys.exit({ve})"))):
            require_failure(expected, lambda: host.resume_view(state, release, preview, envelope_pin, preview_pin))

    def check_reaped(producer, viewer, text, count):
        children = []
        real_popen = subprocess.Popen

        def track(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            children.append(child)
            return child

        with patch.object(host.subprocess, "Popen", side_effect=track):
            require_failure(text, lambda: host.run_view_pipe(producer, viewer, timeout=0.75))
        check(len(children) == count and all(child.returncode is not None and child.stdout.closed and child.stderr.closed
                                            for child in children), "Failure did not reap/close all direct children")
        for child in children:
            try:
                os.waitpid(child.pid, os.WNOHANG)
            except ChildProcessError:
                continue
            raise AssertionError("Child was not reaped before returning")

    asleep = script("time.sleep(10)")
    check_reaped(asleep, [str(work / "missing-viewer")], "No such file", 1)
    check_reaped(script("os.write(2, b'x' * 4097); time.sleep(10)"), asleep, "byte limit", 2)
    check_reaped(asleep, script("os.write(1, b'x' * (65536 + 1)); time.sleep(10)"), "byte limit", 2)
    check_reaped(asleep, asleep, "timed out", 2)
    check_reaped(script("os.close(1); os.close(2); time.sleep(10)"),
                 script("sys.stdin.buffer.read(); os.close(1); os.close(2); time.sleep(10)"), "timed out", 2)

    def changed_during_view():
        (state / host.RECORD).write_bytes(saved + b"\n")
        return accepted

    with patch.object(host, "run_view_pipe", side_effect=lambda *a: changed_during_view()):
        require_failure("Retained envelope changed", lambda: host.resume_view(state, release, preview, envelope_pin, preview_pin))
    (state / host.RECORD).write_bytes(saved)
    check(list(state.iterdir()) == [state / host.RECORD] and (state / host.RECORD).read_bytes() == saved,
          "Read-only view modified the retained state")
    if evidence:
        with (evidence / "dot-restart-view.json").open("xb") as report_file:
            report_file.write(result.stdout)
    print("PASS: retained handoff to real headless view, independent exits and bounded process cleanup")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        verify(Path(sys.argv[1]).resolve(strict=True).parent, Path(sys.argv[2]).resolve(strict=True).parent,
               Path(temp), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
