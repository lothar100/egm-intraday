"""Verify the frozen cohort through the actual browser CLI and mocked GTK ABI."""
import fcntl
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BATCH = ROOT / "ops/strategy_batch.py"
LIFECYCLE = ROOT / "ops/strategy_lifecycle.py"
BROWSER = ROOT / "ops/paper_strategy_browser.py"
FIXTURE = ROOT / "fixtures/synthetic-strategy-batch-v1.json"
TIMEOUT = 15


def cli(script, *args, env=None):
    return subprocess.run([sys.executable, script, *args], env=env, capture_output=True, timeout=TIMEOUT)


def value(process):
    assert process.returncode == 0 and not process.stderr and process.stdout.count(b"\n") == 1, process
    return json.loads(process.stdout)


def fail(process, phrase):
    assert process.returncode == 1 and not process.stdout and phrase.encode() in process.stderr, process


def snapshot(directory):
    return {p.name: (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns, p.stat().st_ino)
            for p in directory.iterdir()}


def native(work, args, plan, journal, old):
    cc = shutil.which("cc")
    if not cc:
        print("SKIP: native paper strategy browser ABI test requires a C compiler.")
        return
    libraries = work / "gtk"
    libraries.mkdir()
    shared = libraries / "libgtk-3.so.0"
    subprocess.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-fPIC", "-shared", "-o", shared,
                    ROOT / "tests/fake_strategy_browser_gtk.c"], check=True, timeout=TIMEOUT)
    for name in ("libgdk-3.so.0", "libgobject-2.0.so.0"):
        (libraries / name).symlink_to(shared.name)
    env = dict(os.environ, LD_LIBRARY_PATH=str(libraries), WAYLAND_DISPLAY="fake-wayland",
               XDG_RUNTIME_DIR=str(work), PATH="")
    env.pop("WAYLAND_SOCKET", None)
    fail(cli(BROWSER, *args[:-1], old, "--gtk", env=env), "Current journal head")
    fail(cli(BROWSER, *args, "--attempt-id", "fixed", "--gtk", env=env), "full attempt ID")
    lock = journal / ".writer.lock"
    prefix = b""
    with subprocess.Popen([sys.executable, BROWSER, *args, "--gtk"], env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            while b"\nREADY\n" not in prefix:
                assert select.select([process.stdout], [], [], TIMEOUT)[0], "fake GTK did not start"
                block = os.read(process.stdout.fileno(), 65536)
                assert block, "fake GTK terminated before its event loop"
                prefix += block
            # GTK waits for the harness here. The shared lock must be released; remove journal access.
            # All later callbacks must use captured evidence, not the path or retained data files.
            with lock.open("rb") as file:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                journal.rename(work / "journal-moved-after-capture")
            stdout, stderr = process.communicate(b"\n", timeout=TIMEOUT)
            assert process.returncode == 0 and not stderr, stderr
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=TIMEOUT)
    transcript = (prefix + stdout).decode()
    assert transcript.count("INIT\n") == 1 and transcript.endswith("CLOSED\n"), transcript
    assert re.findall(r"^WINDOW:(.+)$", transcript, re.M) == [
        "EGM | Paper Strategies | OFFLINE", "EGM | Strategy Detail | OFFLINE", "EGM | Strategy Detail | OFFLINE"]
    assert re.findall(r"^BUTTON:(.+)$", transcript, re.M) == [r["title"] for r in plan["attempts"]]
    assert re.findall(r"BODY<\n(.*?)\n>BODY", transcript, re.S) == [
        plan["attempts"][n]["detail"] for n in (0, 4, 7, 0)]


