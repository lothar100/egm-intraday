#!/usr/bin/env python3
"""Actual CLI, exact membership/accounting and outcome/future independence."""
import copy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

dll = sys.argv[1]
reports = Path(sys.argv[2])
fixture = Path("fixtures/synthetic-split-calendar-v1.json")
base_path = Path("fixtures/synthetic-split-rows-base-v1.json")
ext_path = Path("fixtures/synthetic-split-rows-extended-v1.json")
command = ["dotnet", dll, "synthetic-split-audit"]

def run(calendar, rows, *, path=fixture, expected=0, env=None):
    p = subprocess.run([*command, str(path), calendar, str(rows)], check=False, capture_output=True, env=env)
    assert p.returncode == expected, (p.returncode, p.stdout, p.stderr)
    if expected:
        assert p.stdout == b"" and b"Synthetic split audit failed:" in p.stderr, p
    else:
        assert p.stderr == b"" and p.stdout.endswith(b"\n"), p
    return p.stdout

raw_base = run("base", base_path)
raw_ext = run("extended", ext_path)
assert raw_base == run("base", base_path, env={**os.environ, "TZ": "America/New_York"})
assert raw_ext == run("extended", ext_path, env={**os.environ, "TZ": "America/New_York"})
reports.joinpath("synthetic-split-audit-base.json").write_bytes(raw_base)
reports.joinpath("synthetic-split-audit-extended.json").write_bytes(raw_ext)
base, ext = map(json.loads, (raw_base, raw_ext))
expected_pin = "d856b18dab2ecfca193dc09f3bd5e599413a384c1bde99ccee58c84dba150b56"
assert sha256(fixture.read_bytes()).hexdigest() == expected_pin
for e in (base, ext):
    assert e["calendarSha256"] == expected_pin
    assert e["kind"] == "syntheticChronologicalSplitAudit" and e["syntheticOnly"]
    assert not any(e[k] for k in ("modelTrained", "scoresComputed", "untouchedHoldoutVerified",
                                 "empiricalUncertaintyEstimated", "selectionBasedOnOutcome", "arbitraryEmbargoApplied"))

kept = "trainingKept"
beyond = "labelEvidenceBeyondCutoff"
missing = "labelObservationMissing"
late = "labelObservedAtOrAfterCutoff"
include = ("evidenceExtendsPastCutoff", "evidenceOverlapsEvaluationSession",
           "observationMissing", "observationAtOrAfterCutoff")
fold_one = {
    "early-basic": (kept, 0, 0, 0, 0),
    "early-missing": (missing, 0, 0, 1, 0),
    "ends-at-cut-observed-before": (kept, 0, 0, 0, 0),
    "one-tick-over": (beyond, 1, 1, 0, 1),
    "known-at-cut": (late, 0, 0, 0, 1),
    "known-after-cut": (late, 0, 0, 0, 1),
    "overlap-but-unobserved": (beyond, 1, 1, 1, 0),
    "wholly-after-evaluation": (beyond, 1, 0, 0, 1),
    "between-evaluation-sessions": (beyond, 1, 0, 0, 1),
    "touches-second-evaluation": (beyond, 1, 1, 0, 1),
}
fold_two = {
    **{name: (kept, 0, 0, 0, 0) for name in fold_one},
    "early-missing": (missing, 0, 0, 1, 0),
    "overlap-but-unobserved": (missing, 0, 0, 1, 0),
    "gap-has-perfect-label": (kept, 0, 0, 0, 0),
    "prior-eval-shifts-to-train": (kept, 0, 0, 0, 0),
    "new-overlap-at-fold-two": (beyond, 1, 1, 0, 1),
    "fold-two-known-at-cut": (late, 0, 0, 0, 1),
    "alphabetic-first-at-tie": (kept, 0, 0, 0, 0),
    "fold-two-end-at-cut": (kept, 0, 0, 0, 0),
}
order_two = list(fold_two)
outside = [
    {"gap-a": "gap", "eval-a": "evaluation", "eval-empty": "evaluation",
     "gap-b": "future", "eval-b": "future", "future-a": "future"},
    {"gap-b": "gap", "eval-b": "evaluation", "future-a": "future"},
]
exclusions = {"gap": "excludedGapBlock", "evaluation": "excludedEvaluationBlock", "future": "excludedFutureBlock"}
raw_inputs = {name: json.loads(p.read_bytes()) for name, p in (("base", base_path), ("extended", ext_path))}
for mode, report in (("base", base), ("extended", ext)):
    assert report["calendarId"] == mode
    assert [f["trainingCutoffTick"] for f in report["folds"]] == [30, 50]
    assert [f["id"] for f in report["folds"]] == ["fold-one", "fold-two"]
    row_by_id = {r["rowId"]: r for r in raw_inputs[mode]["rows"]}
    for i, (f, oracle) in enumerate(zip(report["folds"], (fold_one, fold_two), strict=True)):
        training = f["trainingProjection"]
        excluded = f["excludedProjection"]
        assert [t["rowId"] for t in training] == (list(fold_one) if i == 0 else order_two)
        assert {t["rowId"]: (t["primaryReason"], *(t[k] for k in include)) for t in training} == oracle
        assigned = [r["rowId"] for r in [*training, *excluded]]
        assert sorted(assigned) == sorted(row_by_id)
        for r in excluded:
            assert set(r) == {"rowId", "sessionId", "block", "primaryReason"}  # no label diagnostics
            assert r["sessionId"] == row_by_id[r["rowId"]]["sessionId"]
            assert r["block"] == outside[i].get(r["sessionId"], "future")
            assert r["primaryReason"] == exclusions[r["block"]]
        sums = f["sessionSummaries"]
        assert len(sums) == (9 if mode == "base" else 10)
        for s in sums:
            sk = s["sessionId"]
            check = [t for t in training if t["sessionId"] == sk]
            n_kept = sum(t["primaryReason"] == kept for t in check)
            n_purged = len(check) - n_kept
            n_outside = sum(t["sessionId"] == sk for t in excluded)
            assert s["block"] == outside[i].get(sk, "future" if sk == "future-appended" else "training")
            assert (s["trainingKept"], s["trainingPurged"], s["outsideTraining"], s["totalRows"]) == (
                n_kept, n_purged, n_outside, n_kept + n_purged + n_outside)
        assert sum(s["totalRows"] for s in sums) == len(assigned)
        assert next(s for s in sums if s["sessionId"] == "dev-empty")["totalRows"] == 0
        assert next(s for s in sums if s["sessionId"] == "eval-empty")["totalRows"] == 0
        assert "fixtureOutcomeCode" not in raw_base.decode() and "fixtureOutcomeCode" not in raw_ext.decode()

