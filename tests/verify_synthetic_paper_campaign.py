"""Actual multi-session native cash reconciliation with independent synthetic observations."""
from copy import deepcopy
from fractions import Fraction
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from verify_strategy_cost_sensitivity import digest, payload, pin, raw, run
from verify_synthetic_paper_cost_basis import (
    action, call as fifo_call, fixture as fifo_fixture, native_ledger, plan_for as fifo_plan,
    quote, scenario_for, tape, PLAN as FIFO_PLAN, TAPE as FIFO_TAPE, SCENARIO as FIFO_SCENARIO, REPORT_SHA as FIFO_REPORT,
)

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "fixtures/synthetic-campaign-v1"
MODE = "synthetic-paper-campaign"
UID = "chronological-paper-v1"
UNITS = "fictionalQuoteUnits"
REPORT_SHA = "35ad67a15b2d7797a6ede2228e2bf5045450c102c1ddecf4399e5868e12be8e7"
DAY_NAMES = ("day-one", "day-two", "day-three", "day-four", "day-five", "day-six", "day-seven", "day-eight")
DATES = tuple(f"2026-01-{n:02}" for n in range(5, 13))
CONTROL_NAMES = ("campaign-plan.json", "external-flows.json", "book-observations.json", "child-pins.json")


def pretty(x):
    return (json.dumps(x, indent=2) + "\n").encode()


def flat_trade(qty=2, buy="10", sell="9.5"):
    q = [quote(1, 10, buy), quote(2, 20, sell)]
    a = [action(1, "submit", "seed", "B1", side="buy", units=qty), action(1, "fill", "b1", "B1", units=qty),
         action(2, "submit", "sell", "S1", side="sell", units=qty), action(2, "fill", "s1", "S1", units=qty)]
    return q, a


def use_date(rows, date):
    return [dict(row, eventAtUtc=date+row["eventAtUtc"][10:], receivedAtUtc=date+row["receivedAtUtc"][10:]) for row in rows]


def base_models():
    return [(*fifo_fixture(sale_units=4, sale_price="13", close=True), "0.1"),
            (*flat_trade(), "0.25"), ([quote(1, 10, "10")], [], "0")]


def child(dll, root, i, model, *, ledger_edit=None, quote_bytes=None, date=None):
    session, dated = DAY_NAMES[i], date or DATES[i]
    rawq, acts, fee = model
    fifo, q, s, l = (root / session / f for f in ("fifo-plan.json", "quotes.jsonl", "scenario.json", "ledger.jsonl"))
    fifo.parent.mkdir(parents=True, exist_ok=True)
    t = tape(use_date(rawq, dated)) if quote_bytes is None else quote_bytes
    sc = pretty(scenario_for(t, acts))
    q.write_bytes(t)
    s.write_bytes(sc)
    native = native_ledger(dll, q, s) if t != b"\xef\xbb\xbf" else b'{"claimed":"complete"}\n'
    if ledger_edit:
        native = ledger_edit(native)
    l.write_bytes(native)
    fifo.write_bytes(pretty(fifo_plan(t, sc, native, fee, fixtureDateUtc=dated)))
    return dict(sessionId=session, dateUtc=DATES[i],
                localFiles=dict(plan=f"{session}/fifo-plan.json", quotes=f"{session}/quotes.jsonl",
                                scenario=f"{session}/scenario.json", ledger=f"{session}/ledger.jsonl"),
                pins=dict(planSha256=pin(fifo), quoteSha256=pin(q), scenarioSha256=pin(s), ledgerSha256=pin(l)))


def event(id, kind, amount):
    return dict(flowId=id, kind=kind, amount=amount)


def observation(i, amount):
    return dict(observationId=f"check-{i}", afterSessionCount=i, sessionId=DAY_NAMES[i-1] if i else None, bookedCash=amount)


