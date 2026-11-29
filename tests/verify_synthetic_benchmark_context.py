"""Drive the real native benchmark CLI; compute independent exact-return oracles."""

from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_strategy_cost_sensitivity import digest, payload, pin, raw, run

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PLAN_FILE = FIXTURES / "synthetic-benchmark-plan-v1.json"
TARGET_FILE = FIXTURES / "synthetic-benchmark-target-v1.jsonl"
BENCH_FILE = FIXTURES / "synthetic-benchmark-reference-v1.jsonl"
MODE = "synthetic-benchmark-context"
PLAN_SHA = "f7b7eb8e219d847781eeddb065e63c4a3359364f7333d7a1fb2bfeb7b322c509"
TARGET_SHA = "0ca21824b8eb259c062c9e0318c8bb5a3d97580599e54c5746edb4d08e754848"
BENCH_SHA = "17fdda1ec0703e6235e3e792abd1688a2e9c01bcef268c50234eae0fd4db00aa"
GOLDEN_SHA = "c9d30010a0628ce795684b53c9fd5888c2f7f71e89db09d52f1f2191990558f8"
TARGET = ("synthetic-target-feed", "TARGET-DEMO")
BENCH = ("synthetic-benchmark-feed", "BENCH-DEMO")


def timestamp(tick):
    assert 0 <= tick < 10_000_000
    return f"2026-01-02T14:30:00.{tick:07}Z"


def quote(scope, seq, event, receipt, bid, *, ask=None, kind="update", market="open"):
    return dict(schemaVersion=1, source=scope[0], instrument=scope[1], sequence=seq, kind=kind,
                eventAtUtc=timestamp(event), receivedAtUtc=timestamp(receipt), bid=str(bid),
                ask=str(bid if ask is None else ask), marketStatus=market)


def tape(rows):
    # Deliberately emit rather than reparse the authored decimal tokens. Parser
    # adversaries can supply valid JSON numbers outside the exact fixture schema.
    return ("".join("{" + ",".join(json.dumps(k) + ":" + (str(v) if k in ("bid", "ask") else json.dumps(v))
                                  for k, v in row.items()) + "}\n" for row in rows)).encode()


def anchor(rows, index):
    row = rows[index - 1]
    return dict(physicalLine=index, sequence=row["sequence"], sourceAtUtc=row["eventAtUtc"],
                receiptAtUtc=row["receivedAtUtc"])


def plan_for(target, benchmark, *, target_bytes=None, benchmark_bytes=None, decision=2,
             reference=1, source_age=900_000, receipt_age=900_000, native_age=100):
    return dict(schemaVersion=1, kind="syntheticBenchmarkPlan", clock="authoredSharedUtc100ns",
                target=dict(source=TARGET[0], instrument=TARGET[1], sha256=digest(
                    tape(target) if target_bytes is None else target_bytes)),
                benchmark=dict(source=BENCH[0], instrument=BENCH[1], sha256=digest(
                    tape(benchmark) if benchmark_bytes is None else benchmark_bytes)),
                nativeMaxQuoteAgeMs=native_age,
                benchmarkAge=dict(maxSourceAgeTicks=source_age, maxReceiptAgeTicks=receipt_age),
                reference=anchor(target, reference), decision=anchor(target, decision))


def invoke(dll, plan, target, benchmark, pins=None, **kwargs):
    p, t, b = pins or (pin(plan), pin(target), pin(benchmark))
    return run(dll, [MODE, plan, p, target, t, benchmark, b], **kwargs)


def reject(result, text=None, code=1):
    assert result.returncode == code and not result.stdout and result.stderr, result
    if text is not None:
        assert text in result.stderr, result
    assert b"private path" not in result.stderr and b"ignored-secret" not in result.stderr, result


