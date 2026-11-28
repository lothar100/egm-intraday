"""Test typed linked sell observations on the real CLI without using its fold as the oracle."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from verify_recorded_forecast import sha
from verify_recorded_preflight import expect, run

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "synthetic-linked-exit-history-v1.json"
MODE = "synthetic-linked-exit-history"
PIN = "25e1c2c4eb7075ea9ab6f306312c2cfb36f83c5ec11a6823bff290022cef54d6"


def tuple_of(value):
    return (value["stop"]["workingLeavesAtRecordedCut"], value["target"]["workingLeavesAtRecordedCut"],
            value["grossWorkingLeavesAtRecordedCut"], value["observedSellUnits"], value["signedDerivedResidualUnits"],
            value["observedExcessExitUnits"])


def positive(dll, evidence):
    fixture = json.loads(FIXTURE.read_bytes())
    raw = expect(run(dll, MODE, FIXTURE), 0)
    assert sha(raw) == PIN
    model = json.loads(raw)
    assert (model["kind"], model["schemaVersion"], model["protocol"]) == (
        "syntheticLinkedExitEvidenceHistory", 1, "linked-sell-leg-observations-v1")
    assert model["fixtureSha256"] == sha(FIXTURE.read_bytes()) and model["syntheticOnly"] is True
    assert not any(model[key] for key in ("actualAccountStateVerified", "ordersGenerated", "realShortVerified",
                                           "protectionGuaranteed", "serviceShutdownSafe", "tradingAuthority"))
    expected = [
        [(4, None, None, 0, 4, 0), (4, 4, 8, 0, 4, 0), (1, 4, 5, 3, 1, 0), (1, 2, 3, 5, -1, 1),
         (1, 2, 3, 5, -1, 1), (1, 2, 3, 5, -1, 1), (0, 2, 2, 5, -1, 1), (0, 0, 0, 5, -1, 1),
         (0, 0, 0, 5, -1, 1), (0, 0, 0, 5, -1, 1)],
        [(4, None, None, 0, 4, 0), (4, 4, 8, 0, 4, 0), (0, 4, 4, 4, 0, 0),
         (0, 4, 4, 4, 0, 0), (0, 0, 0, 4, 0, 0)],
        [(4, None, None, 0, 4, 0), (4, 4, 8, 0, 4, 0), (1, 4, 5, 3, 1, 0),
         (None, None, None, 3, 1, 0), (None, None, None, 5, -1, 1), (None, None, None, 5, -1, 1)],
        [(4, None, None, 0, 4, 0), (None, None, None, 0, 4, 0), (None, None, None, 0, 4, 0)],
        [(4, None, None, 0, 4, 0), (2, None, None, 2, 2, 0)],
        [(2, None, None, 0, 4, 0), (2, 3, 5, 0, 4, 0), (2, 0, 2, 3, 1, 0), (0, 0, 0, 5, -1, 1)],
        [],
    ]
    actual = model["cases"]
    for p, c, states in zip(actual, fixture["cases"], expected, strict=True):
        assert (p["id"], p["groupId"], p["referenceHeldUnits"]) == (c["id"], "G1", 4)
        assert [row["receipt"] for row in p["history"]] == c["receipts"]
        assert tuple_of(p["opening"]) == (None, None, None, 0, 4, 0)
        assert [tuple_of(row["after"]) for row in p["history"]] == states
        assert p["terminal"] == (p["history"][-1]["after"] if states else p["opening"])
        assert p["opening"]["flatVerified"] is False and p["terminal"]["flatVerified"] is False
        for i, row in enumerate(p["history"], 1):
            assert row["physicalRow"] == i and row["after"]["flatVerified"] is False
            if row["result"] == "identicalReceiptRetry":
                assert row["firstPhysicalRow"] < i and row["receipt"] == p["history"][row["firstPhysicalRow"]-1]["receipt"]
            else:
                assert row["result"] == "observed" and row["firstPhysicalRow"] == i

    a, full, loss, late, missing, unequal, empty = actual
    assert [r["receipt"]["orderId"] for r in a["history"][2:4]] == ["S1", "T1"]
    assert a["history"][2]["receipt"]["receiptTick"] == a["history"][3]["receipt"]["receiptTick"] == 30
    both = a["history"][3]["after"]
    assert both["stop"]["observedPhase"] == both["target"]["observedPhase"] == "workingAcknowledged"
    assert both["stop"]["observedFilledUnits"] == 3 and both["target"]["observedFilledUnits"] == 2
    assert all(row["after"]["observedExcessExitUnits"] == 1 for row in a["history"][3:])
    assert a["history"][6]["after"]["target"]["workingLeavesAtRecordedCut"] == 2
    assert a["terminal"]["stop"]["observedCanceledUnits"] == 1 and a["terminal"]["target"]["observedCanceledUnits"] == 2
    assert [r["firstPhysicalRow"] for r in a["history"][-2:]] == [3, 7]
    assert full["history"][2]["after"]["stop"]["observedPhase"] == "terminalFilled"
    assert full["history"][2]["after"]["target"]["observedPhase"] == "workingAcknowledged"
    assert full["history"][3]["after"]["target"]["observedPhase"] == "cancelPendingObserved"
    assert full["terminal"]["stop"]["observedCanceledUnits"] == 0 and full["terminal"]["target"]["observedCanceledUnits"] == 4
    assert loss["terminal"]["historicalWorkingLeavesAtLoss"] == dict(stopLeaves=1,targetLeaves=4,grossLeaves=5)
    assert loss["terminal"]["target"]["lastReceiptReportedLeaves"] == 2 and loss["terminal"]["target"]["workingLeavesAtRecordedCut"] is None
    assert loss["terminal"]["receiptVisibilityLost"] and loss["history"][-1]["result"] == "identicalReceiptRetry"
    assert late["terminal"]["historicalWorkingLeavesAtLoss"] == dict(stopLeaves=4,targetLeaves=None,grossLeaves=None)
    assert late["terminal"]["target"]["lastReceiptReportedLeaves"] == 4 and late["terminal"]["grossWorkingLeavesAtRecordedCut"] is None
    assert missing["terminal"]["target"]["observedPhase"] == "noWorkingAcknowledgmentObserved"
    assert unequal["terminal"]["signedDerivedResidualUnits"] == -1 and not empty["history"]
    assert expect(run(dll, MODE, FIXTURE, env=dict(os.environ, TZ="America/New_York")), 0) == raw
    (evidence / "linked-exit-history.json").write_bytes(raw)
    return fixture, raw


def refusals(dll, fixture):
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        altered = root / "changed.json"

        def deny(data, marker):
            altered.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
            expect(run(dll, MODE, altered), 1, marker)

        core = fixture["cases"][0]["receipts"]
        changes = [
            (0, {"groupId": "G2"}, b"foreign"),
            (0, {"caseId": "wrong-case"}, b"foreign"),
            (0, {"accountScope": "WRONG"}, b"foreign"),
            (0, {"instrument": "WRONG"}, b"foreign"),
            (0, {"side": "buy"}, b"foreign"),
            (0, {"leg": "target"}, b"exact linked leg"),
            (0, {"orderId": "T1"}, b"exact linked leg"),
            (0, {"leg": "t"}, b"exact linked leg"),
            (0, {"quantity": 3}, b"predeclared leg"),
            (0, {"reportedLeaves": 0}, b"predeclared leg"),
            (0, {"cumulativeFilled": 1}, b"predeclared leg"),
            (1, {"sequence": 5}, b"Noncontiguous"),
            (1, {"receiptTick": 9}, b"regressing"),
            (2, {"executionId": None}, b"execution identity"),
            (2, {"quantity": 0}, b"execution identity"),
            (2, {"quantity": 5}, b"reconcile"),
            (2, {"cumulativeFilled": 2}, b"reconcile"),
            (2, {"reportedLeaves": -1}, b"reconcile"),
            (3, {"executionId": "xS"}, b"reused linked execution"),
            (4, {"reportedLeaves": 0}, b"no terminal evidence"),
            (6, {"quantity": 2}, b"exact remaining canceled"),
            (6, {"cumulativeFilled": 4}, b"exact remaining canceled"),
            (6, {"reportedLeaves": 1}, b"exact remaining canceled"),
            (8, {"receiptTick": 80}, b"Conflicting linked-exit"),
            (8, {"sequence": 9}, b"Conflicting linked-exit"),
            (8, {"executionId": "xS2"}, b"Conflicting linked-exit"),
        ]
        for i, edits, marker in changes:
            edited = deepcopy(fixture)
            edited["cases"][0]["receipts"][i].update(edits)
            deny(edited, marker)
        edited = deepcopy(fixture)
        edited["cases"][0]["receipts"][8].update(id="new-after-terminal", sequence=9, receiptTick=90, executionId="xLate")
        deny(edited, b"terminal fill")
        edited = deepcopy(fixture)
        edited["cases"][0]["receipts"][9].update(id="new-after-terminal", sequence=9, receiptTick=90)
        deny(edited, b"exact remaining canceled")
        edited = deepcopy(fixture)
        edited["cases"][4]["receipts"][1].update(leg="target",orderId="T1")
        deny(edited, b"Unbound/terminal fill")
        edited = deepcopy(fixture)
        edited["cases"][2]["receipts"][3].update(leg="target",orderId="T1")
        deny(edited, b"group-wide observation")
        edited = deepcopy(fixture)
        edited["cases"][0]["targetOrderId"] = "S1"
        deny(edited, b"group identity")
        edited = deepcopy(fixture)
        edited["cases"][0]["targetRequestedUnits"] = 5
        deny(edited, b"version sizes")
        edited = deepcopy(fixture)
        edited["cases"][-1]["receipts"] = [dict(core[0], caseId=edited["cases"][-1]["id"], sequence=5)]
        deny(edited, b"Noncontiguous")  # Bad late case cannot publish the prior six complete results.
        edited = deepcopy(fixture)
        edited["cases"] = [edited["cases"][0]]
        edited["cases"][0]["receipts"] = [core[0]] * 129
        deny(edited, b"receipt row limit")
        deny(b'{"schemaVersion":1,"schemaVersion":1,"cases":[]}', b"Synthetic linked exit history failed")
        deny(FIXTURE.read_bytes() + b" " * 65536, b"linkedExitHistoryByteLimit")

        expect(run(dll, MODE), 2, b"Usage:")
        legacy = root / MODE
        legacy.write_bytes((ROOT / "fixtures/synthetic-quotes.jsonl").read_bytes())
        out = expect(subprocess.run(["dotnet", str(dll), MODE, "--max-quote-age-ms", "250"], cwd=root, timeout=12,
                                    capture_output=True), 0)
        assert b'"line":1' in out and b'"syntheticLinkedExitEvidenceHistory"' not in out


if __name__ == "__main__":
    dll, evidence = (Path(p).resolve(strict=True) for p in sys.argv[1:])
    fixture, raw = positive(dll, evidence)
    refusals(dll, fixture)
    print(f"PASS: independently bound sibling executions, excess residual, no inferred cancellation; SHA-256 {sha(raw)}")
