#!/usr/bin/env python3
"""Recompute authored cut counts, chronology and transport aliases through the actual CLI."""
import copy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

dll = sys.argv[1]
dest = Path(sys.argv[2])
catalog = Path("fixtures/synthetic-look-batches-v1.json")
tape = Path("fixtures/synthetic-look-receipts-v1.json")
cmd = ["dotnet", dll, "synthetic-research-look-audit"]
pin = "b6ce476b8b31900cf73b594185e5def1c39b4d9b166f711e3442e1ca003d44f9"
def run(path=tape, *, cat=catalog, expected=0, env=None):
    r = subprocess.run([*cmd, str(cat), str(path)], check=False, capture_output=True, env=env)
    assert r.returncode == expected, (r.returncode, r.stderr, path)
    if expected:
        assert not r.stdout and r.stderr.startswith(b"Synthetic research-look audit failed:")
    else:
        assert not r.stderr and r.stdout.endswith(b"\n")
    return r.stdout

raw = run()
assert raw == run(env={**os.environ, "TZ": "America/New_York"})
dest.joinpath("synthetic-research-look.json").write_bytes(raw)
report = json.loads(raw)
assert report["schemaVersion"] == 1 and report["kind"] == "syntheticResearchLookAudit"
assert report["syntheticOnly"] and report["catalogSha256"] == pin == sha256(catalog.read_bytes()).hexdigest()
assert report["countedUnit"] == "distinctAuthoredDecisionExposureOccurrence"
assert not any(report[k] for k in ("actualHumanExposureVerified", "actualResearchCompletenessVerified",
                                    "holdoutVerified", "effectiveSampleSizeInferred", "performanceComputed",
                                    "decisionsAuthorized"))
for batch, name in zip(report["predeclaredBatches"],
                       ("synthetic-strategy-study-v1.json", "synthetic-strategy-exit-stress-v1.json"), strict=True):
    ref = sha256((Path("fixtures") / name).read_bytes()).hexdigest()
    assert batch["referenceFixtureFingerprint"] == ref
    assert batch["batchFingerprint"] == sha256(f"egm-authored-research-batch-v1:{batch['id']}:{ref}".encode()).hexdigest()

expected_obs = [0,0,1,1,1,1,1,1,1,1,1,2,3,3,4,4,4,5,5,5,5,5,5,5,5,6,6,6,6]
expected_attempts = [0,1,1,1,1,1,2,2,2,2,3,3,3,4,4,4,5,5,5,5,5,6,6,6,7,7,8,9,9]
expected_copies = [0,0,0,0,1,1,1,1,2,2,2,2,3,3,3,3,3,3,3,3,3,3,3,3,3,3,3,3,3]
expected_exact = {0:0, 9:1, 19:5}
cuts = report["cuts"]
assert len(cuts) == len(expected_obs) == len(expected_attempts) == len(expected_copies)
for tick, d in enumerate(cuts):
    assert d["queryId"] == f"at-{tick:02}" and d["asOfTick"] == tick
    assert d["knownObservedOccurrenceCount"] == len(d["looks"]) == expected_obs[tick]
    assert d["attemptCount"] == len(d["attempts"]) == expected_attempts[tick]
    assert d["nonCountingCopyCount"] == len(d["copies"]) == expected_copies[tick]
    assert d["exactCapturedOccurrenceCount"] == expected_exact.get(tick)
    assert sum(x["attemptCount"] for x in d["batchCounts"]) == expected_attempts[tick]
    assert sum(x["knownObservedOccurrenceCount"] for x in d["batchCounts"]) == expected_obs[tick]
    assert sum(x["knownObservedOccurrenceCount"] for x in d["dependenceLabels"]) == expected_obs[tick]
    for rows in (d["looks"], d["copies"], [x["start"] for x in d["attempts"]]):
        assert [x["firstObservedOrdinal"] for x in rows] == sorted(x["firstObservedOrdinal"] for x in rows)
        assert all(x["firstObservedAtTick"] <= tick for x in rows)
    if tick in expected_exact:
        assert d["coverageAssessment"] == "completeAuthoredCaptureAtCut"
    elif 15 <= tick <= 18:
        assert d["coverageAssessment"] == "incompleteAuthoredCapture"
    elif tick >= 22:
        assert d["coverageAssessment"] == "attemptExposureUncertain"
    else:
        assert d["coverageAssessment"] == "completeMarkerDoesNotCoverCurrentCut"

