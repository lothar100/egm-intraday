"""Test immutable synthetic schedule and actual release evidence at independent historical cutoffs."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from verify_recorded_forecast import sha
from verify_recorded_preflight import expect, run

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/"fixtures/synthetic-event-window-v1.json"
MODE="synthetic-event-window-review"
PIN="968981a14d9b261cd5a7be400c6c191f524ea10ae953eca77485204347720012"
CLEAR={"beforeObservedEventWindow","explicitCompleteEmpty","postReleaseInputFreshInFixture"}


def enc(v):
    return json.dumps(v,separators=(",",":")).encode()


def evaluate(dll, fixture, out):
    raw=expect(run(dll, MODE, FIXTURE),0)
    assert sha(raw)==PIN
    report=json.loads(raw)
    assert report["kind"]=="syntheticEventWindowReview" and report["schemaVersion"]==1
    assert report["syntheticOnly"] and report["requiredEvidenceType"]=="scheduleCalendar"
    assert report["thresholdScope"]=="authoredFixtureOnly" and report["providerCallsMade"]==0
    assert report["fixturePolicy"]==fixture["fixturePolicy"] == dict(beforeScheduleTicks=2,afterScheduleTicks=3,
                                                                      maxCalendarAgeTicks=20,maxPostInputAgeTicks=3)
    assert not any(report[k] for k in ("actualCalendarVerified","executionActionsGenerated","tradingAuthority"))
    assert b"fixtureSha256" not in raw and b"observations" not in raw and b"receiptCount" not in raw

    expected=[
        ["beforeObservedEventWindow","withinObservedEventWindow","withinObservedEventWindow","beforeObservedEventWindow",
         "beforeObservedEventWindow","withinObservedEventWindow","withinObservedEventWindow","postReleaseInputNotObserved",
         "postReleaseInputFreshInFixture","postReleaseInputFreshInFixture","stalePostReleaseInput","staleScheduleCalendar"],
        ["explicitCompleteEmpty","queriedIntervalNotFullyCovered","queriedIntervalNotFullyCovered"],
        ["explicitCompleteEmpty","unavailable","incomplete"],
        ["explicitCompleteEmpty","explicitCompleteEmpty","staleScheduleCalendar"],
        ["explicitCompleteEmpty","conflicted","conflicted"],
        ["missingScheduleCalendar","incomplete","withinObservedEventWindow","conflicted"],
        ["postReleaseInputFreshInFixture","actualReleaseNotObserved"],
        ["missingScheduleCalendar","beforeObservedEventWindow"],
        ["missingScheduleCalendar"],
        ["explicitCompleteEmpty","staleScheduleCalendar","unavailable"],
    ]
    for upstream,c,want in zip(fixture["cases"],report["cases"],expected,strict=True):
        assert c["id"]==upstream["id"] and c["mode"]==upstream["mode"]
        assert [r["contextStatus"] for r in c["decisions"]]==want
        for row,q,status in zip(c["decisions"],upstream["queries"],want,strict=True):
            assert (row["queryId"],row["asOfTick"],row["fromTick"],row["untilExclusiveTick"])==(
                q["id"],q["asOfTick"],q["fromTick"],q["untilExclusiveTick"])
            effect = ("unchanged" if c["mode"]=="optional" else
                      "noVetoFromThisContextOnly" if status in CLEAR else "vetoNewRiskFromThisContext")
            assert row["entryEffect"] == effect
            assert not any(row[k] for k in ("auditReviewSuppressed","reducingEvidenceReviewSuppressed","entriesAuthorized"))
            for field in ("observedCalendar","observedActualRelease","observedPostInput","firstObservedConflict"):
                evidence=row[field]
                assert evidence is None or evidence in upstream["observations"] and evidence["observerReceivedTick"]<=q["asOfTick"]
    a,b,c,d,e,f,g,h,i,j=report["cases"]
    by_cut={v["asOfTick"]:v for v in a["decisions"]}
    assert by_cut[20]["observedCalendar"]["calendarVersion"]==1 and by_cut[20]["observedCalendar"]["scheduledTick"]==20
    assert by_cut[20]["observedActualRelease"] is None and by_cut[20]["observedPostInput"] is None
    assert (by_cut[18]["windowFromTick"],by_cut[18]["windowUntilExclusiveTick"])==(18,23)
    assert (by_cut[21]["observedCalendar"]["publishedTick"],by_cut[21]["observedCalendar"]["observerReceivedTick"])==(15,21)
    assert (by_cut[28]["windowFromTick"],by_cut[28]["windowUntilExclusiveTick"])==(28,33)
    assert (by_cut[33]["observedActualRelease"]["actualReleaseTick"],by_cut[33]["observedActualRelease"]["observerReceivedTick"])==(30,31)
    assert by_cut[33]["observedPostInput"] is None
    assert by_cut[34]["observedPostInput"]["postInputSourceTick"]==33
    assert [x["observedCalendar"]["calendarVersion"] for x in c["decisions"]]==[1,2,3]
    assert {x["observedCalendar"]["observerReceivedTick"] for x in d["decisions"]}=={10}
    assert [x["firstObservedConflict"] and x["firstObservedConflict"]["receiptId"] for x in e["decisions"]]==[None,"e2","e2"]
    assert e["decisions"][1]["observedCalendar"]["receiptId"]=="e1"
    assert g["decisions"][0]["observedActualRelease"]["calendarVersion"]==1
    assert g["decisions"][1]["observedActualRelease"] is None and g["decisions"][1]["observedPostInput"] is None
    assert h["decisions"][0]["observedCalendar"] is None
    assert h["decisions"][1]["observedCalendar"]["calendarVersion"]==2
    assert b["decisions"][0]["observedCalendar"]["evidenceType"]=="scheduleCalendar"
    assert i["decisions"][0]["observedCalendar"] is None
    assert expect(run(dll,MODE,FIXTURE,env=dict(os.environ,TZ="Pacific/Honolulu")),0)==raw
    (out/"synthetic-event-window.json").write_bytes(raw)
    return raw


def adversarial(dll, fixture):
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        path=folder/"event.json"
        def call(value):
            path.write_bytes(value if isinstance(value,bytes) else enc(value))
            return run(dll,MODE,path)
        def isolated(case):
            return dict(fixture,cases=[case])

        a=fixture["cases"][0]
        # Same exact query and prefix; no digest/clock/inventory leak from future calendar, release or input.
        query=dict(a["queries"][2])
        with_future=isolated(dict(a,queries=[query]))
        absent=isolated(dict(a,queries=[query],observations=a["observations"][:1]))
        assert expect(call(with_future),0)==expect(call(absent),0)
        query2=next(q for q in a["queries"] if q["asOfTick"]==33)
        assert expect(call(isolated(dict(a,queries=[query2]))),0)==expect(
            call(isolated(dict(a,queries=[query2],observations=a["observations"][:-1]))),0)

        # A properly observed complete-empty correction withdraws the schedule prospectively only.
        withdrawn=deepcopy(a)
        withdrawn["queries"]=a["queries"][2:4]
        withdrawn["observations"]=withdrawn["observations"][:2]
        withdrawn["observations"][1].update(fact="completeEmpty",scheduledTick=None)
        r=json.loads(expect(call(isolated(withdrawn)),0))["cases"][0]["decisions"]
        assert [x["contextStatus"] for x in r]==["withinObservedEventWindow","explicitCompleteEmpty"]
        # A newer empty claim for only one portion cannot borrow the previous version's coverage.
        withdrawn["observations"][1].update(coverageFromTick=10,coverageUntilExclusiveTick=30)
        r=json.loads(expect(call(isolated(withdrawn)),0))["cases"][0]["decisions"]
        assert r[1]["contextStatus"]=="queriedIntervalNotFullyCovered"

        # Known early release does not create clearance ahead of the scheduled window.
        early=deepcopy(a)
        early["queries"]=[dict(a["queries"][0], asOfTick=25)]
        early["observations"][2].update(actualReleaseTick=24,publishedTick=24,observerReceivedTick=25)
        hit=json.loads(expect(call(isolated(early)),0))["cases"][0]["decisions"][0]
        assert hit["contextStatus"]=="actualReleaseBeforeScheduledWindow" and hit["entryEffect"]=="vetoNewRiskFromThisContext"

        for i,delta,marker in [
            (0,{"scope":"other"},b"foreign"),
            (0,{"publishedTick":13},b"foreign"),
            (0,{"receiptId":""},b"foreign"),
            (0,{"evidenceType":"other"},b"Unsupported"),
            (0,{"evidenceType":"actualRelease"},b"bind a known"),
            (0,{"fact":"completeEmpty"},b"correctly typed"),
            (0,{"coverageFromTick":21},b"correctly typed"),
            (1,{"sequence":3},b"regressed"),
            (1,{"observerReceivedTick":11,"publishedTick":10},b"regressed"),
            (1,{"calendarVersion":3},b"immutable version"),
            (1,{"replacesCalendarVersion":None},b"immutable version"),
            (1,{"receiptId":"e1"},b"Conflicting event receipt"),
            (2,{"actualReleaseTick":32},b"independently bind"),
            (2,{"calendarVersion":3},b"independently bind"),
            (2,{"coverageFromTick":0},b"independently bind"),
            (3,{"postInputSourceTick":30},b"bind the independently"),
            (3,{"postInputSourceTick":34},b"bind the independently"),
            (3,{"calendarVersion":1},b"bind the independently"),
        ]:
            bad=deepcopy(fixture)
            bad["cases"][0]["observations"][i].update(delta)
            expect(call(bad),1,marker)
        # Even an already known version's second receipt must pass predecessor validation.
        # It is structurally malformed at both cutoffs, not a hidden-but-well-formed future fact.
        bad_lineage=deepcopy(a)
        prior=bad_lineage["observations"][1]
        bad_lineage["observations"].append(dict(prior,receiptId="new-id-bad-parent",sequence=5,
                                               observerReceivedTick=40,replacesCalendarVersion=99))
        for sample_cut in (20,40):
            bad_lineage["queries"]=[dict(a["queries"][2],asOfTick=sample_cut)]
            expect(call(isolated(bad_lineage)),1,b"immutable version predecessor")
        # A correctly bound same-version claim from the same cutoff can still report a real conflict.
        bad_lineage["observations"][-1].update(replacesCalendarVersion=1,publishedTick=16,scheduledTick=31)
        bound=json.loads(expect(call(isolated(bad_lineage)),0))["cases"][0]["decisions"][0]
        assert bound["contextStatus"]=="conflicted" and bound["observedCalendar"]["scheduledTick"]==30

        bad=deepcopy(fixture)
        bad["cases"][-1]["queries"].append(dict(bad["cases"][-1]["queries"][0], id="bad-late",asOfTick=59))
        expect(call(bad),1,b"queried half-open")
        bad=deepcopy(fixture)
        bad["cases"][-1]["mode"]="auto"
        expect(call(bad),1,b"case")
        bad=deepcopy(fixture)
        bad["cases"][-1]["queries"]*=33
        expect(call(bad),1,b"case")
        bad=deepcopy(fixture)
        bad["fixturePolicy"]["maxCalendarAgeTicks"]=0
        expect(call(bad),1,b"explicit fixture-only")
        expect(call(b'{"schemaVersion":1,"schemaVersion":1,"cases":[]}'),1,b"failed")
        expect(call(FIXTURE.read_bytes()+b" "*(128<<10)),1,b"eventWindowFixtureByteLimit")
        expect(run(dll,MODE),2,b"Usage:")
        legacy=folder/MODE
        legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes())
        r=subprocess.run(["dotnet",str(dll),MODE,"--max-quote-age-ms","250"],cwd=folder,capture_output=True,timeout=12)
        assert b'"line":1' in expect(r,0)


if __name__=="__main__":
    dll,out=(Path(p).resolve(strict=True) for p in sys.argv[1:])
    fixture=json.loads(FIXTURE.read_bytes())
    raw=evaluate(dll,fixture,out)
    adversarial(dll,fixture)
    print(f"PASS: synthetic causal calendar and separate realized evidence, optional neutrality, no hidden future or authority; SHA-256 {sha(raw)}")