def locked_read(journal, args):
    # Observe the exact blocking flock call made by the browser, then let the real kernel release it.
    probe = (
        "import fcntl, os, runpy, sys\n"
        "real = fcntl.flock\n"
        "def capture(fd, op):\n"
        " assert op == fcntl.LOCK_SH\n"
        " assert fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY\n"
        " print('ready to take shared lock', file=sys.stderr, flush=True)\n"
        " return real(fd, op)\n"
        "fcntl.flock = capture\n"
        "sys.argv = sys.argv[1:]\n"
        "sys.path.insert(0, os.path.dirname(sys.argv[0]))\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    with (journal / ".writer.lock").open("rb") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with subprocess.Popen([sys.executable, "-c", probe, BROWSER, *args], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            try:
                assert select.select([process.stderr], [], [], TIMEOUT)[0], "reader did not attempt the lock"
                assert process.stderr.readline() == b"ready to take shared lock\n"
                assert not select.select([process.stdout], [], [], .2)[0] and process.poll() is None
                fcntl.flock(held, fcntl.LOCK_UN)
                output, error = process.communicate(timeout=TIMEOUT)
                assert not error and process.returncode == 0, error
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate(timeout=TIMEOUT)
    return output


def verify(release):
    with TemporaryDirectory() as name:
        work = Path(name)
        seal, evidence, journal = work / "seal", work / "evidence", work / "journal"
        sp = value(cli(BATCH, "seal", FIXTURE, "frozen", release, seal))["sealSha256"]
        genesis = value(cli(LIFECYCLE, "init", journal, "browser-init", seal, sp))["headSha256"]
        base = (journal, "--seal-sha256", sp, "--current-head-sha256")
        no_tools = dict(os.environ, PATH="", WAYLAND_DISPLAY="", PYTHONDONTWRITEBYTECODE="")
        no_tools.pop("WAYLAND_SOCKET", None)
        before = value(cli(BROWSER, *base, genesis, env=no_tools))
        assert before["headSha256"] == genesis and before["attachedLedgerSha256"] is None
        assert before["scorerReportSha256"] is None and before["attempts"][0]["lifecycle"] == "sealedNotEvaluated"
        assert not any(r["result"] for r in before["attempts"])
        assert all(r["title"].startswith(f"{i}.") for i, r in enumerate(before["attempts"], 1))
        ep = value(cli(BATCH, "evaluate", seal, sp, release, evidence))["ledgerSha256"]
        current = value(cli(LIFECYCLE, "attach", journal, "browser-attach", sp, genesis, evidence, ep))["headSha256"]
        args = (*base, current)
        # Existing inspect retains ancestor-head semantics and its exact output format.
        canon = value(cli(LIFECYCLE, "inspect", journal, sp, genesis))
        assert canon["headSha256"] == current and canon["verifiedKnownHeadSha256"] == genesis
        fail(cli(BROWSER, *base, genesis, env=no_tools), "Current journal head")
        fail(cli(BROWSER, journal, "--seal-sha256", "f" * 64, "--current-head-sha256", current), "committed genesis")
        lock = journal / ".writer.lock"
        lock.chmod(0o400)
        saved = snapshot(journal)
        result = cli(BROWSER, *args, env=no_tools)
        after = value(result)
        assert snapshot(journal) == saved and locked_read(journal, args) == result.stdout
        assert after["kind"] == "syntheticPaperStrategyBrowser" and after["headSha256"] == current
        assert after["syntheticOnly"] and not any(after[k] for k in ("active", "promotionAllowed", "tradingControlsAvailable"))
        assert after["attachedLedgerSha256"] == ep and len(after["attempts"]) == len(before["attempts"]) == 9
        rows = after["attempts"]
        assert after["selectedAttemptId"] == rows[0]["attemptId"]
        for row, original in zip(rows, canon["attempts"], strict=True):
            assert (row["attemptId"], row["versionSha256"], row["lifecycle"], row["result"]) == (
                original["attempt"]["attemptId"], original["attempt"]["versionSha256"],
                original["lifecycle"], original["result"])
        assert "Duplicate of version: " + rows[0]["versionSha256"] in rows[1]["detail"]
        assert rows[1]["versionSha256"] is None and "Version SHA-256: Unavailable" in rows[1]["detail"]
        assert "Parent version SHA-256: " + rows[0]["versionSha256"] in rows[4]["detail"]
        assert rows[5]["versionSha256"] is not None and rows[5]["lifecycle"] == "skippedAsSealed"
        assert rows[7]["versionSha256"] is None and "aliasAlreadySubmitted" in rows[7]["detail"]
        for row, subtotal in ((rows[0], "-0.02"), (rows[4], "-0.10")):
            assert "eval: 3 of 4 matched sessions resolved" in row["detail"]
            assert "Complete matched net difference: Unavailable" in row["detail"]
            assert "Resolved-only subtotal: " + subtotal in row["detail"] and "Unresolved sessions: eval-halt" in row["detail"]
            assert "eval-halt:" in row["detail"] and "unresolved | difference Unavailable" in row["detail"]
            assert "expiry:" in row["detail"] and "resolved | difference 0.00" in row["detail"]
        alternate = value(cli(BROWSER, *args, "--attempt-id", rows[7]["attemptId"], env=no_tools))
        assert alternate == {**after, "selectedAttemptId": rows[7]["attemptId"]}
        for key in ("fixed", rows[7]["attemptId"][:12], rows[4]["versionSha256"], "f" * 64):
            fail(cli(BROWSER, *args, "--attempt-id", key, env=no_tools), "full attempt ID")
        no_display = cli(BROWSER, *args, "--gtk", env=no_tools)
        assert no_display.returncode == 3 and not no_display.stdout and b"local Linux Wayland" in no_display.stderr
        attach = journal / "0001-evidence.json"
        raw = attach.read_bytes()
        attach.write_bytes(raw[:-1] + b" \n")
        fail(cli(BROWSER, *args, env=no_tools), "Invalid committed attachment")
        attach.write_bytes(raw)
        lock.rename(work / "lock-pristine")
        fail(cli(BROWSER, *args, env=no_tools), "Missing stable writer lock")
        assert not lock.exists()
        lock.symlink_to(work / "lock-pristine")
        fail(cli(BROWSER, *args, env=no_tools), "Too many levels")
        lock.unlink()
        (work / "lock-pristine").rename(lock)
        native(work, args, after, journal, genesis)
    print("PASS: current pin, canonical cohort and missing-vs-zero evidence, GTK detail lifecycle from one captured read")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True).parent)
