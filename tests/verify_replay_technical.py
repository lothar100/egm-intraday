"""Independent integer timestamp/nearest-rank oracle and actual local stopwatch shape checks."""
from collections import Counter
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from verify_recorded_forecast import sha
from verify_recorded_preflight import expect, run

ROOT = Path(__file__).resolve().parents[1]
FULL = ROOT / "fixtures" / "synthetic-quotes.jsonl"
BOUNDARY = ROOT / "fixtures" / "synthetic-replay-timing-boundary-v1.jsonl"
MODE = "synthetic-replay-technical-evidence"
FULL_TAPE = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"
EDGE_TAPE = "34d407bc42ad8a95910c7fcd52ef967df1b14702d21853119c1ea2c5375c00eb"
FULL_AUDIT = "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755"
SEMANTIC_REPORTS = {"full": "1e41eee1bbfebaf0291c8b48037172e2bc0865f746fd05e3eb40f9a3952fa0c0",
                    "boundary": "1a7952155c74db601df56bdb274e9309493c51ec2a64b15b4a5ad4c5f8eb8e90"}


def ticks(value):
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,7}))?(?:Z|\+00:00)", value)
    assert m, value
    day = dt.date.fromisoformat(m[1]).toordinal()
    hour, minute, second = map(int, m.group(2,3,4))
    return ((day * 24 + hour) * 3600 + minute * 60 + second) * 10_000_000 + int((m[5] or "").ljust(7, "0"))


def ranks(values):
    a = sorted(values)
    if not a:
        return dict(sampleCount=0, min=None, p50=None, p95=None, p99=None, max=None)
    def pick(p):
        return next(v for i, v in enumerate(a, 1) if i*100 >= len(a)*p)
    return dict(sampleCount=len(a), min=a[0], p50=pick(50), p95=pick(95), p99=pick(99), max=a[-1])


def legacy(dll, tape, env=None):
    return expect(run(dll, tape, "--max-quote-age-ms", "250", env=env), 0)


def verify_semantic(document, source, audit, full):
    assert set(document) == {"schemaVersion", "kind", "syntheticOnly", "establishesUptime",
                             "establishesPerformanceSla", "establishesLivePath",
                             "establishesFullOperationalTrack", "makesTradingDecision", "semantic", "localProcessing"}
    assert (document["kind"], document["schemaVersion"], document["syntheticOnly"]) == ("syntheticReplayTechnicalEvidence", 1, True)
    assert not any(document[k] for k in ("establishesUptime", "establishesPerformanceSla", "establishesLivePath",
                                        "establishesFullOperationalTrack", "makesTradingDecision"))
    assert document["localProcessing"] is None
    s = document["semantic"]
    assert s["tapeId"] == ("published-23-row-replay" if full else "100ns-age-boundaries")
    assert s["inputSha256"] == sha(source) == (FULL_TAPE if full else EDGE_TAPE)
    assert s["legacyAuditSha256"] == sha(audit)
    if full: assert s["legacyAuditSha256"] == FULL_AUDIT
    events = [json.loads(row) for row in source.splitlines()]
    original = [json.loads(row) for row in audit.splitlines()]
    assert len(original) == len(events)
    assert s["instrument"] == "DEMO" and s["source"] == events[0]["source"]
    assert s["clock"] == "authoredSyntheticComparableUtc" and s["timestampTickNanoseconds"] == 100
    assert s["quantileMethod"] == "nearestRankCeilNPercent"
    assert s["maxQuoteAgeMs"] == 250 and s["maxQuoteAgeTicks"] == 2500000
    assert s["physicalRowCount"] == (23 if full else 7)
    assert s["readyRowCount"] == (7 if full else 4) and s["blockedRowCount"] == len(events) - s["readyRowCount"]
    assert s["firstPhysicalSequence"] == events[0]["sequence"] and s["lastPhysicalSequence"] == events[-1]["sequence"]
    assert s["observedSequenceHighWater"] == max(q["sequence"] for q in events)
    assert s["gateResultCounts"] and len(s["gateResultCounts"]) == len(set(a["result"] for a in original))
    assert {r["result"]: r["count"] for r in s["gateResultCounts"]} == Counter(r["result"] for r in original)
    assert s["completeCaptureEstablished"] is False and s["physicalArrivalCoverage"] == "observedForwardJumpsHistoryNotHealed"

    arrival = [ticks(q["receivedAtUtc"]) for q in events]
    elapsed = [rec - ticks(q["eventAtUtc"]) for q, rec in zip(events, arrival, strict=True)]
    cadence = [b-a for a,b in zip(arrival, arrival[1:])]
    assert len(cadence) == len(events) - 1
    assert s["sourceToReceiptSigned100Ns"] == ranks(elapsed)
    assert s["sourceToReceiptNonnegative100Ns"] == ranks([i for i in elapsed if i >= 0])
    assert s["sourceToReceiptReadyOnly100Ns"] == ranks([i for i, q in zip(elapsed, original) if q["entryDataReady"]])
    assert s["adjacentPhysicalReceiptSpacing100Ns"] == ranks(cadence)
    assert s["tiedAdjacentReceipts"] == cadence.count(0)
    assert s["futureTimestampLines"] == [line for line, age in enumerate(elapsed,1) if age < 0]
    assert s["atExactAgeLimitLines"] == [line for line, age in enumerate(elapsed,1) if age == 2500000]
    assert [
        (r["line"], r["sequence"], r["quoteKind"], r["gateResult"], r["signedSourceToReceiptTicks"],
         r["previousPhysicalReceiptDeltaTicks"]) for r in s["timingRows"]
    ] == [(i, event["sequence"], event["kind"], q["result"], age, prior)
          for i, event, q, age, prior in zip(range(1,len(events)+1), events, original, elapsed, [None,*cadence], strict=True)]
    if full:
        assert s["adjacentPhysicalReceiptSpacing100Ns"] == dict(sampleCount=22,min=0,p50=1000000,p95=2000000,
                                                               p99=3000000,max=3000000)
        assert s["tiedAdjacentReceipts"] == 5
        assert s["sourceToReceiptNonnegative100Ns"] == dict(sampleCount=22,min=500000,p50=500000,p95=2510000,
                                                            p99=3000000,max=3000000)
        assert s["sourceToReceiptReadyOnly100Ns"] == dict(sampleCount=7,min=500000,p50=500000,p95=2500000,
                                                         p99=2500000,max=2500000)
        assert elapsed[20] == -500000 and s["atExactAgeLimitLines"] == [18]
        jump = (8,5,7,1,"update","sequenceGap")
        lower = dict(line=9, priorHighWater=7, sequence=6, gateResult="outOfOrder")
        assert s["timingRows"][12]["quoteKind"] == "snapshot" and s["timingRows"][12]["gateResult"] == "ready"
    else:
        assert elapsed == [0,-1,2499999,2500000,2500001,0,1000000]
        assert [q["result"] for q in original] == ["ready","futureQuote","ready","ready","staleQuote","ready","outOfOrder"]
        assert s["tiedAdjacentReceipts"] == 1 and s["atExactAgeLimitLines"] == [4]
        jump = (6,5,8,2,"snapshot","ready")
        lower = dict(line=7, priorHighWater=8, sequence=7, gateResult="outOfOrder")
    (observed,) = s["observedForwardJumps"]
    assert tuple(observed[key] for key in ("line", "priorHighWater", "newSequence", "skippedAtArrivalCount",
                                           "quoteKind", "gateResult")) == jump
    assert s["observedLowerSequenceArrivals"] == [lower]


