"""Exercise authored entry scheduling in the real native simulator, not measured latency."""

from copy import deepcopy
from decimal import Decimal as D
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from verify_strategy_cost_sensitivity import digest, payload, pin, raw, run, fail

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"
STUDY = FIX / "synthetic-entry-latency-study.json"
PLAN = FIX / "synthetic-entry-latency-plan.json"
STUDY_SHA = "a3b425274c1acf7595c66ab441c7e0999847dfd94aca714f9207211dad78c6e9"
PLAN_SHA = "0879b78eb0c3b84c6bdf65d84564d84376648de7c502ad6dc9d25ce5cd5022c0"
REPORT_SHA = "862826e762f5ccc7d82b06807455e4b854c399e21f265987c02ff85fb6ff544a"
COST_SHA = "9e34f1d30ff891d22d0c7a531a6bd67efa4ab6bc4269469402c9e36ca66c6b64"


def invoke(dll, study=STUDY, plan=PLAN, study_sha=None, plan_sha=None, **opt):
    return run(dll, ["strategy-entry-latency", study, study_sha or pin(study), plan, plan_sha or pin(plan)], **opt)


def stage(temp, *, doc=None, study_bytes=None):
    study, plan = (temp / ("secret local file " + name) for name in ("study", "plan"))
    study.write_bytes(STUDY.read_bytes() if study_bytes is None else study_bytes)
    body = json.loads(PLAN.read_bytes()) if doc is None else deepcopy(doc)
    body["studySha256"] = pin(study)
    plan.write_bytes(raw(body))
    return study, plan


def key_rows(report):
    assert report["kind"] == "syntheticEntryLatencySensitivity"
    assert report["timing"] == "authoredTicksOnRecordedFixtureClockNotMeasured"
    assert report["syntheticOnly"] and report["descriptiveOnly"]
    assert not any(report[x] for x in ("sendsOrders", "invokesModels", "blindedHoldout", "rankingsComputed"))
    assert (report["nanosecondsPerTick"], report["quoteAgeMs"], report["entryWindowTicks"],
            report["exitTargetDelayTicks"], report["exitReceiptWindowTicks"]) == (100, 250, 20_000_000, 40_000_000, 30_000_000)
    assert (report["feePerFill"], report["slippagePerFill"]) == (D(".01"), D(".01"))
    return {(s["id"], c["id"], a["arm"]): a for s in report["sessions"] for c in s["cases"] for a in c["arms"]}


def for_arm(table, session, case, arm="fixedEntry"):
    return table[session, case, arm]


def lines(arm):
    return [arm[k]["line"] if arm[k] else None for k in ("opportunity", "entry", "exit")]


def compare_legacy(dll, rows):
    legacy = payload(run(dll, ["strategy-study", STUDY]))
    for ss in legacy["sessions"]:
        for a in ss["arms"]:
            z = for_arm(rows, ss["id"], "reference", a["arm"])
            assert lines(z) == [a[k]["line"] if a[k] is not None else None for k in ("intent", "entry", "exit")]
            for k in ("exitTargetAtUtc", "fillCount", "remainingUnits", "cashMovement", "feesPaid",
                      "slippagePaid", "realizedNet", "resolvedNet"):
                assert z[k] == a[k], (ss["id"], a["arm"], k)
            hypothetical = [m for m in a["marks"] if a["exit"] is None or m["line"] != a["exit"]["line"]]
            if not hypothetical:
                assert z["lastHypotheticalMark"] is None
            else:
                observed = z["lastHypotheticalMark"]
                assert observed["quote"]["line"] == hypothetical[-1]["line"]
                assert observed["hypotheticalNetLiquidation"] == hypothetical[-1]["netLiquidationPnl"]
    prior_study = FIX / "synthetic-strategy-study-v1.json"
    for mode, sha in [
        ("strategy-study", "da7565ac97454054cb6534bdafbf0d1529364e5b8b0e20d3a3fb2c4eb068d67e"),
        ("strategy-exit-audit", "9305f182d1145ecad60439bf88bd12bc2f6c12c278b598f4ab1daf769ce1ad81"),
        ("strategy-matched-report", "b6b9b6215356afaa86a94b852f3d0a4ec774a37801a82cac29e54313e82fc341"),
    ]:
        result = run(dll, [mode, prior_study])
        assert result.returncode == 0 and not result.stderr and digest(result.stdout) == sha
    study, plan = (FIX / f"synthetic-cost-sensitivity-{role}.json" for role in ("study", "plan"))
    result = run(dll, ["strategy-cost-sensitivity", study, pin(study), plan, pin(plan)])
    assert result.returncode == 0 and not result.stderr and digest(result.stdout) == COST_SHA


