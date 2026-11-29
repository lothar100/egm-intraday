"""Verify the actual native as-of bar feature CLI with independently derived synthetic cases."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from verify_strategy_cost_sensitivity import digest, payload, pin, raw, run

ROOT = Path(__file__).resolve().parents[1]
TAPE = ROOT / "fixtures" / "synthetic-bar-availability-v1.json"
TAPE_SHA = "b4fc2e34ffcd42e6aae2047dc2397817fec7b8d403489d12e2d23a24d08efb1d"
REPORT_SHA = "635b255b8c8d3c509fa59689274db5e6c383b5f2e5af2efdfffb32aa97bc4f06"
MODE = "synthetic-bar-availability"
BOUNDARY_FLAGS = ("completenessVerified", "intrabarPathInferred", "strategyExecuted", "fillsInferred")


def invoke(dll, tick, ordinal, tape=TAPE, expected=None, **args):
    return run(dll, [MODE, tape, expected or pin(tape), str(tick), str(ordinal)], **args)


def reject(result, diagnostic=None, *, code=1):
    assert result.returncode == code and not result.stdout and result.stderr, result
    if diagnostic:
        assert diagnostic in result.stderr, result
    assert not any(x in result.stderr for x in (b"secret local file", b"adjacent-second", b"new-after-retraction")), result


def pair(report):
    return report["adjacentCloseChange"]


def bar(report, start):
    return next(b for b in report["bars"] if b["slot"]["startTick"] == start)


def origin(bar_row):
    return bar_row["visibleOrigin"]


def proof(report, state, prior=None, new=None, ratio=None):
    got = pair(report)
    assert got["state"] == state
    if prior is not None:
        assert [slot["startTick"] for slot in got["requiredScheduledSlots"]] == [prior, new]
    if ratio is None:
        assert got["simpleReturn"] is got["closeDeltaRaw"] is None
    else:
        assert got["closeDeltaRaw"] == ratio[0]
        assert got["simpleReturn"] == dict(numeratorRaw=ratio[0], denominatorRaw=ratio[1])
    return got


def shape(report):
    assert set(report) == {"schemaVersion", "kind", "source", "instrument", "priceDenominator",
                           "clock", "nanosecondsPerTick", "cut", "bars", "adjacentCloseChange",
                           "syntheticOnly", "descriptiveOnly", *BOUNDARY_FLAGS}
    assert report["kind"] == "syntheticBarAvailabilityAtCut" and report["schemaVersion"] == 1
    assert report["clock"] == "authoredLocalReceiptThenPhysicalOrdinal" and report["nanosecondsPerTick"] == 100
    assert report["syntheticOnly"] and report["descriptiveOnly"] and not any(report[k] for k in BOUNDARY_FLAGS)
    assert report["source"] == "synthetic-bar-fixture" and report["instrument"] == "BAR-DEMO"
    for entry in report["bars"]:
        assert entry["endedByCut"] == (entry["slot"]["endExclusiveTick"] <= report["cut"]["localReceiptTick"])
        eligible = entry["state"] in ("complete", "correctedComplete") and entry["endedByCut"]
        assert (entry["completePrices"] is not None) == eligible
        if entry["visibleOrigin"] is not None:
            at = entry["visibleOrigin"]
            cut = report["cut"]
            assert (at["firstLocalReceiptTick"], at["firstPhysicalOrdinal"]) <= (
                cut["localReceiptTick"], cut["throughPhysicalOrdinalAtTick"])
    return report


def capture(dll, tick, ordinal=256, tape=TAPE, expected=None):
    return shape(payload(invoke(dll, tick, ordinal, tape, expected)))


def stage(path, data):
    path.write_bytes(raw(data))
    return path


def renumber(rows):
    for ordinal, row in enumerate(rows, 1):
        row["physicalOrdinal"] = ordinal
    return rows


def baseline(dll, root):
    assert pin(TAPE) == TAPE_SHA
    exact = invoke(dll, 33, 5, expected=TAPE_SHA)
    report = shape(payload(exact))
    assert digest(exact.stdout) == REPORT_SHA
    assert invoke(dll, 33, 5, expected=TAPE_SHA, zone="America/New_York", cwd=root).stdout == exact.stdout
    assert not any(v in exact.stdout for v in (TAPE_SHA.encode(), b"opening-correction", b"second-retraction",
                                                b"adjacent-second", b"777775", b"888887"))
    proof(report, "computed", 10, 20, (2, 100))

    # End−1, end with no physical row at this receipt yet, exact initial close,
    # then end+1: only a visible close supplies values.
    before_end = capture(dll, 19)
    assert not bar(before_end, 10)["endedByCut"] and bar(before_end, 10)["state"] == "partial"
    assert b"888887" not in invoke(dll, 19, 256).stdout
    end_before = capture(dll, 20, 0)
    assert bar(end_before, 10)["endedByCut"] and bar(end_before, 10)["state"] == "partial"
    assert bar(end_before, 10)["completePrices"] is None
    end_after = capture(dll, 20, 2)
    assert bar(end_after, 10)["state"] == "complete" and bar(end_after, 10)["completePrices"]["closeRaw"] == 100
    after = capture(dll, 21, 0)
    assert bar(after, 10) == bar(end_after, 10)
    assert pair(after)["state"] == "insufficientEndedSlots"

    gap_at_close = capture(dll, 30, 256)
    assert bar(gap_at_close, 20)["state"] == "partial" and bar(gap_at_close, 20)["endedByCut"]
    proof(gap_at_close, "adjacentPairUnavailable", 10, 20)
    assert not any(x in invoke(dll, 32, 256).stdout for x in (b"second-final", b"second-correction", b"777775"))

    # Same local receipt, distinct global physical ordinal. Publication is not local visibility.
    hidden = capture(dll, 33, 0)
    assert bar(hidden, 20)["state"] == "partial"
    proof(hidden, "adjacentPairUnavailable", 10, 20)
    first = capture(dll, 33, 4)
    assert bar(first, 20)["state"] == "complete"
    assert origin(bar(first, 20)) == dict(versionId="second-final", priorVersionId="second-partial", sourcePublicationTick=30,
                                         firstLocalReceiptTick=33, firstPhysicalOrdinal=4)
    proof(first, "computed", 10, 20, (5, 100))
    assert bar(report, 20)["state"] == "correctedComplete" and origin(bar(report, 20))["firstPhysicalOrdinal"] == 5
    assert origin(bar(report, 20))["sourcePublicationTick"] == 32
    after_tie = capture(dll, 33, 256)
    assert after_tie["bars"] == report["bars"] and pair(after_tie) == pair(report)
    no_match = capture(dll, 34, 0)  # includes all earlier receipt ticks, irrespective of their ordinals
    assert no_match["bars"] == report["bars"] and pair(no_match) == pair(report)
    retry_final = capture(dll, 34, 6)
    assert retry_final["bars"] == no_match["bars"] and pair(retry_final) == pair(no_match)

    # Known zero is 0/100, not missing; a late correction to the older operand
    # changes the signed exact ratio only after its receipt.
    flat = capture(dll, 35)
    proof(flat, "computed", 10, 20, (0, 100))
    assert b"opening-correction" not in invoke(dll, 35, 256).stdout
    moved = capture(dll, 36)
    proof(moved, "computed", 10, 20, (-4, 104))
    assert origin(bar(moved, 10))["firstLocalReceiptTick"] == 36
    assert origin(bar(moved, 10))["sourcePublicationTick"] == 34
    gone = capture(dll, 38)
    proof(gone, "adjacentPairUnavailable", 10, 20)
    assert bar(gone, 20)["state"] == "retracted" and bar(gone, 20)["completePrices"] is None
    for tick in (39, 40):
        later = capture(dll, tick)
        assert bar(later, 20) == bar(gone, 20)

    # A calendar gap or a same-clock boundary between two sessions never
    # contributes a previous-session operand.
    for tick, name in ((60, "afternoon"), (70, "afternoon"), (80, "adjacent"), (90, "adjacent")):
        result = capture(dll, tick)
        assert pair(result)["sessionId"] == name and pair(result)["state"] == "insufficientEndedSlots"
        assert sum(b["completePrices"] is not None for b in result["bars"]) >= 2
        assert all(b["sessionId"] == name for b in pair(result)["requiredScheduledSlots"])
    terminal = capture(dll, 120)
    proof(terminal, "computed", 80, 90, (50, 400))
    return exact.stdout


def witnesses(dll, root):
    # A literal empty tape is valid unknown data, not zero or completed prices.
    object_ = json.loads(TAPE.read_bytes())
    clean = deepcopy(object_)
    clean["observations"] = []
    derived = root / "secret local file variants"
    stage(derived, clean)
    none = capture(dll, 33, 256, derived)
    assert all(b["state"] == "noObservation" and b["visibleOrigin"] is None for b in none["bars"])
    proof(none, "adjacentPairUnavailable", 10, 20)

    hole = deepcopy(object_)
    hole["observations"] = renumber([r for r in hole["observations"] if r["version"]["state"] != "retracted"])
    stage(derived, hole)
    missing = capture(dll, 40, 256, derived)
    assert all(bar(missing,x)["completePrices"] is not None for x in (10, 20))
    assert bar(missing, 30)["state"] == "noObservation"
    proof(missing, "adjacentPairUnavailable", 20, 30)

    # Compare exact earlier output bytes after a moved path, an omitted suffix
    # and a coherently repinned different future version payload. Full-tape hashes
    # do not leak through a historical projection.
    early = invoke(dll, 33, 4, expected=TAPE_SHA)
    shape(payload(early))
    copied = root / "new directory" / "secret local file moved pinned tape"
    copied.parent.mkdir()
    shutil.copyfile(TAPE, copied)
    assert invoke(dll, 33, 4, copied, TAPE_SHA).stdout == early.stdout
    other = deepcopy(object_)
    other["observations"] = other["observations"][:4]
    stage(derived, other)
    assert invoke(dll, 33, 4, derived).stdout == early.stdout
    other = deepcopy(object_)
    for row in other["observations"]:
        if row["version"]["versionId"] == "second-correction":
            row["version"]["prices"].update(highRaw=141, closeRaw=140)
    stage(copied, other)
    assert invoke(dll, 33, 4, copied).stdout == early.stdout
    reject(invoke(dll, 33, 4, copied, TAPE_SHA), b"tape digest mismatch")
    assert pair(capture(dll, 33, 5, copied))["simpleReturn"] == dict(numeratorRaw=40, denominatorRaw=100)

    # Absolute raw magnitudes and unreduced ratio, never floating point.
    amount = deepcopy(object_)
    amount["priceDenominator"] = 1_000_000_000
    greatest = amount["observations"][-2]["version"]["prices"]
    greatest.update(openRaw=999_999_999_999, highRaw=1_000_000_000_000, lowRaw=999_999_999_998, closeRaw=1_000_000_000_000)
    lowest = amount["observations"][-1]["version"]["prices"]
    lowest.update(openRaw=1, highRaw=1, lowRaw=1, closeRaw=1)
    stage(derived, amount)
    largest_delta = capture(dll, 100, 256, derived)
    assert largest_delta["priceDenominator"] == 1_000_000_000
    proof(largest_delta, "computed", 80, 90, (-999_999_999_999, 1_000_000_000_000))

    # 256 rows, name-independent observation tape byte bound, only one capture for output.
    occurrence = deepcopy(object_["observations"][-1])
    occurrence["localReceiptTick"] = 120
    object_["observations"] += [deepcopy(occurrence) for _ in range(256 - len(object_["observations"]))]
    renumber(object_["observations"])
    stage(derived, object_)
    original = derived.read_bytes()
    assert len(original) < 128 << 10
    assert capture(dll, 120, 256, derived)["bars"] == capture(dll, 120, 256)["bars"]
    derived.write_bytes(original.ljust(128 << 10, b" "))
    shape(payload(invoke(dll, 120, 256, derived)))
    derived.write_bytes(derived.read_bytes() + b" ")
    reject(invoke(dll, 120, 256, derived), b"bounded single-link regular")


def refusal(dll, root):
    bad = root / "secret local file bad fixture"
    base = json.loads(TAPE.read_bytes())
    reject(invoke(dll, 20, 0, expected="a"*64), b"digest mismatch")
    reject(invoke(dll, 20, 0, expected="A"*64), b"lowercase tape SHA-256")
    reject(run(dll, [MODE, TAPE, TAPE_SHA, "20"]), b"Usage:", code=2)
    for a,b in ((9,0),(121,0),(-1,2),("01",0),(20,-1),(20,257),(20,"01"),(True,0)):
        reject(invoke(dll,a,b))
    for change,wanted in [
        (lambda d:d["observations"][-1]["version"]["prices"].update(closeRaw=0), b"bounded whole integers"),
        (lambda d:d["observations"][-1]["version"]["prices"].update(closeRaw=450.0), b"bounded whole integers"),
        (lambda d:d["observations"][-1]["version"]["prices"].update(closeRaw=True), b"bounded whole integers"),
        (lambda d:d["observations"][-1]["version"]["prices"].update(closeRaw=450.000001), b"bounded whole integers"),
        (lambda d:d["observations"][-1]["version"]["prices"].update(lowRaw=900), b"coherent extrema"),
        (lambda d:d["observations"][-1]["version"]["prices"].update(highRaw=431), b"coherent extrema"),
        (lambda d:d["observations"][-1].update(physicalOrdinal=99), b"physical ordinals"),
        (lambda d:d["observations"][-1].update(localReceiptTick=89), b"receipt clock regressed"),
        (lambda d:d["observations"][-1]["version"].update(sourcePublicationTick=99), b"before its scheduled end"),
        (lambda d:d["observations"][-1]["version"].update(sourcePublicationTick=101), b"bounded whole integers"),
        (lambda d:d["observations"][-1]["version"].update(barStartTick=89), b"scheduled slot"),
        (lambda d:d["observations"][-1]["version"].update(sessionId="afternoon"), b"scheduled slot"),
        (lambda d:d["observations"][-1]["version"].update(priorVersionId="opening-final"), b"revision lineage"),
        (lambda d:d["observations"][10]["version"].update(priorVersionId="second-partial"), b"changed reuse"),
        (lambda d:d["observations"][8]["version"].update(prices=dict(openRaw=100,closeRaw=100,highRaw=100,lowRaw=100)),
         b"explicitly carry null prices"),
        (lambda d:d["observations"][0]["version"].update(state="retracted",prices=None), b"revision lineage"),
        (lambda d:d["observations"][4]["version"].update(state="partial"), b"revision lineage"),
        (lambda d:d["calendar"]["sessions"][2].update(startTick=79), b"nonoverlapping"),
        (lambda d:d["calendar"]["sessions"][2].update(startTick=999_999_999_999), b"within the authored calendar"),
        (lambda d:d["calendar"].update(slotWidthTicks=0), b"bounded whole integers"),
        (lambda d:d["calendar"].update(slotWidthTicks=9_223_372_036_854_775_808), b"bounded whole integers"),
        (lambda d:d["calendar"].update(sessions=d["calendar"]["sessions"] * 3), b"bounded bar calendar"),
        (lambda d:d.update(observations=d["observations"] * 17), b"bounded bar observation"),
        (lambda d:d.update(source="outside"), b"tape shape or scope"),
    ]:
        altered = deepcopy(base)
        change(altered)
        stage(bad, altered)
        reject(invoke(dll, 20, 2, bad), wanted)

    resurrected = deepcopy(base)
    row = deepcopy(resurrected["observations"][4])
    row["localReceiptTick"] = 40
    row["version"].update(versionId="new-after-retraction", priorVersionId="second-retraction", sourcePublicationTick=40)
    resurrected["observations"].insert(11, row)
    renumber(resurrected["observations"])
    stage(bad, resurrected)
    reject(invoke(dll, 20, 2, bad), b"terminal transition")
    for wrong in (
        b"[" * 100 + b"]" * 100,
        TAPE.read_bytes().replace(b'"schemaVersion": 1', b'"schemaVersion": 1,"schemaVersion":1'),
        TAPE.read_bytes().replace(b'"closeRaw":450', b'"closeRaw":45e1'),
        TAPE.read_bytes().replace(b'"localReceiptTick":100', b'"localReceiptTick":-0'),
    ):
        bad.write_bytes(wrong)
        reject(invoke(dll, 20, 2, bad))
    bad.unlink()
    os.mkfifo(bad)
    reject(invoke(dll, 20, 2, bad, expected=TAPE_SHA), b"bounded single-link regular")
    bad.unlink()
    bad.symlink_to(TAPE)
    reject(invoke(dll, 20, 2, bad, expected=TAPE_SHA), b"bounded single-link regular")
    bad.unlink()
    bad.symlink_to(TAPE.parent, target_is_directory=True)
    reject(invoke(dll, 20, 2, bad/TAPE.name, expected=TAPE_SHA), b"without following links")

    # Older path-first quote command still accepts a filename equal to the new token.
    existing = ROOT / "fixtures" / "synthetic-quotes.jsonl"
    fixture = root / MODE
    shutil.copyfile(existing, fixture)
    a = run(dll, [MODE, "--max-quote-age-ms", "250"], cwd=root)
    b = run(dll, [existing, "--max-quote-age-ms", "250"])
    assert a.returncode == b.returncode == 0 and not a.stderr and not b.stderr
    assert a.stdout == b.stdout and len(a.stdout.splitlines()) == 23


if __name__ == "__main__":
    dll = Path(sys.argv[1]).resolve()
    with TemporaryDirectory(prefix="egm-bar-availability-") as folder:
        root = Path(folder)
        golden = baseline(dll, root)
        witnesses(dll, root)
        refusal(dll, root)
    if len(sys.argv) == 3:
        with Path(sys.argv[2]).open("xb") as outfile:
            outfile.write(golden)
    print("PASS: bounded synthetic bar visibility, exact receipt/ordinal cuts, adjacent complete feature, irreversible retraction and valid future independence")
