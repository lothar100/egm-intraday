"""Verify the finite one-command archive handoff with real offline replay subprocesses."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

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

        for case in ("flat", "open"):
            dest = work / case
            p = record(case, dest)
            check(p.returncode == 0 and not p.stderr and p.stdout.endswith(b"\n") and p.stdout.count(b"\n") == 1,
                  (p.returncode, p.stderr))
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
    print("PASS: one-command verified synthetic archive, independent client pin, no-clobber and late failure gates")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True),
           Path(sys.argv[3]) if len(sys.argv) > 3 else None)
