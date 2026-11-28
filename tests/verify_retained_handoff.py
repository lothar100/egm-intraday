"""Compare from/to frames, counts and atomic fallback with a separate native command."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FILES = tuple(ROOT/"fixtures"/n for n in (
    "synthetic-quotes.jsonl", "synthetic-risk-scenario.json", "synthetic-risk-policy.json"))
MODE = "synthetic-retained-handoff"
NATIVE = "engine-rehearsal"
FINAL = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
NEXT = "retained-handoff-next-epoch"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def compact(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode()


def token(f):
    s = f["snapshot"]
    return dict(runId=s["runId"], epoch=s["epoch"], revision=s["revision"], snapshotSha256=f["snapshotSha256"])


def frame(s):
    return dict(snapshot=s, snapshotSha256=sha(compact(s)))


def run(dll, *args, code=0, error=None, cwd=ROOT, tz="UTC"):
    p = subprocess.run(["dotnet", str(dll), *map(str, args)], cwd=cwd, env=dict(os.environ, TZ=tz, LC_ALL="C"),
                       capture_output=True, check=False, timeout=18)
    assert p.returncode == code, (p.args, p.returncode, p.stdout, p.stderr)
    if error is None:
        assert not p.stderr
    else:
        assert not p.stdout and error in p.stderr, (p.args, p.stdout, p.stderr)
    return p.stdout


def ok(observation, status, n, f):
    assert observation == dict(status=status, reason=None, applied=n,
        projection=dict(stale=False, current=f, lastKnown=f)), observation


def stale(observation, reason, f):
    assert observation == dict(status="resetRequired", reason=reason, applied=0,
        projection=dict(stale=True, current=None, lastKnown=f)), observation


def intact(frame_, known):
    assert frame_ == known and frame_ == frame(frame_["snapshot"]), frame_


def batch(wire, a, b, frames):
    receipt, records = wire["receipt"], wire["records"]
    assert receipt == dict(status="available", reason=None, anchor=token(frames[a]), watermark=token(frames[b]),
                           orderedTargets=[token(x) for x in frames[a+1:b+1]])
    assert len(records) == b-a <= 3
    work = copy.deepcopy(frames[a])
    fields = ("complete","heldUnits","contingentBuyUnits","potentialUnits","workingOrderId","lastAction")
    for index, delta in enumerate(records, start=a+1):
        assert set(delta) == {"previous","next", *fields}
        assert (delta["previous"], delta["next"]) == (token(work), token(frames[index]))
        prior = work["snapshot"]
        patch = dict(prior["state"], **{k: delta[k] for k in fields})
        work = frame(dict(prior, revision=index, state=patch))
        intact(work, frames[index])
    assert work == frames[b]


def main():
    dll, out = (Path(x).resolve() for x in sys.argv[1:])
    quotes, scenario, policy = FILES
    legacy_bytes = run(dll, NATIVE, quotes, "--scenario", scenario, "--policy", policy, "--max-quote-age-ms", "250")
    assert sha(legacy_bytes) == "46356e9a7643cfde759b4d1abaed6ab4b1881653de95f4ac7f4cff38365611c9"
    orig = json.loads(legacy_bytes)
    fs = [s["frame"] for s in orig["snapshots"]]
    assert len(fs) == 13 and orig["finalRiskReportSha256"] == FINAL
    for i, f in enumerate(fs):
        assert f == frame(f["snapshot"]) and f["snapshot"]["revision"] == i
    raw = run(dll, MODE, *FILES)
    assert raw == run(dll, MODE, *FILES, tz="America/New_York")
    report = json.loads(raw)
    assert report["schemaVersion"] == 1 and report["kind"] == "syntheticRetainedHandoff"
    assert report["syntheticOnly"] and report["readOnly"] and not any(report[k] for k in
        ("listener", "durableHistory", "controlsAvailable"))
    assert report["retentionTransitions"] == 3
    assert [report[k] for k in ("quoteSha256","scenarioSha256","policySha256")] == [sha(p.read_bytes()) for p in FILES]
    assert report["initial"]["cursor"] == token(fs[4])
    intact(report["initial"]["frame"], fs[4])
    intact(report["advanceBetweenCaptureAndSubscribe"], fs[5])
    intact(report["sourceAfterFirstBatchWasCaptured"], fs[6])
    f4, f5, f6 = (f["snapshot"]["state"] for f in fs[4:7])
    assert (f4["heldUnits"], f4["contingentBuyUnits"], f4["lastAction"]["id"]) == (2,2,"C2")
    assert (f5["heldUnits"], f5["contingentBuyUnits"], f5["lastAction"]["id"]) == (3,1,"F2")
    assert (f6["heldUnits"], f6["contingentBuyUnits"], f6["lastAction"]["id"]) == (3,0,"A1")
    batch(report["firstReplay"], 4, 5, fs)
    ok(report["applyFirst"], "batchApplied", 1, fs[5])
    ok(report["retry"], "exactReplay", 0, fs[5])
    batch(report["nextReplay"], 5, 6, fs)
    ok(report["applyNext"], "batchApplied", 1, fs[6])
    batch(report["alreadyAtWatermark"]["already"], 6, 6, fs)
    ok(report["alreadyAtWatermark"]["readCurrent"], "alreadyAtWatermark", 0, fs[6])
    batch(report["exactFloor"]["floor"], 3, 6, fs)
    ok(report["exactFloor"]["floorApplied"], "batchApplied", 3, fs[6])
    want = (
        ("pruned", "retentionPruned", 2), ("future", "futureCursor", 4), ("foreign-run", "foreignScope", 4),
        ("foreign-epoch", "foreignScope", 4), ("oldest-wrong-digest", "conflictingCursor", 3),
        ("current-wrong-digest", "conflictingCursor", 6))
    for rejected, (name, reason, revision) in zip(report["windowRefusals"], want, strict=True):
        assert rejected["test"] == name
        t = rejected["transfer"]
        assert t["records"] == [] and t["receipt"]["orderedTargets"] == [] and t["receipt"]["watermark"] is None
        assert t["receipt"]["reason"] == reason and t["receipt"]["status"] == "resetRequired"
        stale(rejected["rejected"], reason, fs[revision])
    controls = dict(r5_missing="batchShapeMismatch", r6_truncated="batchShapeMismatch",
                    reordered="unverifiedRetainedSuffix", duplicate_in_batch="batchShapeMismatch",
                    tail_wrong_parent="unverifiedRetainedSuffix", tail_changed_state="unverifiedRetainedSuffix",
                    tail_foreign_scope="unverifiedRetainedSuffix", tail_rehashed_wrong_state="unverifiedRetainedSuffix",
                    false_watermark="batchShapeMismatch")
    assert set(x["test"].replace("-", "_") for x in report["payloadRefusals"]) == set(controls)
    for bad in report["payloadRefusals"]:
        stale(bad["refusal"], controls[bad["test"].replace("-", "_")], fs[4])
        stale(bad["goodWithoutReset"], "fullSnapshotRequired", fs[4])
    resync = report["explicitResnapshot"]
    stale(resync["oldFull"], "fullSnapshotNotNewer", fs[4])
    stale(resync["badFull"], "invalidFullSnapshot", fs[4])
    ok(resync["freshFull"], "snapshotAttached", 0, fs[6])
    ok(resync["afterExplicitReset"], "batchApplied", 1, fs[7])

    nextfs = [frame(dict(f["snapshot"], epoch=NEXT)) for f in fs]
    epoch = report["epochHandoff"]
    assert epoch["oldEpoch"]["records"] == [] and epoch["oldEpoch"]["receipt"] == dict(
        status="resetRequired", reason="foreignScope", anchor=token(fs[7]), watermark=None, orderedTargets=[])
    stale(epoch["oldEpochStatus"], "foreignScope", fs[7])
    stale(epoch["mismatchedSelection"], "fullSnapshotScopeMismatch", fs[7])
    intact(epoch["rebased"], nextfs[7])
    ok(epoch["newEpochAttach"], "snapshotAttached", 0, nextfs[7])
    ok(epoch["noNewEpochRecords"], "alreadyAtWatermark", 0, nextfs[7])
    batch(epoch["postEpoch"], 7, 8, nextfs)
    ok(epoch["epochStep"], "batchApplied", 1, nextfs[8])
    completed = report["completeSuffix"]
    intact(completed["anchor"], nextfs[9])
    batch(completed["finalSuffix"], 9, 12, nextfs)
    ok(completed["finalApply"], "batchApplied", 3, nextfs[12])
    intact(report["terminal"], nextfs[12])
    assert report["finalRiskReportSha256"] == FINAL and nextfs[12]["snapshot"]["state"]["complete"]

    with TemporaryDirectory(dir=out.parent) as tmp:
        target = Path(tmp)
        for i in range(3):
            path = target / "changed"
            inputs = list(FILES)
            path.write_bytes(inputs[i].read_bytes()+b" ")
            inputs[i] = path
            run(dll, MODE, *inputs, code=1, error=(b"mismatch" if i<2 else b"exact sealed"))
        legacy_name = target/MODE
        legacy_name.write_bytes(quotes.read_bytes())
        assert run(dll, MODE, "--max-quote-age-ms", "250", cwd=target) == run(dll, quotes, "--max-quote-age-ms", "250")
    run(dll, MODE, quotes, scenario, code=2, error=b"Usage")
    (out/"synthetic-retained-handoff.json").write_bytes(raw)
    print("PASS: actual native attach gap and finite captured target vector, exact retained floor/cursors, all-or-none validated deltas and explicit resnapshot/epoch.")


if __name__ == "__main__":
    main()
