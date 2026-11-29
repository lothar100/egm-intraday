"""Run the one-command synthetic demo and check complete validation precedes native launch."""
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from verify_recorded_forecast import PIN as FORECAST_PIN, mock_env, sha

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "ops/omarchy_demo.py"
PINS = (
    "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae",
    "709bfe7a98649c0f1a170513a99685ed5a33c9bd703d99e1904306695e5dc2fb",
    "936a2700ec1a290bbbc25804fae2bba863e973b5197948c72955ca28dcf83ec8",
    FORECAST_PIN,
)
REPLAY = "build/bin/Egm.Replay/release/Egm.Replay.dll"
PREVIEW = "preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
ROLES = ("explorer", "paper", "detail", "liveDisabled", "recordedForecast", "jev")


def command(evidence, *options):
    return [sys.executable, str(LAUNCHER), *options, str(evidence)]


def invoke(*args, cwd=ROOT, env=None):
    return subprocess.run(args, env=env, cwd=cwd, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)


def good(result):
    assert result.returncode == 0 and not result.stderr and result.stdout, result
    return result.stdout


def bad(result, code, marker):
    assert result.returncode == code and not result.stdout and marker in result.stderr, result


def check_plan(result, withheld=False):
    raw = good(result)
    assert raw.endswith(b"\n")
    plan = json.loads(raw)
    assert plan["kind"] == "omarchyOfflineSyntheticDemo" and plan["schemaVersion"] == 1
    assert plan["syntheticOnly"] is True and plan["controlsAvailable"] is False
    assert "no shared clock, joined decision or current authority" in plan["evidenceRelationship"]
    assert tuple(item["sha256"] for item in plan["sources"]) == PINS
    assert plan["completePaperStreamRevision"] == 12
    cursor = plan["selectedHistoricalPaperCursor"]
    assert cursor["status"] == "selectedHistoricalFixture" and cursor["revision"] == 4
    assert cursor["snapshotSha256"] == "b721a4f8043c2f525b8751f1562b3ee265754b66825b0b7ed3c365295e800c0c"
    windows = plan["initialWindows"]
    assert tuple(window["role"] for window in windows) == ROLES
    paper, forecast, jev = (windows[i] for i in (1, 4, 5))
    assert "not the latest or current state" in paper["body"]
    assert "Held units: 2\nReserved buy units: 2\nPotential units: 4 / cap 4" in paper["body"]
    assert "Live view unavailable. No orders or market data." in windows[3]["body"]
    assert ("Case: late-at" if withheld else "Case: equal-tops") in forecast["body"]
    assert "HISTORICAL SYNTHETIC FORECAST EVIDENCE" in forecast["body"]
    assert ("late-at" if withheld else "equal-tops") == plan["forecastCaseId"]
    data = forecast["recordedForecast"]
    assert [bar["percent"] for bar in data["rows"]] == ([] if withheld else [50, 50, 0])
    assert data["abstainReason"] == ("lateReceipt" if withheld else None)
    assert "Jev" not in forecast["body"] and "Jev" not in paper["body"]
    assert plan["jevPlaybackStepMs"] == 800 and jev["jev"]["status"] == "waitingForFixture"
    assert all(x["percent"] is None for x in jev["jev"]["optionWeights"] + jev["jev"]["demoHardRules"])
    rules = jev["jev"]["recordedPaperRule"]
    assert "HISTORICAL" in rules["heading"] and "timeline and demo checks are separate" in rules["context"]
    assert [x["receiptSha256"] for x in rules["sources"]] == list(PINS[1:3])
    rows = {r["id"]: (r["percent"], r["result"], r["barVisible"]) for r in rules["rows"]}
    assert rows == {
        "cap-1-1": (0, "Block", True), "cap-1-2": (100, "Pass", True),
        "cap-1-7": (0, "Block", True), "cap-1-8": (100, "Pass", True),
        "cap-2-1": (100, "Pass", True), "cap-2-2": (None, "Not evaluated", False),
    }
    return raw, forecast