def measure(dll, tape, expected):
    measured = expect(run(dll, MODE, tape, "--measure-local"), 0)
    value = json.loads(measured)
    local = value.pop("localProcessing")
    assert dict(value, localProcessing=None) == expected
    assert local["clock"] == "monotonicStopwatch" and isinstance(local["frequencyHz"], int) and local["frequencyHz"] > 0
    assert local["measurementScope"] == "inProcessPhysicalRowMoveNextDecodeAndGate"
    assert local["exclusions"] == "excludesFileCaptureHashOutputEofAndAnyTransport"
    assert local["performanceThresholdApplied"] is False and local["livePathMeasured"] is False
    samples = local["samples"]
    assert [r["line"] for r in samples] == list(range(1, expected["semantic"]["physicalRowCount"] + 1))
    assert all(type(r["stopwatchTicks"]) is int and r["stopwatchTicks"] >= 0 for r in samples)
    assert local["decodeAndGateTicks"] == ranks([r["stopwatchTicks"] for r in samples])
    return measured


def verify(dll, out):
    measurements = out.parent / "local-replay-measurements"
    measurements.mkdir(exist_ok=False)
    for tape, name, full in ((FULL, "full", True), (BOUNDARY, "boundary", False)):
        raw = expect(run(dll, MODE, tape), 0)
        result = json.loads(raw)
        assert raw.endswith(b"\n") and sha(raw) == SEMANTIC_REPORTS[name]
        verify_semantic(result, tape.read_bytes(), legacy(dll,tape), full)
        assert expect(run(dll, MODE, tape, env=dict(os.environ, TZ="America/New_York")), 0) == raw
        (out / f"replay-technical-{name}.json").write_bytes(raw)
        (measurements / f"{name}-one-local-pass.json").write_bytes(measure(dll, tape, result))
        measure(dll, tape, result)  # No equality or minimum/maximum clock thresholds across passes.
    with tempfile.TemporaryDirectory() as scratch:
        d = Path(scratch)
        tape = d / "copied-opaque-name"
        tape.write_bytes(BOUNDARY.read_bytes())
        assert expect(run(dll, MODE, tape), 0) == (out / "replay-technical-boundary.json").read_bytes()
        raw = BOUNDARY.read_bytes()
        bad = d / "wrong"
        for altered in (raw[:-1], raw+b" ", raw.replace(b'"source":"synthetic-timing-boundary"',b'"source":"synthetic-timing-boundaryX"',1),
                        raw.replace(b'"sequence":8', b'"sequence":7', 1), FULL.read_bytes().splitlines()[0]+b"\n"):
            bad.write_bytes(altered)
            expect(run(dll, MODE, bad, "--measure-local"), 1, b"exact pinned")
        bad.write_bytes(b"x" * ((1 << 20) + 1))
        expect(run(dll, MODE, bad), 1, b"replayTechnicalByteLimit")
        expect(run(dll, MODE), 2, b"Usage:")
        expect(run(dll, MODE, FULL, "--measure-local", "--measure-local"), 2, b"Usage:")
        expect(run(dll, MODE, FULL, "--max-age-ms", 250), 2, b"Usage:")
        old_name = d / MODE
        old_name.write_bytes(FULL.read_bytes())
        # The exact legacy quote-file shape still wins for a file whose name matches this mode.
        normal = subprocess.run(["dotnet", str(dll), MODE, "--max-quote-age-ms", "250"], cwd=d, timeout=12,
                                capture_output=True)
        assert sha(expect(normal, 0)) == FULL_AUDIT
    print("PASS: technical replay integer timelines and boundary, actual separate local Stopwatch summaries, legacy audit parity.")


if __name__ == "__main__":
    verify(*(Path(arg).resolve(strict=True) for arg in sys.argv[1:]))