def baseline(dll, directory):
    assert pin(STUDY) == STUDY_SHA and pin(PLAN) == PLAN_SHA
    result = invoke(dll, study_sha=STUDY_SHA, plan_sha=PLAN_SHA)
    assert digest(result.stdout) == REPORT_SHA
    report = payload(result)
    unlike = invoke(dll, zone="America/New_York", cwd=directory)
    assert unlike.returncode == 0 and not unlike.stderr and unlike.stdout == result.stdout
    assert report["studySha256"] == STUDY_SHA and report["planSha256"] == PLAN_SHA
    assert report["referenceCaseId"] == "reference" and len(report["cases"]) == 8
    assert [x["id"] for x in report["cases"]] == sorted(x["id"] for x in report["cases"])
    table = key_rows(report)
    compare_legacy(dll, table)

    tapes = re.findall(rb'"quotes":(\[\n.*?\n\])', STUDY.read_bytes(), flags=re.S)
    for sess, tape in zip(report["sessions"], tapes, strict=True):
        assert sess["quoteTapeSha256"] == digest(tape)
        for c in sess["cases"]:
            for arm in c["arms"]:
                for key in ("opportunity", "entry", "exit"):
                    anchor = arm[key]
                    if anchor is not None:
                        original = tape.splitlines()[anchor["line"]].strip().removesuffix(b",")
                        assert anchor["rawQuoteSha256"] == digest(original)

    for arm in ("fixedEntry", "trailingBid"):
        ref = for_arm(table, "moved-entry", "reference", arm)
        segmented = for_arm(table, "moved-entry", "segmented", arm)
        transit = for_arm(table, "moved-entry", "transit", arm)
        assert lines(ref) == [3, 4, 9] and lines(segmented) == lines(transit) == [3, 7, 10]
        assert not segmented["opportunityAnchorChanged"] and segmented["entryAnchorChanged"] and segmented["exitAnchorChanged"]
        assert ref["schedule"]["originalReceiptCutoffAtUtc"] == segmented["schedule"]["originalReceiptCutoffAtUtc"]
        assert ref["exitTargetAtUtc"] == "2026-01-05T14:30:06.25Z"
        assert segmented["exitTargetAtUtc"] == "2026-01-05T14:30:06.35Z"
        assert segmented["exitReceiptCutoffAtUtc"] == "2026-01-05T14:30:09.35Z"
        assert segmented["entry"] == transit["entry"] and segmented["exit"] == transit["exit"]
        assert segmented["schedule"]["plannedRequestAtUtc"] == "2026-01-05T14:30:02.15Z"
        assert transit["schedule"]["plannedRequestAtUtc"] == "2026-01-05T14:30:02Z"
        assert segmented["schedule"]["orderAvailableInModelAtUtc"] == transit["schedule"]["orderAvailableInModelAtUtc"]
        assert segmented["resolvedNetDeltaFromReference"] == D("-.02")
        assert segmented["referenceEntryInThisCase"]["quote"] == ref["entry"]
        in_flight = segmented["firstInFlightEarlierSource"]
        assert in_flight["quote"]["line"] == 5 and in_flight["gateVerdict"] == "ready"
        assert in_flight["quote"]["eventAtUtc"] == "2026-01-05T14:30:02.26Z"
        assert in_flight["quote"]["receivedAtUtc"] == "2026-01-05T14:30:02.34Z"
        assert in_flight["decision"] == "sourceNotAfterModeledAvailability"
        assert in_flight["receiptByOriginalCutoff"] and in_flight["sourceAfterModeledAvailability"] is False
        exact_source = segmented["firstReadySourceAtAvailability"]
        assert exact_source["quote"]["line"] == 6  # Next admissible quote is in the same receipt bucket.
        assert exact_source["quote"]["receivedAtUtc"] == segmented["entry"]["receivedAtUtc"]
        # Line 8 was a second qualifying quote at the same receipt; line 7 precedes it physically.
        original_tape = json.loads(STUDY.read_bytes())["sessions"][0]["quotes"]
        assert original_tape[6]["receivedAtUtc"] == original_tape[7]["receivedAtUtc"]
        assert original_tape[6]["eventAtUtc"] < original_tape[7]["eventAtUtc"]
        assert segmented["postOpportunityRowsByDecision"] == [
            {"decision": "sourceNotAfterModeledAvailability", "rows": 3}, {"decision": "filled", "rows": 1}]

        before = for_arm(table, "only-cutoff", "one-before-final", arm)
        exact = for_arm(table, "only-cutoff", "on-final-tick", arm)
        assert lines(before) == [3, 4, None] and before["terminalState"] == "unresolvedAtSessionEnd"
        assert before["schedule"]["orderAvailableInModelAtUtc"].endswith("18.9999999Z")
        assert exact["schedule"]["state"] == "availableByCutoff"
        assert exact["schedule"]["orderAvailableInModelAtUtc"] == exact["schedule"]["originalReceiptCutoffAtUtc"]
        assert exact["firstReadySourceAtAvailability"]["quote"]["line"] == 4
        assert lines(exact) == [3, None, None] and exact["resolvedNet"] == 0
        assert exact["postOpportunityRowsByDecision"] == [
            {"decision": "receiptAfterOriginalCutoff", "rows": 1},
            {"decision": "sourceNotAfterModeledAvailability", "rows": 1}]

        at = for_arm(table, "moved-entry", "request-at-cutoff", arm)
        later_rule = for_arm(table, "moved-entry", "late-rule", arm)
        later_handoff = for_arm(table, "moved-entry", "late-handoff", arm)
        a, b, c = (x["schedule"] for x in (at, later_rule, later_handoff))
        assert a["plannedLocalAvailabilityAtUtc"] == b["plannedLocalAvailabilityAtUtc"] == c["plannedLocalAvailabilityAtUtc"]
        assert a["plannedLocalAvailabilityAtUtc"] == "2026-01-05T14:30:04.0000001Z"
        assert a["state"] == "requestedButAvailabilityAfterCutoff" and a["requestedInModelAtUtc"] == a["originalReceiptCutoffAtUtc"]
        assert b["state"] == c["state"] == "requestWithheldAfterCutoff"
        assert b["requestedInModelAtUtc"] is c["requestedInModelAtUtc"] is b["ruleReadyInModelAtUtc"] is None
        assert c["ruleReadyInModelAtUtc"] == "2026-01-05T14:30:03Z"
        assert all(t["orderAvailableInModelAtUtc"] is None for t in (a, b, c))
        assert all(x["entry"] is None and x["cashMovement"] == x["resolvedNet"] == 0 for x in (at, later_rule, later_handoff))

        blocked = for_arm(table, "native-blockers", "segmented", arm)
        assert lines(blocked) == [3, 10, 11]
        assert {r["gateVerdict"]: r["rows"] for r in blocked["postOpportunityQuoteGateBlocks"]} == {
            name: 1 for name in ("futureQuote", "staleQuote", "marketClosed", "sequenceGap", "snapshotRequired", "marketHalted")}
        absent = for_arm(table, "no-later-row", "segmented", arm)
        assert absent["schedule"] and not absent["postOpportunityRowsByDecision"]
        assert absent["terminalState"] == "intentUnfilled" and absent["resolvedNet"] == 0
        open_ref = for_arm(table, "open-without-mark", "reference", arm)
        flat_delay = for_arm(table, "open-without-mark", "segmented", arm)
        assert open_ref["cashMovement"] == D("-.04") and open_ref["remainingUnits"] == 1
        assert open_ref["resolvedNet"] is open_ref["lastHypotheticalMark"] is None
        assert open_ref["resolvedNetDeltaFromReference"] is flat_delay["resolvedNetDeltaFromReference"] is None
        assert flat_delay["resolvedNet"] == 0

    fixed = for_arm(table, "different-arms", "segmented")
    trail = for_arm(table, "different-arms", "segmented", "trailingBid")
    assert fixed["opportunity"]["line"] == 3 and trail["opportunity"]["line"] == 5
    assert fixed["schedule"]["originalReceiptCutoffAtUtc"] != trail["schedule"]["originalReceiptCutoffAtUtc"]
    for (_, _, arm), r in table.items():
        if arm == "noTrade":
            assert lines(r) == [None, None, None] and r["schedule"] is r["lastHypotheticalMark"] is None
            assert r["fillCount"] == r["cashMovement"] == r["resolvedNet"] == r["resolvedNetDeltaFromReference"] == 0

    paired = {(x["caseId"], x["split"], x["arm"]): x for x in report["paired"]}
    assert len(paired) == 8 * 2 * 3
    for (case, split, arm), group in paired.items():
        rows = [(s["id"], for_arm(table, s["id"], case, arm)["resolvedNetDeltaFromReference"])
                for s in report["sessions"] if s["split"] == split]
        known = [v for _, v in rows if v is not None]
        assert group["sessionCount"] == len(rows) and group["matchedResolvedSessions"] == len(known)
        assert group["unmatchedSessionIds"] == [s for s, v in rows if v is None]
        assert group["matchedResolvedDeltaSubtotal"] == (sum(known) if known else None)
        assert group["completePairedDelta"] == (sum(known) if len(known) == len(rows) else None)
    assert paired["segmented", "dev", "fixedEntry"]["matchedResolvedDeltaSubtotal"] == D("-.02")
    assert paired["segmented", "dev", "fixedEntry"]["completePairedDelta"] is None
    return report, result.stdout