# Compare the byte slices as emitted by the actual executable, not only parsed equality.
def literal_training(raw):
    return [piece.split(b',"excludedProjection":', 1)[0] for piece in raw.split(b'"trainingProjection":')[1:]]

assert literal_training(raw_base) == literal_training(raw_ext)
for a, b in zip(base["folds"], ext["folds"], strict=True):
    assert b["sessionSummaries"][:-1] == a["sessionSummaries"]
    assert b["excludedProjection"][:-2] == a["excludedProjection"]
    assert all(r["block"] == "future" for r in b["excludedProjection"][-2:])
assert all(a["fixtureOutcomeCode"] != b["fixtureOutcomeCode"] for a, b in
           zip(raw_inputs["base"]["rows"], raw_inputs["extended"]["rows"][:19], strict=True))

with tempfile.TemporaryDirectory() as td:
    rows = Path(td) / "rows.json"
    calendar = Path(td) / "calendar.json"
    def mutate(edit, expected=0):
        data = copy.deepcopy(raw_inputs["base"])
        edit(data["rows"])
        rows.write_text(json.dumps(data), encoding="utf-8")
        return run("base", rows, expected=expected)

    # Exact byte parity even when all outcome values (including kept rows) change or rows are shuffled.
    assert mutate(lambda rs: [r.update(fixtureOutcomeCode=77777) for r in rs]) == raw_base
    assert mutate(lambda rs: rs.reverse()) == raw_base

    # No structurally valid label timing in an excluded block can affect that fold's earlier projection.
    r = json.loads(mutate(lambda rs: rs[16].update(labelFromTick=70,labelUntilExclusiveTick=71,labelObservedAtTick=None)))
    assert r == base  # gap-b is excluded in both folds despite radically different clocks/outcome evidence

    result = json.loads(mutate(lambda rs: rs.clear()))
    for before, after in zip(base["folds"], result["folds"], strict=True):
        assert not after["trainingProjection"] and not after["excludedProjection"]
        assert [(s["sessionId"], s["block"]) for s in before["sessionSummaries"]] == [
            (s["sessionId"], s["block"]) for s in after["sessionSummaries"]]
        assert all(not s["totalRows"] for s in after["sessionSummaries"])

    # Structurally malformed future rows fail atomically even if training projections would not use them.
    mutate(lambda rs: rs[-1].update(labelObservedAtTick=73), 1)
    mutate(lambda rs: rs[-1].update(labelFromTick=66), 1)
    mutate(lambda rs: rs[-1].update(labelUntilExclusiveTick=68), 1)
    mutate(lambda rs: rs[-1].update(decisionTick=80), 1)
    mutate(lambda rs: rs[-1].update(sessionId="undeclared"), 1)
    mutate(lambda rs: rs[-1].update(rowId=rs[0]["rowId"]), 1)
    mutate(lambda rs: rs[-1].update(fixtureOutcomeCode={"not": "typed"}), 1)
    mutate(lambda rs: rs[-1].update(overrideBlock="training"), 1)

    # Actual input bytes pinned independently of caller ID/path and label-tape bytes.
    calendar.write_bytes(fixture.read_bytes())
    assert run("base", base_path, path=calendar) == raw_base
    calendar.write_bytes(fixture.read_bytes() + b"\n")
    run("base", base_path, path=calendar, expected=1)
    repinned = json.loads(fixture.read_bytes())
    repinned["calendars"][0]["folds"][0]["gapSessions"][0] = "eval-a"
    calendar.write_text(json.dumps(repinned), encoding="utf-8")
    run("base", base_path, path=calendar, expected=1)
    run("BASE", base_path, expected=1)
    run("base", ext_path, expected=1)  # no later session unless trusted calendar declares it

usage = subprocess.run(command, capture_output=True, check=False)
assert usage.returncode == 2 and not usage.stdout and b"Usage:" in usage.stderr
print("PASS: synthetic split audit, 2 predeclared folds across base/extended tapes, "
      "exact membership/reason/count/clock/pin and outcome/future byte invariance.")
