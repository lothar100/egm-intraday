"""Focused reproduction: real pinned native recipes and no trust from a fixture scaffold."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "ops"))
import offline_focus as focus

SOURCE = "2599d71e465130ffc98e33cf1b2aca571f816406"
TREE = "05f636054c55916acd70bb9a25f75393a56bf0e0"
FROZEN = {
    "bar-variation": ("native-bar-variation.json", 1857, "5c65fdee7696623ce259fe7ec67f960de4ca17f0f1ef0b93cacb784a03faf45b"),
    "quote-bar-entry": ("native-quote-bar-entry.json", 3551, "0cfb933764cb09af2c7b8e9826cab89f4bcde1cd762c3dafc5857029bca071b9"),
    "owner-sells": ("native-paper-owner.json", 20637, "0709ebf403b66db6843b4d367d1e14e302321a32bc3e509a26131181f49d20c5"),
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def cli(*args):
    return [sys.executable, "-I", ROOT / "ops/offline_focus.py", *args]


def refused(result):
    assert result.returncode == 1 and not result.stdout and result.stderr == focus.ISSUE, result


def snapshot(root):
    return {str(p.relative_to(root)): sha(p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def cp(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)


def copy_runtime(work):
    installed = Path(shutil.which("dotnet")).resolve()
    name = "Microsoft.NETCore.App"
    rt = work / "host only"
    cp(installed, rt / "dotnet")
    (rt / "dotnet").chmod(0o700)
    shutil.copytree(installed.parent / "host/fxr", rt / "host/fxr")
    shutil.copytree(installed.parent / "shared" / name, rt / "shared" / name)
    assert subprocess.check_output([rt / "dotnet", "--list-sdks"], timeout=5) == b""
    assert name.encode() in subprocess.check_output([rt / "dotnet", "--list-runtimes"], timeout=5)
    assert not (rt / "sdk").exists()
    return rt / "dotnet"


def copied_inputs(evidence_build, work, *, siblings=False):
    layout = {
        "Egm.Replay": ["Egm.Replay.dll", "Egm.Snapshot.dll"],
        "Egm.RollingBarVariation": ["Egm.RollingBarVariation.dll", "Egm.RollingBarVariation.deps.json",
                                  "Egm.RollingBarVariation.runtimeconfig.json"],
        "Egm.PaperOwnerEvidence": ["Egm.PaperOwnerEvidence.dll", "Egm.PaperOwnerEvidence.deps.json",
                                   "Egm.PaperOwnerEvidence.runtimeconfig.json"],
    }
    for app, names in layout.items():
        if siblings and app != "Egm.Replay":
            names = [*names, *layout["Egm.Replay"]]
        for name in names:
            path = Path("bin", app, "release", name)
            cp(evidence_build / path, work / path)


def copy_fixtures(work):
    work.mkdir()
    paths = ["synthetic-rolling-bar-variation-v1.json", "synthetic-quote-bar-entry-plan-v1.json",
             "synthetic-quote-bar-entry-quotes-v1.jsonl", "synthetic-quote-bar-entry-scenario-v1.json",
             "synthetic-paper-owner-plan-v1.json", "synthetic-paper-marked-loss-quotes-v1.jsonl",
             "synthetic-paper-owner-scenario-v1.json", "synthetic-paper-owner-roster-v1.json"]
    for name in paths:
        cp(ROOT / "fixtures" / name, work / name)


@contextmanager
def replace_child(value):
    original = focus.measure_child
    focus.measure_child = value
    try:
        yield
    finally:
        focus.measure_child = original


def expect_invalid(invoke):
    try:
        invoke()
    except (ValueError, OSError, RecursionError):
        pass
    else:
        raise AssertionError("Expected evidence refusal")


def verify(evidence, work):
    # The full runner hasn't yet emitted reports.sha256/PASS. This purpose-built scaffold
    # uses the actual selected native reports/build, not a claim about full run completion.
    source = work / "selected scaffold only"
    build = source / "build"
    copied_inputs(evidence / "build", build, siblings=True)
    report_root = source / "reports"
    live = {}
    for key, (report, count, digest) in FROZEN.items():
        cp(evidence / "reports" / report, report_root / report)
        raw = (report_root / report).read_bytes()
        assert len(raw) == count and sha(raw) == digest
        live[key] = raw
    marker = source / "PASS"
    marker.write_text("PASS: 3 synthetic suites; no real-market, brokerage, service or desktop verification.\n", encoding="ascii")
    report_file = source / "reports.sha256"
    report_file.write_text("".join(f"{digest}  {report}\n" for report, _, digest in
                                  sorted(FROZEN.values())), encoding="ascii")
    cp(evidence / "focus-build.sha256", source / "focus-build.sha256")
    build_pin = sha((evidence / "focus-build.sha256").read_bytes())
    report_pin = sha(report_file.read_bytes())
    fixtures = work / "frozen inputs"
    copy_fixtures(fixtures)
    where = work / "sealed receipt"
    bare = work / "minimal build"
    copied_inputs(evidence / "build", bare)
    assert len(snapshot(bare)) == 8
    host = copy_runtime(work)
    host_pin = sha(host.read_bytes())
    cold_cwd = work / "unrelated read only"
    cold_cwd.mkdir(mode=0o555)
    temp = work / "private temporary"
    temp.mkdir(mode=0o700)
    parent_env = dict(PATH="/no executable search", TMPDIR=str(temp), LC_ALL="C", TZ="UTC",
                      HOME=str(cold_cwd), PYTHONPATH=str(cold_cwd), PYTHONHOME="/not the interpreter",
                      DOTNET_STARTUP_HOOKS="/not an authorized startup hook",
                      DOTNET_ROLL_FORWARD_TO_PRERELEASE="1", DOTNET_ROOT="/not the runtime")

    def call(*args):
        return subprocess.run(cli(*args), cwd=cold_cwd, env=parent_env, capture_output=True, timeout=25)
    def get_seal(target, rp=report_pin, bp=build_pin):
        return call("seal", source, fixtures, bp, rp, SOURCE, TREE, target)
    before = snapshot(source)
    sealed = get_seal(where)
    assert sealed.returncode == 0 and not sealed.stderr, sealed
    seal_raw = where.read_bytes()
    seal_pin = sha(seal_raw)
    obj = json.loads(seal_raw)
    assert json.loads(sealed.stdout)["evidenceSealSha256"] == seal_pin
    assert json.loads(sealed.stdout)["fullSuiteVerified"] is False
    assert obj["retainedBuildListSha256"] == build_pin and obj["retainedReportListSha256"] == report_pin
    assert obj["declaredSourceCommit"] == SOURCE and obj["declaredSourceTree"] == TREE
    assert obj["retainedRunMarkerSha256"] == sha(marker.read_bytes())
    assert set(obj["build"]) == set(snapshot(bare))
    assert len(obj["build"]) == 8 and len(obj["fixtures"]) == 8 and set(obj["recipes"]) == set(FROZEN)
    second = work / "same seal again"
    assert get_seal(second).stdout == sealed.stdout and second.read_bytes() == seal_raw
    refused(get_seal(where))
    assert where.read_bytes() == seal_raw
    assert snapshot(source) == before
    redirected = work / "preexisting seal link"
    redirected.symlink_to(where)
    refused(get_seal(redirected))
    redirected.unlink()
    redirected.symlink_to(source, target_is_directory=True)
    refused(get_seal(redirected / "mutation"))
    assert not (source / "mutation").exists()
    assert snapshot(source) == before

    # Both argument roles used to preserve a lexical "//" anchor while
    # Linux treats it as "/", bypassing the original containment check.
    internal = source / "reports" / "nested alias"
    forbidden_inputs = (
        (str(source), str(fixtures), "/" + str(internal)),
        ("/" + str(source), str(fixtures), str(internal)),
        (str(source), str(fixtures), "/" + str(fixtures / "nested alias")),
        (str(source), "/" + str(fixtures), str(fixtures / "nested alias")),
        (str(source), str(fixtures), "/" + str(ROOT / "ops" / "must-not-create")),
        (str(source), str(fixtures), str(work / "does not exist" / ".." / "output")),
    )
    for eroot, froot, target in forbidden_inputs:
        refused(call("seal", eroot, froot, build_pin, report_pin, SOURCE, TREE, target))
        assert not Path(target).exists()
    normal_alias = work / "valid leading slash alias"
    assert get_seal("/" + str(normal_alias)).stdout == sealed.stdout
    assert normal_alias.read_bytes() == seal_raw

    # Deterministic actual filesystem replacements in the interval after fsync of
    # the temp, before final linking. Recheck + descriptor-relative cleanup
    # refuse both paths and avoid leaving staged bytes in the moved directory.
    output_parent = work / "independent output parent"
    output_parent.mkdir()
    candidate = output_parent / "not published"
    moved = source / "reports" / "moved parent"
    validation = focus.validate_publication
    for as_link in (False, True):
        visits = []
        def replace_after_sync(output, parent, excluded, check):
            visits.append(None)
            if len(visits) == 2:
                assert len(list(output_parent.glob(".egm-focus-seal-*"))) == 1
                output_parent.rename(moved)
                if as_link:
                    output_parent.symlink_to(moved, target_is_directory=True)
                else:
                    output_parent.mkdir()
            return validation(output, parent, excluded, check)
        focus.validate_publication = replace_after_sync
        try:
            expect_invalid(lambda: focus.seal(source, fixtures, build_pin, report_pin,
                                               SOURCE, TREE, candidate, lambda: None))
        finally:
            focus.validate_publication = validation
        assert len(visits) == 2 and list(moved.iterdir()) == []
        assert not candidate.exists()
        if as_link:
            output_parent.unlink()
        else:
            output_parent.rmdir()
        moved.rename(output_parent)

    visits = []
    def publish_winner(output, parent, excluded, check):
        validation(output, parent, excluded, check)
        visits.append(None)
        if len(visits) == 2:
            candidate.write_bytes(b"original competing seal")
    focus.validate_publication = publish_winner
    try:
        expect_invalid(lambda: focus.seal(source, fixtures, build_pin, report_pin, SOURCE,
                                           TREE, candidate, lambda: None))
    finally:
        focus.validate_publication = validation
    assert candidate.read_bytes() == b"original competing seal"
    assert list(output_parent.iterdir()) == [candidate]
    assert snapshot(source) == before

    bad_seal = work / "must not publish"
    original_inventory = report_file.read_bytes()
    omit = b"".join(line for line in original_inventory.splitlines(keepends=True)
                    if not line.endswith(b"  native-quote-bar-entry.json\n"))
    report_file.write_bytes(omit)
    (report_root / "native-quote-bar-entry.json").unlink()
    # Legacy supplied-list hash (with re-pinning) cannot distinguish this omission.
    legacy = subprocess.run(["sha256sum", "--check", report_file], cwd=report_root,
                            capture_output=True, check=False, timeout=3)
    assert legacy.returncode == 0 and legacy.stdout.count(b": OK\n") == 2
    refused(get_seal(bad_seal, rp=sha(omit)))
    assert not bad_seal.exists()
    report_file.write_bytes(original_inventory)
    (report_root / "native-quote-bar-entry.json").write_bytes(live["quote-bar-entry"])
    for bp, rp in ((report_pin, build_pin), ("0" * 64, report_pin), (build_pin, "0" * 64)):
        refused(get_seal(bad_seal, rp, bp))
    # A build copy not even used on replay may not disagree at enrollment.
    copy = build / "bin/Egm.PaperOwnerEvidence/release/Egm.Snapshot.dll"
    previous = copy.read_bytes()
    copy.write_bytes(previous[:-1] + bytes([previous[-1] ^ 1]))
    refused(get_seal(bad_seal))
    copy.write_bytes(previous)
    assert snapshot(source) == before and not bad_seal.exists()

    # Retained focused operation doesn't need the seal source (including reports/PASS or sibling refs).
    shutil.rmtree(source)
    assert not source.exists()
    assert len(list(bare.rglob("*.dll"))) == 4

    args = (where, seal_pin, build_pin, bare, fixtures, host, host_pin)

    def invoke(choice, *aux):
        return call("run", choice, *args, *aux)
    actual = invoke("all")
    assert actual.returncode == 0 and not actual.stderr, actual
    receipt = json.loads(actual.stdout)
    assert receipt["kind"] == "focusedFixtureReproduced" and receipt["fullSuiteVerified"] is False
    assert receipt["evidenceSealSha256"] == seal_pin
    assert [(r["recipe"], r["role"], r["byteCount"], r["sha256"]) for r in receipt["reports"]] == [
        (name, *row) for name, row in FROZEN.items()]
    for name, row in FROZEN.items():
        actual_raw = invoke(name, "--raw")
        assert actual_raw.returncode == 0 and not actual_raw.stderr and actual_raw.stdout == live[name]

    starts = []
    real = focus.measure_child
    def identify(argv, cwd, environment, limits, stopped):
        starts.append((Path(argv[2]).name, argv[3]))
        assert Path(argv[0]) == host and argv[1] == "exec" and all(x not in environment for x in (
            "PATH", "DOTNET_STARTUP_HOOKS", "DOTNET_ROOT", "DOTNET_ROLL_FORWARD_TO_PRERELEASE"))
        assert not (cwd / "PASS").exists() and Path(argv[2]).parent == cwd
        return real(argv, cwd, environment, limits, stopped)
    def directly(choice="all", a=args):
        return focus.run(choice, *a, False, lambda: None)

    # Corruption in the final selected sibling or fixture can't be hidden by the first valid child.
    last_binary = bare / "bin/Egm.PaperOwnerEvidence/release/Egm.PaperOwnerEvidence.dll"
    last_fixture = fixtures / "synthetic-paper-owner-roster-v1.json"
    with replace_child(identify):
        for target in (last_binary, last_fixture):
            raw = target.read_bytes()
            target.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
            expect_invalid(directly)
            assert starts == []
            # Unselected owner roles are not dependencies of a selected bar report.
            assert json.loads(directly("bar-variation"))["reports"][0]["sha256"] == FROZEN["bar-variation"][2]
            assert starts.pop() == ("Egm.RollingBarVariation.dll", "compute")
            target.write_bytes(raw)
        old = last_fixture.read_bytes()
        for make in (lambda p: p.symlink_to("/dev/null"), lambda p: os.mkfifo(p),
                     lambda p: p.mkdir(), lambda p: p.write_bytes(old + b"X")):
            last_fixture.unlink()
            make(last_fixture)
            expect_invalid(directly)
            assert starts == []
            if last_fixture.is_dir():
                last_fixture.rmdir()
                last_fixture.touch()
            last_fixture.unlink()
            last_fixture.write_bytes(old)

        # Canonical schema and separately retained build pin both matter even under a new outer pin.
        path = work / "mutated seal"
        forged = json.loads(seal_raw)
        modified = last_binary.read_bytes()
        tampered = modified[:-1] + bytes([modified[-1] ^ 1])
        last_binary.write_bytes(tampered)
        forged["build"][str(last_binary.relative_to(bare))]["sha256"] = sha(tampered)
        new_list = "".join(f"{forged['build'][k]['sha256']}  {k}\n" for k in
                           focus.guarded_build(bare, focus.APPS)).encode("ascii")
        forged["retainedBuildListSha256"] = sha(new_list)
        wrong = focus.canonical(forged)
        path.write_bytes(wrong)
        expect_invalid(lambda: directly(a=(path, sha(wrong), *args[2:])))
        assert starts == []
        last_binary.write_bytes(modified)
        for invalid in (seal_raw.replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1'),
                        seal_raw.replace(b'"byteCount":1857', b'"byteCount":true', 1),
                        seal_raw[:-1], seal_raw + b"\n",
                        focus.canonical(obj | {"executable": "/bin/false"}),
                        focus.canonical(obj | {"protocol": "portable-omarchy-joint-v1"})):
            path.write_bytes(invalid)
            expect_invalid(lambda: directly(a=(path, sha(invalid), *args[2:])))
            assert starts == []

    # After capture, replacing both origins doesn't change what ANY child gets.
    def delete_after_capture(argv, cwd, environment, limits, stopped):
        if not starts:
            shutil.rmtree(bare)
            shutil.rmtree(fixtures)
        return identify(argv, cwd, environment, limits, stopped)
    with replace_child(delete_after_capture):
        assert directly() == receipt_bytes(receipt)
        assert starts == [("Egm.RollingBarVariation.dll", "compute"),
                          ("Egm.RollingBarVariation.dll", "rehearse-entry"),
                          ("Egm.PaperOwnerEvidence.dll", "rehearse")]
    copied_inputs(evidence / "build", bare)
    copy_fixtures(fixtures)

    # Actual owned children for fault cases; the internal test seam changes only the process,
    # not the production run arguments, preflight, native-selection loop or success predicate.
    for code in ("print('not a report')", "raise SystemExit(42)", "import os; os.write(1,b'x'*4096)",
                 "import time; time.sleep(10)", "import os; os.close(1); os.close(2); import time; time.sleep(10)"):
        owned = []
        def failing(argv, cwd, environment, limits, stopped):
            limit = limits | {"childWallMs": 150}
            child = real([sys.executable, "-I", "-c", code], cwd, environment, limit, stopped)
            owned.append(child)
            return child
        with replace_child(failing):
            expect_invalid(directly)
        assert len(owned) == 1

    partial = []
    def failed_second(argv, cwd, environment, limits, stopped):
        partial.append(argv[3])
        if len(partial) == 1:
            return real(argv, cwd, environment, limits, stopped)
        pid_file = work / "second pid"
        code = "import os, pathlib, sys, time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(10)"
        return real([sys.executable, "-I", "-c", code, str(pid_file)], cwd, environment,
                    limits | {"childWallMs": 350}, stopped)
    with replace_child(failed_second):
        expect_invalid(directly)
    assert partial == ["compute", "rehearse-entry"]
    assert not Path(f"/proc/{int((work / 'second pid').read_bytes())}").exists()

    for sig in (signal.SIGINT, signal.SIGTERM):
        # Have a legal but stalled consumer: real validated Owner output exceeds one pipe.
        with subprocess.Popen(cli("run", "owner-sells", *args, "--raw"), cwd=cold_cwd, env=parent_env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, pipesize=4096) as proc:
            import array
            import fcntl
            import termios
            until = time.monotonic() + 12
            queued = array.array("i", [0])
            while time.monotonic() < until:
                fcntl.ioctl(proc.stdout.fileno(), termios.FIONREAD, queued, True)
                if queued[0] == 4096:
                    break
                assert proc.poll() is None
                time.sleep(.02)
            try:
                assert queued[0] == 4096 and list(temp.iterdir()) == []
                proc.send_signal(sig)
                assert proc.wait(timeout=4) == 128 + sig
                raw = proc.stdout.read()
                assert raw and live["owner-sells"].startswith(raw) and len(raw) < len(live["owner-sells"])
                assert not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    # Broken consumer: no false success, scratch removed before final emission.
    with subprocess.Popen(cli("run", "owner-sells", *args, "--raw"), cwd=cold_cwd, env=parent_env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        proc.stdout.close()
        assert proc.wait(timeout=8) == 1 and proc.stderr.read() == focus.ISSUE
    assert list(temp.iterdir()) == []


def receipt_bytes(item):
    return json.dumps(item, sort_keys=True, separators=(",", ":")).encode("ascii") + b"\n"


if __name__ == "__main__":
    with TemporaryDirectory(prefix="egm-focus-test-") as where:
        verify(Path(sys.argv[1]).absolute(), Path(where))
    print("Focused native evidence: pinned exact recipes, true SDK-less reuse, scoped preflight, bounded delivery.")
