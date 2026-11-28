#!/usr/bin/env python3
"""Actual CLI, curated cutoff oracles and fail-closed/causality controls for both tapes."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

dll = sys.argv[1]
reports = Path(sys.argv[2])
fixtures = [Path("fixtures") / f"synthetic-trading-status-{name}-v1.json"
            for name in ("timeline", "scope")]
command = ["dotnet", dll, "synthetic-trading-status-review"]
ready = "resumedWithFreshQuoteInFixture"
pending = "postResumptionQuoteNotObserved"
tied = "notStrictlyAfterStatusBarrier"
quote_bad = "postResumptionQuoteNotReady"
quote_old = "stalePostResumptionQuote"

def run(path, expected=0, env=None):
    result = subprocess.run([*command, str(path)], check=False, capture_output=True, env=env)
    assert result.returncode == expected, (result.returncode, result.stderr.decode(errors="replace"), path)
    if expected:
        assert not result.stdout and b"Synthetic trading-status review failed" in result.stderr, result
    else:
        assert not result.stderr and result.stdout.endswith(b"\n"), result.stderr
    return result.stdout

def absolute(result):
    assert not result["tradingAuthority"] and not result["executionActionsGenerated"]
    assert result["providerCallsMade"] == 0 and not result["actualVenueStatusVerified"]
    assert result["syntheticOnly"] and result["fixturePolicy"] == {"maxStatusAgeTicks": 20, "maxQuoteAgeTicks": 5}
    assert result["thresholdScope"] == "authoredFixtureOnly" and result["timeUnit"] == "fixture100nsTick"
    for case in result["cases"]:
        for d in case["decisions"]:
            assert not any(d[k] for k in ("auditReviewSuppressed", "reducingEvidenceReviewSuppressed", "entriesAuthorized"))
            assert d["entryEffect"] == ("noVetoFromThisContextOnly" if d["contextStatus"] == ready
                                        else "vetoNewRiskFromThisContext")
            for evidence in ("lastDescriptiveQuote", "lastEpochQuote"):
                if d[evidence] is not None:
                    assert d[evidence]["observation"]["observerReceivedTick"] <= d["asOfTick"]
            if d["historicalLastAcceptedStatus"]:
                assert d["historicalLastAcceptedStatus"]["observerReceivedTick"] <= d["asOfTick"]
            if d["statusFault"]:
                assert d["statusFault"]["observerReceivedTick"] <= d["asOfTick"]
            if d["contextStatus"] == ready:
                e = d["lastEpochQuote"]
                s = d["historicalLastAcceptedStatus"]
                assert e["gateResult"] == "ready" and e["barrierRejection"] is None
                assert s["status"]["phase"] == "tradingResumed" and not d["statusFault"]
                assert d["quoteBarrierTick"] < e["observation"]["observerReceivedTick"]
                assert d["quoteBarrierTick"] < e["observation"]["quote"]["sourceTick"]
                assert e["observation"]["quote"]["sourceTick"] + 5 >= d["asOfTick"]
                assert s["status"]["sourceTick"] + 20 >= d["asOfTick"]

observed = {}
for fixture in fixtures:
    raw = run(fixture)
    assert raw == run(fixture, env={**os.environ, "TZ": "America/New_York"})
    data = json.loads(raw)
    absolute(data)
    for case in data["cases"]:
        assert case["id"] not in observed
        observed[case["id"]] = {d["asOfTick"]: d for d in case["decisions"]}
    reports.joinpath(fixture.name.replace("-v1", "")).write_bytes(raw)

oracle = {
    "quote-is-not-trading": {
        0: pending, 1: ready, 4: "halted", 5: "halted", 6: "paused", 7: "paused",
        8: "displayOnly", 9: "displayOnly", 10: "displayOnly", 11: tied, 12: tied,
        13: quote_bad, 14: ready, 18: ready, 19: ready, 20: quote_old,
        21: "unknown", 22: "unknown", 23: "closed", 24: "closed",
    },
    "snapshot-before-deltas": {
        1: "statusSnapshotRequired", 2: "statusSnapshotRequired", 3: pending, 4: quote_bad, 5: ready,
        6: "statusSequenceGap", 7: "statusSequenceGap", 8: "statusSequenceGap", 9: "statusSequenceGap",
        10: pending, 11: tied, 12: ready, 13: "statusSequenceConflict", 14: "statusSequenceConflict",
        15: tied, 16: ready,
    },
    "status-conflict-and-regression": {
        1: pending, 2: pending, 3: ready, 4: ready, 5: "statusSequenceConflict",
        6: "statusSequenceConflict", 7: pending, 8: ready, 9: "statusCursorRegression",
        10: pending, 11: ready, 12: ready, 13: "statusSourceNotIncreasing",
        14: pending, 15: ready, 16: ready,
    },
    "quote-domain-veto": {
        1: ready, 2: "quoteCursorConflict", 3: ready, 4: ready, 5: quote_bad, 7: quote_bad,
        8: quote_bad, 9: quote_bad, 13: quote_bad, 14: ready, 15: quote_bad, 16: ready,
        17: "quoteCursorRegression", 18: "epochQuoteSourceNotIncreasing", 19: ready,
    },
    "venue-a-only": {0: pending, 1: ready, 2: ready, 3: "halted", 5: "halted"},
    "venue-b-only": {0: pending, 1: ready, 2: ready, 3: ready, 5: ready},
    "security-over-venue-a": {0: pending, 1: ready, 2: ready, 3: ready, 5: "halted"},
    "security-over-venue-b": {0: pending, 1: ready, 2: ready, 3: ready, 5: "halted"},
    "status-clock-unproven": dict.fromkeys((0, 1, 5),"statusClockComparisonUnproven"),
    "quote-clock-unproven": {0: "quoteClockComparisonUnproven", 1: "quoteClockComparisonUnproven",
                             3: "halted", 5: "halted"},
    "foreign-is-not-coverage": dict.fromkeys((0, 1, 2, 3), "statusNotObserved"),
    "idle-status-and-quote-expiry": {
        0: pending, 1: ready, 6: ready, 7: quote_old, 8: quote_old, 19: quote_old, 20: quote_old,
        21: "statusExpiredBeforeDelta", 25: "statusExpiredBeforeDelta", 26: "statusExpiredBeforeDelta",
        27: pending, 28: ready, 33: ready, 34: quote_old, 40: quote_old, 44: ready,
        49: ready, 50: quote_old, 60: quote_old, 61: "staleStatus",
    },
    "bad-snapshot-starts-no-epoch": {1: "statusSourceAfterReceipt", 2: "statusSourceAfterReceipt",
                                    22: "statusSourceAfterReceipt", 23: pending, 24: ready},
    "stale-first-snapshot": {22: "staleStatusOnReceipt", 23: "staleStatusOnReceipt", 24: pending, 25: ready},
}
assert {case: {t: d["contextStatus"] for t, d in ds.items()}
        for case, ds in observed.items()} == oracle

timeline = observed["quote-is-not-trading"]
assert timeline[9]["lastDescriptiveQuote"]["gateResult"] == "ready" and timeline[9]["lastEpochQuote"] is None
assert timeline[10]["historicalLastAcceptedStatus"]["status"]["phase"] == "displayOnly"
for t in (11, 12, 13, 14, 18, 19, 20):
    assert (timeline[t]["quoteEpoch"], timeline[t]["quoteBarrierTick"]) == (2, 11)
assert timeline[11]["lastEpochQuote"]["observation"]["observerReceivedTick"] == 11
assert timeline[12]["lastEpochQuote"]["observation"]["quote"]["sourceTick"] == 10
assert timeline[13]["lastEpochQuote"]["gateResult"] == "snapshotRequired"
for t in (14, 18, 19, 20):
    assert timeline[t]["lastEpochQuote"]["observation"]["receiptId"] == "ready-first"
    assert timeline[t]["lastEpochQuote"]["observation"]["observerReceivedTick"] == 14

gap = observed["snapshot-before-deltas"]
assert [gap[t]["quoteEpoch"] for t in (2, 3, 9, 10, 14, 15)] == [0, 1, 1, 2, 2, 3]
for t in (6, 7, 8, 9):
    assert gap[t]["historicalLastAcceptedStatus"]["status"]["sourceSequence"] == 2
    assert gap[t]["statusFault"]["observerReceivedTick"] == 6
    assert gap[t]["lastEpochQuote"] is None and gap[t]["quoteBarrierTick"] is None
assert gap[10]["historicalLastAcceptedStatus"]["status"]["sourceEpoch"] == 2
assert gap[10]["lastDescriptiveQuote"]["gateResult"] == "ready" and gap[10]["lastEpochQuote"] is None
conflict = observed["status-conflict-and-regression"]
assert conflict[5]["historicalLastAcceptedStatus"]["status"]["phase"] == "tradingResumed"
assert conflict[5]["statusFault"] == conflict[6]["statusFault"]
assert conflict[13]["historicalLastAcceptedStatus"]["status"]["sourceSequence"] == 1
assert conflict[15]["lastEpochQuote"] == conflict[16]["lastEpochQuote"]

quotes = observed["quote-domain-veto"]
assert quotes[2]["lastDescriptiveQuote"]["gateResult"] == "sequenceConflict"
assert quotes[3]["lastEpochQuote"] == quotes[4]["lastEpochQuote"]
for t, result in {5: "futureQuote", 7: "snapshotRequired", 8: "invalidPrices",
                  9: "marketHalted", 13: "staleQuote", 15: "sequenceGap"}.items():
    assert quotes[t]["lastEpochQuote"]["gateResult"] == result
assert quotes[17]["lastDescriptiveQuote"]["gateResult"] == "outOfOrder"
assert quotes[18]["lastEpochQuote"]["gateResult"] is None

assert observed["status-clock-unproven"][1]["lastDescriptiveQuote"]["gateResult"] == "ready"
assert observed["status-clock-unproven"][1]["historicalLastAcceptedStatus"] is None
assert observed["quote-clock-unproven"][1]["historicalLastAcceptedStatus"]["status"]["phase"] == "tradingResumed"
assert observed["quote-clock-unproven"][1]["lastDescriptiveQuote"] is None
assert observed["venue-a-only"][3]["historicalLastAcceptedStatus"]["status"]["venue"] == "VENUE-A"
assert observed["security-over-venue-b"][5]["historicalLastAcceptedStatus"]["status"]["venue"] is None
ages = observed["idle-status-and-quote-expiry"]
assert ages[20]["historicalLastAcceptedStatus"]["observerReceivedTick"] == 0
for t in (7, 8, 20):
    assert ages[t]["lastEpochQuote"]["observation"]["observerReceivedTick"] == 1
for t in (21, 25, 26):
    assert ages[t]["statusFault"]["observerReceivedTick"] == 21
    assert ages[t]["historicalLastAcceptedStatus"]["observerReceivedTick"] == 0
assert ages[27]["statusFault"] is None and ages[27]["quoteBarrierTick"] == 27

with tempfile.TemporaryDirectory() as td:
    path = Path(td) / "authored-control.json"
    def evaluate(body, expected=0):
        path.write_text(json.dumps(body), encoding="utf-8")
        return run(path, expected)

    # Every early case has identical output with its valid future physically absent.
    for fixture in fixtures:
        with_future = json.loads(fixture.read_bytes())
        for c in with_future["cases"]:
            c["queries"] = c["queries"][:3]
        without_future = copy.deepcopy(with_future)
        for c in without_future["cases"]:
            cut = max(q["asOfTick"] for q in c["queries"])
            c["observations"] = [e for e in c["observations"] if e["observerReceivedTick"] <= cut]
        assert evaluate(with_future) == evaluate(without_future)

    base = json.loads(fixtures[0].read_bytes())
    base["cases"] = base["cases"][:1]
    base["cases"][0]["queries"] = base["cases"][0]["queries"][:1]
    tape = base["cases"][0]["observations"]
    last = copy.deepcopy(tape[-1])
    # Fail atomically even if a malformed suffix won't appear at the query.
    def reject(edit):
        body = copy.deepcopy(base)
        edit(body["cases"][0]["observations"], body)
        evaluate(body, 1)
    reject(lambda rows, _: rows[-1].update(physicalOrdinal=len(rows) + 2))
    reject(lambda rows, _: rows[-1].update(observerReceivedTick=0))
    reject(lambda rows, _: rows[-1].update(receiptId=rows[1]["receiptId"]))
    reject(lambda rows, _: rows[-1].update(quote=None))
    reject(lambda rows, _: rows[-2]["status"].update(scope="security"))
    reject(lambda rows, _: rows[-2]["status"].update(phase="halt-pause"))
    reject(lambda rows, _: rows[-1]["quote"].update(kind=0))
    reject(lambda rows, _: rows[-1]["quote"].update(marketStatus="open,halted"))
    reject(lambda rows, _: rows[-1]["quote"].update(unexpected=1))
    reject(lambda _, body: body["cases"][0].update(statusClockBasis="assumed-via-source"))
    assert tape[-1] == last

    # A novel quote far after recovery but with precisely the old barrier source remains vetoed.
    body = copy.deepcopy(base)
    case = body["cases"][0]
    case["observations"] = case["observations"][:9]
    row = copy.deepcopy(tape[9])
    row["observerReceivedTick"] = 15
    case["observations"].append(row)
    case["queries"] = [{"id": "later-receipt", "asOfTick": 15}]
    d = json.loads(evaluate(body))["cases"][0]["decisions"][0]
    assert d["contextStatus"] == tied and d["lastDescriptiveQuote"]["gateResult"] == "ready"

    # Strictly later by one tick on both declared axes; QuoteGate accepts age <= five.
    row["quote"]["sourceTick"] = 12
    row["observerReceivedTick"] = 17
    case["queries"][0]["asOfTick"] = 17
    d = json.loads(evaluate(body))["cases"][0]["decisions"][0]
    assert d["contextStatus"] == ready
    row["observerReceivedTick"] = 18
    case["queries"][0]["asOfTick"] = 18
    d = json.loads(evaluate(body))["cases"][0]["decisions"][0]
    assert d["contextStatus"] == quote_bad and d["lastEpochQuote"]["gateResult"] == "staleQuote"

    # Exactly the status receipt age bound is admissible. Contiguous logical delta can't
    # renew eligibility when the preceding evidence aged out one tick before its receipt.
    expiry = json.loads(fixtures[1].read_bytes())
    expiry["cases"] = [c for c in expiry["cases"] if c["id"] == "idle-status-and-quote-expiry"]
    c = expiry["cases"][0]
    c["observations"] = c["observations"][:6]
    last = c["observations"][-1]
    last["observerReceivedTick"] = 20
    last["status"]["sourceTick"] = 20
    c["queries"] = [{"id": "health-at-exact-age", "asOfTick": 21}]
    report = json.loads(evaluate(expiry))["cases"][0]["decisions"][0]
    assert report["statusFault"] is None and report["contextStatus"] == quote_old
    assert report["historicalLastAcceptedStatus"]["status"]["sourceSequence"] == 2
    last["observerReceivedTick"] = 21
    report = json.loads(evaluate(expiry))["cases"][0]["decisions"][0]
    assert report["statusFault"]["reason"] == "statusExpiredBeforeDelta"
    assert report["historicalLastAcceptedStatus"]["status"]["sourceSequence"] == 1

usage = subprocess.run(command, check=False, capture_output=True)
assert usage.returncode == 2 and not usage.stdout and b"Usage:" in usage.stderr
print(f"trading-status: {len(observed)} cases, {sum(map(len, observed.values()))} cutoff oracles; "
      "two deterministic tapes, actual QuoteGate, clock/scope, malformed suffix and future hiding")