def capture(evidence, folder):
    common = ["fixtures/synthetic-quotes.jsonl", "--scenario", "fixtures/synthetic-risk-scenario.json",
              "--policy", "fixtures/synthetic-risk-policy.json", "--max-quote-age-ms", "250"]
    commands = [
        ["snapshot-pipe", *common], ["paper-unit-cap-receipt", *common],
        ["paper-unit-cap-receipt", common[0], "--scenario", "fixtures/synthetic-paper-unit-cap-competing-scenario.json",
         "--policy", "fixtures/synthetic-paper-unit-cap-competing-policy.json", "--max-quote-age-ms", "250"],
        ["probability-receipt-rehearsal", "fixtures/synthetic-probability-receipts-v1.json"],
    ]
    paths = []
    for i, args in enumerate(commands):
        p = invoke("dotnet", str(evidence / REPLAY), *args)
        assert p.returncode == 0 and sha(p.stdout) == PINS[i], p
        dest = folder / f"capture-{i}"
        dest.write_bytes(p.stdout)
        paths.append(str(dest))
    assert (folder / "capture-0").stat().st_size == 8163
    return paths


def process_gate(evidence, folder):
    # Trace real process starts; still run the real .NET artifacts unless exercising one bad producer result.
    shim_dir = folder / "shim"
    shim_dir.mkdir()
    dotnet = str(Path(shutil.which("dotnet")).resolve())
    shim = shim_dir / "dotnet"
    shim.write_text("""#!/usr/bin/env python3
import os
from pathlib import Path
import subprocess
import sys
with open(os.environ["EGM_DEMO_PROCESS_LOG"], "a") as log:
    mode = sys.argv[2]
    log.write(mode + "\\n")
if mode == os.environ.get("EGM_DEMO_CORRUPT_MODE"):
    r = subprocess.run([os.environ["EGM_DEMO_REAL_DOTNET"], *sys.argv[1:]], capture_output=True)
    sys.stdout.buffer.write(r.stdout[:-1] + bytes([r.stdout[-1] ^ 1]))
    sys.stderr.buffer.write(r.stderr)
    sys.exit(r.returncode)
os.execv(os.environ["EGM_DEMO_REAL_DOTNET"], [os.environ["EGM_DEMO_REAL_DOTNET"], *sys.argv[1:]])
""")
    shim.chmod(0o700)
    log = folder / "spawn.log"
    run_env = dict(os.environ, PATH=f"{shim_dir}{os.pathsep}{os.environ['PATH']}", EGM_DEMO_REAL_DOTNET=dotnet,
                   EGM_DEMO_PROCESS_LOG=str(log))
    produced = ["snapshot-pipe", "paper-unit-cap-receipt", "paper-unit-cap-receipt", "probability-receipt-rehearsal"]
    # Check success invoked exactly four finite producers and one presenter, with no build/restore.
    good(invoke(*command(evidence), env=run_env))
    assert log.read_text().splitlines() == [*produced, "--native-synthetic-demo-plan"]
    # A corrupted late frame (valid producer exit and diagnostic) cannot reach any presenter.
    for mode, artifact, launched in [(produced[0], b"paper.frames", produced[:1]), (produced[-1], b"forecast.json", produced)]:
        log.unlink()
        bad(invoke(*command(evidence, "--gtk"), env=dict(run_env, EGM_DEMO_CORRUPT_MODE=mode)), 1, artifact)
        assert log.read_text().splitlines() == launched
    log.unlink()
    stale = folder / "stale-build"
    stale.mkdir()
    shutil.copy2(evidence / "demo-build.sha256", stale)
    for line in (stale / "demo-build.sha256").read_text().splitlines():
        name = line.split("  ", 1)[1]
        dest = stale / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(evidence / name, dest)
    with (stale / PREVIEW).open("ab") as dst:
        dst.write(b"x")
    bad(invoke(*command(stale, "--gtk"), env=run_env), 1, b"build identity mismatch")
    assert not log.exists()
    with (stale / "demo-build.sha256").open("ab") as dst:
        dst.write(b"f" * 64 + b"  build/extra.dll\n")
    bad(invoke(*command(stale, "--gtk"), env=run_env), 1, b"Unexpected entry")
    assert not log.exists()