def shape(result):
    report = payload(result)
    assert set(report) == {
        "schemaVersion", "kind", "clock", "nanosecondsPerTick", "benchmarkReceiptRule", "priceBasis",
        "nativeMaxQuoteAgeMs", "benchmarkAge", "target", "benchmark", "targetMinusBenchmarkSimpleReturn",
        "syntheticOnly", "descriptiveOnly", "continuousCoverageVerified", "realClockSynchronizationVerified",
        "entryEligibilityDecided", "strategyExecuted"}
    assert report["schemaVersion"] == 1 and report["kind"] == "syntheticStrictPriorBenchmarkContext"
    assert report["clock"] == "authoredSharedUtc100ns" and report["nanosecondsPerTick"] == 100
    assert report["benchmarkReceiptRule"] == "strictlyBeforeEachTargetReceipt"
    assert report["priceBasis"] == "nativeReadyBidAtTwoEndpoints"
    assert report["syntheticOnly"] and report["descriptiveOnly"]
    assert not any(report[key] for key in ("continuousCoverageVerified", "realClockSynchronizationVerified",
                                            "entryEligibilityDecided", "strategyExecuted"))
    for side in ("target", "benchmark"):
        assert set(report[side]) == {"scope", "reference", "decision", "movement"}
        for key in ("reference", "decision"):
            arm = report[side][key]
            assert set(arm) == {"status", "visibleAnchor", "nativeVerdict", "sourceAgeTicks", "receiptAgeTicks", "bid", "ask"}
            assert (arm["bid"] is not None and arm["ask"] is not None) == (arm["status"] == "ready"), arm
    return report


def fraction(value, expected):
    if expected is None:
        assert value is None, value
    else:
        assert value == dict(numerator=str(expected.numerator), denominator=str(expected.denominator)), (value, expected)


def ret(a, b):
    return (Fraction(b) - Fraction(a)) / Fraction(a)


def movements(r, target, bench, *, target_state="computed", bench_state="computed"):
    assert r["target"]["movement"]["status"] == target_state
    assert r["benchmark"]["movement"]["status"] == bench_state
    fraction(r["target"]["movement"]["simpleReturn"], target)
    fraction(r["benchmark"]["movement"]["simpleReturn"], bench)
    fraction(r["targetMinusBenchmarkSimpleReturn"], target - bench if target is not None and bench is not None else None)


def benchpoint(r, key, status, line=None, native=None, ages=None):
    point = r["benchmark"][key]
    assert (point["status"], point["nativeVerdict"]) == (status, native), point
    if line is None:
        assert point["visibleAnchor"] is point["sourceAgeTicks"] is point["receiptAgeTicks"] is None
    else:
        assert point["visibleAnchor"]["physicalLine"] == line, point
    if ages is not None:
        assert (point["sourceAgeTicks"], point["receiptAgeTicks"]) == ages, point
    return point


def make_case(dll, root, t, b, *, alter_plan=None, target_bytes=None, benchmark_bytes=None,
              plan_bytes=None, **opts):
    target = root / "private path target.jsonl"
    benchmark = root / "private path benchmark.jsonl"
    plan = root / "private path plan.json"
    target.write_bytes(tape(t) if target_bytes is None else target_bytes)
    benchmark.write_bytes(tape(b) if benchmark_bytes is None else benchmark_bytes)
    data = plan_for(t, b, target_bytes=target_bytes, benchmark_bytes=benchmark_bytes, **opts)
    if alter_plan:
        alter_plan(data)
    plan.write_bytes(raw(data) if plan_bytes is None else plan_bytes)
    return invoke(dll, plan, target, benchmark)


def fixture_rows():
    t = [quote(TARGET, 10, 280_000, 300_000, "100.25", ask="100.30", kind="snapshot"),
         quote(TARGET, 11, 790_000, 800_000, "98.75", ask="98.79"),
         quote(TARGET, 12, 990_000, 1_000_000, "110.125")]
    b = [quote(BENCH, 20, 180_000, 200_000, "80.125", kind="snapshot"),
         quote(BENCH, 21, 250_000, 300_000, "50.13"),
         quote(BENCH, 21, 250_000, 400_000, "50.1300"),
         quote(BENCH, 22, 680_000, 700_000, "85.50"),
         quote(BENCH, 23, 750_000, 800_000, "95.125"),
         quote(BENCH, 24, 1_050_000, 1_100_000, "190.010")]
    return t, b


