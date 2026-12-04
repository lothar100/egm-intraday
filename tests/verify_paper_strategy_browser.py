"""Verify the frozen cohort through the actual browser CLI and mocked GTK ABI."""
import base64
from copy import deepcopy
from decimal import Decimal
import fcntl
from hashlib import sha256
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


def verify_app_dark(work, args):
    # Audit ctypes' actual library handles as well as the C calls. The three test
    # sonames can share one ABI double without masking a lookup on the wrong handle.
    runner = """
import os, runpy, sys
from pathlib import Path
def audit(event, args):
    if event == "ctypes.dlopen" and args[0]:
        line = "load " + args[0]
    elif event == "ctypes.dlsym":
        line = "lookup " + str(args[0]._name) + " " + args[1]
    else:
        return
    with open(os.environ["EGM_TEST_GTK_TRACE"], "a") as trace:
        print(line, file=trace)
sys.addaudithook(audit)
sys.argv = sys.argv[1:]
sys.path.insert(0, str(Path(sys.argv[0]).parent))
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    def libraries(name, *flags):
        directory = work / name
        directory.mkdir()
        shared = directory / "libgtk-3.so.0"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", *flags,
                        ROOT / "tests/fake_strategy_browser_gtk.c", "-o", shared], check=True, timeout=TIMEOUT)
        for lib in ("libgdk-3.so.0", "libgobject-2.0.so.0"):
            (directory / lib).symlink_to(shared.name)
        return directory

    full = libraries("full-dark", "-DTEST_APP_DARK")
    trace = work / "native.trace"
    env = dict(os.environ, EGM_TEST_GTK_TRACE=str(trace), XDG_RUNTIME_DIR=str(work), WAYLAND_DISPLAY="test",
               PYTHONDONTWRITEBYTECODE="1", PATH="")
    env.pop("WAYLAND_SOCKET", None)
    requested = ["--gtk", "--appearance", "dark"]
    symbols = ["gtk_settings_get_default", "g_type_from_name", "g_value_init", "g_value_set_boolean",
               "g_value_get_boolean", "g_object_set_property", "g_object_get_property", "g_value_unset"]

    def run(flags, lib=full, fault="", evidence=args, **overrides):
        trace.write_text("")
        result = subprocess.run([sys.executable, "-IB", "-c", runner, BROWSER, *evidence, *flags],
                                env=dict(env, LD_LIBRARY_PATH=str(lib), EGM_TEST_GTK_FAULT=fault, **overrides),
                                input=b"\n", capture_output=True, timeout=TIMEOUT)
        events = trace.read_text().splitlines()
        calls = [e for e in events if not e.startswith(("load ", "lookup "))]
        return result, events, calls

    plain = libraries("no-dark")
    ordinary, lookups, calls = run(["--gtk"], plain)
    assert ordinary.returncode == 0 and not ordinary.stderr
    assert calls == ["wayland", "init", "window", "window", "window"]
    assert not any(line.split()[-1] in symbols for line in lookups)
    ok, events, calls = run(requested)
    assert ok.returncode == 0 and not ok.stderr and ok.stdout == ordinary.stdout
    setting = ["settings", "type", "value-init", "set-one", "write-property", "clear", "read-property",
               "get-boolean", "unset"]
    assert calls == ["wayland", "init", *setting, "window", "window", "window"]
    for symbol in symbols:
        library = "libgtk-3.so.0" if symbol.startswith("gtk_") else "libgobject-2.0.so.0"
        assert events.index(f"lookup {library} {symbol}") < events.index("init")

    for missing in ("SETTINGS", "GETTER"):
        broken = libraries("missing-" + missing, "-DTEST_APP_DARK", "-DOMIT_DARK_" + missing)
        result, _, calls = run(requested, broken)
        assert result.returncode == 3 and not result.stdout and not calls
    for fault, tail in (("init", []), ("null-settings", setting[:2]), ("wrong-type", setting[:2]),
                        ("value-init", setting[:3]), ("unchanged-getter", setting), ("false-getter", setting)):
        result, _, calls = run(requested, fault=fault)
        assert result.returncode == 3 and result.stderr and calls == ["wayland", "init", *tail]
    for flags, code, options in ((["--appearance", "dark"], 2, {}),
                                 (requested, 3, {"WAYLAND_DISPLAY": ""})):
        result, events, _ = run(flags, **options)
        assert result.returncode == code and not result.stdout and not events

    bad = shutil.copytree(args[0], work / "damaged-journal")
    (bad / "0001-evidence.json").write_bytes(b"{}")
    result, events, _ = run(requested, evidence=[bad, *args[1:]])
    assert result.returncode == 1 and not result.stdout and not events
    print("PASS: Dark export preflight, ordered GTK preference readback, reopen, and before-window refusals")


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
        verify_costs(journal, sp, current)
        if shutil.which("cc") and sys.platform == "linux" and os.uname().machine == "x86_64":
            verify_app_dark(work, args)
        native(work, args, after, journal, genesis)
    print("PASS: current pin, canonical cohort and missing-vs-zero evidence, GTK detail lifecycle from one captured read")


def verify_costs(journal, seal, head):
    """Exercise the public browser with a real attached teaching journal; no producer required."""
    with TemporaryDirectory() as name:
        work = Path(name)
        local = work / "journal"
        shutil.copytree(journal, local)
        args = ("--explain-costs", local, "--seal-sha256", seal, "--current-head-sha256")
        genesis = sha256((local / "0000-genesis.json").read_bytes()).hexdigest()
        attachment = local / "0001-evidence.json"
        saved = attachment.read_bytes()
        assert sha256(saved).hexdigest() == head
        doc = json.loads(saved)
        raw = base64.b64decode(doc["scorerReportBase64"], validate=True)
        scorer_pin = "90c3cc7678df7d30521a384fd55c60937c51df6881ee4db6215637559447282f"
        assert sha256(raw).hexdigest() == scorer_pin
        scorer = json.loads(raw, parse_float=Decimal)
        attempt_rows = json.loads(base64.b64decode(doc["ledgerBase64"]))["attempts"]
        env = dict(os.environ, PATH="", WAYLAND_DISPLAY="", WAYLAND_SOCKET="")
        plan = value(cli(BROWSER, *args, head, env=env))
        default = value(cli(BROWSER, *args[1:], head, env=env))
        assert plan["scorerReportSha256"] == scorer_pin
        for i, (row, old, scored) in enumerate(zip(plan["attempts"], default["attempts"], attempt_rows, strict=True), 1):
            assert dict(row, detail=old["detail"]) == old and row["detail"].endswith("\n\n" + old["detail"])
            explanation = row["detail"].removesuffix("\n\n" + old["detail"])
            attempt = scored["attempt"]
            assert attempt["ordinal"] == i and attempt["attemptId"] == row["attemptId"]
            if scored["result"] is None:
                assert "No recorded cost result." in explanation and "Booked cash movement" not in explanation
                continue
            assert scored["evaluationId"] in old["detail"] and attempt["versionSha256"] in old["detail"]
            assert scorer_pin in explanation
            recipe = attempt["proposal"]["recipe"]
            sections = explanation.split("\n\n")[1:]
            for section, session in zip(sections, scorer["sessions"], strict=True):
                arm = (session["outcome"] if recipe == "two-ready-bids-v1" else
                       next(c["outcome"] for c in session["controls"] if c["constantArm"] == recipe))
                assert section.splitlines()[0] == f'{session["split"]} / {session["id"]} · {arm["arm"]}'
                net = Decimal(0)
                for key, label, side, sign in (("entry", "Buy", "ask", -1), ("exit", "Sell", "bid", 1)):
                    leg = arm[key]
                    if leg is None:
                        assert f"{label} · quote line " not in section
                    else:
                        net += sign * leg["price"] - leg["fee"]
                        assert (f'{label} · quote line {leg["line"]} · {side} {leg["quotedPrice"]:.2f} · '
                                f'modeled fill {leg["price"]:.2f} · fee {leg["fee"]:.2f}') in section
                signed = f"{net:+.2f}" if net else "0.00"
                remaining = arm["remainingUnits"]
                assert net == arm["cashMovement"] and section.endswith(
                    f"Booked cash movement {signed} · units remaining {remaining} · closed result " +
                    ("Unavailable" if remaining else signed))
                if session["id"] == "eval-follow":
                    assert "Quoted bid minus entry ask +0.02 · modeled fill difference 0.00" in section
                    assert "Slippage included in fill prices 0.02 · fees paid 0.02" in section and net == Decimal("-0.02")
                if session["id"] == "eval-halt":
                    assert net == Decimal("-100.10") and remaining == 1 and "+0.06" not in section
                if session["id"] == "eval-expiry":
                    assert "No fills recorded." in section and net == 0 and remaining == 0

        # A distinct fee size makes charging zero, one or three fees observable.
        sys.path.insert(0, str(ROOT / "ops"))
        from paper_strategy_browser import explain_costs, session_cost_lines
        from strategy_lifecycle import read_current_for_browser
        captured = read_current_for_browser(local, seal, head, include_scorer=True)
        fixed = captured["attempts"][4]
        def refuses(entry, snapshot, message):
            try:
                explain_costs(entry, snapshot)
            except ValueError as error:
                assert message in str(error), error
            else:
                raise AssertionError(message)
        refuses(dict(fixed, evaluationId=captured["attempts"][0]["evaluationId"]), captured, "provenance")
        sessions = captured["costScorer"]["sessions"]
        swapped = dict(captured["costScorer"], sessions=list(reversed(sessions)))
        refuses(fixed, dict(captured, costScorer=swapped), "identity")
        # Same fixed arm and same exit line number; the other session's fill has a different price.
        wrong = deepcopy(captured)
        fixed_arms = [next(c["outcome"] for c in s["controls"] if c["constantArm"] == "fixedEntry")
                      for s in wrong["costScorer"]["sessions"]]
        fixed_arms[2]["exit"] = fixed_arms[3]["exit"]
        refuses(fixed, wrong, "disagree")
        toy = dict(arm="unit-control", entry=dict(line=1, quotedPrice=100, price=100, fee=Decimal("0.60")),
                   exit=dict(line=2, quotedPrice=101, price=101, fee=Decimal("0.60")))
        summary = dict(split="test", sessionId="one-unit", fills=2, feesPaid="1.20", slippagePaid="0.00",
                       cashMovement="-0.20", remainingUnits=0, resolvedNet="-0.20")
        assert session_cost_lines(summary, toy)[-1].endswith("closed result -0.20")

        for flag in ((), ("--gtk",)):
            fail(cli(BROWSER, *args, genesis, *flag, env=env), "Current journal head")
        # Remove a cost from the scorer and rebind the outer head. The fixed scorer pin still governs.
        damaged = json.loads(raw)
        del damaged["sessions"][-1]["outcome"]["feesPaid"]
        doc["scorerReportBase64"] = base64.b64encode(json.dumps(damaged).encode()).decode()
        attachment.write_bytes((json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode())
        rebound = sha256(attachment.read_bytes()).hexdigest()
        for flag in ((), ("--gtk",)):
            fail(cli(BROWSER, *args, rebound, *flag, env=env), "Fixed selector report mismatch")
        attachment.unlink()
        unattached = value(cli(BROWSER, *args, genesis, env=env))
        assert all("No recorded cost result." in row["detail"] for row in unattached["attempts"])
        attachment.write_bytes(saved)
        native(work, (*args, head), plan, local, genesis)
    print("PASS: attached fill legs, booked cash and fees, open vs zero, missing costs and stale heads")


def expected_card(e):
    owner = e['journalAttemptId'] or {'unmatched': 'No exact-version attempt',
                                      'ambiguous': 'Multiple exact-version attempts'}[e['ownerStatus']]
    return (f"Unresolved · {e['split']} / {e['sessionId']} · {e['remainingUnits']} units remaining\n"
            f"Receipt {e['receiptOrdinal']} · SHA-256 {e['receiptSha256']}\n"
            f"Cohort {e['cohortOrdinal']} ({e['cohortId']}) · seal SHA-256 {e['sealSha256']}\n"
            f"Receipt attempt {e['receiptAttemptOrdinal']} · ID {e['receiptAttemptId']}\n"
            f"Current journal attempt ID: {owner}\n"
            f"Version SHA-256: {e['versionSha256']} · session record {e['sessionOrdinal']}")


def moved_callbacks(command, env, paths):
    moved = []
    with subprocess.Popen(command, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        prefix = b""
        try:
            while b"\nREADY\n" not in prefix:
                assert select.select([proc.stdout], [], [], TIMEOUT)[0], "GTK double stalled at startup"
                part = os.read(proc.stdout.fileno(), 65536)
                assert part, proc.stderr.read()
                prefix += part
            assert b"WINDOW:EGM | Unresolved" not in prefix and b"WINDOW:EGM | Queue Notices" not in prefix
            for path in paths:
                moved.append((path.rename(path.with_name("moved-" + path.name)), path))
            out, err = proc.communicate(b"\n", timeout=TIMEOUT)
            assert proc.returncode == 0 and not err, (proc.returncode, err)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
            for new, old in reversed(moved):
                new.rename(old)
    return (prefix + out).decode()


def review_callbacks(command, plan, env, paths):
    transcript = moved_callbacks(command, dict(env, EGM_TEST_UNRESOLVED="1"), paths)
    assert transcript.endswith("CLOSED\n") and transcript.count("WINDOW:EGM | Unresolved Sessions | OFFLINE\n") == 2
    entries = plan["unresolvedSessions"]
    owned = [e for e in entries if e['journalAttemptId'] is not None]
    cards = [expected_card(e) for e in entries] or ["No unresolved scored sessions in the supplied receipts."]
    assert re.findall(r"CARD<\n(.*?)\n>CARD", transcript, re.S) == cards * 2
    assert transcript.count("BUTTON:Open owning Strategy Detail\n") == 2 * len(owned)
    rows = {row["attemptId"]: row for row in plan["attempts"]}
    regular = rows[plan["selectedAttemptId"]]["detail"]
    expected = [expected_card(e) + "\n\n" + rows[e["journalAttemptId"]]["detail"] for e in owned]
    assert re.findall(r"BODY<\n(.*?)\n>BODY", transcript, re.S) == [regular, *expected, *expected[-1:], regular]


def verify_parent_comparison(journal_args, packets, work, env, has_compiler):
    import hashlib
    from copy import deepcopy
    from paper_strategy_browser import parent_comparison, paired_splits
    import verify_paper_strategy_history as history

    # The queue already emitted real evidence for this exact teaching seal. Only an
    # explicit journal attachment makes its scores available to this projection.
    journal, _, seal, _, genesis = journal_args
    args = [*journal_args, *history.queue_args(packets), "--unresolved-sessions", "--compare-parent"]
    detached = value(cli(BROWSER, *args, env=env))["attempts"]
    assert detached[4]["parentComparison"]["status"] == "noAttachment" and detached[4]["queueHistory"]
    proof_dir = packets[0][0] / "results/01"
    ledger_bytes = (proof_dir / "evaluation-ledger.json").read_bytes()
    ledger = json.loads(ledger_bytes)
    digest = hashlib.sha256(ledger_bytes).hexdigest()
    current = value(cli(LIFECYCLE, "attach", journal, "compare-parent", seal, genesis, proof_dir, digest))["headSha256"]
    args[4] = current
    child_id = ledger["attempts"][4]["attempt"]["attemptId"]
    args += ["--attempt-id", child_id]
    inputs = [journal, *(p[0] for p in packets)]
    inventory = history.inventory(inputs)
    plan = value(cli(BROWSER, *args, env=env))
    rows = plan["attempts"]
    assert plan["selectedAttemptId"] == child_id
    comparison = rows[4]["parentComparison"]
    assert comparison["status"] == "compared" and comparison["ledgerSha256"] == digest
    assert comparison["scorerReportSha256"] == hashlib.sha256((proof_dir / "selector-report.json").read_bytes()).hexdigest()
    for role, index in (("child", 4), ("parent", 0)):
        source = ledger["attempts"][index]
        attempt = source["attempt"]
        assert comparison[role] == dict(attemptId=attempt["attemptId"], versionSha256=attempt["versionSha256"],
                                       recipe=attempt["proposal"]["recipe"], evaluationId=source["evaluationId"])
        assert all(v in rows[4]["detail"] for v in comparison[role].values())
    assert [s["split"] for s in comparison["splits"]] == ["dev", "eval"]
    dev, ev = comparison["splits"]
    assert (dev["paired"], dev["total"], dev["pairedSubtotal"], dev["completeDifference"]) == (2, 2, "0.00", "0.00")
    assert (ev["paired"], ev["total"], ev["pairedSubtotal"], ev["completeDifference"]) == (3, 4, "-0.08", None)
    assert (ev["pairedChildSubtotal"], ev["pairedParentSubtotal"]) == ("-0.10", "-0.02")
    # Literal oracle, in the frozen scorer's physical order, independent of production arithmetic.
    expected = [("dev-rise", "0.05", "0.05", "0.00", 0), ("dev-gap", "-0.17", "-0.17", "0.00", 0),
                ("eval-follow", "-0.02", "-0.02", "0.00", 0), ("eval-chop", "-0.08", "0.00", "-0.08", 0),
                ("eval-halt", None, None, None, 1), ("eval-expiry", "0.00", "0.00", "0.00", 0)]
    for s, (key, left, right, delta, units) in zip(dev["sessions"] + ev["sessions"], expected, strict=True):
        assert s == dict(sessionId=key, childArm="fixedEntry", parentArm="trailingBid",
                         childRemainingUnits=units, parentRemainingUnits=units, childMatchedNet=left,
                         parentMatchedNet=right, difference=delta)
        assert key in rows[4]["detail"]
    assert "3 of 4 sessions paired" in rows[4]["detail"] and "Complete difference: Unavailable" in rows[4]["detail"]
    for index, status in [(0, "root"), (1, "rejected"), (3, "rejected"), (5, "skipped"), (7, "rejected")]:
        comp = rows[index]["parentComparison"]
        assert comp["status"] == status and comp["splits"] == []
    assert rows[1]["parentComparison"]["reason"] == "duplicateRecipe"
    assert rows[7]["parentComparison"]["reason"] == "aliasAlreadySubmitted"

    # Impossible-on-wire cases exercise the joins separately from the authenticated reader.
    verified = value(cli(LIFECYCLE, "inspect", journal, seal, current))
    child, parent = verified["attempts"][4], verified["attempts"][0]
    def refuses(message, function, *arguments):
        try:
            function(*arguments)
        except ValueError as error:
            assert message in str(error), error
        else:
            raise AssertionError(message)
    refuses("earlier admitted", parent_comparison, child, [], verified)
    refuses("earlier admitted", parent_comparison, child, [parent, parent], verified)
    refuses("provenance", parent_comparison, child, [parent], dict(verified, scorerReportSha256="0" * 64))
    refuses("provenance", parent_comparison, child, [dict(parent, evaluationId=child["evaluationId"])], verified)
    for role in ("child", "parent"):
        c, p = (dict(child, result=None), parent) if role == "child" else (child, dict(parent, result=None))
        comp = parent_comparison(c, [p], verified)
        assert comp["status"] == "missingResult" and comp["role"] == role and not comp["splits"]
    left, right = child["result"], parent["result"]
    for change, reason in (("duplicate", "Duplicate"), ("missing", "identities"), ("wrongSplit", "identities"),
                           ("reversed", "order")):
        other = deepcopy(right)
        sessions = other["sessions"]
        if change == "duplicate":
            sessions.append(sessions[0])
        elif change == "missing":
            sessions.pop()
        elif change == "wrongSplit":
            sessions[0]["split"] = "eval"
        else:
            sessions.reverse()
        refuses(reason, paired_splits, left, other)
    missing = deepcopy(right)
    for s in missing["sessions"]:
        s["matchedNetMinusNoTrade"] = None
    for split in paired_splits(left, missing):
        assert split["paired"] == 0 and split["total"] > 0 and split["pairedSubtotal"] is split["completeDifference"] is None
        assert split["pairedChildSubtotal"] is split["pairedParentSubtotal"] is None
    # Keep a nonzero child out of its subtotal when only the parent observation is missing.
    partial = deepcopy(right)
    partial["sessions"][3]["matchedNetMinusNoTrade"] = None
    ev = paired_splits(left, partial)[1]
    assert (ev["paired"], ev["pairedChildSubtotal"], ev["pairedParentSubtotal"], ev["pairedSubtotal"]) == (2, "-0.02", "-0.02", "0.00")
    # Repeated session IDs across splits are distinct keys; exercise a positive signed result too.
    l, r = deepcopy(left), deepcopy(right)
    for result in [l, r]:
        result["sessions"][0]["sessionId"] = result["sessions"][2]["sessionId"]
    l["sessions"][0]["matchedNetMinusNoTrade"] = "0.15"
    assert paired_splits(l, r)[0]["sessions"][0]["difference"] == "0.10"

    for gtk_flag in ([], ["--gtk"]):
        fail(cli(BROWSER, *args[:4], genesis, *args[5:], *gtk_flag, env=env), "Current journal head")
        bad = list(args)
        bad[bad.index(packets[-1][2])] = "0" * 64
        fail(cli(BROWSER, *bad, *gtk_flag, env=env), "Queue receipt SHA-256 mismatch")
    damaged_journal = work / "damaged-comparison-journal"
    shutil.copytree(journal, damaged_journal)
    file = damaged_journal / "0001-evidence.json"
    original = file.read_bytes()
    file.write_bytes(original + b" ")
    for gtk_flag in ([], ["--gtk"]):
        fail(cli(BROWSER, damaged_journal, *args[1:], *gtk_flag, env=env), "Invalid committed attachment")

    if has_compiler:
        compare_callbacks(args, rows, inputs, env)
    assert history.inventory(inputs) == inventory
    print("PASS: recorded-parent comparison, six literal paired rows, two denominators, refusal controls and queue isolation")


def compare_callbacks(args, rows, inputs, env, *, attached=True):
    moved = []
    with subprocess.Popen([sys.executable, BROWSER, *args, "--gtk"], env=dict(env, EGM_TEST_COMPARE_PARENT="1"),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        prefix = b""
        try:
            while b"\nREADY\n" not in prefix:
                assert select.select([proc.stdout], [], [], TIMEOUT)[0], "Comparison GTK startup timed out"
                part = os.read(proc.stdout.fileno(), 65536)
                assert part, proc.stderr.read()
                prefix += part
            for path in inputs:
                moved.append((path.rename(path.with_name("moved-" + path.name)), path))
            out, err = proc.communicate(b"\n", timeout=TIMEOUT)
            assert proc.returncode == 0 and not err, err
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
            for new, old in reversed(moved):
                new.rename(old)
    transcript = (prefix + out).decode()
    assert transcript.endswith("CLOSED\n")
    assert transcript.count("WINDOW:EGM | Strategy Detail | OFFLINE") == 2
    bodies = re.findall(r"BODY<\n(.*?)\n>BODY", transcript, re.S)
    assert bodies == [rows[i]["detail"] for i in (4, 5, 1, 4, 7, 0)]
    child = "Sessions resolved on both sides: Dev 2/2 · Eval 3/4 (pinned roster)" if attached else "No evaluation ledger attached"
    assert re.findall(r"^BUTTON:(.+)$", transcript, re.M) == [
        "1. route | Root · no parent", "2. renamed | Rejected · duplicateRecipe",
        "3. unsupported | Rejected · unsupportedRecipe", "4. orphan | Rejected · parentNotAdmitted",
        f"5. fixed | {child}", "6. withdrawn | Child skipped as sealed", "7. extra | Rejected · admissionCap",
        "8. fixed | Rejected · aliasAlreadySubmitted", "9. late | Rejected · attemptBudget", "Review unresolved sessions"]
    assert rows[4]["attemptId"] != rows[7]["attemptId"]
    assert rows[4]["attemptId"] in bodies[3] and rows[7]["attemptId"] in bodies[4]
    print("PASS: parent comparison and legacy Detail bytes agree with headless selection after moving journal and four packets")


def retained_comparison_labels(inputs):
    sys.path.insert(0, str(ROOT / "tests"))
    import verify_paper_strategy_history as history
    sys.path.insert(0, str(ROOT / "ops"))
    from paper_strategy_gtk import attempt_button_label

    seal = "7861f9ba37e09ff435988944610fe15c996dafbee3862bc8411cef8db55e79a5"
    genesis = "c5a7fdcc10bc2d3f6b21268e7dca61bde36b43a69bf2e2d3d7a0e0c07fc0c65e"
    head = "717dd1a758a3cc30e2d2d036fbc5fb12689f5750a2f500a31b79aab57498ddf1"
    with TemporaryDirectory() as name:
        work = Path(name)
        env = history.gtk_environment(work)
        packets = []
        for case in ("success", "failure", "deferred", "mixed"):
            directory = shutil.copytree(inputs / case, work / case)
            if case == "failure":
                # File-only kits omit the empty results directory of the zero-result packet.
                (directory / "results").mkdir(exist_ok=True)
            packets.append((directory, history.sha((directory / "queue-input.json").read_bytes()),
                            history.sha((directory / "queue-receipt.json").read_bytes())))
        for state, pin in (("journal", genesis), ("attached", head)):
            journal = shutil.copytree(inputs / state, work / state)
            args = [journal, "--seal-sha256", seal, "--current-head-sha256", pin]
            args += [*history.queue_args(packets), "--unresolved-sessions", "--compare-parent"]
            rows = value(cli(BROWSER, *args, env=env))["attempts"]
            args.extend(["--attempt-id", rows[4]["attemptId"]])
            compare_callbacks(args, rows, [journal, *(p[0] for p in packets)], env, attached=state == "attached")

        # The retained scorer's frozen rows include a genuine zero; the open halt remains in the roster.
        split = rows[4]["parentComparison"]["splits"][1]
        assert [(s["sessionId"], s["childMatchedNet"], s["parentMatchedNet"]) for s in split["sessions"]] == [
            ("eval-follow", "-0.02", "-0.02"), ("eval-chop", "-0.08", "0.00"),
            ("eval-halt", None, None), ("eval-expiry", "0.00", "0.00")]
        varied = dict(rows[4], parentComparison=dict(status="compared", splits=[
            dict(split="dev", paired=0, total=2), dict(split="eval", paired=4, total=4)]))
        assert attempt_button_label(varied) == "5. fixed | Sessions resolved on both sides: Dev 0/2 · Eval 4/4 (pinned roster)"
        # These role-specific states do not occur on the attached teaching journal.
        for role in ("child", "parent"):
            for status, expected in (("missingResult", f"No recorded {role} result"),
                                     ("skipped", f"{role.title()} skipped as sealed")):
                row = dict(rows[4], parentComparison=dict(status=status, role=role))
                assert attempt_button_label(row) == "5. fixed | " + expected
        plain = [journal, "--seal-sha256", seal, "--current-head-sha256", head]
        native(work, plain, value(cli(BROWSER, *plain)), journal, genesis)
        print("PASS: captured comparison buttons, resolved denominators, unavailable reasons and ordinary labels")


def check_notice_window(command, expected, env, paths):
    count = len(expected)
    trace = moved_callbacks(command, dict(env, EGM_TEST_QUEUE_NOTICES=str(count)), paths)
    assert trace.endswith("CLOSED\n") and trace.count("WINDOW:EGM | Queue Notices | OFFLINE\n") == 2
    assert trace.count("NOTICE:Recorded outcomes from supplied historical receipts\n") == 2
    assert re.findall(r"^BUTTON:Queue notices \((\d+) unread\)$", trace, re.M) == [str(count)]
    assert re.findall(r"^COUNT:Queue notices \((\d+) unread\)$", trace, re.M) == [
        str(n) for n in reversed(range(count))]
    if not expected:
        assert trace.count("NOTICE:No reported failures or capacity deferrals.\n") == 2
        assert "BUTTON:Mark reviewed" not in trace
        return
    cards = re.findall(r"^SELECT:Notice (\d+) of (\d+) · (Unread|Reviewed)\n([^\n]+)\n([^\n]+)\n([^\n]+)$",
                       trace, re.M)
    # Open, previous at boundary, mark twice, next, reopen, then mark and advance to the end.
    second = (1, "Unread") if count > 1 else (0, "Reviewed")
    visits = [(0, "Unread"), (0, "Unread"), (0, "Reviewed"), (0, "Reviewed"), second, second]
    for i in range(1, count):
        visits.extend([(i, "Reviewed"), (i + 1, "Unread") if i + 1 < count else (i, "Reviewed")])
    visits.append((count - 1, "Reviewed"))
    visits.extend((i, "Reviewed") for i in reversed(range(count - 1)))
    assert len(cards) == len(visits)
    for card, (i, state) in zip(cards, visits, strict=True):
        e = expected[i]
        message = ("Evaluation failure reported by receipt · executionOrEvidenceFailure"
                   if e["outcome"] == "evaluationFailed" else "Evaluation deferred by queue capacity/backpressure")
        assert card == (str(i + 1), str(count), state, message,
                        f'Supplied receipt {e["receiptOrdinal"]} · SHA-256 {e["receiptSha256"]}',
                        f'Physical cohort {e["cohortOrdinal"]} ({e["cohortId"]}) · seal SHA-256 {e["sealSha256"]}')


def retained_queue_notices(inputs):
    sys.path.insert(0, str(ROOT / "tests"))
    import verify_paper_strategy_history as history
    sys.path.insert(0, str(ROOT / "ops"))
    import paper_strategy_browser as browser
    from unittest.mock import patch

    before = history.inventory([inputs])
    assert len(before) == 38
    seal = "7861f9ba37e09ff435988944610fe15c996dafbee3862bc8411cef8db55e79a5"
    head = "717dd1a758a3cc30e2d2d036fbc5fb12689f5750a2f500a31b79aab57498ddf1"
    packet_pins = [
        ("success", "64ad6aac11800d7af1ad32432ebb6661c8d5bc6d9eb2997c21f8fbab84bfe954"),
        ("failure", "608da0a4e5b2e95e31a91ae043c497f0d86573e412cc8584db85ab990fef7ebf"),
        ("deferred", "03d82f0a610cd1e6c46f5a30b1e8be3fe022d84e8fdbef81a7e201211d826db3"),
        ("mixed", "3875d851a232113ad85b22ac65b0a17d85b363c6a5949bd7c19f377c48a97c69"),
    ]
    expected = [dict(receiptOrdinal=r, receiptSha256=packet_pins[r - 1][1], cohortOrdinal=c,
                     cohortId="teaching", sealSha256=seal, outcome=status, recordedFailureReason=reason)
                for r, c, status, reason in [(2, 1, "evaluationFailed", "executionOrEvidenceFailure"),
                                              (3, 2, "deferredBackpressure", None)]]
    with TemporaryDirectory() as name:
        work = Path(name)
        env = history.gtk_environment(work)
        journal = shutil.copytree(inputs / "attached", work / "attached")
        args = [journal, "--seal-sha256", seal, "--current-head-sha256", head]
        packets = []
        for case, digest in packet_pins:
            directory = shutil.copytree(inputs / case, work / case)
            if case == "failure":
                (directory / "results").mkdir(exist_ok=True)  # Empty directory omitted by file-only transfers.
            raw = (directory / "queue-receipt.json").read_bytes()
            assert sha256(raw).hexdigest() == digest
            packets.append((directory, json.loads(raw)["plan"]["inputSha256"], digest))
        paths = [journal, *(p[0] for p in packets)]
        saved = history.inventory(paths)
        flags = history.queue_args(packets)
        with patch.object(browser, "capture_verified_run", wraps=browser.capture_verified_run) as captures:
            plan = browser.browser_plan(journal, seal, head, None, packets, review_unresolved=True, queue_notices=True)
            assert [call.args for call in captures.call_args_list] == packets
        legacy = value(cli(BROWSER, *args, *flags, "--unresolved-sessions"))
        assert plan == {**legacy, "queueNotices": expected} and "queueNotices" not in legacy
        reverse = value(cli(BROWSER, *args, "--queue-notices", *history.queue_args(packets[::-1])))
        assert reverse["queueNotices"] == [dict(e, receiptOrdinal=5 - e["receiptOrdinal"]) for e in expected[::-1]]
        # A genuine journal with no matching version must still see both teaching-cohort notices.
        foreign = work / "foreign"
        foreign_pin = "01df73cc675d0e251dd6b4deb726e8a591cb0d28d13b8615f071bf1284efe67c"
        genesis = value(cli(LIFECYCLE, "init", foreign, "open", inputs / "inputs/foreign", foreign_pin))
        other = value(cli(BROWSER, foreign, "--seal-sha256", foreign_pin, "--current-head-sha256",
                          genesis["headSha256"], *flags, "--queue-notices"))
        assert other["queueNotices"] == expected
        for row in other["attempts"]:
            assert all(o["sealSha256"] != seal for run in row["queueHistory"] for o in run["occurrences"])
        cmd = [sys.executable, BROWSER, *args, "--queue-notices", "--gtk"]
        check_notice_window(cmd + flags, expected, env, paths)
        check_notice_window(cmd + flags, expected, env, paths)  # Fresh process starts unread.
        check_notice_window(cmd + history.queue_args(packets[1:2]), [dict(expected[0], receiptOrdinal=1)], env, paths)
        check_notice_window(cmd + history.queue_args(packets[:1]), [], env, paths)
        assert history.inventory(paths) == saved

        # UI capacity exercise only. These 96 entries are not producer receipts.
        many = [dict(expected[0], receiptOrdinal=r, receiptSha256=f"{r:064x}", cohortOrdinal=c)
                for r in range(1, 5) for c in range(1, 25)]
        view = work / "capacity.json"
        view.write_text(json.dumps(dict(legacy, queueNotices=many)))
        code = ("import json,sys; sys.path.insert(0,sys.argv[1]); from paper_strategy_gtk import display; "
                "sys.exit(display(json.load(open(sys.argv[2]))))")
        check_notice_window([sys.executable, "-IB", "-c", code, ROOT / "ops", view], many, env, [])
        # Mutate only the private fourth packet after all successful captures.
        (packets[3][0] / "results/01/evaluation-ledger.json").write_bytes(b"{}")
        for mode in ([], ["--gtk"]):
            for runs, message in (([], "requires at least one"), (packets[:1] * 2, "Repeated queue receipt"),
                                  (packets, "External ledger digest mismatch")):
                fail(cli(BROWSER, *args, "--queue-notices", *mode, *history.queue_args(runs), env=env), message)
    assert before == history.inventory([inputs])
    print("PASS: four verified packets, two receipt-level notices, unmatched journal, moved-input review, "
          "empty and fresh-process states, atomic refusals and 96-entry presentation boundary")


def verify_unresolved(release, work):
    # Reuse the real sealed four-packet producer used by the queue-history verifier.
    sys.path.insert(0, str(ROOT / "tests"))
    import verify_paper_strategy_history as history
    host = Path(shutil.which("dotnet")).resolve(strict=True)
    teaching_args, packets = history.prepare(work, release, host)
    # A different batch ID gives the same versions distinct current journal attempt IDs.
    proposal = history.json_file(FIXTURE)
    proposal["batchId"] = "journal-only"
    source, seal, journal = work / "alternate.json", work / "alternate-seal", work / "alternate-journal"
    source.write_text(json.dumps(proposal))
    pin = value(cli(BATCH, "seal", source, "frozen", release, seal))["sealSha256"]
    head = value(cli(LIFECYCLE, "init", journal, "review", seal, pin))["headSha256"]
    args = [journal, "--seal-sha256", pin, "--current-head-sha256", head]
    has_compiler = shutil.which("cc") is not None
    env = history.gtk_environment(work) if has_compiler else dict(os.environ, PATH="")

    def command(selected):
        return [*args, *history.queue_args(selected), "--unresolved-sessions"]

    paths = [journal, *(p[0] for p in packets)]
    before = history.inventory(paths)
    plan = value(cli(BROWSER, *command(packets), env=env))
    legacy = value(cli(BROWSER, *args, *history.queue_args(packets), env=env))
    assert plan == {**legacy, "unresolvedSessions": plan["unresolvedSessions"]} and "unresolvedSessions" not in legacy
    rows, entries = plan["attempts"], plan["unresolvedSessions"]
    # These are physical positions in independent captured seal and ledger files.
    positions = [(1, 1, 1, 5, 0), (1, 1, 5, 5, 4), (3, 1, 1, 5, None), (4, 1, 1, 5, None)]
    assert len(entries) == len(positions)
    for e, (r, c, a, s, owner) in zip(entries, positions, strict=True):
        directory, _, digest = packets[r - 1]
        cohort = history.json_file(directory / "queue-receipt.json")["plan"]["cohorts"][c - 1]
        attempt = history.json_file(directory / f"captured-seals/{c:02d}.json")["attempts"][a - 1]
        scored = history.json_file(directory / f"results/{c:02d}/evaluation-ledger.json")["attempts"][a - 1]["result"]
        assert any(x["matchedNetMinusNoTrade"] == "0.00" for x in scored["sessions"])
        session = scored["sessions"][s - 1]
        assert session["matchedNetMinusNoTrade"] is None and session["sessionId"] == "eval-halt"
        current = None if owner is None else rows[owner]["attemptId"]
        assert current != attempt["attemptId"]
        assert e == dict(receiptOrdinal=r, receiptSha256=digest, cohortOrdinal=c, cohortId=cohort["id"],
                         sealSha256=cohort["sealSha256"], receiptAttemptOrdinal=a, receiptAttemptId=attempt["attemptId"],
                         versionSha256=attempt["versionSha256"], journalAttemptId=current,
                         ownerStatus="unmatched" if owner is None else "unique", sessionOrdinal=s,
                         split=session["split"], sessionId=session["sessionId"], remainingUnits=session["remainingUnits"])
    outcomes = [[x["status"] for x in history.json_file(p[0] / "queue-receipt.json")["outcomes"]]
                for p in packets]
    assert outcomes == [["evaluated", "duplicateSeal"], ["evaluationFailed", "duplicateSeal"],
                        ["evaluated", "deferredBackpressure"], ["evaluated", "noEvaluationScheduled"]]
    notices = value(cli(BROWSER, *command(packets), "--queue-notices", env=env)).pop("queueNotices")
    assert [(n["receiptOrdinal"], n["receiptSha256"], n["cohortOrdinal"], n["cohortId"], n["outcome"])
            for n in notices] == [(2, packets[1][2], 1, "teaching", "evaluationFailed"),
                                  (3, packets[2][2], 2, "teaching", "deferredBackpressure")]
    foreign = history.json_file(packets[2][0] / "captured-seals/01.json")["attempts"][0]
    assert foreign["proposal"]["alias"] == "fixed" and "fixed |" in rows[4]["title"]
    assert rows[1]["versionSha256"] is None and entries[0]["versionSha256"] in rows[1]["detail"]
    reversed_view = value(cli(BROWSER, *command(packets[::-1]), env=env))["unresolvedSessions"]
    assert reversed_view == [dict(e, receiptOrdinal=5 - r) for r in (4, 3, 2, 1) for e in entries if e["receiptOrdinal"] == r]
    fourth = work / "damaged-fourth"
    shutil.copytree(packets[-1][0], fourth)
    ledger = fourth / "results/01/evaluation-ledger.json"
    ledger.write_bytes(ledger.read_bytes() + b" ")
    for flag in ([], ["--gtk"]):
        fail(cli(BROWSER, *command([]), *flag, env=env), "at least one queue receipt")
        bad = packets[:-1] + [(packets[-1][0], packets[-1][1], "0" * 64)]
        fail(cli(BROWSER, *command(bad), *flag, env=env), "Queue receipt SHA-256 mismatch")
        damaged = packets[:-1] + [(fourth, *packets[-1][1:])]
        fail(cli(BROWSER, *command(damaged), *flag, env=env), "External ledger digest mismatch")
        for key in ("fixed", entries[0]["receiptAttemptId"]):
            fail(cli(BROWSER, *command(packets), "--attempt-id", key, *flag, env=env), "full attempt ID")

    def gtk(selected, expected):
        review_callbacks([sys.executable, BROWSER, *command(selected), "--gtk"], expected, env,
                         [journal, *(p[0] for p in selected)])

    only_failure = packets[1:2]
    empty = value(cli(BROWSER, *command(only_failure), env=env))
    assert empty["unresolvedSessions"] == []
    # Ambiguous exact ownership cannot be produced by a valid sealed journal. Exercise the defensive
    # projection with two owner rows, and an unrelated version bearing the foreign receipt attempt ID.
    sys.path.insert(0, str(ROOT / "ops"))
    from paper_strategy_browser import add_queue_history
    uncertain = value(cli(BROWSER, *args, env=env))["attempts"]
    uncertain[1]["versionSha256"] = entries[0]["versionSha256"]
    uncertain[7]["attemptId"] = entries[-1]["receiptAttemptId"]
    pending = []
    add_queue_history(uncertain, packets, pending)
    assert [e["ownerStatus"] for e in pending] == ["ambiguous", "unique", "unmatched", "unmatched"]
    assert [e["journalAttemptId"] for e in pending] == [None, rows[4]["attemptId"], None, None]
    defensive = dict(plan, attempts=uncertain, unresolvedSessions=pending)
    captured = work / "defensive.json"
    captured.write_text(json.dumps(defensive))
    runner = ("import json,sys; sys.path.insert(0,sys.argv[1]); from paper_strategy_gtk import display; "
              "sys.exit(display(json.load(open(sys.argv[2]))))")
    if has_compiler:
        gtk(packets, plan)
        gtk(only_failure, empty)
        review_callbacks([sys.executable, "-IB", "-c", runner, ROOT / "ops", captured], defensive, env, paths)
        print("PASS: populated, empty and ambiguous GTK views, Detail selection and reopen after moving inputs")
    else:
        print("SKIP: unresolved-session GTK ABI scenarios require a C compiler.")
    assert history.inventory(paths) == before
    verify_parent_comparison(teaching_args, packets, work, env, has_compiler)
    print("PASS: four pinned receipts, four ordered unresolved occurrences, two unique current owners, "
          "alias and ambiguity refusal, atomic rejection of damaged fourth receipt")


def verify_switch_lock_errors(journal):
    import errno
    from unittest.mock import patch
    sys.path.insert(0, str(ROOT / "ops"))
    import strategy_lifecycle as lifecycle

    for number in (errno.EAGAIN, errno.EACCES, errno.EIO):
        with patch.object(fcntl, "flock", side_effect=OSError(number, "injected lock error")) as syscall:
            try:
                with lifecycle.lock(journal, shared=True, read_only=True, try_shared=True):
                    raise AssertionError("failed lock admitted capture")
            except lifecycle.JournalBusy:
                assert number == errno.EAGAIN
            except OSError as error:
                assert number != errno.EAGAIN and error.errno == number
            syscall.assert_called_once()
            fd, operation = syscall.call_args.args
            assert operation == fcntl.LOCK_SH | fcntl.LOCK_NB
            try:
                os.fstat(fd)
            except OSError as error:
                assert error.errno == errno.EBADF
            else:
                raise AssertionError("failed capture leaked its lock fd")


def switch_review_callbacks(root, a, pin_a, b, pin_b, direct, packets, a_plan, b_plan):
    import time
    work = root.parent
    abi = work / "switch-abi"
    abi.mkdir()
    so = abi / "libgtk-3.so.0"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-DTEST_APP_DARK", "-fPIC",
                    "-shared", "-o", so, ROOT / "tests/fake_strategy_browser_gtk.c"], check=True, timeout=TIMEOUT)
    for lib in ("libgdk-3.so.0", "libgobject-2.0.so.0"):
        (abi / lib).symlink_to(so.name)
    trace = work / "switch.trace"
    env = dict(os.environ, LD_LIBRARY_PATH=str(abi), WAYLAND_DISPLAY="fake-wayland", XDG_RUNTIME_DIR=str(work),
               EGM_TEST_SWITCH="1", EGM_TEST_GTK_TRACE=str(trace), PATH="")
    env.pop("WAYLAND_SOCKET", None)
    initial = ["--open-review", a, "--review-sha256", pin_a]
    verify_switch_lock_errors(root / "journal")
    # Observe the original read-only blocking syscall for direct and initial saved captures.
    assert locked_read(root / "attached", direct) == cli(BROWSER, *direct).stdout
    assert locked_read(root / "attached", initial) == cli(BROWSER, *initial).stdout
    command = [sys.executable, "-B", BROWSER, *initial, "--gtk", "--appearance", "dark", "--queue-notices"]
    rows_a, rows_b = a_plan["attempts"], b_plan["attempts"]
    with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as proc:
        def receive():
            data = b""
            until = time.monotonic() + TIMEOUT
            while not data.endswith(b"AWAIT\n"):
                assert select.select([proc.stdout], [], [], max(0, until - time.monotonic()))[0], "switch GTK stalled"
                part = os.read(proc.stdout.fileno(), 65536)
                assert part, proc.stderr.read()
                data += part
            return data[:-6].decode()

        def step(line):
            proc.stdin.write((line + "\n").encode())
            proc.stdin.flush()
            return receive()

        def click(label):
            return step("click " + label)

        def body(text, row):
            assert re.findall(r"^BODY<\n(.*?)\n>BODY$", text, re.M | re.S) == [row["detail"]]

        def draft(name, pin):
            step("name " + name)
            step("pin " + pin)

        opener = "Open another saved review..."
        invalid = "SELECT:Could not verify this saved review. Check the filename, digest and inputs.\n"
        try:
            initial_text = receive()
            body(initial_text, rows_a[0])
            body(click(rows_a[4]["title"]), rows_a[4])
            click("Queue notices (2 unread)")
            assert "COUNT:Queue notices (1 unread)" in click("Mark reviewed")
            assert "WINDOW:EGM | Open saved review | OFFLINE" in click(opener)
            assert click(opener) == ""  # Present the existing prompt.
            draft(b.name, pin_b)
            click("Cancel")
            click(opener)
            assert click("Open review") == invalid  # A fresh prompt starts empty.
            for name, pin in ((a.name, pin_b), (b.name, pin_a), ("../" + b.name, pin_b),
                              ("missing.json", pin_b), (b.name, "g" * 64), (b.name, pin_b + "0")):
                draft(name, pin)
                assert click("Open review") == invalid

            # Correct descriptor digest but a genuinely advanced genesis journal.
            attachment = root / "journal/0001-evidence.json"
            shutil.copy2(root / "attached" / attachment.name, attachment)
            try:
                draft(b.name, pin_b)
                assert click("Open review") == invalid
            finally:
                attachment.unlink()
            ledger = packets[-1][0] / "results/01/evaluation-ledger.json"
            moved = ledger.rename(work / "saved-ledger")
            try:
                ledger.write_bytes(b"{}")
                draft(a.name, pin_a)
                assert click("Open review") == invalid
            finally:
                moved.replace(ledger)
            draft(b.name, pin_b)
            with (root / "journal/.writer.lock").open("rb") as writer:
                fcntl.flock(writer, fcntl.LOCK_EX)
                start = time.monotonic()
                assert click("Open review") == "SELECT:This review's journal is busy. Try again.\n"
                busy_ms = (time.monotonic() - start) * 1000
                # Same A windows and unread state; none was closed or rebuilt by any refusal.
                assert click("Queue notices (1 unread)") == ""
                assert "Notice 2 of 2" in click("Next notice")
                selected = click(rows_a[7]["title"])
                body(selected, rows_a[7])
                assert "WINDOW:" not in selected
                step("keep " + rows_a[7]["title"])

            # Same prompt and unchanged draft after releasing B's writer.
            start = time.monotonic()
            success = click("Open review")
            switch_ms = (time.monotonic() - start) * 1000
            body(success, rows_b[0])
            assert "BUTTON:Queue notices" not in success and "BUTTON:" + opener in success
            assert step("stale") == ""  # A's saved clicked trampoline/token cannot select in B.
            old = root.rename(work / "moved-during-b")
            try:
                step("close detail")
                body(click(rows_b[4]["title"]), rows_b[4])
            finally:
                old.rename(root)
            click(opener)
            draft(a.name, pin_a)
            again = click("Open review")
            body(again, rows_a[0])
            assert "BUTTON:Queue notices (2 unread)" in again
            assert "Notice 1 of 2 · Unread" in click("Queue notices (2 unread)")
            click(opener)  # Closing main must also dispose the open draft and all A children.
            tail, err = proc.communicate(b"close main\n", timeout=TIMEOUT)
            assert tail == b"CLOSED\n" and not err and proc.returncode == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    calls = trace.read_text().splitlines()
    assert all(calls.count(event) == 1 for event in ("init", "write-property", "read-property", "unset"))
    print(f"PASS: saved GTK A/B/A, busy reply {busy_ms:.1f} ms, retry {switch_ms:.1f} ms, stale signals, "
          "moved inputs, one Dark initialization and blocking compatibility")


def retained_saved_review(inputs, *, switching=False):
    sys.path.insert(0, str(ROOT / "tests"))
    import verify_paper_strategy_history as history

    before = history.inventory([inputs])
    digest = sha256()
    for filename in sorted(before):
        path = Path(filename)
        digest.update(path.relative_to(inputs).as_posix().encode() + b"\0" + sha256(path.read_bytes()).digest())
    assert len(before) == 38 and digest.hexdigest() == "37aa6698bad9b57868e0f70a534ecb3ac5c19d70305194ed7a07fe40d9f0c5f3"
    seal = "7861f9ba37e09ff435988944610fe15c996dafbee3862bc8411cef8db55e79a5"
    head = "717dd1a758a3cc30e2d2d036fbc5fb12689f5750a2f500a31b79aab57498ddf1"
    genesis = "c5a7fdcc10bc2d3f6b21268e7dca61bde36b43a69bf2e2d3d7a0e0c07fc0c65e"

    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        env = history.gtk_environment(work)
        root = shutil.copytree(inputs, work / "review")
        (root / "failure/results").mkdir(exist_ok=True)  # File-only kit omits empty directories.
        source_names = ["attached", "journal", "success", "failure", "deferred", "mixed"]
        sources_before = history.inventory([root / n for n in source_names])
        direct = [root / "attached", "--seal-sha256", seal, "--current-head-sha256", head]
        packets = []
        expected_runs = []
        for name in source_names[2:]:
            raw = (root / name / "queue-receipt.json").read_bytes()
            manifest_pin = json.loads(raw)["plan"]["inputSha256"]
            receipt_pin = sha256(raw).hexdigest()
            packets.append((root / name, manifest_pin, receipt_pin))
            expected_runs.append(dict(directory=name, manifestSha256=manifest_pin, receiptSha256=receipt_pin))
        flags = history.queue_args(packets)
        display = ["--queue-notices", "--compare-parent", "--explain-costs", "--unresolved-sessions"]
        # Captured from the unmodified 35fd7b98 CLI using the identical retained source bytes.
        for opts, parent_sha in [
            ([], "721a0457dac9ef2d72778c213a855a5f11c0d6106734eca95954624db630ee30"),
            (flags, "ab862337b9c7cd0a55ba34df0f8364cb0662388d2e5bf212b3631473317a81fd"),
            (flags + display, "83b03c1fd92e41a2fd3d29d6baa308144ad8222fc788638825c0b5985b438a86"),
        ]:
            direct_result = cli(BROWSER, *direct, *opts)
            assert direct_result.returncode == 0 and not direct_result.stderr
            assert sha256(direct_result.stdout).hexdigest() == parent_sha

        a = root / "review.json"
        result = cli(BROWSER, *direct, *flags, "--save-review", a)
        raw_a = a.read_bytes()
        pin_a = sha256(raw_a).hexdigest()
        assert (result.returncode, result.stderr, result.stdout) == (0, b"", pin_a.encode() + b"\n")
        assert a.stat().st_mode & 0o777 == 0o600
        manifest = json.loads(raw_a)
        assert manifest == dict(schemaVersion=1, kind="syntheticPaperStrategyReview",
                                journal=dict(directory="attached", sealSha256=seal, headSha256=head),
                                queueRuns=expected_runs)
        def reopen(pin, *opts):
            return cli(BROWSER, "--open-review", a, "--review-sha256", pin, *opts, env=env)

        def parity(pin, expected, *opts):
            run = reopen(pin, *opts)
            assert (run.returncode, run.stderr, run.stdout) == (0, b"", expected)

        parity(pin_a, direct_result.stdout, *display)
        abbreviated = cli(BROWSER, direct[0], "--s", *direct[2:], *flags, *display)
        assert (abbreviated.returncode, abbreviated.stderr, abbreviated.stdout) == (0, b"", direct_result.stdout)
        omitted = cli(BROWSER, "--open-review", a, "--gtk", env=env)
        assert omitted.returncode == 2 and not omitted.stdout and b"--review-sha256" in omitted.stderr
        refused_target = root / "refused.json"
        for option in ("--gtk", "--queue-notices"):
            refused = cli(BROWSER, *direct, *flags, "--save-review", refused_target, option, env=env)
            assert refused.returncode == 2 and not refused.stdout and not refused_target.exists()
        occupied = cli(BROWSER, *direct, *flags, "--save-review", a)
        fail(occupied, "File exists")
        assert a.read_bytes() == raw_a
        race = root / "racing.json"
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool:
            writers = [pool.submit(cli, BROWSER, *direct, *flags, "--save-review", race) for _ in range(2)]
            winner, loser = sorted((w.result() for w in writers), key=lambda run: run.returncode)
        assert (winner.returncode, winner.stderr, winner.stdout) == (0, b"", result.stdout)
        fail(loser, "File exists")
        assert race.read_bytes() == raw_a and not list(root.glob(".paper-review-*"))
        b = root / "genesis.json"
        other = [root / "journal", "--seal-sha256", seal, "--current-head-sha256", genesis]
        result = cli(BROWSER, *other, "--save-review", b)
        raw_b = b.read_bytes()
        pin_b = sha256(raw_b).hexdigest()
        assert pin_b != pin_a and (result.returncode, result.stderr, result.stdout) == (0, b"", pin_b.encode() + b"\n")
        baseline_b = cli(BROWSER, *other)
        assert baseline_b.returncode == 0 and not baseline_b.stderr
        if switching:
            switch_review_callbacks(root, a, pin_a, b, pin_b, direct, packets,
                                    value(cli(BROWSER, *direct, *flags, "--queue-notices")), json.loads(baseline_b.stdout))
        a.write_bytes(raw_b)
        fail(reopen(pin_a, "--gtk"), "Review SHA-256 mismatch")
        parity(pin_b, baseline_b.stdout)
        # A real successor record makes the saved genesis head stale.
        evidence = root / "journal/0001-evidence.json"
        shutil.copy2(root / "attached/0001-evidence.json", evidence)
        fail(reopen(pin_b, "--gtk"), "Current journal head")
        evidence.unlink()
        a.write_bytes(raw_a)
        for extra in ([root / "attached"], ["--seal-sha256", seal], ["--current-head-sha256", head],
                      flags[:4], ["--save-review", b]):
            conflict = reopen(pin_a, *extra, "--gtk")
            assert conflict.returncode == 2 and not conflict.stdout and b"error:" in conflict.stderr
        for edit, message in [
            ({"kind": "command"}, "Unsupported saved review"),
            ({"schemaVersion": True}, "Unsupported saved review"),
            ({"command": "ignored"}, "Unexpected fields"),
            ({"journal": {**manifest["journal"], "directory": "../attached"}}, "Invalid saved sibling name"),
            ({"journal": {**manifest["journal"], "directory": str(root / "attached")}}, "Invalid saved sibling name"),
            ({"journal": {**manifest["journal"], "directory": "a" * 129}}, "Invalid saved sibling name"),
            ({"queueRuns": expected_runs * 2}, "at most four"),
            ({"queueRuns": expected_runs[:1] * 2}, "distinct directories"),
            ({"queueRuns": [{**expected_runs[0], "directory": "attached"}]}, "distinct directories"),
            ({"queueRuns": [expected_runs[0], {**expected_runs[1], "receiptSha256": packets[0][2]}]},
             "Repeated queue receipt"),
            ({"queueRuns": [{**expected_runs[0], "directory": "failure"}]}, "mismatch"),
        ]:
            altered = json.dumps({**manifest, **edit}).encode()
            a.write_bytes(altered)
            fail(reopen(sha256(altered).hexdigest(), "--gtk"), message)
        for raw, reason in ((b'{"kind":"x",' + raw_a[1:], "Duplicate JSON field"),
                            (raw_a + b" " * 8192, "over its byte limit")):
            a.write_bytes(raw)
            fail(reopen(sha256(raw).hexdigest(), "--gtk"), reason)
        a.unlink()
        a.symlink_to(b)
        fail(reopen(pin_b, "--gtk"), "symbolic links")
        refused = cli(BROWSER, *direct, "--save-review", a)
        fail(refused, "File exists")
        assert a.is_symlink() and b.read_bytes() == raw_b
        a.unlink()
        a.write_bytes(raw_a)
        link = root / "alias"
        link.symlink_to("success", target_is_directory=True)
        linked = {**manifest, "queueRuns": [{**expected_runs[0], "directory": "alias"}]}
        a.write_text(json.dumps(linked))
        fail(reopen(sha256(a.read_bytes()).hexdigest(), "--gtk"), "directory")
        a.write_bytes(raw_a)
        link.unlink()
        nofile = work / "outside.json"
        fail(cli(BROWSER, *direct, "--save-review", nofile), "siblings")
        assert not nofile.exists()
        assert history.inventory([root / n for n in source_names]) == sources_before

        # Move everything as a unit, then remove even that location during actual GTK callbacks.
        root = root.rename(work / "relocated")
        a = root / a.name
        parity(pin_a, direct_result.stdout, *display)
        expected = json.loads(direct_result.stdout)["queueNotices"]
        assert [(n["receiptOrdinal"], n["cohortOrdinal"]) for n in expected] == [(2, 1), (3, 2)]
        check_notice_window([sys.executable, BROWSER, "--open-review", a, "--review-sha256", pin_a,
                             "--queue-notices", "--gtk"], expected, env, [root])

        ledger = root / "mixed/results/01/evaluation-ledger.json"
        ledger.write_bytes(b"{}")
        fail(reopen(pin_a, "--gtk"), "External ledger digest mismatch")
        bad = root / "bad.json"
        new_packets = [(root / path.name, m, r) for path, m, r in packets]
        inventory = set(root.iterdir())
        fail(cli(BROWSER, root / "attached", *direct[1:], *history.queue_args(new_packets), "--save-review", bad),
             "External ledger digest mismatch")
        assert not bad.exists() and set(root.iterdir()) == inventory
    assert history.inventory([inputs]) == before
    print("PASS: pinned save/reopen, A/B substitution, direct/relocated byte parity, captured GTK callbacks, "
          "create-only save and malformed or stale input refusals")


if __name__ == "__main__":
    if sys.argv[1:2] in (["--retained-saved-review"], ["--retained-review-switch"]):
        _, _, directory = sys.argv
        retained_saved_review(Path(directory).resolve(strict=True), switching=sys.argv[1] == "--retained-review-switch")
        sys.exit(0)
    if sys.argv[1:2] == ["--retained-queue-notices"]:
        _, _, directory = sys.argv
        retained_queue_notices(Path(directory).resolve(strict=True))
        sys.exit(0)
    if sys.argv[1:2] == ["--retained-dark"]:
        _, _, directory = sys.argv
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            journal = shutil.copytree(Path(directory) / "attached", work / "journal")
            verify_app_dark(work, [journal, "--seal-sha256",
                                   "7861f9ba37e09ff435988944610fe15c996dafbee3862bc8411cef8db55e79a5",
                                   "--current-head-sha256",
                                   "717dd1a758a3cc30e2d2d036fbc5fb12689f5750a2f500a31b79aab57498ddf1"])
        sys.exit(0)
    if sys.argv[1:2] == ["--retained-comparison-labels"]:
        _, _, inputs = sys.argv
        retained_comparison_labels(Path(inputs).resolve(strict=True))
        sys.exit(0)
    if sys.argv[1:2] == ["--retained-costs"]:
        _, _, path, seal, head = sys.argv
        assert shutil.which("cc"), "Retained GTK acceptance requires a C compiler"
        verify_costs(Path(path).resolve(strict=True), seal, head)
        sys.exit(0)
    release = Path(sys.argv[1]).resolve(strict=True).parent
    verify(release)
    with TemporaryDirectory() as name:
        verify_unresolved(release, Path(name))