def native_case(text, withheld):
    assert text.startswith("backend:wayland\ninit\nwindow:1\n"), text
    assert len(re.findall(r"(?m)^window:", text)) == 7  # Six initial + intentional reopened forecast.
    assert text.count("activate-existing-forecast\n") == text.count("activate-reopen-forecast\n") == 1
    assert re.search(r"activate-existing-forecast\npresent:\d+\ndestroy-forecast\nactivate-reopen-forecast\nwindow:", text)
    assert text.count("timer-install:50\n") == text.count("timer-remove:1\n") == text.count("\nquit\n") == 1
    assert text.count("tick\n") == 1 and text.endswith("quit\nmain-return:0\ntimer-remove:1\n")
    assert "set-label:Wait: 35%" in text and "RECORDED PAPER-SIMULATOR RULE | UNIT CAP (HISTORICAL)" in text
    assert re.search(r"set-label:Replay 1, action 7 C3/Y[^\n]*Block[^\n]*\nfraction:(\d+):0\.0+\ntext:\1:0%\nshow-text:\1:1\n", text)
    assert re.search(r"set-label:Replay 1, action 8 C4/Z[^\n]*Pass[^\n]*\nfraction:(\d+):1\.0+\ntext:\1:100%\nshow-text:\1:1\n", text)
    assert re.search(r"set-label:Replay 2, action 2 X/other[^\n]*Not evaluated[^\n]*\nfraction:(\d+):0\.0+\ntext:\1:\nshow-text:\1:0\nwidget-hide:\1\n", text)
    sections = [chunk for chunk in re.split(r"(?m)^window:\d+\n", text)
                if "title:Recorded Forecast (synthetic)\n" in chunk]
    assert len(sections) == 2
    for section in sections:
        pane = section.split("tick\n", 1)[0]
        assert ("Case: late-at" if withheld else "Case: equal-tops") in pane
        if withheld:
            assert "No outcome distribution shown" in pane and not re.search(r"(?m)^bar:", pane)
        else:
            assert re.findall(r"(?m)^text:\d+:(\d+%)$", pane) == ["50%", "50%", "0%"], pane
    assert "Target first" not in text.split("tick\n")[-1], "Static forecast repainted with illustrative Jev timer."


@contextmanager
def subreaper():
    # Test process may observe an omitted wait rather than letting PID 1 hide
    # a killed child between the launcher exit and our procfs inspection.
    libc = ctypes.CDLL(None, use_errno=True)
    prior = ctypes.c_int()
    assert libc.prctl(37, ctypes.byref(prior), 0, 0, 0) == 0, ctypes.get_errno()
    assert libc.prctl(36, 1, 0, 0, 0) == 0, ctypes.get_errno()
    try:
        yield
    finally:
        assert libc.prctl(36, prior.value, 0, 0, 0) == 0, ctypes.get_errno()


def assert_reaped(pid):
    try:
        abandoned, status = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        assert not Path(f"/proc/{pid}/status").exists(), f"Owned process {pid} still present"
        return
    if abandoned == 0:
        # Only an actual child adopted by this test can enter this branch.
        os.kill(pid, signal.SIGKILL)
        abandoned, status = os.waitpid(pid, 0)
    raise AssertionError(f"Static demo abandoned child {abandoned}, status {status}, instead of reaping it")


def ready_pid(path, proc, required_live=True):
    end = time.monotonic() + 12
    while True:
        try:
            text = path.read_text()
        except FileNotFoundError:
            text = ""
        if text.endswith("\n"):
            pid = int(text)
            assert pid != proc.pid
            if required_live:
                status = Path(f"/proc/{pid}/status").read_text()
                assert f"PPid:\t{proc.pid}\n" in status, status
            return pid
        assert proc.poll() is None and time.monotonic() < end, "Owned process never reached the test barrier"
        time.sleep(0.01)


