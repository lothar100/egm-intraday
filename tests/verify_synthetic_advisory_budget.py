"""Exercise the native synthetic advisory budget CLI and an actual callback entry spy."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_strategy_cost_sensitivity import digest, payload, pin, raw, run

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures/synthetic-advisory-budget-v1.json"
PLAN_ONE = ROOT / "fixtures/synthetic-advisory-budget-one-v1.json"
PLAN_TWO = ROOT / "fixtures/synthetic-advisory-budget-two-v1.json"
HOST = ROOT / "tests/hosts/AdvisoryBudgetSpy/AdvisoryBudgetSpy.csproj"
MODE = "synthetic-advisory-budget"
FIXTURE_SHA, ONE_SHA, TWO_SHA = "19900369867e9a44e574b37648ae18f7625fb054782cb30daa99bad056d0113e", "4b25b274c26738abd9da30805c542867bd73420fb9bfe0df3e949a064e0a3bb0", "e445a78ddb86a03ff046e38debf27ff2542123b51c23f086c567e7d70b278126"
REPORT_ONE_SHA, REPORT_TWO_SHA = "89674cd5933a9ebffa4b456e1558d0c123afd8b19cd601a14310207aea0cc6a0", "fdee6f5be79e7db279975a66aa41026242e1f176c9626295193dd756160e351b"
INSTRUMENT, VENUE, CLOCK = "DEMO", "VENUE-DEMO", "observerAlignedFixtureTicks"
RUN = "budget-chronology-v1"


def status(ordinal, seq, tick, phase="tradingResumed"):
    return dict(receiptId=f"status-{seq}", physicalOrdinal=ordinal, observerReceivedTick=tick, quote=None,
                status=dict(source="fixture-status", instrument=INSTRUMENT, venue=VENUE, scope="venue",
                            kind="snapshot" if seq == 1 else "delta", sourceEpoch=1, sourceSequence=seq,
                            sourceTick=tick, phase=phase))


def quote(ordinal, seq, tick, market="open", kind="snapshot", bid=100, ask=101):
    return dict(receiptId=f"quote-{seq}", physicalOrdinal=ordinal, observerReceivedTick=tick, status=None,
                quote=dict(source="fixture-quote", instrument=INSTRUMENT, venue=VENUE, sourceSequence=seq,
                           sourceTick=tick, kind=kind, bid=bid, ask=ask, marketStatus=market))


def calendar(ident, tick, fact, prior=None, cover=False):
    return dict(receiptId=f"calendar-{ident}", sequence=ident, publishedTick=tick, observerReceivedTick=tick,
                scope="DEMO-CALENDAR-FIXTURE", evidenceType="scheduleCalendar", fact=fact, calendarVersion=ident,
                replacesCalendarVersion=prior, coverageFromTick=0 if cover else None,
                coverageUntilExclusiveTick=80 if cover else None, scheduledTick=None, actualReleaseTick=None,
                postInputSourceTick=None)


def anchor(q):
    return dict(physicalOrdinal=q["physicalOrdinal"], receiptId=q["receiptId"], nativeLine=q["quote"]["sourceSequence"],
                sequence=q["quote"]["sourceSequence"], sourceTick=q["quote"]["sourceTick"], receiptTick=q["observerReceivedTick"])


def ack(id):
    return raw(dict(schemaVersion=1, kind="fixtureCallbackAcknowledgment", requestId=id)).decode().strip()


def request(q, id, *, reply=None, behavior="return", deadline=None, assessment=None, received=None, strategy="rule-example-v1"):
    at = q["observerReceivedTick"]
    return dict(observerTick=at, role="advisory", management=None,
                request=dict(id=id, strategyVersion=strategy, anchor=anchor(q),
                             deadlineTick=deadline if deadline is not None else at + 2,
                             assessmentTick=assessment if assessment is not None else at + 4,
                             script=dict(behavior=behavior, receiptTick=received if received is not None else (
                                 at + 1 if behavior == "return" else None),
                                 opaqueReply=ack(id) if reply is None and behavior == "return" else reply)))


def manage(q, role, type_, id, order, **attrs):
    origin = anchor(q)
    return dict(observerTick=origin["receiptTick"], role=role, request=None,
                management=dict(anchor=origin, action=dict(line=origin["nativeLine"], type=type_,
                                                           id=id, orderId=order, **attrs)))


def sample():
    start = status(1, 1, 1)
    buy, fill, timed, a, b, c = [quote(i + 1, i, tick) for i, tick in enumerate((2, 3, 5, 8, 12, 15), 1)]
    pause = status(8, 2, 17, "halted")
    cancel, confirm = quote(9, 7, 20, "halted"), quote(10, 8, 21, "halted")
    resume = status(11, 3, 22)
    reduce, reduce_fill = quote(12, 9, 23, bid=109, ask=110), quote(13, 10, 24, bid=110, ask=111)
    a_intent = request(a, "request-a")
    return dict(schemaVersion=1, kind="syntheticAdvisoryBudgetFixture", runId=RUN, clock=CLOCK,
                statusTape=dict(id="fixture-witness", instrument=INSTRUMENT, venue=VENUE, authorityScope="venue",
                                statusClockBasis=CLOCK, quoteClockBasis=CLOCK, queries=[],
                                observations=[start, buy, fill, timed, a, b, c, pause, cancel, confirm,
                                              resume, reduce, reduce_fill]),
                statusPolicy=dict(maxStatusAgeTicks=40, maxQuoteAgeTicks=10_000),
                calendar=dict(instrument=INSTRUMENT, venue=VENUE, clockBasis=CLOCK, mode="required",
                              coverageFromTick=0, coverageUntilExclusiveTick=80,
                              policy=dict(beforeScheduleTicks=2, afterScheduleTicks=2, maxCalendarAgeTicks=40,
                                          maxPostInputAgeTicks=10),
                              observations=[calendar(1, 1, "completeEmpty", cover=True),
                                            calendar(2, 5, "completeEmpty", 1, True)]),
                countOnlyPaperUnitCap=4,
                rows=[manage(buy, "historicalSeed", "submit", "seed", "seed-buy", side="buy", units=4),
                      manage(fill, "historicalSeed", "fill", "seed-partial", "seed-buy", units=3),
                      request(timed, "tied", behavior="error"), a_intent,
                      dict(deepcopy(a_intent), observerTick=9), request(b, "request-b", reply="{malformed-fixture-reply"),
                      request(c, "request-c", behavior="error"),
                      manage(cancel, "cancelLifecycle", "requestCancel", "cancel-seed", "seed-buy"),
                      manage(confirm, "cancelLifecycle", "confirmCancel", "confirm-seed", "seed-buy"),
                      manage(reduce, "reducing", "submit", "reduce", "sell-existing", side="sell", units=1),
                      manage(reduce_fill, "reducing", "fill", "reducing-fill", "sell-existing", units=1)])


def plan_for(fixt, cap, run_id=RUN):
    return dict(schemaVersion=1, kind="syntheticAdvisoryBudgetPlan", runId=run_id, fixtureSha256=digest(fixt), maxDispatches=cap)


def invoke(dll, p, f, *, pins=None, **kwargs):
    pp, fp = pins or (pin(p), pin(f))
    return run(dll, [MODE, p, pp, f, fp], **kwargs)


def reject(result, text=None, code=1):
    assert result.returncode == code and not result.stdout and result.stderr, result
    if text:
        assert text in result.stderr, result
    assert not any(v in result.stderr for v in (b"private input path", b"reply-secret", b"request-secret")), result


def stage(temp, fixture, cap, *, alter_plan=None, fixture_bytes=None, plan_bytes=None):
    f = temp / "private input path fixture.json"
    p = temp / "private input path plan.json"
    fb = raw(fixture) if fixture_bytes is None else fixture_bytes
    f.write_bytes(fb)
    plan = plan_for(fb, cap, fixture["runId"])
    if alter_plan:
        alter_plan(plan)
    p.write_bytes(raw(plan) if plan_bytes is None else plan_bytes)
    return p, f


def build_spy(temp):
    build = temp / "spy"
    nuget = temp / "NuGet.Config"
    nuget.write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    options = ["--artifacts-path", str(build)]
    for command in (["restore", str(HOST), *options, "--configfile", str(nuget), "-p:NuGetAudit=false"],
                    ["build", str(HOST), *options, "--no-restore", "-c", "Release", "--warnaserror",
                     "-p:UseSharedCompilation=false"]):
        result = subprocess.run(["dotnet", *command], check=False, timeout=25, capture_output=True, cwd=ROOT)
        assert result.returncode == 0, result.stdout + result.stderr
    return build / "bin/AdvisoryBudgetSpy/release/AdvisoryBudgetSpy.dll"


def spy(host, dll, p, f):
    result = subprocess.run(["dotnet", str(host), str(dll), str(p), pin(p), str(f), pin(f)], check=False,
                            timeout=8, stdin=subprocess.DEVNULL, capture_output=True)
    return payload(result)


def shape(result, cap):
    r = payload(result)
    assert set(r) == {"schemaVersion", "kind", "runId", "clock", "instrument", "venue", "nanosecondsPerTick",
                      "budgetScope", "maxDispatches", "usedDispatches", "requests", "nativeManagement",
                      "syntheticOnly", "noModelInference", "providerCallsMade", "advisoryOrderApplications",
                      "tradingAuthority"}
    assert r["schemaVersion"] == 1 and r["kind"] == "syntheticAdvisoryBudgetRehearsal"
    assert r["clock"] == CLOCK and r["instrument"] == INSTRUMENT and r["venue"] == VENUE
    assert r["nanosecondsPerTick"] == 100 and r["budgetScope"] == "oneFiniteRun" and r["maxDispatches"] == cap
    assert r["syntheticOnly"] is r["noModelInference"] is True and r["tradingAuthority"] is False
    assert r["providerCallsMade"] == r["advisoryOrderApplications"] == 0
    used = 0
    for row in r["requests"]:
        assert len(row["requestSha256"]) == 64 and row["usedBefore"] == used, row
        if row["routeStatus"] == "dispatchedToFixture":
            used += 1
            assert row["actualDispatchOrdinal"] == used and row["fixtureOutcome"] is not None
        else:
            assert row["actualDispatchOrdinal"] is row["fixtureOutcome"] is None
        assert row["usedAfter"] == used
    assert r["usedDispatches"] == used <= cap
    return r


def check_spy(r, host, dll, p, f, expected_ids):
    actual = spy(host, dll, p, f)
    calls = [[row["requestId"], row["requestSha256"]] for row in r["requests"] if row["actualDispatchOrdinal"] is not None]
    assert [row[0] for row in calls] == expected_ids
    assert actual == dict(calls=calls, reportBytes=len(invoke(dll, p, f).stdout), refused=False, errorType=None), actual


def baseline(dll, out, host):
    assert (pin(FIXTURE), pin(PLAN_ONE), pin(PLAN_TWO)) == (FIXTURE_SHA, ONE_SHA, TWO_SHA)
    assert json.loads(FIXTURE.read_bytes()) == sample()
    results = [invoke(dll, p, FIXTURE, pins=(ph, FIXTURE_SHA)) for p, ph in ((PLAN_ONE, ONE_SHA), (PLAN_TWO, TWO_SHA))]
    one, two = [shape(result, cap) for cap, result in enumerate(results, 1)]
    assert [digest(v.stdout) for v in results] == [REPORT_ONE_SHA, REPORT_TWO_SHA]
    for r, p, calls in ((one, PLAN_ONE, ["request-a"]), (two, PLAN_TWO, ["request-a", "request-b"])):
        check_spy(r, host, dll, p, FIXTURE, calls)
        assert r["runId"] == RUN
        rows = r["requests"]
        assert [x["requestId"] for x in rows] == ["tied", "request-a", "request-a", "request-b", "request-c"]
        want = ["inputVeto", "dispatchedToFixture", "duplicateTransport",
                "fixtureBudgetExhausted" if p == PLAN_ONE else "dispatchedToFixture", "fixtureBudgetExhausted"]
        assert [x["routeStatus"] for x in rows] == want
        assert rows[0]["gates"]["calendar"]["contextStatus"] == "calendarReceiptOrderUnproved"
        assert rows[0]["gates"]["nativeQuoteResult"] == "ready" and rows[0]["gates"]["status"]["noContextVeto"]
        assert rows[1]["fixtureOutcome"] == "fixtureAcknowledgmentOnly"
        assert rows[1]["gates"] == rows[2]["gates"] and rows[1]["requestSha256"] == rows[2]["requestSha256"]
        assert rows[2]["firstRowOrdinal"] == rows[1]["rowOrdinal"] != rows[2]["rowOrdinal"]
        assert rows[2]["observerTick"] == 9 and rows[2]["gates"]["anchor"]["receiptTick"] == 8
        if p == PLAN_TWO:
            assert rows[3]["fixtureOutcome"] == "malformedOrForeignReplyAbstain" and rows[3]["usedAfter"] == 2
    assert [x["requestSha256"] for x in one["requests"]] == [x["requestSha256"] for x in two["requests"]]
    assert one["nativeManagement"] == two["nativeManagement"]
    # Compare the actual emitted byte suffix for native history and fixed boundary
    # flags, not only decoded field equality.
    assert results[0].stdout.split(b'"nativeManagement":', 1)[1] == results[1].stdout.split(b'"nativeManagement":', 1)[1]
    native = one["nativeManagement"]
    assert [r["rowOrdinal"] for r in native] == [1, 2, 8, 9, 10, 11]
    assert [r["actionId"] for r in native] == ["seed", "seed-partial", "cancel-seed", "confirm-seed", "reduce", "reducing-fill"]
    assert [r["heldAfter"] for r in native] == [0, 3, 3, 3, 3, 2]
    assert [r["reservedBuyAfter"] for r in native] == [4, 1, 1, 0, 0, 0]
    assert native[2]["workingOrder"]["cancelPending"] and native[3]["workingOrder"] is None
    assert native[3]["order"]["lifecycle"] == "canceled" and native[3]["order"]["canceled"] == 1
    assert native[5]["fill"]["price"] == 110 and native[5]["fill"]["side"] == "sell"
    assert b"malformed-fixture-reply" not in results[1].stdout
    out.write_bytes(results[0].stdout)
    out.with_name("synthetic-advisory-budget-two.json").write_bytes(results[1].stdout)


def scenarios(dll, temp, host):
    def check(f, cap, expected):
        p, path = stage(temp, f, cap)
        report = shape(invoke(dll, p, path), cap)
        check_spy(report, host, dll, p, path, expected)
        return report

    original = sample()
    r = check(original, 0, [])
    assert [x["routeStatus"] for x in r["requests"]] == [
        "inputVeto", "fixtureBudgetExhausted", "duplicateTransport", "fixtureBudgetExhausted", "fixtureBudgetExhausted"]
    a, b, c = 3, 5, 6
    original_result = check(original, 2, ["request-a", "request-b"])
    req = original_result["requests"][1]
    native = original_result["nativeManagement"]

    for behavior, received, opaque, expected in [
        ("return", 8, ack("request-a"), "fixtureAcknowledgmentOnly"),
        ("return", 9, ack("request-a"), "fixtureAcknowledgmentOnly"),
        ("return", 7, ack("request-a"), "beforeDispatchAbstain"),
        ("return", 10, "reply-secret invalid JSON", "lateReceiptAbstain"),
        ("return", 11, ack("request-a"), "lateReceiptAbstain"),
        ("return", 13, "reply-secret invisible", "missingAtAssessmentAbstain"),
        ("return", 9, "", "malformedOrForeignReplyAbstain"),
        ("return", 9, ack("foreign-reply"), "malformedOrForeignReplyAbstain"),
        ("return", 9, '{"schemaVersion":1,"kind":"fixtureCallbackAcknowledgment","requestId":"request-a","odds":0}', "malformedOrForeignReplyAbstain"),
        ("return", 9, '{"schemaVersion":1,"kind":"fixtureCallbackAcknowledgment","requestId":"request-a","requestId":"request-a"}', "malformedOrForeignReplyAbstain"),
        ("missing", None, None, "missingAtAssessmentAbstain"),
        ("error", None, None, "fixtureErrorAbstain"),
    ]:
        f = deepcopy(original)
        for index in (a, a+1):
            f["rows"][index]["request"]["script"] = dict(behavior=behavior, receiptTick=received, opaqueReply=opaque)
        result = check(f, 1, ["request-a"])
        assert result["requests"][1]["requestSha256"] == req["requestSha256"]
        assert result["requests"][1]["fixtureOutcome"] == expected
        assert result["requests"][2]["fixtureOutcome"] is None and result["requests"][2]["usedAfter"] == 1
        assert result["requests"][3]["routeStatus"] == "fixtureBudgetExhausted"
        assert result["nativeManagement"] == native

    f = deepcopy(original)
    f["rows"][b]["request"]["strategyVersion"] = "other-strategy-v1"
    result = check(f, 3, ["request-a", "request-b", "request-c"])
    assert result["requests"][3]["requestSha256"] != original_result["requests"][3]["requestSha256"]
    assert result["requests"][4]["fixtureOutcome"] == "fixtureErrorAbstain"
    assert result["nativeManagement"] == native

    f = deepcopy(original)
    f["rows"].insert(c+1, dict(deepcopy(f["rows"][a]), observerTick=16))
    result = check(f, 2, ["request-a", "request-b"])
    row = result["requests"][-1]
    assert row["observerTick"] == 16 and row["routeStatus"] == "duplicateTransport"
    assert row["gates"]["anchor"]["receiptTick"] == 8 and row["usedBefore"] == row["usedAfter"] == 2
    assert row["actualDispatchOrdinal"] is row["fixtureOutcome"] is None

    # Required absence and optional unknown are independent and visibly
    # different, with the same genuine Ready native quote in both versions.
    f = deepcopy(original)
    f["calendar"]["observations"] = []
    required = check(f, 3, [])
    assert required["requests"][1]["gates"]["calendar"]["contextStatus"] == "missingScheduleCalendar"
    assert required["requests"][1]["gates"]["nativeQuoteResult"] == "ready"
    f["calendar"]["mode"] = "optional"
    opt = check(f, 2, ["tied", "request-a"])
    assert opt["requests"][1]["gates"]["calendar"] == dict(contextStatus="missingScheduleCalendar",
                                                           entryEffect="unchanged", calendarReceiptId=None)
    assert opt["requests"][1]["routeStatus"] == "dispatchedToFixture"
    assert opt["nativeManagement"] == required["nativeManagement"] == native

    # The exact quote is Ready yet same-tick status cannot establish cross-source precedence.
    f = deepcopy(original)
    obs = f["statusTape"]["observations"]
    status_tie = status(5, 2, 8)
    obs.insert(4, status_tie)
    for i, row in enumerate(obs, 1):
        row["physicalOrdinal"] = i
        if row["status"] is not None and row["observerReceivedTick"] > 8:
            row["status"]["sourceSequence"] += 1
            row["receiptId"] = f'status-{row["status"]["sourceSequence"]}'
    for row in f["rows"]:
        selected = row.get("request") or row.get("management")
        prior = selected["anchor"]
        if prior["physicalOrdinal"] >= 5:
            prior["physicalOrdinal"] += 1
    result = check(f, 2, ["request-b", "request-c"])
    proved = result["requests"][1]["gates"]
    assert proved["nativeQuoteResult"] == "ready"
    assert proved["status"]["contextStatus"] == "statusReceiptOrderUnproved" and not proved["status"]["noContextVeto"]

    # A native bad quote and the independent status quote-epoch latch keep
    # physical identity while preventing callback execution.
    f = deepcopy(original)
    f["statusTape"]["observations"][4]["quote"].update(bid=120, ask=119)
    f["statusTape"]["observations"][5]["quote"]["kind"] = "update"
    result = check(f, 2, ["request-c"])
    a_p, b_p = (result["requests"][i]["gates"] for i in (1, 3))
    assert a_p["nativeQuoteResult"] == "invalidPrices" and not a_p["status"]["noContextVeto"]
    assert b_p["nativeQuoteResult"] == "snapshotRequired" and not b_p["status"]["noContextVeto"]

    # Future quote/calendar appended after all observed cuts leaves every
    # prior native/route row and digest byte-identical, without whole pin fields.
    p, path = stage(temp, original, 2)
    exact = invoke(dll, p, path).stdout
    f = deepcopy(original)
    f["statusTape"]["observations"].append(quote(14, 11, 29, bid=151, ask=152))
    f["calendar"]["observations"].append(calendar(3, 31, "unavailable", 2))
    p, path = stage(temp, f, 2)
    assert invoke(dll, p, path).stdout == exact and pin(path).encode() not in exact and pin(p).encode() not in exact

    # Changing admission policy separately does not change the already bound
    # request. Changing the visible raw native quote does.
    f = deepcopy(original)
    f["statusTape"]["observations"][4]["quote"].update(bid=99, ask=101)
    p, path = stage(temp, f, 2)
    current = shape(invoke(dll, p, path), 2)
    assert current["requests"][1]["requestSha256"] != req["requestSha256"]


def invalid_cases(dll, temp, host):
    original = sample()
    private = temp / "private input path assorted"
    private.mkdir()
    fifo = private / "feed"
    os.mkfifo(fifo)
    symlink = private / "link"
    symlink.symlink_to(FIXTURE)
    directory_link = private / "base"
    directory_link.symlink_to(FIXTURE.parent, target_is_directory=True)
    for path in (fifo, symlink, directory_link / FIXTURE.name, private):
        reject(invoke(dll, PLAN_ONE, path, pins=(ONE_SHA, FIXTURE_SHA)))
    for pins in (("0"*64, FIXTURE_SHA), (ONE_SHA.upper(), FIXTURE_SHA), (FIXTURE_SHA, ONE_SHA), (ONE_SHA, TWO_SHA)):
        reject(invoke(dll, PLAN_ONE, FIXTURE, pins=pins))
    reject(run(dll, [MODE]), b"Usage:", code=2)

    def assure_zero(p, f):
        reject(invoke(dll, p, f))
        observed = spy(host, dll, p, f)
        assert observed["calls"] == [] and observed["reportBytes"] == 0 and observed["refused"], observed
        assert observed["errorType"] in ("SyntheticAdvisoryBudgetRefusal", "CostStudyRefusal", "InvalidDataException", "JsonException"), observed

    for edit in [
        lambda f: f["rows"][-1]["management"]["anchor"].update(sequence=11),
        lambda f: f["rows"][-1]["management"]["anchor"].update(receiptId="changed-unused"),
        lambda f: f["rows"][-1]["management"]["anchor"].update(nativeLine=9),
        lambda f: f["rows"][-1]["management"]["anchor"].update(sourceTick=22),
        lambda f: f["rows"][-1].update(observerTick=0),
        lambda f: f["rows"][-1].update(role="request-secret"),
        lambda f: f["rows"][-1].update(role="historicalSeed"),
        lambda f: f["rows"][-1].update(unknown="request-secret"),
        lambda f: f["rows"][-1]["management"]["action"].update(units=2),
        lambda f: f["rows"][-1]["management"]["action"].update(orderId="request-secret"),
        lambda f: f["rows"][-1]["management"]["action"].update(id="seed-partial"),
        lambda f: f["rows"][6]["request"].update(deadlineTick=15),
        lambda f: f["rows"][6]["request"].update(assessmentTick=16),
        lambda f: f["rows"][6]["request"]["script"].update(behavior="external"),
        lambda f: f["rows"][6]["request"]["script"].update(behavior="missing", receiptTick=17),
        lambda f: f["rows"][6]["request"]["anchor"].update(physicalOrdinal=6),
        lambda f: f["rows"][4]["request"].update(strategyVersion="changed-retry"),
        lambda f: f["rows"][4]["request"]["script"].update(opaqueReply="reply-secret"),
        lambda f: f["rows"].append(dict(deepcopy(f["rows"][3]), observerTick=26,
                                              request=dict(f["rows"][3]["request"], deadlineTick=11))),
        lambda f: f["rows"].extend([None] * 65),
        lambda f: f["calendar"].update(venue="WRONG"),
        lambda f: f["calendar"].update(instrument="OTHER"),
        lambda f: f["calendar"].update(clockBasis="comparisonUnproven"),
        lambda f: f["calendar"]["observations"].append(calendar(3, 30, "invalid", 2)),
        lambda f: f["statusTape"].update(queries=None),
        lambda f: f["statusTape"]["observations"][-1]["quote"].update(source="other-source"),
        lambda f: f["statusTape"]["observations"][-1]["quote"].update(venue="venue-demo"),
        lambda f: f["statusTape"]["observations"][-1]["quote"].update(instrument="OTHER"),
        lambda f: f["statusTape"]["observations"][-1]["quote"].update(bid=1e-9),
        lambda f: f["statusTape"]["observations"].append(status(14, 4, 30, phase="review")),
        lambda f: f["statusTape"]["observations"].append(dict(status(14, 4, 30), status=dict(
            status(14, 4, 30)["status"], source="other-status"))),
    ]:
        f = deepcopy(original)
        edit(f)
        assure_zero(*stage(temp, f, 2))
    for edit in [
        lambda p: p.update(fixtureSha256="0"*64), lambda p: p.update(runId="wrong-run"),
        lambda p: p.update(maxDispatches=True), lambda p: p.update(maxDispatches=-1),
        lambda p: p.update(maxDispatches=17), lambda p: p.update(extra="request-secret"),
    ]:
        assure_zero(*stage(temp, original, 2, alter_plan=edit))
    data = raw(original)
    for malformed in (
        data + b"\xff", data + b"{}", b"["*13 + b"]"*13, b" " * ((128<<10) + 1),
        data.replace(b'"kind":', b'"kind":"x","kind":', 1),
    ):
        assure_zero(*stage(temp, original, 2, fixture_bytes=malformed))
    assure_zero(*stage(temp, original, 2, plan_bytes=b" " * ((4<<10) + 1)))


def main():
    dll, out = map(Path, sys.argv[1:])
    with TemporaryDirectory(prefix="egm-advisory-budget-") as temporary:
        temp = Path(temporary)
        host = build_spy(temp)
        baseline(dll, out, host)
        scenarios(dll, temp, host)
        invalid_cases(dll, temp, host)
    print("PASS synthetic advisory budget: callback entry spy, exact gates and debit, native management parity, no effects on refusal")


if __name__ == "__main__":
    main()
