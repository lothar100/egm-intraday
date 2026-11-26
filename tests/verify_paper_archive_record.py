"""Verify the finite one-command archive handoff with real offline replay subprocesses."""
from errno import EEXIST
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from verify_archived_paper_recap import PINS
from verify_archived_paper_windows import PLAN_SHA

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/record_paper_session.py"
NAMES = ("paper-ledger.jsonl", "ledger-verification.json", "paper-recap.json", "archive-manifest.json")


def verify(engine, client, evidence):
    def check(ok, label):
        if not ok:
            raise AssertionError(label)

    def h(raw):
        return sha256(raw).hexdigest()

    def runner(dll, *args):
        return subprocess.run(["dotnet", dll, *args], capture_output=True, timeout=10)

    def fail(p, rc, reason):
        check(p.returncode == rc and not p.stdout and reason.encode() in p.stderr, (p.returncode, p.stderr))

    with TemporaryDirectory() as d:
        work = Path(d)
        release = engine.parent

        def record(case, output, *, tool_env=None):
            return subprocess.run([sys.executable, "-B", SCRIPT, case, release, output],
                                  capture_output=True, timeout=35, env=tool_env)

        reference_acks = {}
        for case in ("flat", "open"):
            dest = work / case
            p = record(case, dest)
            check(p.returncode == 0 and not p.stderr and p.stdout.endswith(b"\n") and p.stdout.count(b"\n") == 1,
                  (p.returncode, p.stderr))
            reference_acks[case] = p.stdout
            ack = json.loads(p.stdout)
            saved = {name: (dest / name).read_bytes() for name in NAMES}
            manifest = json.loads(saved[NAMES[-1]])
            check(set(path.name for path in dest.iterdir()) == set(NAMES) and stat.S_IMODE(dest.stat().st_mode) == 0o700 and
                  all(stat.S_IMODE((dest / name).stat().st_mode) == 0o600 for name in NAMES),
                  "Archive not private or contains unexpected/pending files")
            check(ack == dict(kind="archivePrepared", case=case, status="endedNotCurrent",
                              archiveManifestSha256=h(saved[NAMES[-1]]), recapSha256=PINS[case][1]),
                  "Incorrect declared archive digest")
            check(manifest["verification"] == "byteExactReplay" and manifest["status"] == ack["status"] and
                  manifest["case"] == case and manifest["artifacts"] ==
                  {k: dict(byteCount=len(saved[k]), sha256=h(saved[k])) for k in NAMES[:-1]} and
                  all(h((release / k).read_bytes()) == v for k,v in manifest["buildSha256"].items()) and
                  set(manifest["buildSha256"]) == {"Egm.Replay.dll", "Egm.Snapshot.dll", "Egm.Replay.deps.json",
                                                   "Egm.Replay.runtimeconfig.json"},
                  "Incorrect bundle member/build manifest")
            check(h(saved[NAMES[0]]) == PINS[case][0] and h(saved[NAMES[2]]) == PINS[case][1],
                  "Changed source paper or recap evidence")
            for flag, expected in (("--paper-recap", PINS[case][2]), ("--native-paper-recap-plan", PLAN_SHA[case])):
                shown = runner(client, flag, dest / NAMES[2], "--sha256", ack["recapSha256"])
                check(shown.returncode == 0 and not shown.stderr and h(shown.stdout) == expected,
                      "Client cannot reopen the published archive with its independent acknowledgement pin")
            duplicate = record(case, dest)
            fail(duplicate, 1, "Choose a new archive directory")
            check(all((dest / n).read_bytes() == v for n,v in saved.items()), "Existing run was overwritten")
            visible_copy = work / f"{case}-altered-archive"
            shutil.copytree(dest, visible_copy)
            (visible_copy / NAMES[2]).write_bytes(saved[NAMES[2]][:-1] + b" \n")
            manifest["artifacts"][NAMES[2]]["sha256"] = h((visible_copy / NAMES[2]).read_bytes())
            (visible_copy / NAMES[-1]).write_text(json.dumps(manifest))
            fail(runner(client, "--paper-recap", visible_copy / NAMES[2], "--sha256", ack["recapSha256"]),
                 1, "expected SHA-256")
            if evidence:
                with (evidence / f"paper-record-{case}-pin.json").open("xb") as stream:
                    stream.write(p.stdout)
                with (evidence / f"paper-record-{case}-manifest.json").open("xb") as stream:
                    stream.write(saved[NAMES[-1]])
        again = work / "repeat"
        repeat = record("open", again)
        check(repeat.returncode == 0 and json.loads(repeat.stdout)["archiveManifestSha256"] ==
              h((work / "open" / NAMES[-1]).read_bytes()), "Archive depends on temporary path")

        # Both CLI processes must clear the early absence check before competing for mkdir.
        rendezvous = """
from pathlib import Path
import runpy
import sys
from time import monotonic, sleep

script, case, release, dest, ready, gate = sys.argv[1:]
output = Path(dest)
mkdir = Path.mkdir
def claim(path, *args, **kwargs):
    if path == output:
        Path(ready).touch(exist_ok=False)
        deadline = monotonic() + 40
        while not Path(gate).exists():
            if monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for the publication gate")
            sleep(0.01)
    return mkdir(path, *args, **kwargs)
Path.mkdir = claim
sys.argv = [script, case, release, dest]
sys.path.insert(0, str(Path(script).parent))
runpy.run_path(script, run_name="__main__")
"""
        target = work.resolve() / "contended"
        gate = work / "publication-gate"
        ready = {case: work / f"ready-{case}" for case in reference_acks}
        children = {}
        results = {}
        try:
            for case, marker in ready.items():
                children[case] = subprocess.Popen(
                    [sys.executable, "-B", "-c", rendezvous, SCRIPT, case, release, target, marker, gate],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                    env={**os.environ, "LC_ALL": "C"})
            deadline = monotonic() + 35
            while not all(marker.exists() for marker in ready.values()):
                check(monotonic() < deadline and all(p.poll() is None for p in children.values()),
                      "Both recorders must reach the final publication boundary")
                sleep(0.01)
            check(not target.exists(), "An archive was created before the publication gate opened")
            gate.touch(exist_ok=False)
            for case, child in children.items():
                out, err = child.communicate(timeout=10)
                results[case] = (child.returncode, out, err)
        finally:
            for child in children.values():
                if child.poll() is None:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                child.communicate(timeout=5)
        winners = [case for case, (status, _, _) in results.items() if status == 0]
        check(len(winners) == 1, ("Expected exactly one recorder to publish", results))
        winner, = winners
        loser, = ready.keys() - {winner}
        check(results[winner] == (0, reference_acks[winner], b""), "Winning acknowledgment changed")
        status, out, err = results[loser]
        check(status == 1 and not out and err.startswith(f"Paper archive failed: [Errno {EEXIST}]".encode()),
              ("Losing recorder must fail at exclusive directory creation without a pin", results[loser]))
        check({member.name: member.read_bytes() for member in target.iterdir()} ==
              {name: (work / winner / name).read_bytes() for name in NAMES},
              "Contended archive differs from the winning fixture")
        pin = json.loads(reference_acks[winner])["archiveManifestSha256"]
        shown = runner(client, "--paper-archive", target, "--manifest-sha256", pin)
        reference = runner(client, "--paper-archive", work / winner, "--manifest-sha256", pin)
        check(shown.returncode == reference.returncode == 0 and not shown.stderr and not reference.stderr and
              shown.stdout == reference.stdout and shown.stdout, "Cannot reopen winner with its independent pin")

        alias = work / "alias"
        alias.symlink_to(ROOT, target_is_directory=True)
        fail(record("open", alias / "not-a-valid-output"), 1, "outside the source checkout")
        fail(record("live", work / "live"), 2, "invalid choice")
        target_link = work / "target-link"
        target_link.symlink_to(work / "not-created")
        fail(record("open", target_link), 1, "Choose a new archive directory")

        # Exercise real paper and verifier, then a failing recap command in a controlled local test shim.
        dotnet = shutil.which("dotnet")
        check(dotnet is not None, "Missing installed dotnet")
        tools = work / "shim"
        tools.mkdir()
        trace = work / "attempts.txt"
        shim = tools / "dotnet"
        shim.write_text("#!/usr/bin/env python3\n"
                        "import os, sys\n"
                        "with open(os.environ['EGM_TEST_TRACE'], 'a') as f: f.write(sys.argv[2] + '\\n')\n"
                        "if sys.argv[2] == 'paper-recap': sys.exit(31)\n"
                        "p = os.environ['EGM_TEST_DOTNET']; os.execv(p, [p, *sys.argv[1:]])\n")
        shim.chmod(0o700)
        env = dict(os.environ, PATH=f"{tools}{os.pathsep}{os.environ['PATH']}",
                   EGM_TEST_TRACE=str(trace), EGM_TEST_DOTNET=dotnet)
        burned = work / "recap-failed"
        fail(record("open", burned, tool_env=env), 1, "Finite paper-recap command failed")
        check(not burned.exists() and trace.read_text().splitlines() == ["paper", "verify-ledger", "paper-recap"],
              "Failed replay stage created an archive or retried")

        # A local publication error can leave member files, but must not create the completion marker or pin.
        fail_publish = """
import pathlib, sys
sys.path.insert(0, sys.argv[1])
import record_paper_session as launcher
existing = launcher.write_synced
def intercept(p, raw):
    if p.name == '.archive-manifest.pending':
        raise OSError('controlled publication failure')
    return existing(p, raw)
launcher.write_synced = intercept
try:
    launcher.record('open', pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]))
except OSError as e:
    sys.stderr.write(str(e) + '\\n')
    sys.exit(1)
"""
        half = work / "publication-failed"
        p = subprocess.run([sys.executable, "-B", "-c", fail_publish, str(SCRIPT.parent), str(release), str(half)],
                           capture_output=True, timeout=35)
        fail(p, 1, "controlled publication failure")
        check({f.name for f in half.iterdir()} == set(NAMES[:-1]), "Failed publication emitted a complete marker")
        # Kill the recorder itself at two real filesystem boundaries. No success acknowledgment
        # can be inferred from the files; only the reader with an independently held pin can verify them.
        kill_at_boundary = """
import os, pathlib, signal, sys
sys.path.insert(0, sys.argv[1])
import record_paper_session as launcher
release, output = map(pathlib.Path, sys.argv[2:4])
boundary = sys.argv[4]
write_synced, sync_dir = launcher.write_synced, launcher.sync_dir
def after_write(path, raw):
    write_synced(path, raw)
    if boundary == 'before-rename' and path.name == '.archive-manifest.pending':
        os.kill(os.getpid(), signal.SIGKILL)
def before_sync(directory):
    if boundary == 'after-rename' and directory == output:
        os.kill(os.getpid(), signal.SIGKILL)
    sync_dir(directory)
launcher.write_synced = after_write
launcher.sync_dir = before_sync
launcher.record('open', release, output)
"""
        control = work / "open"
        independent_pin = json.loads(repeat.stdout)["archiveManifestSha256"]
        flags = ("--paper-archive", "--native-paper-archive-plan")
        def open_whole(flag, path):
            return runner(client, flag, path, "--manifest-sha256", independent_pin)

        expected = {flag: open_whole(flag, control) for flag in flags}
        check(all(p.returncode == 0 and p.stdout and not p.stderr for p in expected.values()),
              "Control archive must be readable with its independently produced pin")
        for boundary, extras in (("before-rename", {".archive-manifest.pending"}),
                                 ("after-rename", {NAMES[-1]})):
            interrupted = work / boundary
            result = subprocess.run([sys.executable, "-B", "-c", kill_at_boundary, str(SCRIPT.parent),
                                     str(release), str(interrupted), boundary], capture_output=True, timeout=35)
            check(result.returncode == -signal.SIGKILL and not result.stdout and not result.stderr,
                  ("Interrupted recorder emitted status or pin", boundary, result.returncode, result.stderr))
            members = {f.name: f.read_bytes() for f in interrupted.iterdir()}
            check(set(members) == set(NAMES[:-1]) | extras, ("Wrong interruption boundary", boundary, set(members)))
            check(all(members[n] == (control / n).read_bytes() for n in NAMES[:-1]), "Incomplete artifact bytes")
            if boundary == "before-rename":
                check(h(members[".archive-manifest.pending"]) == independent_pin, "Wrong pending manifest")
                for flag in flags:
                    fail(open_whole(flag, interrupted), 1, NAMES[-1])
            else:
                check(h(members[NAMES[-1]]) == independent_pin, "Wrong visible manifest")
                for flag in flags:
                    outcome = open_whole(flag, interrupted)
                    check(outcome.returncode == 0 and not outcome.stderr and outcome.stdout == expected[flag].stdout,
                          "Published bytes did not reopen with the independently held pin")
            fail(record("open", interrupted), 1, "Choose a new archive directory")
            check({f.name: f.read_bytes() for f in interrupted.iterdir()} == members,
                  "Retry modified the interrupted destination")
        recovered = work / "recovered-after-interrupt"
        retry = record("open", recovered)
        check(retry.returncode == 0 and not retry.stderr and retry.stdout == repeat.stdout,
              "Fresh-destination recovery did not emit the expected acknowledgment")
        outcome = open_whole("--paper-archive", recovered)
        check(outcome.returncode == 0 and not outcome.stderr and outcome.stdout == expected["--paper-archive"].stdout,
              "Recovered archive did not reopen with the independent pin")
    print("PASS: verified synthetic archive, independent pin, real recorder interruption, exclusive publication and fresh retry")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True),
           Path(sys.argv[3]) if len(sys.argv) > 3 else None)