assert cuts[8]["coverageEvidence"]["firstObservedAtTick"] == 8 and cuts[8]["exactCapturedOccurrenceCount"] is None
assert cuts[8]["copies"][-1]["firstObservedAtTick"] == 8  # same tick after the incomplete-for-cut marker
assert cuts[9]["coverageEvidence"]["evidence"]["priorPhysicalOrdinal"] == cuts[8]["copies"][-1]["firstObservedOrdinal"]
assert cuts[19]["coverageEvidence"] == cuts[20]["coverageEvidence"]  # marker retry doesn't re-date 19 as 20
assert cuts[23]["coverageEvidence"]["evidence"]["state"] == "completeAuthoredCapture"
assert cuts[23]["exactCapturedOccurrenceCount"] is None  # explicit unresolved attempt wins
assert cuts[2]["looks"] == cuts[5]["looks"]
assert cuts[4]["copies"][0] == cuts[10]["copies"][0]
last = cuts[-1]
assert last["batchCounts"] == [
    {"batchId": "frozen-authored", "attemptCount": 3, "knownObservedOccurrenceCount": 4},
    {"batchId": "stress-authored", "attemptCount": 6, "knownObservedOccurrenceCount": 2},
]
assert last["dependenceLabels"] == [
    {"dependenceLabel": "shared-data", "knownObservedOccurrenceCount": 5},
    {"dependenceLabel": "shared-protocol", "knownObservedOccurrenceCount": 1},
]
facts = [l["evidence"] for l in last["looks"]]
first, second, same_attempt, methods, other_batch, same_later = facts
assert first["artifactFingerprint"] == second["artifactFingerprint"] ==        same_attempt["artifactFingerprint"] == same_later["artifactFingerprint"]
assert len({f["artifactFingerprint"] for f in facts if f["artifactFingerprint"] is not None}) == 2
assert second["attemptId"] == same_attempt["attemptId"] and second["occurrenceId"] != same_attempt["occurrenceId"]
assert methods == {"occurrenceId":"look-method", "attemptId":"method-change","choiceKind":"methodSelection",
                   "dependenceLabel":"shared-protocol", "artifactFingerprint":None,
                   "metricChanged":True, "costModelChanged":True}
attempts = {r["start"]["submitted"]["attemptId"]: r for r in last["attempts"]}
assert attempts["first-preview"]["end"]["end"]["disposition"] == "abortedAfterExposure"
assert attempts["first-preview"]["observedOccurrenceIds"] == ["look-one"]
assert attempts["first-preview"]["start"]["firstObservedAtTick"] == 1
assert attempts["first-preview"]["end"]["firstObservedAtTick"] == 3
assert attempts["pre-exposure-abort"]["end"]["end"]["disposition"] == "abortedBeforeExposure"
assert attempts["pre-exposure-abort"]["observedOccurrenceIds"] == []
assert attempts["complete-with-no-exposure"]["end"]["end"]["disposition"] == "completed"
assert attempts["complete-with-no-exposure"]["observedOccurrenceIds"] == []
assert attempts["only-proposed"]["end"] is None and attempts["only-proposed"]["observedOccurrenceIds"] == []
assert attempts["repeat-result"]["observedOccurrenceIds"] == ["look-two", "look-two-same-attempt-new-choice"]
assert cuts[26]["looks"] == cuts[25]["looks"]  # alias to already closed earliest attempt
assert cuts[28]["attempts"] == cuts[27]["attempts"]