def baseline(dll, root, report_path):
    assert (pin(PLAN_FILE), pin(TARGET_FILE), pin(BENCH_FILE)) == (PLAN_SHA, TARGET_SHA, BENCH_SHA)
    t, b = fixture_rows()
    assert tape(t) == TARGET_FILE.read_bytes() and tape(b) == BENCH_FILE.read_bytes()
    pins = PLAN_SHA, TARGET_SHA, BENCH_SHA
    exact = invoke(dll, PLAN_FILE, TARGET_FILE, BENCH_FILE, pins)
    report = shape(exact)
    assert digest(exact.stdout) == GOLDEN_SHA
    assert invoke(dll, PLAN_FILE, TARGET_FILE, BENCH_FILE, pins,
                  zone="America/New_York", cwd=root).stdout == exact.stdout
    for forbidden in (*pins, "190.010", "95.125", "110.125", "50.13", "private path"):
        assert forbidden.encode() not in exact.stdout
    movements(report, ret("100.25", "98.75"), ret("80.125", "85.50"))
    benchpoint(report, "reference", "ready", 1, "ready", (120_000, 100_000))
    benchpoint(report, "decision", "ready", 4, "ready", (120_000, 100_000))
    assert report["target"]["reference"]["visibleAnchor"]["physicalLine"] == 1
    assert report["target"]["decision"]["visibleAnchor"]["physicalLine"] == 2
    report_path.write_bytes(exact.stdout)

    # Independently pinned moved paths plus valid different suffixes may not
    # identify or perturb an earlier cut. A repinned malformed suffix refuses.
    assert make_case(dll, root, t[:2], b[:4]).stdout == exact.stdout
    extra = quote(BENCH, 901, 1_500_000, 1_600_000, "9999.9999", kind="snapshot")
    assert make_case(dll, root, t[:2], [*b, extra]).stdout == exact.stdout
    reject(make_case(dll, root, t, b, benchmark_bytes=tape(b) + b"[]\n"))
    reject(make_case(dll, root, t, b, target_bytes=tape(t) + b"{}\n"))

    # Both cross-stream ties were invisible above, not "sorted" by older
    # provider stamps. With later targets the formerly tied rows are visible.
    early = shape(make_case(dll, root, t, b[:3]))
    benchpoint(early, "reference", "ready", 1, "ready", (120_000, 100_000))
    benchpoint(early, "decision", "ready", 2, "ready", (550_000, 500_000))
    movements(early, ret("100.25", "98.75"), ret("80.125", "50.13"))
    late = shape(make_case(dll, root, t, b, decision=3))
    benchpoint(late, "decision", "ready", 5, "ready", (250_000, 200_000))
    movements(late, ret("100.25", "110.125"), ret("80.125", "95.125"))


def endpoint_cases(dll, root):
    t, b = fixture_rows()
    result = shape(make_case(dll, root, t, b[:1]))
    movements(result, ret("100.25", "98.75"), None, bench_state="sameBenchmarkObservation")
    assert (result["benchmark"]["reference"]["visibleAnchor"] ==
            result["benchmark"]["decision"]["visibleAnchor"])
    dup_only = [b[0], dict(b[0], receivedAtUtc=timestamp(650_000), bid="80.1250", ask="80.1250")]
    assert make_case(dll, root, t, dup_only).stdout == make_case(dll, root, t, b[:1]).stdout
    result = shape(make_case(dll, root, t, dup_only, source_age=600_000))
    benchpoint(result, "decision", "sourceTooOld", 1, "ready", (620_000, 600_000))
    movements(result, ret("100.25", "98.75"), None, bench_state="endpointUnavailable")

    equal = quote(BENCH, 21, 680_000, 700_000, "80.125000")
    result = shape(make_case(dll, root, t, [b[0], equal]))
    movements(result, ret("100.25", "98.75"), Fraction(0))
    tzero = [t[0], dict(t[1], bid="100.2500", ask="101")]
    movements(shape(make_case(dll, root, tzero, [b[0], equal])), Fraction(0), Fraction(0))
    result = shape(make_case(dll, root, t, [b[-1]]))
    for key in ("reference", "decision"):
        benchpoint(result, key, "noStrictPriorObservation")
    movements(result, ret("100.25", "98.75"), None, bench_state="endpointUnavailable")

    # Old source newly received cannot backfill. Low-receipt lag does not make
    # an old source fresh. Age boundaries are evaluated separately at *each* target.
    prior = [b[0], quote(BENCH, 21, 599_999, 799_999, "81")]
    exact = shape(make_case(dll, root, t, prior, source_age=200_001, receipt_age=100_000))
    benchpoint(exact, "decision", "ready", 2, "ready", (200_001, 1))
    over = shape(make_case(dll, root, t, prior, source_age=200_000, receipt_age=100_000))
    benchpoint(over, "decision", "sourceTooOld", 2, "ready", (200_001, 1))
    benchpoint(over, "reference", "ready", 1, "ready", (120_000, 100_000))
    delayed = [b[0], quote(BENCH, 21, 299_999, 300_001, "81")]
    result = shape(make_case(dll, root, t, delayed))
    benchpoint(result, "reference", "ready", 1, "ready", (120_000, 100_000))
    benchpoint(result, "decision", "ready", 2, "ready", (500_001, 499_999))

    for src, rcv, status in [(120_000, 100_000, "ready"), (119_999, 100_000, "sourceTooOld"),
                             (120_000, 99_999, "receiptTooOld"), (119_999, 99_999, "bothClocksTooOld")]:
        result = shape(make_case(dll, root, t, [b[0], b[1], b[2], b[3]], source_age=src, receipt_age=rcv))
        benchpoint(result, "reference", status, 1, "ready", (120_000, 100_000))
        benchpoint(result, "decision", status, 4, "ready", (120_000, 100_000))

    # Native arrival freshness and authored per-target age are distinct. A
    # one-tick late arrival is native stale even with generous endpoint policy.
    stale = quote(BENCH, 21, 200_000, 700_001, "82")
    result = shape(make_case(dll, root, t, [b[0], stale], native_age=50))
    benchpoint(result, "decision", "nativeQuoteNotReady", 2, "staleQuote", (600_000, 99_999))
    exact_native = dict(stale, receivedAtUtc=timestamp(700_000))
    result = shape(make_case(dll, root, t, [b[0], exact_native], native_age=50))
    benchpoint(result, "decision", "ready", 2, "ready", (600_000, 100_000))


