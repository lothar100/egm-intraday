"""Check true protective-inspector receipt provenance and the actual read-only preview CLI."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from verify_recorded_forecast import mock_env, sha
from verify_recorded_preflight import expect, one_capture, run

PIN = "0430aa88a8ca19fb4287fff2424acb4a3c94e6a9728f61308d82aa8979013f35"
FIXTURE_PIN = "4603040a90eb3d3e649c818404b49e4da81cafc2239bfbfd12da35629685a8e6"
PLAN = "--native-recorded-protection-plan"
GTK = "--gtk-recorded-protection"
CASES = (
    "trigger-only", "receipt-feed-missing", "submit-only", "working", "partial-cancel", "preack-fill",
    "loss", "loss-before-ack", "rejected", "full-no-ack", "quote-gap", "receipt-tie", "quote-tie", "quiet",
    "halted", "exact-bid-age", "one-tick-stale",
)


def compare_plan(plan, case):
    model = json.loads(plan)
    assert plan.endswith(b"\n")
    assert set(model) == {
        "schemaVersion", "kind", "historicalSyntheticOnly", "controlsAvailable", "accountStateVerified", "flatVerified",
        "serviceShutdownSafe", "caseId", "reportSha256", "fixtureSha256", "referenceHeldUnits", "stopBidCents",
        "quoteSummary", "submissionProvablyAfterTrigger", "physicalReceiptEvidence", "terminal", "initialWindows",
    }
    assert (model["schemaVersion"], model["kind"], model["caseId"]) == (1, "omarchyRecordedSyntheticProtectiveExit", case["id"])
    assert model["historicalSyntheticOnly"] is True
    assert all(model[key] is False for key in ("controlsAvailable", "accountStateVerified", "flatVerified", "serviceShutdownSafe"))
    assert model["reportSha256"] == PIN and model["fixtureSha256"] == FIXTURE_PIN
    assert model["referenceHeldUnits"] == case["referenceHeldUnits"] == 4 and model["stopBidCents"] == 10000
    assert model["quoteSummary"] == case["quotes"] and model["terminal"] == case["terminal"]
    assert model["submissionProvablyAfterTrigger"] is case["submissionProvablyAfterTrigger"]
    for parsed, source in zip(model["physicalReceiptEvidence"], case["receipts"], strict=True):
        receipt = {k: v for k, v in source["receipt"].items() if k != "caseId"}
        assert parsed == dict(source, receipt=receipt)
    (window,) = model["initialWindows"]
    assert window["role"] == "recordedProtection" and "HISTORICAL" in window["title"]
    assert window["scrollable"] and window["menuLabel"] == "Recorded protection"
    assert set(window) == {"role", "title", "width", "height", "scrollable", "body", "menuLabel"}
    body = window["body"]
    assert "HISTORICAL SYNTHETIC PROTECTIVE EXIT EVIDENCE" in body
    assert "not a live account, actual fill, price guarantee or trading control" in body
    assert "Flatness and safe shutdown are not verified, including when derived residual is zero" in body
    before, receipts = body.split("INDEPENDENT EXIT RECEIPTS (PHYSICAL RECORD ORDER)\n")
    rows, terminal = receipts.split("TERMINAL FIXTURE EVIDENCE (NOT CURRENT STATE)\n")
    assert "QUOTE CAPTURE SUMMARY (NOT A QUOTE TIMELINE)" in before
    assert f"Case: {case['id']}; reference held units: 4." in before
    assert "quote and receipt sections are not a merged chronology" in before
    assert "% " not in body and "forecast" not in body and "Jev" not in body
    if model["submissionProvablyAfterTrigger"]:
        assert "strictly later than the proved crossing; this does not establish causation" in before
    else:
        assert "is not established; no earlier or causal order is inferred" in before
    assert [int(line.split()[1]) for line in rows.splitlines() if line.startswith("Row ")] == [
        row["physicalRow"] for row in case["receipts"]]
    return model, before, rows, terminal, body


def assert_oracles(parsed):
    m, _, r, end, _ = parsed["partial-cancel"]
    events, terminal = m["physicalReceiptEvidence"], m["terminal"]
    assert events[3]["result"] == "identicalRetry" and events[3]["firstPhysicalRow"] == 3
    assert "Identical retry of row 3; no new effect." in r
    assert events[1]["derived"]["observedWorkingLeaves"] == 3
    assert events[1]["derived"]["uncoveredUnits"] == events[2]["derived"]["uncoveredUnits"] == 1
    assert events[2]["derived"]["observedWorkingLeaves"] == 2
    assert (terminal["observedFillUnits"], terminal["derivedResidualUnits"], terminal["observedWorkingLeaves"],
            terminal["uncoveredUnits"]) == (1, 3, 0, 3)
    assert "Observed working leaves: 0; uncovered units: 3." in end
    assert "Fixture protection gap." in end and "Acknowledgment was observed; this does not prove coverage." in end

    m, _, r, end, _ = parsed["loss"]
    terminal = m["terminal"]
    assert m["physicalReceiptEvidence"][-1]["firstPhysicalRow"] == 3
    assert m["physicalReceiptEvidence"][-1]["result"] == "identicalRetry"
    assert "Receipt visibility lost." in r and "Identical retry of row 3; no new effect." in r
    assert (terminal["observedFillUnits"], terminal["derivedResidualUnits"], terminal["observedWorkingLeaves"],
            terminal["uncoveredUnits"], terminal["lastKnownWorkingLeaves"]) == (1, 3, None, None, 2)
    assert "Observed working leaves: unknown; uncovered units: unknown." in end
    assert "Last-known working leaves (history only): 2." in end
    assert "Fixture working coverage unknown." in end

    m, _, r, end, _ = parsed["full-no-ack"]
    assert m["terminal"]["derivedResidualUnits"] == 0 and m["terminal"]["observedFillUnits"] == 4
    assert m["terminal"]["workingAckObserved"] is False and m["terminal"]["observedWorkingLeaves"] is None
    assert "No working acknowledgment observed." in end and "Fixture working coverage unknown." in end
    assert "Observed filled units: 4; derived residual: 0." in end

    m, quote, _, end, _ = parsed["quote-gap"]
    assert m["quoteSummary"]["firstProvenCrossing"] is None and m["quoteSummary"]["firstObservedCandidate"] is not None
    assert "Observed crossing candidate; first crossing is not proved." in quote
    assert m["terminal"]["observedFillUnits"] == 1 and "Observed filled units: 1; derived residual: 3." in end

    m, q, r, end, _ = parsed["trigger-only"]
    assert m["quoteSummary"]["firstProvenCrossing"]["receiptTick"] == 10000000
    assert "First crossing proved in this fixture." in q and "No receipt rows in this fixture capture." in r
    contrasting, q2, r2, e2, _ = parsed["receipt-feed-missing"]
    assert q2.replace("receipt-feed-missing", "trigger-only") == q
    assert "Observed working leaves: 0; uncovered units: 4." in end
    assert "No receipt rows available; visibility missing." in r2 and "uncovered units: unknown." in e2
    assert contrasting["terminal"]["observedWorkingLeaves"] is None
    assert "No crossing observed in the covered window." in parsed["quiet"][1]
    assert "No crossing evidence with a coverage gap; absence is not proved." in parsed["halted"][1]
    assert parsed["receipt-tie"][0]["submissionProvablyAfterTrigger"] is False
    assert "no earlier or causal order is inferred" in parsed["receipt-tie"][1]


def main(replay, preview, evidence):
    raw = expect(run(replay, "synthetic-protective-exit", "fixtures/synthetic-protective-exit-v1.json"), 0)
    assert (len(raw), sha(raw)) == (25486, PIN)
    model = json.loads(raw)
    assert tuple(case["id"] for case in model["cases"]) == CASES
    with tempfile.TemporaryDirectory(prefix="recorded-protection-test-", dir=evidence.parent) as tmp:
        work = Path(tmp)
        report = work / "not-a-case-name.json"
        report.write_bytes(raw)
        rendered = {}
        parsed = {}
        for case in model["cases"]:
            name = case["id"]
            out = expect(run(preview, PLAN, report, name), 0)
            rendered[name] = out
            parsed[name] = compare_plan(out, case)
        assert_oracles(parsed)
        for key in ("partial-cancel", "loss", "quote-gap", "full-no-ack"):
            (evidence / f"recorded-protection-{key}.json").write_bytes(rendered[key])
        other_env = dict(os.environ, TZ="Pacific/Honolulu", LANG="C")
        assert expect(run(preview, PLAN, report, "loss", env=other_env), 0) == rendered["loss"]
        if sys.platform == "linux":
            # The same helper sends a raw report once; no second file open would find it.
            one_capture(preview, work, raw, rendered["partial-cancel"], PLAN, ("partial-cancel",))
        for index, changed in enumerate((raw[:-1], raw + b" ", raw + b"x" * 65536,
                                         raw.replace(b'"referenceHeldUnits":4', b'"referenceHeldUnits":0', 1),
                                         json.dumps(model, indent=2).encode())):
            bad = work / f"bad-{index}"
            bad.write_bytes(changed)
            assert sha(changed) != PIN
            expect(run(preview, PLAN, bad, "loss"), 1, b"exact canonical")
        for name in ("", "Loss", "loss ", "unknown-case", "--sha256"):
            expect(run(preview, PLAN, report, name), 1, b"exact protective-exit report case")
        expect(run(preview, PLAN, report), 2, b"Usage:")
        expect(run(preview, PLAN, report, "loss", "--sha256", PIN), 2, b"Usage:")
        no_display = dict(os.environ)
        no_display.pop("WAYLAND_DISPLAY", None)
        expect(run(preview, GTK, report, "loss", env=no_display), 3, b"no GTK initialization")
        expect(run(preview, GTK, bad, "loss", env=no_display), 1, b"exact canonical")
        compiler = shutil.which("cc")
        if sys.platform == "linux" and compiler:
            env = mock_env(compiler, work / "abi", demo=True)
            for name in CASES:
                native = expect(run(preview, GTK, report, name, env=env), 0).decode()
                assert native.startswith("backend:wayland\ninit\nwindow:1\n") and native.endswith("main\nquit\nmain-return:0\n")
                assert "menu:Recorded protection" in native and "text-editable:0\ntext-cursor:0\n" in native
                assert f"text-buffer:-1<{parsed[name][-1]}>\n" in native and native.count("text-buffer:") == 1
                assert all(token not in native for token in ("timer-install:", "\nbar:", "fraction:", "%"))
            expect(run(preview, GTK, bad, "loss", env=env), 1, b"exact canonical")
            expect(run(preview, GTK, report, "Loss", env=env), 1, b"exact protective-exit report case")
            print("PASS: actual fake GTK protective preview for all 17 cases, exact read-only text and early refusal, "
                  "no bars or timer; not visual acceptance.")
        else:
            print("SKIP: protective preview fake GTK process gate needs a local Linux C compiler.")
    print("PASS: one pinned protective report, independent quote summaries and physical receipts for all 17 cases.")


if __name__ == "__main__":
    main(*(Path(x).resolve(strict=True) for x in sys.argv[1:]))