def mutations(dll, temp, report):
    study_doc = json.loads(STUDY.read_bytes())
    window = study_doc["sessions"][0]
    final = window["quotes"][8]
    window["quotes"] = window["quotes"][:8] + [final]
    final["receivedAtUtc"] = final["eventAtUtc"] = "2026-01-05T14:30:09.3500000Z"
    study, plan = stage(temp, study_bytes=raw(study_doc))
    on_time = key_rows(payload(invoke(dll, study, plan)))
    assert lines(for_arm(on_time, "moved-entry", "segmented")) == [3, 7, 9]
    assert lines(for_arm(on_time, "moved-entry", "reference")) == [3, 4, None]
    final["receivedAtUtc"] = final["eventAtUtc"] = "2026-01-05T14:30:09.3500001Z"
    study, plan = stage(temp, study_bytes=raw(study_doc))
    off_time = key_rows(payload(invoke(dll, study, plan)))
    late = for_arm(off_time, "moved-entry", "segmented")
    before = for_arm(on_time, "moved-entry", "segmented")
    assert late["entry"] == before["entry"] and late["schedule"] == before["schedule"]
    assert late["exit"] is None and late["resolvedNet"] is None and late["remainingUnits"] == 1
    assert late["lastHypotheticalMark"]["quote"]["line"] == 9
    assert late["cashMovement"] == D("-.12")

    body = json.loads(PLAN.read_bytes())
    body["cases"].reverse()
    study, plan = stage(temp, doc=body)
    rerun = payload(invoke(dll, study, plan))
    assert rerun["planSha256"] != report["planSha256"]
    assert {k: v for k, v in rerun.items() if k != "planSha256"} == {k: v for k, v in report.items() if k != "planSha256"}
    body["cases"] = [c for c in body["cases"] if c["id"] in ("reference", "transit")]
    alt = next(c for c in body["cases"] if c["id"] == "transit")
    alt["localAvailabilityTransitTicks"] = 30_000_000
    study, plan = stage(temp, doc=body)
    assert len(payload(invoke(dll, study, plan))["cases"]) == 2

    # A true zero matched denominator must not become a numeric zero subtotal.
    only = json.loads(STUDY.read_bytes())
    only["sessions"] = [only["sessions"][1], only["sessions"][-1]]
    study, plan = stage(temp, study_bytes=raw(only))
    report = payload(invoke(dll, study, plan))
    group = next(p for p in report["paired"] if p["caseId"] == "reference" and p["split"] == "eval" and p["arm"] == "fixedEntry")
    assert group["matchedResolvedSessions"] == 0 and group["unmatchedSessionIds"] == ["open-without-mark"]
    assert group["matchedResolvedDeltaSubtotal"] is group["completePairedDelta"] is None