source = json.loads(tape.read_bytes())
with tempfile.TemporaryDirectory() as td:
    p = Path(td) / "receipts.json"
    cat = Path(td) / "catalog.json"
    def evaluate(d, expected=0):
        p.write_text(json.dumps(d), encoding="utf-8")
        return run(p, expected=expected)

    for tick in (0, 2, 8, 9, 14, 19, 23, 25):
        held = {**source, "queries": [q for q in source["queries"] if q["asOfTick"] <= tick]}
        prefix = {**held, "receipts": [e for e in source["receipts"] if e["observerTick"] <= tick]}
        assert evaluate(held) == evaluate(prefix)
    no_knowledge = json.loads(evaluate({**source, "queries": source["queries"][:1], "receipts": []}))["cuts"][0]
    assert no_knowledge["knownObservedOccurrenceCount"] == 0
    assert no_knowledge["exactCapturedOccurrenceCount"] is None and no_knowledge["coverageAssessment"] == "noCoverageEvidence"

    # A wholly new later observed occurrence can increase knowledge at its own cut only.
    later = copy.deepcopy(source)
    entry = copy.deepcopy(next(e for e in source["receipts"] if e["receiptId"] == "observe-look-later-duplicate-packet"))
    entry.update(receiptId="new-later-exposure", physicalOrdinal=len(later["receipts"]) + 1, observerTick=31)
    entry["look"]["occurrenceId"] = "fresh-opportunity-same-artifact"
    later["receipts"].append(entry)
    assert evaluate(later) == raw
    later["queries"].append({"id": "new-cut", "asOfTick": 31})
    enlarged = json.loads(evaluate(later))
    assert enlarged["cuts"][:-1] == cuts
    assert enlarged["cuts"][-1]["knownObservedOccurrenceCount"] == 7
    assert enlarged["cuts"][-1]["exactCapturedOccurrenceCount"] is None

    def reject(label, change):
        invalid = copy.deepcopy(source)
        invalid["queries"] = invalid["queries"][:1]
        row = next(x for x in invalid["receipts"] if x["receiptId"] == label)
        change(row)
        evaluate(invalid, 1)
    reject("observe-look-two", lambda r: r["look"].update(attemptId="first-preview"))  # fresh after closed
    reject("additional-alias-same-occurrence", lambda r: r["look"].update(dependenceLabel="another-label"))
    reject("additional-alias-same-attempt", lambda r: r["start"].update(batchId="stress-authored"))
    reject("additional-alias-same-disposition", lambda r: r["end"].update(disposition="completed"))
    reject("settle-first-preview", lambda r: r["end"].update(disposition="abortedBeforeExposure"))
    reject("settle-pre-exposure-abort", lambda r: r["end"].update(disposition="abortedAfterExposure"))
    reject("transfer-copy-three", lambda r: r["copy"].update(artifactFingerprint="a"*64))
    reject("transfer-copy-three", lambda r: r["copy"].update(occurrenceId="never-observed"))
    reject("observe-look-method", lambda r: r["look"].update(metricChanged=False,costModelChanged=False))
    reject("prepare-second-batch-preview", lambda r: r["start"].update(batchId="outside"))
    reject("second-complete", lambda r: r["coverage"].update(priorPhysicalOrdinal=0))
    reject("first-complete", lambda r: r["coverage"].update(throughObserverTick=10))
    reject("first-complete", lambda r: r.update(physicalOrdinal=99))

    cat.write_bytes(catalog.read_bytes())
    assert run(cat=cat) == raw
    cat.write_bytes(catalog.read_bytes() + b"\n")
    run(cat=cat, expected=1)
    run(cat=tape, expected=1)

usage = subprocess.run(cmd, check=False, capture_output=True)
assert usage.returncode == 2 and not usage.stdout and b"Usage:" in usage.stderr
print("PASS: cumulative research-look audit, 29 cuts and 2 independent authored batch identities; "
      "attempts/dispositions vs choices/copies, sticky unknown, exact future/retry and coverage boundaries.")