def native_cases(dll, root):
    t, b = fixture_rows()
    check = lambda rows: shape(make_case(dll, root, t, rows))
    target_move = ret("100.25", "98.75")
    # Equal receipts inside one file follow recorded physical order, unlike
    # the unresolvable cross-tape tie.
    same_receipt = [b[0], quote(BENCH, 21, 625_001, 700_000, "83"),
                    quote(BENCH, 22, 625_002, 700_000, "87")]
    result = check(same_receipt)
    benchpoint(result, "decision", "ready", 3, "ready")
    movements(result, target_move, ret("80.125", "87"))
    ignored = [*same_receipt, dict(same_receipt[-1], receivedAtUtc=timestamp(760_000)),
               dict(same_receipt[1], receivedAtUtc=timestamp(770_000))]
    assert make_case(dll, root, t, ignored).stdout == make_case(dll, root, t, same_receipt).stdout
    unknown = check([b[0], quote(BENCH, 23, 615_000, 630_000, "82"),
                     quote(BENCH, 22, 590_000, 650_000, "83"),
                     quote(BENCH, 24, 675_000, 680_000, "84")])
    benchpoint(unknown, "decision", "nativeQuoteNotReady", 4, "snapshotRequired")
    movements(unknown, target_move, None, bench_state="endpointUnavailable")
    conflict = [b[0], quote(BENCH, 20, 180_000, 630_000, "80.126", kind="snapshot"),
                dict(b[0], receivedAtUtc=timestamp(642_000)),
                quote(BENCH, 21, 650_000, 660_000, "82")]
    benchpoint(check(conflict[:3]), "decision", "nativeQuoteNotReady", 2, "sequenceConflict")
    benchpoint(check(conflict), "decision", "nativeQuoteNotReady", 4, "snapshotRequired")
    recovered = [*conflict, quote(BENCH, 30, 700_000, 710_000, "91", kind="snapshot")]
    benchpoint(check(recovered), "decision", "ready", 5, "ready")
    movements(check(recovered), target_move, ret("80.125", "91"))
    gap = [b[0], quote(BENCH, 22, 610_000, 660_000, "94"),
           quote(BENCH, 23, 677_000, 680_000, "89", kind="snapshot")]
    benchpoint(check(gap[:2]), "decision", "nativeQuoteNotReady", 2, "sequenceGap")
    benchpoint(check(gap), "decision", "ready", 3, "ready")

    for kind, market, event, bid, ask, verdict in [
        ("update", "halted", 650_000, "80", "81", "marketHalted"),
        ("update", "closed", 650_000, "80", "81", "marketClosed"),
        ("update", "unknown", 650_000, "80", "81", "marketStatusUnknown"),
        ("update", "open", 660_001, "80", "81", "futureQuote"),
        ("update", "open", 650_000, "0", "81", "invalidPrices"),
        ("snapshot", "open", 650_000, "-3", "81", "invalidPrices"),
        ("update", "open", 650_000, "82", "81", "invalidPrices"),
        ("update", "open", 179_999, "80", "81", "sourceTimeRegression"),
    ]:
        broken = [b[0], quote(BENCH, 21, event, 660_000, bid, ask=ask, kind=kind, market=market)]
        benchpoint(check(broken), "decision", "nativeQuoteNotReady", 2, verdict)
        after = [*broken, quote(BENCH, 22, 720_000, 725_000, "85")]
        benchpoint(check(after), "decision", "ready" if kind == "update" else "nativeQuoteNotReady",
                   3, "ready" if kind == "update" else "snapshotRequired")

    blocked_target = [t[0], dict(t[1], marketStatus="closed")]
    report = shape(make_case(dll, root, blocked_target, b))
    assert report["target"]["decision"]["nativeVerdict"] == "marketClosed"
    movements(report, None, ret("80.125", "85.50"), target_state="endpointUnavailable")

    ignored_target = [t[0], quote(TARGET, 12, 600_000, 700_000, "106", kind="snapshot"), t[1]]
    report = shape(make_case(dll, root, ignored_target, b, decision=3))
    point = report["target"]["decision"]
    assert (point["status"], point["nativeVerdict"], point["visibleAnchor"]["physicalLine"]) == (
        "nativeQuoteNotReady", "outOfOrder", 3)
    movements(report, None, ret("80.125", "85.50"), target_state="endpointUnavailable")


