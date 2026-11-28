"""Project exactly four real preflight receipts through the managed and fake GTK process CLI."""
import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from verify_recorded_forecast import mock_env, sha

PLAN = "--native-recorded-preflight-plan"
GTK = "--gtk-recorded-preflight"
CASES = {
    "matched": (3854, "e0f57f8d6b4e98a3d8b4af8092047723cfdad0cfd47946be6a0f02e439546586"),
    "late-idle": (818, "dfa39f10702145f9bcee6badd079d909683fe86da01e16635e947493daf9e499"),
    "recovered-known-zero": (3564, "7500f8b5293e04f140e767afbdad591aded87f53d014a935cf867184a5188bb1"),
    "proof-history-missing": (1042, "fed85f0917ec5ae5c19e71d32f7b87042b1597e7a7e9f546d9a98aa5afcb1b75"),
}
CONTINUITY = "c0b9e25d928ef578b01d10b27857e54b92489002bd0583c7d3a155d90b91a743"
SIDECAR = "72bda157204fcb4a84626ae1ab57087b09bb63889305dd89322b81307016940a"
ROOT = Path(__file__).resolve().parents[1]


def run(dll, *args, env=None):
    return subprocess.run(["dotnet", str(dll), *map(str, args)], env=env, cwd=ROOT,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=15)


def expect(result, code, marker=None):
    assert result.returncode == code, result
    if marker is not None:
        assert not result.stdout and marker in result.stderr, result
    else:
        assert not result.stderr and result.stdout, result
    return result.stdout


def produce(replay, case):
    return expect(run(replay, "synthetic-reservation-preflight", "fixtures/synthetic-preflight-continuity-v1.json",
                      case, "fixtures/synthetic-preflight-sidecar-v1.json"), 0)


def verify_model(case, raw, produced):
    model = json.loads(raw)
    source = json.loads(produced)
    assert raw.endswith(b"\n") and set(model) == {
        "schemaVersion", "kind", "historicalSyntheticOnly", "controlsAvailable", "reportSha256", "caseId",
        "continuitySha256", "sidecarSha256", "verdict", "continuity", "allocation", "initialWindows",
    }
    assert (model["kind"], model["schemaVersion"], model["caseId"]) == (
        "omarchyRecordedSyntheticReservationPreflight", 1, case)
    assert (model["reportSha256"], model["continuitySha256"], model["sidecarSha256"]) == (
        CASES[case][1], CONTINUITY, SIDECAR)
    assert model["historicalSyntheticOnly"] is True and model["controlsAvailable"] is False
    assert model["verdict"] == source["verdict"]
    (window,) = model["initialWindows"]
    assert set(window) == {"role", "title", "width", "height", "body", "scrollable", "menuLabel"}
    assert window["role"] == "recordedPreflight" and "HISTORICAL" in window["title"] and window["scrollable"]
    assert window["menuLabel"] == "Recorded preflight"
    body = window["body"]
    assert "HISTORICAL SYNTHETIC ACCOUNT PRECHECK" in body and f"Case: {case}\n" in body
    assert "No live account, entry, order, exit coverage, or reservation release." in body
    assert "%" not in body and "Jev" not in body and "forecast" not in body.lower()
    continuity, alloc = model["continuity"], model["allocation"]
    expected_history = source["lastKnown"] if source["lastKnownIsHistorical"] else None
    assert continuity == dict(evaluationCutTick=source["evaluationCutTick"], streamHighWater=15,
                              recoveryLock=source["recoveryLock"], knownAtRecordedCut=source["current"],
                              historicalLastKnown=expected_history)
    before, after = body.split("ALLOCATOR EVIDENCE (COUNTERFACTUAL ONLY)\n")
    assert "CONTINUITY AT RECORDED FIXTURE CUT" in before
    if case == "late-idle":
        assert (continuity["evaluationCutTick"], continuity["recoveryLock"]) == (121, True)
        assert continuity["knownAtRecordedCut"] is None and continuity["historicalLastKnown"]["heldUnits"] == 7
        assert "Known at the recorded cut only" not in before
        assert "Exposure at the recorded cut is unknown." in before
        assert "Stale last-known (history only): C15" in before
        assert alloc is None and "continuity was locked at the final cut" in after
    else:
        assert (continuity["evaluationCutTick"], continuity["recoveryLock"]) == (109, False)
        assert continuity["historicalLastKnown"] is None and "Stale last-known" not in before
        assert "Known at the recorded cut only." in before
    if case == "proof-history-missing":
        assert continuity["knownAtRecordedCut"]["cursor"] == 15 and continuity["knownAtRecordedCut"]["heldUnits"] == 7
        assert alloc is None and "historical order proof was incomplete, even though cut exposure was known" in after
    if alloc is None:
        assert "No cap verdict or allocation quantities recorded." in after
        assert not any(w in after for w in ("Fixture caps:", "Opening projection:", "Terminal projection:", "Group "))
        return body
    assert alloc["status"] == "counterfactualOnly"
    assert (alloc["maxProjectedLongUnits"], alloc["maxGrossLeavesUnits"]) == (15, 12)
    assert alloc["opening"] == source["allocation"]["opening"] and alloc["terminal"] == source["allocation"]["terminal"]
    assert continuity["knownAtRecordedCut"]["heldUnits"] == (0 if case == "recovered-known-zero" else 7)
    assert "cohort labels are not executable times or actions" in after
    assert "Group 10: Opposed proposals; cap checks not reached." in after
    assert "Group 50: Short proposal unsupported; cap checks not reached." in after
    expected = [(10, "conflictNoEntry", None, []), (20, "reserved", 1, []), (30, "reserved", 2, []),
                (50, "shortUnsupported", None, [])]
    if case == "matched":
        expected.insert(3, (40, "limitBlocked", None, ["projectedLongUnits", "grossLeavesUnits"]))
        assert "buy-v1 buy leaves 3, buy-v2 buy leaves 2, reduce sell leaves 4" in before
        assert "Opening projection: long 12; gross leaves 9." in after
        assert "Group 40: Blocked by projected long cap and gross leaves cap." in after
        assert "Terminal projection: long 15; gross leaves 12." in after
    else:
        expected.insert(3, (40, "reserved", 1, []))
        assert continuity["knownAtRecordedCut"]["workingOrders"] == []
        assert "Held units: 0.\nWorking order evidence: none in this fixture." in before
        assert "Opening projection: long 0; gross leaves 0." in after
        assert "Terminal projection: long 4; gross leaves 4." in after
    assert [(r["group"], r["decision"], r["fixtureReserveIncrement"], r["blockingCaps"]) for r in alloc["cohorts"]] == expected
    for row, upstream in zip(alloc["cohorts"], source["allocation"]["cohorts"], strict=True):
        assert row["before"] == upstream["before"] and row["after"] == upstream["after"]
    return body


