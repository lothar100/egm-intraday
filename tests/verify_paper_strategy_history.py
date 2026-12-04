"""Compare the real queue and browser CLIs and the GTK ABI double against pinned receipts."""
import hashlib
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
OPS = ROOT / "ops"
BROWSER = OPS / "paper_strategy_browser.py"
QUEUE = OPS / "paper_evaluation_queue.py"
TEACHING = ROOT / "fixtures/synthetic-strategy-batch-v1.json"
TIMEOUT = 30


def sha(data):
    return hashlib.sha256(data).hexdigest()


def invoke(script, *args, env=None):
    return subprocess.run([sys.executable, "-B", script, *args], capture_output=True, env=env, timeout=TIMEOUT)


def good(script, *args, env=None):
    p = invoke(script, *args, env=env)
    assert p.returncode == 0 and not p.stderr, (script.name, p.returncode, p.stderr)
    return p.stdout


def json_file(p):
    return json.loads(p.read_bytes())


def queue_args(packets):
    return [token for packet in packets for token in ("--queue-run", *packet)]


def inventory(roots):
    return {str(p): (p.stat().st_mode, p.stat().st_mtime_ns, sha(p.read_bytes()))
            for root in roots for p in root.rglob("*") if p.is_file()}


def prepare(work, release, host):
    inputs = work / "inputs"
    inputs.mkdir()

    def seal(name, source):
        dest = inputs / name
        pin = json.loads(good(OPS / "strategy_batch.py", "seal", source, "frozen", release, dest))["sealSha256"]
        return dict(id=name, sealFile=name + "/batch-seal.json", sealSha256=pin)

    teaching = seal("teaching", TEACHING)
    proposal = json_file(TEACHING)
    proposal["proposals"] = [dict(proposal["proposals"][0], alias="another-label", disposition="skip")]
    source = work / "proposals.json"
    source.write_text(json.dumps(proposal))
    skipped = seal("skip", source)
    proposal["proposals"][0].update(alias="fixed", disposition="evaluate", hypothesis="Different version.")
    source.write_text(json.dumps(proposal))
    foreign = seal("foreign", source)

    journal = work / "journal"
    seal_pin = teaching["sealSha256"]
    genesis = json.loads(good(OPS / "strategy_lifecycle.py", "init", journal, "open", inputs / "teaching", seal_pin))
    args = [journal, "--seal-sha256", seal_pin, "--current-head-sha256", genesis["headSha256"]]

    def packet(name, rows, executable, waiting):
        manifest = inputs / (name + ".json")
        manifest.write_text(json.dumps(dict(schemaVersion=1, maxParallelCohorts=1, maxReservedVersions=2,
                                            maxWaitingCohorts=waiting, cohorts=rows)))
        pin = sha(manifest.read_bytes())
        dest = work / name
        receipt = json.loads(good(QUEUE, "run", inputs, manifest.name, pin, release, executable, dest))
        return (dest, pin, receipt["receiptSha256"])

    order = [teaching, dict(teaching, id="repeated")]
    success = packet("success", order, host, 0)
    failure = packet("failure", order, Path(shutil.which("false")).resolve(strict=True), 0)
    deferred = packet("deferred", [foreign, teaching], host, 0)
    mixed = packet("mixed", [foreign, skipped], host, 1)
    return args, [success, failure, deferred, mixed]


def gtk_environment(work):
    lib = work / "abi"
    lib.mkdir()
    so = lib / "libgtk-3.so.0"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-fPIC", "-shared", "-o", so,
                    ROOT / "tests/fake_strategy_browser_gtk.c"], check=True, timeout=TIMEOUT)
    for other in ("libgdk-3.so.0", "libgobject-2.0.so.0"):
        (lib / other).symlink_to(so.name)
    env = dict(os.environ, LD_LIBRARY_PATH=str(lib), WAYLAND_DISPLAY="fake-wayland", XDG_RUNTIME_DIR=str(work),
               PATH="", PYTHONDONTWRITEBYTECODE="1")
    env.pop("WAYLAND_SOCKET", None)
    return env


def gtk_selection(work, args, packets, rows, env):
    # Inputs disappear after verification, before the double selects three more rows and reopens Detail.
    cmd = [sys.executable, "-B", BROWSER, *args, *queue_args(packets), "--gtk"]
    with subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        start = b""
        try:
            while b"\nREADY\n" not in start:
                assert select.select([proc.stdout], [], [], TIMEOUT)[0], "GTK double did not reach event loop"
                block = os.read(proc.stdout.fileno(), 65536)
                assert block, proc.stderr.read()
                start += block
            for path in [args[0], *(p[0] for p in packets)]:
                path.rename(work / ("moved-" + path.name))
            remaining, err = proc.communicate(b"\n", timeout=TIMEOUT)
            assert proc.returncode == 0 and not err, err
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    transcript = (start + remaining).decode()
    assert transcript.count("INIT\n") == 1 and transcript.endswith("CLOSED\n")
    assert re.findall(r"BODY<\n(.*?)\n>BODY", transcript, re.S) == [rows[i]["detail"] for i in (0, 4, 7, 0)]
    return sha(start + remaining)