def control_wires(days, *, opening="100", flows=None, observations=None):
    if flows is None:
        flows = [[event("initial-deposit", "deposit", "500")], [event("separate-withdrawal", "withdrawal", "50")]]
        flows += [[] for _ in days[2:]]
    if observations is None:
        observations = [observation(0, "100"), observation(1, "606"), observation(2, "554")]
        observations += [observation(i, "554") for i in range(3, len(days)+1)]
    flow_data = dict(schemaVersion=1, kind="syntheticCampaignExternalFlows", campaignId=UID, units=UNITS,
                     days=[dict(sessionId=d["sessionId"], dateUtc=d["dateUtc"], events=e) for d,e in zip(days, flows, strict=True)])
    checkpoints = dict(schemaVersion=1, kind="syntheticCampaignBookObservations", campaignId=UID, units=UNITS,
                       observations=observations)
    registry = dict(schemaVersion=1, kind="syntheticCampaignChildPins", campaignId=UID,
                    sessions=[{v: deepcopy(d[v]) for v in ("sessionId","dateUtc","pins")} for d in days])
    plan = dict(schemaVersion=1, kind="syntheticPaperCampaignPlan", campaignId=UID, units=UNITS,
                openingBookedCash=opening, days=days)
    return plan, flow_data, checkpoints, registry


def bind(root, wires, *, alter_plan=None, raw_controls=None):
    p, f, c, r = (root / name for name in CONTROL_NAMES)
    plan, *rest = wires
    a, b, d = (pretty(obj) for obj in rest) if raw_controls is None else raw_controls
    f.write_bytes(a); c.write_bytes(b); r.write_bytes(d)
    plan = deepcopy(plan)
    plan.update(flowTapeSha256=digest(a), checkpointTapeSha256=digest(b), childPinsSha256=digest(d))
    if alter_plan:
        alter_plan(plan)
    p.write_bytes(pretty(plan))
    return p, f, c, r


def invoke(dll, paths, root, *, pins=None, **kw):
    args = [elt for pair in zip(paths, pins if pins else map(pin, paths), strict=True) for elt in pair]
    return run(dll, [MODE, *args, root], **kw)


def successful(resp):
    report = payload(resp)
    assert report["schemaVersion"] == 1 and report["kind"] == "syntheticPaperCampaignCashReconciliation"
    assert report["campaignId"] == UID and report["units"] == UNITS and report["instrument"] == "DEMO"
    assert report["basis"] == "independentFlatRunsBeforeSessionFlows"
    assert report["syntheticOnly"] is True
    for key in ("currencyAssigned", "holdingsCarried", "intradaySolvencyTested", "accountEquityCalculated",
                "returnCalculated", "reservesCalculated", "transfersPerformed", "tradingAuthority"):
        assert report[key] is False
    rows = report["rows"]
    assert 3 <= len(rows) <= 9 and [r["afterSessionCount"] for r in rows] == list(range(len(rows)))
    assert (rows[0]["sessionId"], rows[0]["dateUtc"], rows[0]["nativeSession"]) == (None, None, None)
    assert report["verifiedCompleteProjection"] == rows[-1]["verifiedThroughPrefix"]
    opening = Fraction(report["openingBookedCash"])
    d = w = Fraction(0)
    trade = Fraction(0)
    verified = True
    first_missing = first_mismatch = first_exposure = None
    for i,row in enumerate(rows):
        if i:
            assert (row["sessionId"], row["dateUtc"]) == (DAY_NAMES[i-1], DATES[i-1])
            for flow in row["beforeSessionFlows"]:
                if flow["kind"] == "deposit":
                    d += Fraction(flow["amount"])
                else:
                    w += Fraction(flow["amount"])
            s = row["nativeSession"]
            if s["heldUnits"] or s["workingOrder"] is not None:
                assert s["standaloneFullSessionNet"] is None
                trade = None
                if first_exposure is None:
                    first_exposure = i
            else:
                assert s["standaloneFullSessionNet"] == s["standaloneRealizedNet"] == s["standaloneNetCashMovement"]
                assert s["unmarkedAcquisitionBasis"] == "0"
                if trade is not None:
                    trade += Fraction(s["standaloneFullSessionNet"])
        else:
            assert not row["beforeSessionFlows"]
        fun = row["cumulativeFunding"]
        assert list(map(Fraction, (fun["deposits"], fun["withdrawals"], fun["netContributions"]))) == [d, w, d-w]
        cp = row["checkpoint"]
        if cp["status"] == "missing" and first_missing is None:
            first_missing = i
        if trade is None:
            assert row["completeNativeNet"] is row["projectedBookedCash"] is cp["observedMinusProjected"] is None
            assert cp["status"] in ("notComputable", "missing")
        else:
            assert Fraction(row["completeNativeNet"]) == trade
            calculated = opening+d-w+trade
            assert Fraction(row["projectedBookedCash"]) == calculated
            if cp["status"] == "missing":
                assert cp["observedBookedCash"] is cp["observedMinusProjected"] is None
            else:
                residual = Fraction(cp["observedBookedCash"]) - calculated
                assert Fraction(cp["observedMinusProjected"]) == residual
                assert cp["status"] == ("matched" if residual == 0 else "mismatch")
                if residual != 0 and first_mismatch is None:
                    first_mismatch = i
        verified = verified and cp["status"] == "matched"
        assert row["verifiedThroughPrefix"] is verified
    assert report["firstMissingCheckpointAfterSessionCount"] == first_missing
    assert report["firstMismatchAfterSessionCount"] == first_mismatch
    assert report["firstUnresolvedExposureAfterSessionCount"] == first_exposure
    return report