def one_capture(preview, folder, wire, expected, mode=PLAN, trailing=()):
    fifo = folder / "one-capture"
    os.mkfifo(fifo)
    with subprocess.Popen(["dotnet", str(preview), mode, str(fifo), *trailing], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        try:
            stop = time.monotonic() + 10
            while True:
                try:
                    fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                    break
                except OSError as error:
                    assert error.errno == errno.ENXIO and p.poll() is None and time.monotonic() < stop, error
                    time.sleep(0.015)
            with os.fdopen(fd, "wb") as writer:
                writer.write(wire)
            out, err = p.communicate(timeout=10)
            assert p.returncode == 0 and out == expected and not err
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)


def main(replay, preview, d):
    with tempfile.TemporaryDirectory(prefix="risk-view-test-", dir=d.parent) as tmp:
        folder = Path(tmp)
        accepted = {}
        for index, (name, (length, pin)) in enumerate(CASES.items()):
            # Opaque reverse case filename: pins, not filenames or extra arguments choose the case.
            receipt = folder / f"arbitrary-receipt-{3 - index}"
            upstream = produce(replay, name)
            assert (len(upstream), sha(upstream)) == (length, pin)
            receipt.write_bytes(upstream)
            rendered = expect(run(preview, PLAN, receipt), 0)
            body = verify_model(name, rendered, upstream)
            assert expect(run(preview, PLAN, receipt, env=dict(os.environ, TZ="Pacific/Honolulu")), 0) == rendered
            (d / f"recorded-preflight-{name}.json").write_bytes(rendered)
            accepted[name] = (receipt, upstream, rendered, body)
        target, raw, plan, _ = accepted["matched"]
        if sys.platform == "linux":
            one_capture(preview, folder, raw, plan)
        other_case = produce(replay, "active-leaves-swapped")  # A real producer success outside the four reviewed examples.
        altered = [raw[:-1], raw + b" ", raw.replace(b'"heldUnits":7', b'"heldUnits":0', 1),
                   json.dumps(json.loads(raw), indent=2).encode(), other_case, raw + b"x" * 65536]
        for index, invalid in enumerate(altered):
            bad = folder / f"invalid-{index}"
            bad.write_bytes(invalid)
            expect(run(preview, PLAN, bad), 1, b"four exact canonical")
        expect(run(preview, PLAN), 2, b"Usage:")
        expect(run(preview, PLAN, target, "matched"), 2, b"Usage:")
        expect(run(preview, PLAN, target, "--sha256", sha(raw)), 2, b"Usage:")
        no_display = dict(os.environ)
        no_display.pop("WAYLAND_DISPLAY", None)
        expect(run(preview, GTK, target, env=no_display), 3, b"no GTK initialization")
        expect(run(preview, GTK, bad, env=no_display), 1, b"four exact canonical")
        compiler = shutil.which("cc")
        if sys.platform == "linux" and compiler:
            env = mock_env(compiler, folder / "abi", demo=True)
            for _, (receipt, _, _, body) in accepted.items():
                text = expect(run(preview, GTK, receipt, env=env), 0).decode()
                assert text.startswith("backend:wayland\ninit\nwindow:1\n") and text.endswith("main\nquit\nmain-return:0\n")
                assert "menu:Recorded preflight" in text and "text-editable:0\ntext-cursor:0\n" in text
                assert f"text-buffer:-1<{body}>\n" in text and text.count("text-buffer:") == 1
                assert all(needle not in text for needle in ("timer-install:", "\nbar:", "fraction:", "show-text:", "%"))
            expect(run(preview, GTK, bad, env=env), 1, b"four exact canonical")
            print("PASS: actual fake GTK process, four immutable scrollable bodies, no controls/bars/timer, "
                  "fail before native on changed evidence; not visual acceptance.")
        else:
            print("SKIP: recorded preflight fake GTK process gate needs a local Linux C compiler.")
    print("PASS: four exact receipt-derived cases, separate historical/current-cut fixture evidence, categorical allocator results.")


if __name__ == "__main__":
    main(*(Path(arg).resolve(strict=True) for arg in sys.argv[1:]))