def history_checks(rows, packets):
    route = rows[0]["queueHistory"]
    assert [p["receiptSha256"] for p in route] == [p[2] for p in packets]
    assert [p["inputSha256"] for p in route] == [p[1] for p in packets]
    assert [p["suppliedOrdinal"] for p in route] == [1, 2, 3, 4]
    assert [p["completion"] for p in route] == ["completed", "completedWithFailures", "completed", "completed"]
    hits = [r["occurrences"] for r in route]
    assert [[(h["cohortOrdinal"], h["attemptOrdinal"], h["cohortOutcome"], h["disposition"]) for h in group]
            for group in hits] == [
        [(1, 1, "evaluated", "evaluate"), (2, 1, "duplicateSeal", "evaluate")],
        [(1, 1, "evaluationFailed", "evaluate"), (2, 1, "duplicateSeal", "evaluate")],
        [(2, 1, "deferredBackpressure", "evaluate")], [(2, 1, "noEvaluationScheduled", "skip")]]
    scored = hits[0][0]
    assert hits[1][0]["recordedFailureReason"] == "executionOrEvidenceFailure"
    assert hits[0][1]["attemptId"] == scored["attemptId"] and hits[3][0]["attemptId"] != scored["attemptId"]
    assert all(h["result"] is None and h["evaluationId"] is None for group in hits for h in group if h != scored)
    ledger_path = packets[0][0] / "results/01/evaluation-ledger.json"
    ledger = json_file(ledger_path)
    assert scored["cohortLedgerSha256"] == sha(ledger_path.read_bytes())
    assert scored["cohortScorerReportSha256"] == sha((ledger_path.parent / "selector-report.json").read_bytes())
    assert (scored["evaluationId"], scored["result"]) == (ledger["attempts"][0]["evaluationId"], ledger["attempts"][0]["result"])
    split = next(s for s in scored["result"]["splits"] if s["split"] == "eval")
    assert (split["bothResolved"], split["sessions"], split["completeMatchedNet"],
            split["matchedResolvedOnlySubtotal"], split["unresolvedSessionIds"]) == (3, 4, None, "-0.02", ["eval-halt"])
    sessions = {s["sessionId"]: s for s in scored["result"]["sessions"]}
    assert sessions["eval-expiry"]["matchedNetMinusNoTrade"] == "0.00"
    assert sessions["eval-halt"]["matchedNetMinusNoTrade"] is None and sessions["eval-halt"]["remainingUnits"] > 0
    assert "unresolved | difference Unavailable" in rows[0]["detail"] and "resolved | difference 0.00" in rows[0]["detail"]
    assert "Failure reported by this queue receipt" in rows[0]["detail"]
    for row in rows:
        for receipt in row["queueHistory"]:
            if row["versionSha256"] is None:
                assert receipt["matchStatus"] == "noVersion" and not receipt["occurrences"]
            for hit in receipt["occurrences"]:
                packet = packets[receipt["suppliedOrdinal"] - 1][0]
                seal = json_file(packet / f'captured-seals/{hit["cohortOrdinal"]:02d}.json')
                attempt = seal["attempts"][hit["attemptOrdinal"] - 1]
                assert attempt["versionSha256"] == row["versionSha256"] and attempt["attemptId"] == hit["attemptId"]
    assert rows[4]["queueHistory"][3]["matchStatus"] == "noMatch" and not rows[4]["queueHistory"][3]["occurrences"]
    assert "No occurrence of this version" in rows[4]["detail"]
    assert rows[1]["versionSha256"] is None and "Duplicate of version" in rows[1]["detail"]
    skipped = rows[5]["queueHistory"][0]["occurrences"][0]
    assert (skipped["cohortOutcome"], skipped["disposition"], skipped["result"], skipped["evaluationId"]) == (
        "evaluated", "skip", None, None)