def lifecycle_shim(folder, env):
    d = folder / "lifecycle-shim"
    d.mkdir()
    real = str(Path(shutil.which("dotnet")).resolve())
    shim = d / "dotnet"
    shim.write_text(r"""#!/usr/bin/env python3
import os
from pathlib import Path
import signal
import sys
mode = sys.argv[2]
with open(os.environ["DEMO_LIFECYCLE_LOG"], "a") as w:
    w.write(mode + "\n")
if mode == os.environ.get("DEMO_LIFECYCLE_MODE"):
    Path(os.environ["DEMO_LIFECYCLE_READY"]).write_text(str(os.getpid()) + "\n")
    action = os.environ["DEMO_LIFECYCLE_ACTION"]
    if action == "flood-stdout":
        sys.stdout.buffer.write(b"x" * 65537)
        sys.stdout.buffer.flush()
    elif action == "flood-stderr":
        sys.stderr.buffer.write(b"x" * 8193)
        sys.stderr.buffer.flush()
    elif action == "exit-seven":
        print("ordinary child stdout")
        print("ordinary child diagnostic", file=sys.stderr)
        sys.exit(7)
    elif action == "close":
        os.close(1)
        os.close(2)
    if action != "forward":
        while True:
            signal.pause()
real = os.environ["DEMO_LIFECYCLE_DOTNET"]
os.execv(real, [real, *sys.argv[1:]])
""")
    shim.chmod(0o700)
    return dict(env, PATH=f"{d}{os.pathsep}{os.environ['PATH']}", DEMO_LIFECYCLE_DOTNET=real)


def signal_wrapper(folder):
    # Force actual control delivery after the kernel child exists but before
    # Popen hands ownership to the launcher. No production hook or fake PID.
    wrapper = folder / "test-spawn-registration.py"
    wrapper.write_text("""import os
from pathlib import Path
import signal
import subprocess
import sys
import time
sys.dont_write_bytecode = True
script = Path(sys.argv[1])
sys.path.insert(0, str(script.parent))
import omarchy_demo
sys.argv = [str(script), *sys.argv[2:]]
original = subprocess.Popen
def producing(*args, **kwargs):
    child = original(*args, **kwargs)
    if args[0][2] == os.environ["DEMO_LIFECYCLE_MODE"]:
        ready = Path(os.environ["DEMO_LIFECYCLE_READY"])
        end = time.monotonic() + 8
        while not ready.exists() or not ready.stat().st_size:
            assert child.poll() is None and time.monotonic() < end
            time.sleep(.01)
        burst = os.environ.get("DEMO_TEST_BEFORE_REGISTRATION_RETURNS")
        if burst:
            for name in burst.split(","):
                os.kill(os.getpid(), getattr(signal, name))
        else:
            original_kill = child.kill
            def kill_with_second_signal():
                Path(os.environ["DEMO_TEST_DURING_STOP_MARKER"]).write_text(str(child.pid))
                os.kill(os.getpid(), signal.SIGTERM)
                original_kill()
            child.kill = kill_with_second_signal
    return child
subprocess.Popen = producing
sys.exit(omarchy_demo.main())
""")
    return wrapper