def refusal(result, text=None, code=1):
    assert result.returncode == code and not result.stdout and result.stderr, result
    if text:
        assert text in result.stderr, result
    assert b"private campaign input" not in result.stderr and b"bad-correlation" not in result.stderr, result


def baseline(dll, root, report):
    folder = root / "checked-in"
    shutil.copytree(DEMO, folder)
    for name in DAY_NAMES[:2]:
        child_dir = folder / name
        native = native_ledger(dll, child_dir/"quotes.jsonl", child_dir/"scenario.json")
        (child_dir/"ledger.jsonl").write_bytes(native)
    control = tuple(folder / n for n in CONTROL_NAMES)
    response = invoke(dll, control, folder)
    data = successful(response)
    assert digest(response.stdout) == REPORT_SHA
    assert invoke(dll, control, folder, zone="America/New_York", cwd=root).stdout == response.stdout
    assert [r["projectedBookedCash"] for r in data["rows"]] == ["100", "606", "554"]
    assert [r["completeNativeNet"] for r in data["rows"]] == ["0", "6", "4"]
    assert [r["cumulativeFunding"]["netContributions"] for r in data["rows"]] == ["0", "500", "450"]
    assert [r["nativeSession"]["standaloneFullSessionNet"] for r in data["rows"][1:]] == ["6", "-2"]
    assert data["verifiedCompleteProjection"]
    assert b"checked-in" not in response.stdout and b'"localFiles"' not in response.stdout
    report.write_bytes(response.stdout)
    return data