def refusals(work, args, packets, env):
    labels = []
    first, second, third, fourth = packets

    def refuse(label, run_list):
        for flags in ([], ["--gtk"]):
            p = invoke(BROWSER, *args, *queue_args(run_list), *flags, env=env)
            assert p.returncode == 1 and not p.stdout and p.stderr, (label, flags, p)
        labels.append(label)

    copied = work / "same-receipt"
    shutil.copytree(first[0], copied)
    refuse("duplicate digest in relocated packet", [first, (copied, *first[1:])])
    refuse("five supplied packets", packets + [first])
    refuse("wrong manifest pin", [first, second, third, (fourth[0], "0"*64, fourth[2])])
    refuse("wrong receipt pin", [first, second, third, (fourth[0], fourth[1], "0"*64)])
    link = work / "linked"
    link.symlink_to(fourth[0], target_is_directory=True)
    refuse("linked packet root", [first, second, third, (link, *fourth[1:])])
    for label, member, change in (
            ("changed ledger in unrelated cohort", "results/01/evaluation-ledger.json", "damage"),
            ("missing final receipt", "queue-receipt.json", "remove"),
            ("unexpected result directory", "results/99", "extra"),
            ("linked captured seal", "captured-seals/02.json", "link")):
        bad = work / ("bad-" + change)
        shutil.copytree(fourth[0], bad)
        path = bad / member
        if change == "damage":
            path.write_bytes(path.read_bytes() + b" ")
        elif change == "remove":
            path.unlink()
        elif change == "extra":
            path.mkdir()
        else:
            path.unlink()
            path.symlink_to(fourth[0] / member)
        refuse(label, [first, second, third, (bad, *fourth[1:])])
    return labels


def verify(base, dll, work):
    host = Path(shutil.which("dotnet")).resolve(strict=True)
    args, packets = prepare(work, dll.parent, host)
    roots = [work/"inputs", args[0], *(p[0] for p in packets)]
    saved = inventory(roots)
    env = gtk_environment(work)
    before = good(base/"ops"/BROWSER.name, *args, env=env)
    assert good(BROWSER, *args, env=env) == before
    for packet in packets:
        assert good(QUEUE, "verify", *packet, env=env) == good(base/"ops"/QUEUE.name, "verify", *packet, env=env)
    # Exercise both exact journal head states without changing the journal used for history.
    attached = work / "attached"
    shutil.copytree(args[0], attached)
    ledger = packets[0][0] / "results/01/evaluation-ledger.json"
    attached_head = json.loads(good(OPS / "strategy_lifecycle.py", "attach", attached, "score", args[2],
                                    args[4], ledger.parent, sha(ledger.read_bytes())))["headSha256"]
    attached_args = [attached, *args[1:4], attached_head]
    attached_legacy = good(base/"ops"/BROWSER.name, *attached_args, env=env)
    assert good(BROWSER, *attached_args, env=env) == attached_legacy
    assert json.loads(good(BROWSER, *attached_args, *queue_args(packets[:1]), env=env))["headSha256"] == attached_head
    raw = good(BROWSER, *args, *queue_args(packets), env=env)
    rows = json.loads(raw)["attempts"]
    history_checks(rows, packets)
    reversed_plan = json.loads(good(BROWSER, *args, *queue_args(packets[::-1]), env=env))
    for a, b in zip(rows, reversed_plan["attempts"], strict=True):
        assert [h["occurrences"] for h in a["queueHistory"]] == [h["occurrences"] for h in reversed(b["queueHistory"])]
        assert [h["receiptSha256"] for h in b["queueHistory"]] == [p[2] for p in packets[::-1]]
    selected = good(BROWSER, *args, "--attempt-id", rows[4]["attemptId"], *queue_args(packets[:2]), env=env)
    selection = json.loads(selected)
    assert selection["selectedAttemptId"] == rows[4]["attemptId"]
    assert selection["attempts"][4]["queueHistory"] == rows[4]["queueHistory"][:2]
    labels = refusals(work, args, packets, env)
    assert inventory(roots) == saved
    transcript = gtk_selection(work, args, packets, rows, env)
    for path in [args[0], *(p[0] for p in packets)]:
        (work / ("moved-" + path.name)).rename(path)
    assert inventory(roots) == saved
    return dict(attachedLegacySha256=sha(attached_legacy), packetPins=[p[1:] for p in packets], headlessSha256=sha(raw), legacyBrowserSha256=sha(before),
                gtkDoubleTranscriptSha256=transcript, gtkSelections=[1, 5, 8, 1], rejectedHeadlessAndGtk=labels,
                journalAttempts=len(rows), unchangedInputFiles=len(saved))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: verify_paper_strategy_history.py BASELINE_CHECKOUT Egm.Replay.dll")
    with TemporaryDirectory() as temp:
        print(json.dumps(verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(strict=True), Path(temp)), sort_keys=True))