def bad_inputs(dll, temp):
    fail(invoke(dll, study_sha=PLAN_SHA, plan_sha=STUDY_SHA), b"plan digest mismatch")
    fail(invoke(dll, study_sha="a" * 64), b"does not bind")
    fail(run(dll, ["strategy-entry-latency", STUDY, STUDY_SHA, PLAN]), b"Usage:", code=2)
    study, plan = stage(temp)
    study.write_bytes(study.read_bytes() + b" ")
    fail(invoke(dll, study, plan, study_sha=STUDY_SHA), b"study digest mismatch")

    original = json.loads(PLAN.read_bytes())
    transforms = [
        lambda p: p["cases"][1].update(ruleReadyHoldoffTicks=30_000_001),
        lambda p: p["cases"][1].update(ruleReadyHoldoffTicks=1.0),
        lambda p: p["cases"][1].update(ruleReadyHoldoffTicks=-1),
        lambda p: p["cases"][1].update(ruleReadyHoldoffTicks=None),
        lambda p: p["cases"][1].update(ruleReadyHoldoffTicks="100"),
        lambda p: p["cases"][1].update(id="UPPER"),
        lambda p: p["cases"][1].update(id="reference"),
        lambda p: p["cases"][1].update(ruleReadyHoldoffTicks=0, requestHandoffHoldoffTicks=0, localAvailabilityTransitTicks=0),
        lambda p: p.update(referenceCaseId="transit"),
        lambda p: p.update(cases=p["cases"][:1]),
        lambda p: p.update(cases=p["cases"] + [dict(p["cases"][2], id="ninth")]),
        lambda p: p.update(schemaVersion=True),
        lambda p: p.update(protocol="real-provider"),
    ]
    for transform in transforms:
        obj = deepcopy(original)
        transform(obj)
        study, plan = stage(temp, doc=obj)
        fail(invoke(dll, study, plan))
    bad_plan = raw(original).replace(b'"ruleReadyHoldoffTicks":0', b'"ruleReadyHoldoffTicks":-0', 1)
    plan.write_bytes(bad_plan)
    fail(invoke(dll, study, plan))

    invalid_late = json.loads(STUDY.read_bytes())
    invalid_late["sessions"][-1]["quotes"][-1]["eventAtUtc"] = "2026-01-05T14:31:17.25000001Z"
    study, plan = stage(temp, study_bytes=raw(invalid_late))
    fail(invoke(dll, study, plan), b"invalid study input")

    study, plan = stage(temp)
    pipe = temp / "secret local file pipe"
    os.mkfifo(pipe)
    fail(invoke(dll, pipe, plan, study_sha=STUDY_SHA), b"bounded single-link regular study")
    fail(invoke(dll, study, pipe, plan_sha=pin(plan)), b"bounded single-link regular plan")
    alias = temp / "secret local file alias"
    alias.symlink_to(study)
    fail(invoke(dll, alias, plan, study_sha=STUDY_SHA), b"bounded single-link regular study")
    alias.unlink()
    empty = temp / "real"
    empty.mkdir()
    (empty / "study").write_bytes(study.read_bytes())
    alias.symlink_to(empty, target_is_directory=True)
    fail(invoke(dll, alias / "study", plan, study_sha=STUDY_SHA), b"without following links")


if __name__ == "__main__":
    dll = Path(sys.argv[1]).resolve()
    with TemporaryDirectory(prefix="egm-entry-latency-") as d:
        root = Path(d)
        original, report_bytes = baseline(dll, root)
        mutations(dll, root, original)
        bad_inputs(dll, root)
    if len(sys.argv) == 3:
        with Path(sys.argv[2]).open("xb") as dest:
            dest.write(report_bytes)
    print("PASS: authored local entry delays, native causal fills, hard cutoffs, unchanged later exit rules and exact report bindings")