def exactness_and_refusals(dll, root):
    t, b = fixture_rows()
    repinned = lambda **kw: make_case(dll, root, t, b, **kw)
    wide = [dict(t[0], bid="999999999999999999999999", ask="999999999999999999999999"),
            dict(t[1], bid="876543210987654321.321987", ask="876543210987654321.321987")]
    narrow = [dict(b[0], bid="0.000000000001", ask="0.000000000001"),
              quote(BENCH, 21, 680_000, 700_000, "0.123456789012")]
    value = make_case(dll, root, wide, narrow)
    report = json.loads(value.stdout, parse_float=Decimal)
    assert report["target"]["decision"]["bid"] == Decimal(wide[1]["bid"])
    movements(report, ret(wide[0]["bid"], wide[1]["bid"]), ret(narrow[0]["bid"], narrow[1]["bid"]))

    for bad in ("1e0", "1E+0", "1.0000000000001", "1.00000000000000000000000000001",
                "1234567890123456789012345", "79228162514264337593543950336"):
        damaged = [*b, dict(b[-1], bid=bad)]
        reject(repinned(benchmark_bytes=tape(damaged)), b"exact bounded native decimal")
        # Even a known older sequence that native replay would ignore is shape checked.
        damaged = [*b, dict(b[0], receivedAtUtc=timestamp(1_200_000), ask=bad)]
        reject(repinned(benchmark_bytes=tape(damaged)), b"exact bounded native decimal")
    for bad in ("2026-01-02T14:30:00.08000001Z", "2026-01-02T14:30:00.08000000Z",
                "2026-01-02T14:30:00.0800000-00:00", "2026-01-02T14:30:00.0800000",
                "2026-01-02T14:30:00.0800000+01:00", "2026-01-02t14:30:00.0800000Z"):
        reject(repinned(benchmark_bytes=tape([*b, dict(b[-1], eventAtUtc=bad)])), b"exact UTC clock")
        reject(repinned(alter_plan=lambda p: p["decision"].update(receiptAtUtc=bad)), b"exact UTC clock")
    offset = [dict(row, receivedAtUtc=row["receivedAtUtc"][:-1] + "+00:00") for row in b]
    assert repinned(benchmark_bytes=tape(offset)).stdout == repinned().stdout

    for anchor_field, invalid_value in (("physicalLine", 1), ("physicalLine", 3), ("sequence", 10), ("sequence", 14),
                                       ("sourceAtUtc", timestamp(790_001)), ("receiptAtUtc", timestamp(800_001)),
                                       ("receiptAtUtc", timestamp(300_000)), ("physicalLine", 513), ("sequence", True)):
        reject(repinned(alter_plan=lambda p: p["decision"].update({anchor_field: invalid_value})))
    for field, invalid_value in (("maxSourceAgeTicks", 600_000_001), ("maxSourceAgeTicks", -1),
                                 ("maxReceiptAgeTicks", True), ("maxReceiptAgeTicks", 600_000_001)):
        reject(repinned(alter_plan=lambda p: p["benchmarkAge"].update({field: invalid_value})))
    for edit in [
        lambda p: p["benchmark"].update(source=TARGET[0]),
        lambda p: p["benchmark"].update(instrument=TARGET[1]),
        lambda p: p["benchmark"].update(source=TARGET[0].upper()),
        lambda p: p["target"].update(source=BENCH[1].lower()),
        lambda p: p["target"].update(source="mispaired-source"),
        lambda p: p["benchmark"].update(sha256=p["target"]["sha256"]),
        lambda p: p.update(target=p["benchmark"], benchmark=p["target"]),
        lambda p: p.update(extra="ignored-secret"),
        lambda p: p.update(nativeMaxQuoteAgeMs=0),
    ]:
        reject(repinned(alter_plan=edit))

    invalid_suffixes = (
        b"{}\n", b'{"nested":{"x":{"y":{"z":{"a":1}}}}}\n', b"\xff\n", b"\n", b'{"x":"ignored-secret"}\n',
        tape([dict(b[-1], instrument="UNPLANNED")]), tape([dict(b[-1], source=TARGET[0])]),
        tape([dict(b[-1], source=BENCH[0].upper())]),
        tape([dict(b[-1], receivedAtUtc=timestamp(1_099_999))]),
        tape([dict(b[-1], marketStatus="closed,open")]),
        tape([b[-1]]).replace(b'"bid":', b'"bid":0,"bid":', 1), b" " * 2048 + tape([b[-1]]),
    )
    for suffix in invalid_suffixes:
        reject(repinned(benchmark_bytes=tape(b) + suffix))
    valid_line = tape([b[-1]])
    at_row_budget = tape(b) + b" " * (2048 - len(valid_line) + 1) + valid_line
    assert repinned(benchmark_bytes=at_row_budget).stdout == repinned().stdout
    at_count_budget = tape(b) + valid_line * (512 - len(b))
    assert repinned(benchmark_bytes=at_count_budget).stdout == repinned().stdout
    escaped_clock = tape(b).replace(b"2026-01-02T14", b"2026-01-02\\u005414", 1)
    reject(repinned(benchmark_bytes=escaped_clock), b"exact UTC clock")
    reject(repinned(benchmark_bytes=tape(b).rstrip(b"\n")))
    reject(repinned(benchmark_bytes=tape(b).replace(b"\n", b"\r\n")))
    reject(repinned(benchmark_bytes=tape(b[:1]) * 513), b"physical row budget")
    reject(repinned(benchmark_bytes=b" " * ((256 << 10) + 1)), b"bounded single-link regular")
    reject(repinned(plan_bytes=b" " * ((16 << 10) + 1)), b"bounded single-link regular")
    reject(repinned(plan_bytes=raw(plan_for(t, b)).replace(b'"schemaVersion":', b'"schemaVersion":0,"schemaVersion":', 1)))

    p, t_path, b_path = PLAN_FILE, TARGET_FILE, BENCH_FILE
    pins = PLAN_SHA, TARGET_SHA, BENCH_SHA
    for wrong in [("0" * 64, *pins[1:]), (pins[0], pins[2], pins[1]), (*pins[:2], "0" * 64),
                  (pins[0].upper(), *pins[1:]), (pins[0], pins[1], pins[1])]:
        reject(invoke(dll, p, t_path, b_path, wrong))
    reject(invoke(dll, p, b_path, t_path, pins), b"target quote tape digest mismatch")
    reject(invoke(dll, p, t_path, b_path, (pins[0], "abc", pins[2])))
    reject(run(dll, [MODE]), b"Usage:", code=2)
    private = root / "private path aliases"
    private.mkdir()
    fifo = private / "private path fifo"
    os.mkfifo(fifo)
    leaf = private / "leaf"
    leaf.symlink_to(b_path)
    directory_link = private / "parent"
    directory_link.symlink_to(b_path.parent, target_is_directory=True)
    hard = private / "hard-source"
    origin = private / "hard-origin"
    origin.write_bytes(b_path.read_bytes())
    os.link(origin, hard)
    for forbidden in (fifo, leaf, directory_link / b_path.name, private, hard):
        reject(invoke(dll, p, t_path, forbidden, pins))


def main():
    dll, report = map(Path, sys.argv[1:])
    with TemporaryDirectory(prefix="egm-benchmark-test-") as temp:
        root = Path(temp)
        baseline(dll, root, report)
        endpoint_cases(dll, root)
        native_cases(dll, root)
        exactness_and_refusals(dll, root)
    print("PASS synthetic benchmark context: strict prior native observations, exact typed endpoints and fractions, pinned bounded refusal")


if __name__ == "__main__":
    main()