def interrupt(evidence, folder, env):
    base = lifecycle_shim(folder, env)
    registration = signal_wrapper(folder)
    first, last, headless = "snapshot-pipe", "probability-receipt-rehearsal", "--native-synthetic-demo-plan"
    producers = [first, "paper-unit-cap-receipt", "paper-unit-cap-receipt", last]
    with subreaper():
        unrelated = subprocess.Popen(["sleep", "90"])
        try:
            for tag, beat, sig, burst, stages in (
                ("real-gtk-int", None, signal.SIGINT, None, None),
                ("real-gtk-term", None, signal.SIGTERM, None, None),
                ("first-producer-int", first, signal.SIGINT, None, producers[:1]),
                ("last-producer-term", last, signal.SIGTERM, None, producers),
                ("headless-int", headless, signal.SIGINT, None, producers + [headless]),
                ("during-registration-int", first, signal.SIGINT, "SIGINT,SIGTERM", producers[:1]),
                ("during-registration-term", last, signal.SIGTERM, "SIGTERM,SIGINT", producers),
                ("second-signal-during-stop", first, signal.SIGINT, "during-stop", producers[:1]),
            ):
                attempt = folder / tag
                attempt.mkdir()
                scratch = attempt / "staged"
                scratch.mkdir()
                ready, log = attempt / "owned.pid", attempt / "starts"
                command_line = command(evidence, *(("--gtk",) if beat is None else ()))
                if beat is None:
                    run_env = dict(env, EGM_DEMO_HOLD_FILE=str(ready), TMPDIR=str(scratch))
                else:
                    run_env = dict(base, DEMO_LIFECYCLE_MODE=beat, DEMO_LIFECYCLE_ACTION="hold",
                                   DEMO_LIFECYCLE_READY=str(ready), DEMO_LIFECYCLE_LOG=str(log), TMPDIR=str(scratch))
                stop_marker = attempt / "second-signal"
                during_stop = burst == "during-stop"
                if burst:
                    command_line.insert(1, str(registration))
                    if during_stop:
                        run_env["DEMO_TEST_DURING_STOP_MARKER"] = str(stop_marker)
                    else:
                        run_env["DEMO_TEST_BEFORE_REGISTRATION_RETURNS"] = burst
                p = subprocess.Popen(command_line, cwd=ROOT, env=run_env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                try:
                    owned = ready_pid(ready, p, required_live=burst is None or during_stop)
                    if burst is None or during_stop:
                        p.send_signal(sig)
                    assert p.wait(timeout=8) == 128 + sig and not p.stderr.read(), tag
                    assert unrelated.poll() is None and not list(scratch.iterdir())
                    assert_reaped(owned)
                    if during_stop:
                        assert stop_marker.read_text() == str(owned)
                    if stages is not None:
                        assert log.read_text().splitlines() == stages, tag
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.wait(timeout=5)
                    p.stderr.close()

            for action in ("flood-stdout", "flood-stderr", "close", "exit-seven"):
                phase = headless if action == "exit-seven" else first
                attempt = folder / action
                attempt.mkdir()
                scratch = attempt / "staged"
                scratch.mkdir()
                ready, log = attempt / "owned.pid", attempt / "starts"
                run_env = dict(base, DEMO_LIFECYCLE_MODE=phase, DEMO_LIFECYCLE_ACTION=action,
                               DEMO_LIFECYCLE_READY=str(ready), DEMO_LIFECYCLE_LOG=str(log), TMPDIR=str(scratch))
                started = time.monotonic()
                r = invoke(*command(evidence), env=run_env)
                if action == "exit-seven":
                    assert (r.returncode, r.stdout, r.stderr) == (7, b"ordinary child stdout\n", b"ordinary child diagnostic\n")
                    assert log.read_text().splitlines() == [*producers, headless]
                else:
                    bad(r, 1, b"timed out" if action == "close" else b"exceeded its output bound")
                    assert log.read_text().splitlines() == producers[:1]
                    if action == "close":
                        assert 14.9 <= time.monotonic() - started < 22
                assert not list(scratch.iterdir()) and unrelated.poll() is None
                assert_reaped(int(ready.read_text()))
        finally:
            unrelated.terminate()
            unrelated.wait(timeout=5)


def output_pressure(evidence, folder, env):
    import fcntl

    area = folder / "backpressure"
    area.mkdir()
    shim = lifecycle_shim(area, env)
    native_mode = "--native-synthetic-demo-plan"

    def pipe_full():
        r, w = os.pipe()
        capacity = fcntl.fcntl(w, fcntl.F_GETPIPE_SZ)
        filler = b"q" * capacity
        assert os.write(w, filler) == capacity
        return r, w, filler

    with subreaper():
        for sig in (signal.SIGINT, signal.SIGTERM):
            for stream in ("stderr", "stdout"):
                here = area / f"{stream}-{sig}"
                here.mkdir()
                staged = here / "private-work"
                staged.mkdir()
                r, w, filler = pipe_full()
                if stream == "stderr":
                    # Actual preflight refusal, no native process involved.
                    args = command(here / "missing-evidence")
                    ready = None
                    run_env = dict(env, TMPDIR=str(staged))
                else:
                    # Record the direct child's PID, then exec the real native
                    # deterministic headless presenter into the already full pipe.
                    args = command(evidence)
                    ready = here / "presenter.pid"
                    run_env = dict(shim, TMPDIR=str(staged), DEMO_LIFECYCLE_MODE=native_mode,
                                   DEMO_LIFECYCLE_ACTION="forward", DEMO_LIFECYCLE_READY=str(ready),
                                   DEMO_LIFECYCLE_LOG=str(here / "starts"))
                p = subprocess.Popen(args, cwd=ROOT, env=run_env, stdin=subprocess.DEVNULL,
                    stdout=w if stream == "stdout" else subprocess.DEVNULL,
                    stderr=w if stream == "stderr" else subprocess.DEVNULL)
                try:
                    owned = ready_pid(ready, p) if ready is not None else None
                    blocked_pid = owned or p.pid
                    end = time.monotonic() + 7
                    while p.poll() is None:
                        chance = Path(f"/proc/{blocked_pid}/wchan").read_text().strip()
                        # Old blocking print, new nonblocking writer, or native
                        # child actually blocked on its inherited stdout.
                        if chance in ("pipe_write", "anon_pipe_write") or (owned is None and not os.get_blocking(w)):
                            break
                        assert time.monotonic() < end, f"Never reached {stream} output pressure: {chance}"
                        time.sleep(.01)
                    else:
                        raise AssertionError(f"Exited before hitting full {stream}")
                    p.send_signal(sig)
                    assert p.wait(timeout=3) == 128 + sig
                    assert not list(staged.iterdir()) and os.get_blocking(w)
                    if owned is not None:
                        assert_reaped(owned)
                    os.close(w)
                    w = None
                    result = b""
                    while True:
                        part = os.read(r, 8192)
                        if not part:
                            break
                        result += part
                    assert result == filler, f"Unexpected partial output on entirely full {stream}"
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.wait(timeout=5)
                    os.close(r)
                    if w is not None:
                        os.close(w)

    # Broken diagnostic sink still yields the normal failure code, not a traceback.
    r, w = os.pipe()
    os.close(r)
    try:
        broken = subprocess.run(command(area / "unavailable"), cwd=ROOT, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=w, timeout=5)
        assert broken.returncode == 1 and not broken.stdout
    finally:
        os.close(w)


def main(evidence, out):
    with tempfile.TemporaryDirectory(prefix="omarchy-demo-test-", dir=out.parent) as tmp:
        folder = Path(tmp)
        default, forecast = check_plan(invoke(*command(evidence), cwd=folder))
        withheld, no_forecast = check_plan(invoke(*command(evidence, "--plan", "--withheld")), withheld=True)
        assert good(invoke(*command(evidence, "--plan"))) == default
        bad(invoke(*command(evidence, "--plan", "--gtk")), 2, b"not allowed")
        (out / "omarchy-demo.json").write_bytes(default)
        (out / "omarchy-demo-withheld.json").write_bytes(withheld)
        captured = capture(evidence, folder)
        for case, expected in (("equal-tops", forecast), ("late-at", no_forecast)):
            r = good(invoke("dotnet", str(evidence / PREVIEW), "--native-recorded-forecast-plan", captured[-1], case))
            assert json.loads(r)["initialWindows"][0] == expected
        process_gate(evidence, folder)
        no_display = dict(os.environ)
        no_display.pop("WAYLAND_DISPLAY", None)
        bad(invoke(*command(evidence, "--gtk"), env=no_display), 3, b"no GTK initialization")
        compiler = shutil.which("cc")
        if sys.platform == "linux" and compiler:
            env = mock_env(compiler, folder / "abi", demo=True)
            for args in [(), ("--withheld",)]:
                native_case(good(invoke(*command(evidence, "--gtk", *args), env=env)).decode(), bool(args))
            # Direct managed paths independently fail before any fake ABI startup.
            launch = ("dotnet", str(evidence / PREVIEW), "--gtk-synthetic-demo")
            for i in range(4):
                bad_path = folder / f"bad-{i}"
                original = Path(captured[i]).read_bytes()
                bad_path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                mutated = captured[:i] + [str(bad_path)] + captured[i + 1:]
                bad(invoke(*launch, *mutated, "equal-tops", env=env), 1, b"Headless preview failed")
            bad(invoke(*launch, *captured, "bad-sum", env=env), 1, b"fixed synthetic demo forecast")
            interrupt(evidence, folder, env)
            output_pressure(evidence, folder, env)
            print("PASS: composed fake GTK process: preflight before paint, six independent roles, active/reopen, "
                  "Jev-only timer, last close and reaped owned processes on interrupt/error; not visual acceptance.")
        else:
            print("SKIP: composed fake GTK process ABI gate needs a local Linux C compiler.")
    print("PASS: one-command synthetic demo, fixed build and four complete artifact identities, independent evidence.")


if __name__ == "__main__":
    main(*(Path(p).resolve(strict=True) for p in sys.argv[1:]))