def scenarios(dll, root, baseline_data):
    models = base_models()
    days = [child(dll, root, i, model) for i,model in enumerate(models[:2])]
    wires = control_wires(days)
    f = bind(root, wires)
    r = successful(invoke(dll, f, root))
    assert [row["nativeSession"] for row in r["rows"]] == [row["nativeSession"] for row in baseline_data["rows"]]

    cases = [
        (["101", "606", "554"], ["mismatch", "matched", "matched"], (None,0), [False,False,False]),
        ([None, "606", "554"], ["missing", "matched", "matched"], (0,None), [False,False,False]),
        (["100", None, "554"], ["matched", "missing", "matched"], (1,None), [True,False,False]),
        (["100", "607", "554"], ["matched", "mismatch", "matched"], (None,1), [True,False,False]),
    ]
    for values, labels, firsts, verified in cases:
        control = bind(root, control_wires(days, observations=[observation(i,v) for i,v in enumerate(values) if v is not None]))
        variant = successful(invoke(dll, control, root))
        assert [r["checkpoint"]["status"] for r in variant["rows"]] == labels
        assert [r["projectedBookedCash"] for r in variant["rows"]] == ["100","606","554"]
        assert [r["verifiedThroughPrefix"] for r in variant["rows"]] == verified
        assert (variant["firstMissingCheckpointAfterSessionCount"], variant["firstMismatchAfterSessionCount"]) == firsts
    changed = bind(root, control_wires(days, flows=[[event("different-deposit","deposit","501")],
                                                      [event("separate-withdrawal","withdrawal","50")]]))
    changed_report = successful(invoke(dll, changed, root))
    assert [row["completeNativeNet"] for row in changed_report["rows"]] == ["0","6","4"]
    assert [row["projectedBookedCash"] for row in changed_report["rows"]] == ["100","607","555"]
    assert [row["checkpoint"]["observedMinusProjected"] for row in changed_report["rows"]] == ["0","-1","-1"]

    days.append(child(dll, root, 2, models[2]))
    extending = successful(invoke(dll, bind(root, control_wires(days)), root))
    assert extending["rows"][:3] == r["rows"]
    assert extending["provenance"] != r["provenance"]
    assert extending["rows"][3]["nativeSession"]["standaloneFullSessionNet"] == "0"

    # Replacing a child with a new same-date flat native input with a
    # quote-only suffix changes provenance, not campaign arithmetic.
    changed_q, acts, fee = models[1]
    changed_days = [days[0], child(dll, root, 1, ([*changed_q,quote(3,30,"15")], acts, fee))]
    quote_extension = successful(invoke(dll, bind(root, control_wires(changed_days)), root))
    for old, new in zip(r["rows"], quote_extension["rows"], strict=True):
        assert old["checkpoint"] == new["checkpoint"]
        for key in ("completeNativeNet","projectedBookedCash","cumulativeFunding","verifiedThroughPrefix"):
            assert old[key] == new[key]
    assert quote_extension["rows"][2]["nativeSession"]["pins"] != r["rows"][2]["nativeSession"]["pins"]

    # Large native P&L and minimum-decimal external amount must survive
    # aggregation even when the result cannot be represented by .NET decimal.
    maxq, maxp = 2**31-1, 79228162514264337593543950335
    tiny = "0.0000000000000000000000000001"
    days2 = [child(dll, root, 0, (*flat_trade(qty=maxq,buy="1",sell=str(maxp)), "0")),
             child(dll, root, 1, models[1])]
    control = bind(root, control_wires(days2, opening="0", flows=[[event("small","deposit",tiny)],[]],
                                      observations=[observation(0,"0"),observation(1,"0"),observation(2,"0")]))
    large = successful(invoke(dll,control,root))
    expected = maxq*(maxp-1)
    assert Fraction(large["rows"][1]["projectedBookedCash"]) == expected+Fraction(tiny)
    assert Fraction(large["rows"][1]["checkpoint"]["observedMinusProjected"]) == -expected-Fraction(tiny)
    assert Fraction(large["rows"][2]["projectedBookedCash"]) == expected-2+Fraction(tiny)

    maximum = [child(dll, root, i, models[i] if i<2 else models[2]) for i in range(8)]
    full = successful(invoke(dll,bind(root,control_wires(maximum)),root))
    assert full["rows"][:3] == r["rows"] and len(full["rows"]) == 9
    assert full["rows"][-1]["projectedBookedCash"] == "554" and full["verifiedCompleteProjection"]
    too_many = deepcopy(maximum)
    too_many.append(too_many[-1])
    extra = bind(root,control_wires(too_many, observations=[observation(0,"100")]))
    refusal(invoke(dll,extra,root),b"declared inventory")


