#!/usr/bin/env python3
"""Actual CLI/native Apply evidence; authored independently expected state and exact gate exclusions."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

dll = sys.argv[1]
out = Path(sys.argv[2])
fixture = Path("fixtures/synthetic-context-paper-v1.json")
command = ["dotnet", dll, "synthetic-context-paper-rehearsal"]
pin = "58674c1b2828bfa62f4daa81ed361fa8ce929ae9ba770f7fe8abf14c75fa78fd"

def run(path=fixture, *, expected=0, env=None):
    p = subprocess.run([*command, str(path)], capture_output=True, check=False, env=env)
    assert p.returncode == expected, (p.returncode, p.stdout, p.stderr)
    if expected:
        assert not p.stdout and p.stderr.startswith(b"Synthetic context-to-paper rehearsal failed:")
    else:
        assert not p.stderr and p.stdout.endswith(b"\n")
    return p.stdout

raw = run()
assert raw == run(env={**os.environ, "TZ": "America/New_York"})
assert sha256(fixture.read_bytes()).hexdigest() == pin
receipt = json.loads(raw)
out.joinpath("synthetic-context-paper.json").write_bytes(raw)
assert receipt["kind"] == "syntheticContextPaperRehearsal"
assert receipt["fixtureSha256"] == pin and receipt["syntheticOnly"]
assert receipt["executionBasis"] == "isolatedExistingPaperProcessor"
assert receipt["newRiskVetoBoundary"] == "beforeNativeApply"
assert not any(receipt[k] for k in ("actualProtectionVerified", "candidateFillAvailable", "liveAuthorization",
                                    "productionRoutingEnabled", "providerCallsMade", "externalOrdersSent"))
cases = {c["id"]: {b["id"]: b for b in c["branches"]} for c in receipt["cases"]}
raw_fixture = json.loads(fixture.read_bytes())
assert len(cases) == 10 and list(cases) == [c["id"] for c in raw_fixture["cases"]]
for pc in receipt["cases"]:
    assert (pc["instrument"], pc["venue"], pc["authorityScope"]) == ("DEMO-A", "VENUE-A", "venue")

gate_pass = "resumedWithFreshQuoteInFixture"
evt_veto = "requiredCalendarContextVeto"
stat_veto = "statusContextVeto"
open_order = "workingPaperBuy"
block_order = "vetoedBeforeApply"
known_empty = "explicitCompleteEmpty"
native_cap = "nativeRejected"
test_pair = cases["required-veto-preserves-reducing"]

calendar_expectations = {
    "required-clear": (known_empty, "calendar-1", open_order, None),
    "required-unavailable": ("unavailable", "calendar-2", block_order, evt_veto),
    "optional-unavailable": ("unavailable", "calendar-2", open_order, None),
    "required-foreign": ("calendarScopeUnproved", None, block_order, evt_veto),
    "required-clock-unproved": ("calendarClockComparisonUnproven", None, block_order, evt_veto),
    "required-tied": ("calendarReceiptOrderUnproved", None, block_order, evt_veto),
    "optional-tied": ("calendarReceiptOrderUnproved", None, open_order, None),
    "required-future-unavailable": (known_empty, "calendar-1", open_order, None),
    "required-missing": ("missingScheduleCalendar", None, block_order, evt_veto),
}
assert test_pair.keys() == calendar_expectations.keys()

def native_only(step):
    return {k: v for k, v in step.items() if k != "calendarContext"}

pair_history = [native_only(x) for x in test_pair["required-clear"]["nativeHistory"]]
for name, (state, cal_receipt, outcome, veto) in calendar_expectations.items():
    b = test_pair[name]
    h = b["nativeHistory"]
    c = b["candidate"]
    assert (c["quoteReceiptId"], c["observerTick"], c["quoteGateResult"], c["actionId"], c["orderId"]) == (
        "quote-5", 14, "ready", "proposal-one", "candidate-B")
    assert (c["heldBefore"], c["heldAfter"], c["reservedBuyBefore"], c["reservedBuyAfter"]) == (
        2, 2, 0, 1 if outcome == open_order else 0)
    assert c["statusProof"] == {"contextStatus": gate_pass, "noContextVeto": True,
                                "statusReceiptId": "venue-a-status-1", "epochQuoteReceiptId": "quote-5",
                                "quoteBarrierTick": 1}
    assert c["calendarProof"]["calendarReceiptId"] == cal_receipt
    assert c["calendarProof"]["contextStatus"] == state
    assert c["calendarProof"]["entryEffect"] == ("unchanged" if name.startswith("optional-") else
        "vetoNewRiskFromThisContext" if veto else "noVetoFromThisContextOnly")
    assert (c["disposition"], c["preApplyVeto"]) == (outcome, veto)
    assert [native_only(x) for x in h] == pair_history
    assert [x["type"] for x in h] == ["submit", "fill", "submit", "fill"]
    assert [(x["heldAfter"], x["reservedBuyAfter"]) for x in h] == [(0, 3), (3, 0), (3, 0), (2, 0)]
    assert all(x["outcome"] == "accepted" and x["statusContext"] == gate_pass for x in h)
    assert h[3]["fill"] == {"id": "reduce-fill", "orderId": "reduce-S", "side": "sell", "units": 1, "price": 100}
    assert native_only(h[2])["order"]["side"] == "sell" and h[2]["order"]["outstanding"] == 1
    if name in ("required-unavailable", "optional-unavailable"):
        assert h[2]["calendarContext"] == h[3]["calendarContext"] == "unavailable"
    if outcome == open_order:
        n = c["nativeResult"]
        assert c["nativeApplyCalled"] and n["fill"] is None
        assert (n["outcome"], n["reason"], n["order"]["side"], n["order"]["outstanding"]) == ("accepted", None, "buy", 1)
        assert (n["workingOrder"]["orderId"], n["workingOrder"]["filled"]) == ("candidate-B", 0)
    else:
        assert not c["nativeApplyCalled"] and c["nativeResult"] is None
p0 = test_pair["required-clear"]["candidate"]["nativeResult"]
for name in ("optional-unavailable", "optional-tied", "required-future-unavailable"):
    assert native_only(test_pair[name]["candidate"]["nativeResult"]) == native_only(p0)
assert test_pair["required-future-unavailable"] == {**test_pair["required-clear"],"id":"required-future-unavailable"}

single = {
    "halt-preserves-native-cancel": ("halted", known_empty, block_order, stat_veto, "ready", 2, 0),
    "same-tick-status-not-established": ("statusReceiptOrderUnproved", known_empty, block_order, stat_veto, "ready", 0, 0),
    "separate-venue-status-is-not-coverage": ("statusNotObserved", known_empty, block_order, stat_veto, "ready", 0, 0),
    "unrelated-tied-status-does-not-veto": (gate_pass, known_empty, open_order, None, "ready", 0, 1),
    "status-source-clock-unproved": ("statusClockComparisonUnproven", known_empty, block_order, stat_veto, "ready", 0, 0),
    "status-expired-native-quote-ready": ("staleStatus", known_empty, block_order, stat_veto, "ready", 0, 0),
    "calendar-expired-native-quote-ready": (gate_pass, "staleScheduleCalendar", block_order, evt_veto, "ready", 0, 0),
    "cached-quote-is-not-the-anchor": ("nativeAnchorNotCurrentEpochQuote", known_empty, block_order, stat_veto, "duplicate", 0, 0),
    "clear-context-does-not-override-native-cap": (gate_pass, known_empty, native_cap, None, "ready", 4, 0),
}
for name, wanted in single.items():
    b = cases[name]["required-clear"]
    c = b["candidate"]
    assert (c["statusProof"]["contextStatus"], c["calendarProof"]["contextStatus"],
            c["disposition"], c["preApplyVeto"], c["quoteGateResult"], c["heldBefore"], c["reservedBuyAfter"]) == wanted
    assert c["heldBefore"] == c["heldAfter"] and not c["reservedBuyBefore"]
    if c["disposition"] == block_order:
        assert not c["nativeApplyCalled"] and c["nativeResult"] is None
    else:
        assert c["nativeApplyCalled"] and c["nativeResult"]["fill"] is None
        if c["disposition"] == native_cap:
            assert (c["nativeResult"]["outcome"], c["nativeResult"]["reason"],
                    c["nativeResult"]["workingOrder"]) == ("rejected", "potentialUnitCap", None)

c = cases["halt-preserves-native-cancel"]["required-clear"]
h = c["nativeHistory"]
assert [(x["heldAfter"], x["reservedBuyAfter"]) for x in h] == [(0, 4), (2, 2), (2, 2), (2, 0)]
for x in h[2:]:
    assert (x["quoteGateResult"], x["statusContext"], x["outcome"], x["fill"]) == ("marketHalted", "halted", "accepted", None)
request, confirmed = (x["order"] for x in h[2:])
assert (request["cancelPending"], request["filled"], request["canceled"], request["outstanding"]) == (True, 2, 0, 2)
assert (confirmed["cancelPending"], confirmed["filled"], confirmed["canceled"], confirmed["outstanding"]) == (False, 2, 2, 0)
assert c["nativeHistory"][2]["workingOrder"] == request and c["nativeHistory"][3]["workingOrder"] is None

tied = cases["same-tick-status-not-established"]["required-clear"]["candidate"]["statusProof"]
assert tied["statusReceiptId"] is None and tied["epochQuoteReceiptId"] is None
cached = cases["cached-quote-is-not-the-anchor"]["required-clear"]["candidate"]
assert cached["quoteReceiptId"] == "cached-retry" and cached["statusProof"]["epochQuoteReceiptId"] == "quote-1"

with tempfile.TemporaryDirectory() as td:
    p = Path(td) / "assay.json"
    p.write_bytes(fixture.read_bytes())
    assert run(p) == raw
    p.write_bytes(fixture.read_bytes() + b"\n")
    run(p, expected=1)
    raw_fixture["cases"][0]["candidate"]["anchorOrdinal"] += 1
    p.write_text(json.dumps(raw_fixture), encoding="utf-8")
    run(p, expected=1)
    run(Path("fixtures/synthetic-trading-status-timeline-v1.json"), expected=1)

usage = subprocess.run(command, capture_output=True, check=False)
assert usage.returncode == 2 and not usage.stdout and b"Usage:" in usage.stderr
print("PASS: required-only veto before native Apply, 10 cases/18 branches, same anchor and held-risk "
      "controls, actual reducing and halt cancel/confirm, scoped clocks/ties and no candidate fills.")
