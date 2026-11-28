"""Validate withheld/confirmed two-version exposure without reusing the C# fold logic."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile

from verify_recorded_forecast import sha
from verify_recorded_preflight import expect, run

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "synthetic-replacement-history-v1.json"
MODE = "synthetic-replacement-history"
PIN = "fdafe22e5f07b273befe0e745b6853eef8338acb6a302fb81b11fa2a3e69eed3"


def state(value):
    return (value["derivedHeldFromObservedEvidence"], value["old"]["workingLeavesAtRecordedCut"],
            value["replacement"]["workingLeavesAtRecordedCut"], value["unresolvedReplacementPotentialAtRecordedCut"],
            value["totalPotentialAtRecordedCut"])


def verify_positive(dll, evidence):
    report = expect(run(dll, MODE, FIXTURE), 0)
    assert sha(report) == PIN
    fixture = json.loads(FIXTURE.read_bytes())
    model = json.loads(report)
    assert model["schemaVersion"] == 1 and model["kind"] == "syntheticReplacementEvidenceHistory"
    assert model["protocol"] == "two-version-replacement-observations-v1"
    assert model["fixtureSha256"] == sha(FIXTURE.read_bytes()) and model["syntheticOnly"] is True
    assert not any(model[k] for k in ("actualAccountStateVerified", "ordersGenerated", "reservationsReleased", "tradingAuthority"))

    expected_totals = (
        [7, 10, 10, 7, 7, 7, 4, 4], [7, 10, 10, 10, 10, 10, 10, 7, 7],
        [7, 10, 10, 10, 10, 10, 10, 10], [7, 10, 10, None, None, None],
        [7], [7, 10, 10, 10, 10, 10], [],
    )
    cases = model["cases"]
    for c, original, known_totals in zip(cases, fixture["cases"], expected_totals, strict=True):
        assert c["id"] == original["id"] and c["referenceHeldUnits"] == 2
        assert c["replaceRequestId"] == "replace-1" and c["oldCancelRequestId"] == "cancel-1"
        assert state(c["opening"]) == (2, 5, 0, 0, 7)
        assert c["terminal"] == (c["history"][-1]["after"] if c["history"] else c["opening"])
        assert [r["after"]["totalPotentialAtRecordedCut"] for r in c["history"]] == known_totals
        assert [r["observation"] for r in c["history"]] == original["observations"]
        assert all(r["after"]["flatVerified"] is False for r in c["history"]) and c["terminal"]["flatVerified"] is False
        for i, row in enumerate(c["history"], 1):
            assert row["physicalRow"] == i
            if row["result"] == "identicalReceiptRetry":
                assert row["firstPhysicalRow"] < i
            else:
                assert row["result"] == "observed" and row["firstPhysicalRow"] == i

    a, overlap, rejected, loss, staged, old_filled, empty = cases
    arows = [r["after"] for r in a["history"]]
    assert [state(x) for x in arows] == [
        (2, 5, 0, 0, 7), (2, 5, None, 3, 10), (4, 3, None, 3, 10), (4, 3, 0, 0, 7),
        (4, 3, 0, 0, 7), (4, 3, 0, 0, 7), (4, 0, 0, 0, 4), (4, 0, 0, 0, 4),
    ]
    assert arows[1]["knownWorkingSubtotalAtRecordedCut"] == 5  # Unknown replacement is not known working.
    assert arows[3]["replacement"]["phase"] == "terminalUnfilledReplacementRejected"
    assert arows[3]["replacement"]["observedTerminalUnfilledUnits"] == 3
    assert arows[5]["oldCancelRequestState"] == "pendingAcknowledged" and arows[5]["old"]["phase"] == "referenceWorking"
    assert arows[6]["old"]["observedFilledUnits"] == 2 and arows[6]["old"]["observedTerminalUnfilledUnits"] == 3
    assert arows[6]["oldCancelRequestState"] == "terminalCancelEvidenceObserved"
    assert a["history"][-1]["result"] == "identicalReceiptRetry" and a["history"][-1]["firstPhysicalRow"] == 3
    ov = overlap["history"]
    assert state(ov[2]["after"]) == (2, 5, 3, 0, 10) and ov[2]["after"]["knownWorkingSubtotalAtRecordedCut"] == 8
    assert ov[3]["observation"]["receiptTick"] == ov[4]["observation"]["receiptTick"] == 40
    assert state(ov[4]["after"]) == (5, 3, 2, 0, 10)
    assert state(ov[7]["after"]) == (5, 0, 2, 0, 7) and state(overlap["terminal"]) == (7, 0, 0, 0, 7)
    assert overlap["terminal"]["replacement"]["phase"] == "filled"
    assert rejected["history"][2]["after"]["replaceRequestState"] == "timeoutUnknown"
    assert rejected["terminal"]["replaceRequestState"] == "requestRejectedOnly" and rejected["terminal"]["oldCancelRequestState"] == "requestRejectedOnly"
    assert state(rejected["terminal"]) == (4, 3, None, 3, 10)
    lrows = [r["after"] for r in loss["history"]]
    assert all(q["receiptCoverageLost"] and q["historicalLastKnownPotential"] == 10 and
               q["knownWorkingSubtotalAtRecordedCut"] is None for q in lrows[3:])
    assert state(loss["terminal"]) == (5, None, None, None, None)
    assert loss["terminal"]["replacement"]["observedFilledUnits"] == 1
    assert state(staged["terminal"]) == (2, 5, 0, 0, 7)
    assert staged["terminal"]["replacement"]["phase"] == "localOnlyStaged"
    assert state(old_filled["terminal"]) == (7, 0, None, 3, 10)
    assert old_filled["terminal"]["old"]["phase"] == "filled" and old_filled["terminal"]["oldCancelRequestState"] == "requestRejectedOnly"
    assert empty["history"] == [] and empty["opening"] == empty["terminal"]

    import os
    assert expect(run(dll, MODE, FIXTURE, env=dict(os.environ, TZ="America/New_York")), 0) == report
    (evidence / "replacement-history.json").write_bytes(report)
    return fixture, report


def verify_refusals(dll, fixture):
    a = fixture["cases"][0]
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        changed = folder / "altered.json"

        def deny(data, marker):
            changed.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
            expect(run(dll, MODE, changed), 1, marker)

        tweaks = [
            (0, {"accountScope": "OTHER"}, b"foreign"),
            (0, {"instrument": "OTHER"}, b"foreign"),
            (0, {"side": "sell"}, b"foreign"),
            (0, {"caseId": "other-case"}, b"foreign"),
            (0, {"replacesOrderId": "foreign"}, b"lineage"),
            (0, {"evidenceLane": "independentFixtureObservations"}, b"Wrong evidence lane"),
            (1, {"evidenceLane": "localAuthoredFacts"}, b"Wrong evidence lane"),
            (0, {"orderId": "orig-A"}, b"lineage"),
            (0, {"requestId": "cancel-1"}, b"lineage"),
            (0, {"quantity": 3}, b"untouched"),
            (1, {"quantity": 0}, b"quantity"),
            (1, {"quantity": 4}, b"quantity"),
            (1, {"sequence": 3}, b"noncontiguous"),
            (1, {"receiptTick": 0}, b"Regressing"),
            (2, {"executionId": None}, b"execution identity"),
            (2, {"quantity": 3}, b"reconcile"),
            (2, {"workingLeaves": 0}, b"reconcile"),
            (2, {"workingLeaves": -1}, b"reconcile"),
            (2, {"cumulativeFilled": 3}, b"reconcile"),
            (2, {"requestId": "replace-1"}, b"Unbound"),
            (3, {"cumulativeFilled": 1}, b"terminal evidence"),
            (3, {"workingLeaves": 3}, b"terminal evidence"),
            (5, {"workingLeaves": 0}, b"not a terminal"),
            (6, {"quantity": 5}, b"remaining canceled"),
            (6, {"cumulativeFilled": 0}, b"remaining canceled"),
            (6, {"workingLeaves": 1}, b"remaining canceled"),
            (7, {"receiptTick": 300}, b"Conflicting replacement receipt ID"),
            (7, {"sequence": 8}, b"Conflicting replacement receipt ID"),
            (7, {"quantity": 1}, b"Conflicting replacement receipt ID"),
        ]
        for i, edits, marker in tweaks:
            bad = deepcopy(fixture)
            bad["cases"][0]["observations"][i].update(edits)
            deny(bad, marker)
        b = deepcopy(fixture)
        second = b["cases"][1]["observations"][4]
        second["executionId"] = "old-1"  # Same execution via different observation AND different order.
        deny(b, b"reused execution identity")
        b = deepcopy(fixture)
        b["cases"][0]["observations"][3].update(
            id="reused-under-another-observation", sequence=4, receiptTick=40, kind="oldFillObserved",
            orderId="orig-A", replacesOrderId=None, requestId=None, executionId="old-1", quantity=1,
            cumulativeFilled=3, workingLeaves=2)
        deny(b, b"reused execution identity")
        b = deepcopy(fixture)
        b["cases"][0]["observations"][-1].update(id="new-after-terminal", sequence=8, receiptTick=80, executionId="old-2")
        deny(b, b"terminal-version fill")

        b = deepcopy(fixture)
        b["cases"][-1]["observations"] = [dict(a["observations"][0], caseId=b["cases"][-1]["id"], sequence=5)]
        deny(b, b"noncontiguous")  # A malformed final case suppresses all earlier stdout.
        b = deepcopy(fixture)
        b["cases"][0]["oldOrderId"] = b["cases"][0]["replacementOrderId"]
        deny(b, b"Invalid authored replacement case")
        b = deepcopy(fixture)
        b["cases"][-1]["id"] = b["cases"][0]["id"]
        deny(b, b"Invalid authored replacement case")
        b = deepcopy(fixture)
        b["cases"] = [b["cases"][0]]
        b["cases"][0]["observations"] = [a["observations"][0]] * 129
        deny(b, b"physical row limit")
        deny(b'{"schemaVersion":1,"schemaVersion":1,"cases":[]}', b"Synthetic replacement history failed")
        deny(FIXTURE.read_bytes() + b" " * 65536, b"replacementHistoryByteLimit")
        expect(run(dll, MODE), 2, b"Usage:")

        # Existing quote CLI still accepts a file with the same basename as this opt-in command.
        old = folder / MODE
        old.write_bytes((ROOT / "fixtures/synthetic-quotes.jsonl").read_bytes())
        import subprocess
        p = subprocess.run(["dotnet", str(dll), MODE, "--max-quote-age-ms", "250"], cwd=folder,
                           capture_output=True, timeout=12)
        raw = expect(p, 0)
        assert b'"line":1' in raw and b'"syntheticReplacementEvidenceHistory"' not in raw


if __name__ == "__main__":
    d, out = (Path(p).resolve(strict=True) for p in sys.argv[1:])
    fixture, report = verify_positive(d, out)
    verify_refusals(d, fixture)
    print(f"PASS: bound two-version lifecycle, independent execution IDs and terminal evidence; SHA-256 {sha(report)}")