def unresolved_cases(dll, root):
    models = base_models()
    for position in ("open", "working", "confirmed"):
        if position == "open":
            open_model = (*fifo_fixture(), "0.5")
        else:
            before = [action(1,"submit","held-future","B1",side="buy",units=3),
                      action(1,"requestCancel","cancel-intent","B1")]
            if position == "confirmed":
                before.append(action(1,"confirmCancel","completion","B1"))
            open_model = ([quote(1,10,"11")],before,"0.5")
        days = [child(dll,root,0,open_model),child(dll,root,1,models[1])]
        f = bind(root, control_wires(days, observations=[observation(0,"100"),observation(1,"600"),observation(2,"548")]))
        result = successful(invoke(dll,f,root))
        first, second = result["rows"][1:]
        assert second["nativeSession"]["standaloneFullSessionNet"] == "-2"
        assert second["cumulativeFunding"]["netContributions"] == "450"
        if position == "open":
            assert first["nativeSession"]["heldUnits"] == 2
            assert first["nativeSession"]["standaloneRealizedNet"] == "-2"
            assert first["nativeSession"]["standaloneNetCashMovement"] == "-27"
            assert first["nativeSession"]["unmarkedAcquisitionBasis"] == "25"
        elif position == "working":
            assert first["nativeSession"]["heldUnits"] == 0 and first["nativeSession"]["workingOrder"]["cancelPending"]
            assert first["nativeSession"]["workingOrder"]["outstanding"] == 3
        else:
            assert [row["projectedBookedCash"] for row in (first,second)] == ["600","548"]
            assert result["verifiedCompleteProjection"]
            continue
        assert first["completeNativeNet"] is second["completeNativeNet"] is None
        assert [row["checkpoint"]["status"] for row in (first,second)] == ["notComputable","notComputable"]
        assert [row["checkpoint"]["observedBookedCash"] for row in (first,second)] == ["600","548"]
        assert result["firstUnresolvedExposureAfterSessionCount"] == 1
        assert result["firstMismatchAfterSessionCount"] is None

    # A freshly repinned but forged final ledger after real open exposure
    # still refuses the entire report, including all earlier valid rows.
    d = [child(dll,root,0,(*fifo_fixture(),"0.5")),child(dll,root,1,models[1],
         ledger_edit=lambda v: v.replace(b'"price":10',b'"price":11',1))]
    refusal(invoke(dll,bind(root,control_wires(d)),root),b"ledger mismatch")

    days = [child(dll,root,0,(*fifo_fixture(),"0.5")),child(dll,root,1,models[1])]
    f = bind(root,control_wires(days,observations=[observation(0,"99"),observation(2,"548")]))
    result = successful(invoke(dll,f,root))
    assert (result["firstMismatchAfterSessionCount"],result["firstMissingCheckpointAfterSessionCount"],
            result["firstUnresolvedExposureAfterSessionCount"]) == (0,1,1)
    assert [row["checkpoint"]["status"] for row in result["rows"]] == ["mismatch","missing","notComputable"]


def invalid_cases(dll, root):
    days = [child(dll,root,i,m) for i,m in enumerate(base_models()[:2])]
    f = bind(root,control_wires(days))
    pins = tuple(map(pin,f))
    for i in range(len(f)):
        swapped = list(pins)
        swapped[i] = "0"*64
        refusal(invoke(dll,f,root,pins=swapped))
    refusal(run(dll,[MODE]),b"Usage:",code=2)

    def wrong(index, edit):
        wires = control_wires(deepcopy(days))
        edit(wires[index])
        return invoke(dll, bind(root,wires), root)
    for ix, edit in [
        (0,lambda p:p.update(openingBookedCash="-1")), (0,lambda p:p.update(openingBookedCash=None)),
        (0,lambda p:p.update(units="USD")), (0,lambda p:p.update(campaignId="Other")),
        (0,lambda p:p["days"][0]["localFiles"].update(ledger="../escape")),
        (0,lambda p:p["days"][0]["localFiles"].update(ledger="day-one//ledger.jsonl")),
        (0,lambda p:p["days"][0]["localFiles"].update(ledger="day-one/FIFO-PLAN.JSON")),
        (0,lambda p:p["days"][0]["localFiles"].update(ledger="/tmp/absolute")),
        (0,lambda p:p["days"][0]["localFiles"].update(ledger="day-one/space file")),
        (0,lambda p:p["days"][0]["localFiles"].update(ledger="day-one/*.json")),
        (1,lambda p:p.update(campaignId="bad-correlation")),
        (1,lambda p:p["days"].pop()), (1,lambda p:p["days"].reverse()),
        (1,lambda p:p["days"][1]["events"].append(event("initial-deposit","withdrawal","1"))),
        (1,lambda p:p["days"][0]["events"][0].update(amount="0")), (1,lambda p:p["days"][0]["events"][0].update(amount="-1")),
        (1,lambda p:p["days"][0]["events"][0].update(amount=None)), (1,lambda p:p["days"][0]["events"][0].update(kind="profit")),
        (1,lambda p:p["days"][0]["events"].extend(event(f"e-{i}","deposit","1") for i in range(16))),
        (2,lambda p:p["observations"][1].update(afterSessionCount=0)),
        (2,lambda p:p["observations"][1].update(sessionId="bad-correlation")),
        (2,lambda p:p["observations"][1].update(bookedCash="606.00")),
        (2,lambda p:p["observations"][1].update(bookedCash=606)),
        (2,lambda p:p["observations"][1].update(bookedCash=None)),
        (2,lambda p:p["observations"][1].update(observationId="check-0")),
        (2,lambda p:p["observations"].reverse()),
        (3,lambda p:p["sessions"][0]["pins"].update(ledgerSha256="0"*64)),
        (3,lambda p:p["sessions"].reverse()),
    ]:
        refusal(wrong(ix,edit))
    f = bind(root,control_wires(days))
    special = root/"day-two"/"fake"
    fifo = root/"day-two"/"ledger.jsonl"
    os.mkfifo(special)
    bad_days = deepcopy(days)
    bad_days[1]["localFiles"]["ledger"] = "day-two/fake"
    refusal(invoke(dll,bind(root,control_wires(bad_days)),root),b"single-link regular")
    special.unlink()
    special.symlink_to(fifo)
    refusal(invoke(dll,bind(root,control_wires(bad_days)),root))
    special.unlink()
    os.link(fifo,special)
    refusal(invoke(dll,bind(root,control_wires(bad_days)),root),b"single-link regular")
    special.unlink()
    f=bind(root,control_wires(days))
    refusal(invoke(dll,f,root/".."/root.name))
    bom = [days[0],child(dll,root,1,([quote(1,10,"1")],[],"0"),quote_bytes=b"\xef\xbb\xbf")]
    refusal(invoke(dll,bind(root,control_wires(bom)),root))
    wrong_date = [days[0],child(dll,root,1,base_models()[1],date="2026-01-07")]
    refusal(invoke(dll,bind(root,control_wires(wrong_date)),root),b"native child date")
    duplicate_dates = deepcopy(wrong_date)
    duplicate_dates[1]["dateUtc"] = duplicate_dates[0]["dateUtc"]
    refusal(invoke(dll,bind(root,control_wires(duplicate_dates)),root),b"distinct chronological")
    duplicate_ids = deepcopy(wrong_date)
    duplicate_ids[1]["sessionId"] = duplicate_ids[0]["sessionId"]
    refusal(invoke(dll,bind(root,control_wires(duplicate_ids)),root),b"distinct chronological")
    f = bind(root,control_wires(days))
    f[2].write_bytes(f[2].read_bytes()+b"{}")
    refusal(invoke(dll,f,root))


def old_parity(dll, root):
    ledger = root/"old-ledger.jsonl"
    ledger.write_bytes(native_ledger(dll,FIFO_TAPE,FIFO_SCENARIO))
    r = fifo_call(dll,(FIFO_PLAN,FIFO_TAPE,FIFO_SCENARIO,ledger))
    assert r.returncode == 0 and not r.stderr and digest(r.stdout) == FIFO_REPORT


def main():
    dll, out = map(Path,sys.argv[1:])
    with TemporaryDirectory(prefix="egm-paper-campaign-") as tmp:
        root = Path(tmp)
        baseline_data = baseline(dll,root,out)
        for test in (scenarios, unresolved_cases, invalid_cases, old_parity):
            case = root / f"private campaign input-{test.__name__}"
            case.mkdir()
            if test is scenarios:
                test(dll,case,baseline_data)
            else:
                test(dll,case)
    print("PASS synthetic native paper campaign: exact contribution and fill arithmetic, sticky separate checkpoints and exposure gaps")


if __name__=="__main__":
    main()
