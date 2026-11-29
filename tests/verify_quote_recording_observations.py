"""Exercise the private diagnostic CLI against independent synthetic oracles."""

from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
PREP = ROOT / "ops" / "prepare_quote_recording.py"
CLI = ROOT / "ops" / "inspect_quote_recording.py"
DECL = FIXTURES / "synthetic-prepared-quote-recording.json"
CSV = FIXTURES / "synthetic-prepared-quote-recording.csv"
PLAN = FIXTURES / "synthetic-quote-observation-plan.json"
CLOCKS = ["sourceEventNs", "providerCaptureNs", "localReceiptNs"]
PACKET_PIN = "bb6e41ab69552fabf68e0c7b1c4aefb58b7ebf55f82c8dd2f14ed43ade798a98"
MARKERS = (b"secret local path", b"SyntheticDeck", b"ALPHA-X", b"authored-test-only",
           b"1700000000000000019", b"9223372036854775807")


def digest(raw):
    return sha256(raw).hexdigest()


def pin(path):
    return digest(path.read_bytes())


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"


def run(argv, root):
    return subprocess.run(argv, cwd=root, check=False, stdin=subprocess.DEVNULL, capture_output=True, timeout=5)


def prepare(root, decl, src, packet, *, valid=True):
    result = run([sys.executable, "-B", PREP, "prepare", decl, pin(decl), src, pin(src), packet], root)
    if valid:
        assert result.returncode == 0 and not result.stderr, result
        assert json.loads(result.stdout)["packetSha256"] == pin(packet), result
    else:
        reject(result, b"outside the declared half-open window")
        assert not packet.exists()


def arguments(mode, decl, src, packet, plan, report, report_sha=None, *,
              declaration_sha=None, data_sha=None, packet_sha=None, plan_sha=None):
    argv = [sys.executable, "-B", CLI, mode, decl, declaration_sha or pin(decl), src, data_sha or pin(src),
            packet, packet_sha or pin(packet), plan, plan_sha or pin(plan), report]
    return argv if mode == "inspect" else [*argv, report_sha or pin(report)]


def report_result(result, report, *, verify=False):
    assert result.returncode == 0 and not result.stderr, result
    raw = report.read_bytes()
    assert stat.S_IMODE(report.stat().st_mode) == 0o600
    assert result.stdout == canonical({
        "schemaVersion": 1, "reportSha256": digest(raw), "observationGeometryOnly": True,
        "kind": "verifiedQuoteRecordingObservationReport" if verify else "inspectedQuoteRecording"})
    assert not any(m in result.stdout for m in MARKERS)
    report = json.loads(raw)
    assert raw == canonical(report) and report["kind"] == "recordedQuoteObservationReport"
    assert report["boundary"]["observationGeometryOnly"] is True
    assert all(v is False for k, v in report["boundary"].items() if k != "observationGeometryOnly")
    assert not any(k in raw for k in (b'"quotes"', b'"replayEligible"', b'"bidRaw"', b'"askRaw"',
                                     b'authored-test-only', b'physicalRecordSha256'))
    grid, n = report["selectedWindow"], report["recording"]["rowCount"]
    assert grid["assignedRows"] + grid["missingSelectionClockRows"] == n
    assert grid["assignedRows"] == sum(grid["observedRowsByBin"])
    assert len(grid["observedRowsByBin"]) == grid["totalBins"]
    assert grid["binsWithObservedRows"] == sum(x > 0 for x in grid["observedRowsByBin"])
    union = report["jointClockPresence"]
    assert union["clockOrder"] == CLOCKS and sum(union["rowsByPresentMask"].values()) == n
    assert set(union["rowsByPresentMask"]) == {format(i, "03b") for i in range(8)}
    for j, role in enumerate(CLOCKS):
        axis = report["clocks"][role]
        assert sum(v for k, v in union["rowsByPresentMask"].items() if k[j] == "1") == axis["presentRows"]
        assert axis["presentRows"] + axis["missingRows"] == n
        assert sum(axis[x] for x in ("increasePairs", "tiePairs", "decreasePairs")) == axis["adjacentPresentPairs"]
        assert (axis["largestAdjacentIncrease"] is None) == (axis["increasePairs"] == 0)
    return report


def reject(result, diagnostic=None):
    assert result.returncode == 1 and not result.stdout and result.stderr, result
    if diagnostic:
        assert diagnostic in result.stderr, result
    assert not any(m in result.stderr for m in MARKERS), result


def empty_run(position, lower, upper):
    return dict(position=position, firstBin=lower, endBinExclusive=upper)


def plan_for(target, packet_pin, width):
    target.write_bytes(canonical(
        dict(schemaVersion=1, kind="recordedQuoteObservationPlan", binWidthNs=width, packetSha256=packet_pin)))
    return target


def fixture(root):
    packet, report, second = (root / k for k in ("original packet", "first report", "another report"))
    prepare(root, DECL, CSV, packet)
    assert pin(packet) == PACKET_PIN
    got = report_result(run(arguments("inspect", DECL, CSV, packet, PLAN, report), root), report)
    report_result(run(arguments("inspect", DECL, CSV, packet, PLAN, second), ROOT), second)
    assert second.read_bytes() == report.read_bytes()
    report_result(run(arguments("verify", DECL, CSV, packet, PLAN, report), root), report, verify=True)
    assert got["inputs"] == dict(declarationSha256=pin(DECL), dataSha256=pin(CSV), packetSha256=PACKET_PIN,
                                 observationPlanSha256=pin(PLAN))
    assert got["recording"]["declaredMapping"]["venueScope"] == "singleVenueTopOfBook"
    assert got["recording"]["declaredClockRelation"] == "unverified"
    grid = got["selectedWindow"]
    assert (grid["totalBins"], grid["binsWithObservedRows"], grid["assignedRows"]) == (19, 3, 5)
    assert grid["clock"] == "localReceiptNs" and grid["binWidthNs"] == "1"
    assert grid["observedRowsByBin"] == [1, 3, *([0] * 16), 1]
    assert grid["emptyObservedRuns"] == [empty_run("interior", 2, 18)]
    local, provider = [got["clocks"][role] for role in CLOCKS[2:0:-1]]
    assert local["adjacentPresentPairs"] == 3 and local["largestAdjacentIncrease"] is None
    assert local["tiePairs"] == 2 and local["decreasePairs"] == 1
    assert local["firstPhysical"] == dict(ordinal=1, ns="1700000000000000002")
    assert local["lastPhysical"] == dict(ordinal=6, ns="1700000000000000019")
    assert local["minObservedNs"] == "1700000000000000001" and local["longestMissingPhysicalRun"] == {
        "firstOrdinal": 5, "lastOrdinal": 5, "rowCount": 1}
    assert provider["largestAdjacentIncrease"] == dict(fromOrdinal=4, toOrdinal=5, deltaNs="2")
    assert got["jointClockPresence"]["rowsByPresentMask"] == {
        "000": 0, "001": 0, "010": 1, "011": 0, "100": 0, "101": 1, "110": 0, "111": 4}
    return packet, report


def invented(root, slots, begin, end, width, *, valid=True, clock="localReceiptNs", scope="unknown"):
    root.mkdir(mode=0o700)
    source = json.loads(DECL.read_bytes())
    source["clocks"]["sourceEventNs"] = "unknown"
    source["mapping"].update(clock=clock, venue=None, venueScope=scope,
                             validFromNs=str(begin), validUntilNs=str(end))
    source["window"].update(startNs=str(begin), endNs=str(end), clock=clock)
    source["rowCount"] = len(slots)
    path = root / "secret local path CSV"
    lines = [CSV.read_bytes().splitlines()[0].decode("ascii")]
    for values in slots:
        clocks = ["null" if ns is None else str(ns) for ns in values]
        lines.append(",".join(["SyntheticDeck", "ALPHA-X", *clocks, "1", "update", "unknown", "0", "1"]))
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    source["dataSha256"] = pin(path)
    declaration, packet, plan, report = (
        root / f"secret local path {role}" for role in ("declaration", "packet", "plan", "report"))
    declaration.write_bytes(canonical(source))
    prepare(root, declaration, path, packet, valid=valid)
    if not valid:
        return None
    plan_for(plan, pin(packet), width)
    return report_result(run(arguments("inspect", declaration, path, packet, plan, report), root), report)


def geometry(root):
    selected = [102, None, 102, 106, 110, 106, 106, 110]
    other = [910, None, 915, 916, 916, 906, None, 905]
    rows = list(zip(other, [None] * 8, selected, strict=True))
    report = invented(root / "oracle", rows, 100, 116, "2")
    grid, c = report["selectedWindow"], report["clocks"]
    assert grid["observedRowsByBin"] == [0, 2, 0, 3, 0, 2, 0, 0]
    assert (grid["assignedRows"], grid["missingSelectionClockRows"], grid["binsWithObservedRows"]) == (7, 1, 3)
    assert grid["emptyObservedRuns"] == [empty_run("leading", 0, 1), empty_run("interior", 2, 3),
                                       empty_run("interior", 4, 5), empty_run("trailing", 6, 8)]
    local = c["localReceiptNs"]
    assert (local["increasePairs"], local["tiePairs"], local["decreasePairs"], local["adjacentPresentPairs"]) == (3, 1, 1, 5)
    assert local["largestAdjacentIncrease"] == dict(fromOrdinal=3, toOrdinal=4, deltaNs="4")
    assert c["sourceEventNs"]["declaredSlot"] == "unknown" and c["sourceEventNs"]["presentRows"] == 6
    assert c["sourceEventNs"]["largestAdjacentIncrease"] == dict(fromOrdinal=3, toOrdinal=4, deltaNs="1")
    assert c["sourceEventNs"]["longestMissingPhysicalRun"] == dict(firstOrdinal=2, lastOrdinal=2, rowCount=1)
    assert c["providerCaptureNs"]["declaredSlot"] == "providerCaptureUtc"
    assert c["providerCaptureNs"]["presentRows"] == 0 and c["providerCaptureNs"]["lastPhysical"] is None
    assert report["recording"]["declaredMapping"]["venueScope"] == "unknown"

    # Same aggregate histogram, same extrema, different physical comparison geometry.
    reordered = [rows[i] for i in [0, 2, 4, 3, 1, 5, 6, 7]]
    alt = invented(root / "same observations different order", reordered, 100, 116, "2")
    assert alt["selectedWindow"] == grid
    assert alt["clocks"]["localReceiptNs"]["largestAdjacentIncrease"] == {
        "fromOrdinal": 2, "toOrdinal": 3, "deltaNs": "8"}

    none = invented(root / "selected absent", [(910, 920, None), (None, 921, None)], 100, 116, "2")
    assert none["selectedWindow"]["emptyObservedRuns"] == [empty_run("wholeWindow", 0, 8)]
    assert none["selectedWindow"]["missingSelectionClockRows"] == 2
    axis = none["clocks"]["localReceiptNs"]
    assert all(axis[k] is None for k in ("firstPhysical", "lastPhysical", "minObservedNs", "maxObservedNs",
                                        "largestAdjacentIncrease"))
    assert axis["longestMissingPhysicalRun"] == dict(firstOrdinal=1, lastOrdinal=2, rowCount=2)

    rows = [tuple(n if bit == "1" else None for bit, n in zip(format(i, "03b"), (100, 215, 330), strict=True))
            for i in range(8)]
    modes = [invented(root / f"mask {width}", rows, 100, 228, str(width),
                      clock="sourceEventNs", scope="consolidatedNbbo") for width in (128, 1)]
    assert modes[0]["selectedWindow"]["observedRowsByBin"] == [4]
    assert modes[1]["selectedWindow"]["observedRowsByBin"] == [4, *([0] * 127)]
    assert modes[0]["jointClockPresence"]["rowsByPresentMask"] == {format(i, "03b"): 1 for i in range(8)}
    assert modes[1]["recording"]["declaredMapping"]["venueScope"] == "consolidatedNbbo"

    edges = invented(root / "edges", [(None, None, 100), (None, None, 101), (None, None, 115)], 100, 116, "2")
    assert edges["selectedWindow"]["observedRowsByBin"] == [2, 0, 0, 0, 0, 0, 0, 1]
    assert edges["clocks"]["localReceiptNs"]["largestAdjacentIncrease"] == {
        "fromOrdinal": 2, "toOrdinal": 3, "deltaNs": "14"}
    invented(root / "excluded", [(None, None, 100), (None, None, 116)], 100, 116, "2", valid=False)
    wide = invented(root / "no cross-clock subtraction", [(2**63 - 2, 1, 100), (2**63 - 1, 2**63 - 1, 101)],
                    100, 102, "1", clock="localReceiptNs")
    assert wide["clocks"]["providerCaptureNs"]["largestAdjacentIncrease"]["deltaNs"] == str(2**63 - 2)
    assert "gapNs" not in wide and "latency" not in wide


def refusals(root, packet, report):
    new = root / "secret local path not published"

    def try_inspect(plan=PLAN, arg_packet=packet, **pins):
        reject(run(arguments("inspect", DECL, CSV, arg_packet, plan, new, **pins), root))
        assert not new.exists()

    try_inspect(declaration_sha=pin(CSV))
    try_inspect(data_sha=pin(DECL))
    try_inspect(packet_sha=pin(PLAN))
    try_inspect(plan_sha=pin(packet))
    try_inspect(plan_sha="A" * 64)
    try_inspect(plan_for(root / "wrong scope plan", "f" * 64, "1"))
    for width in ("0", "2", "20", True, 1, "+1", "01", "86400000000001"):
        try_inspect(plan_for(root / "invalid plan", PACKET_PIN, width))
    bad = root / "bad shape plan"
    for blob in (b"", b" " * 4097, b'{"schemaVersion":1,"schemaVersion":1}',
                 b"[" * 1200 + b"0" + b"]" * 1200, PLAN.read_bytes().replace(b'"schemaVersion": 1', b'"schemaVersion": true')):
        bad.write_bytes(blob)
        try_inspect(bad)
    fifo = root / "secret local path fifo"
    os.mkfifo(fifo)
    try_inspect(fifo, plan_sha=pin(PLAN))
    link = root / "secret local path plan link"
    link.symlink_to(PLAN)
    try_inspect(link)

    # Whole-window denominator exceeds 128 even with a valid pinned origin and genuine prepared packet.
    d = root / "wide window"
    wide = invented(d, [(110, None, 300)], 100, 229, "129", clock="sourceEventNs")
    assert wide["selectedWindow"]["totalBins"] == 1
    wide_packet, wide_plan = (d / f"secret local path {r}" for r in ("packet", "plan"))
    plan_for(wide_plan, pin(wide_packet), "1")
    reject(run(arguments("inspect", d / "secret local path declaration", d / "secret local path CSV",
                         wide_packet, wide_plan, new), root), b"1 to 128 whole bins")
    assert not new.exists()

    changed = root / "repinned packet"
    bad_body = json.loads(packet.read_bytes())
    bad_body["records"][4]["localReceiptNs"] = "1700000000000000018"
    changed.write_bytes(canonical(bad_body))
    changed.chmod(0o600)
    repinned_plan = plan_for(root / "repinned modified packet plan", pin(changed), "1")
    reject(run(arguments("inspect", DECL, CSV, changed, repinned_plan, new), root), b"differs from the pinned original")
    assert not new.exists()

    report_bad = root / "repinned modified report"
    contents = json.loads(report.read_bytes())
    contents["selectedWindow"]["binsWithObservedRows"] = 0
    report_bad.write_bytes(canonical(contents))
    report_bad.chmod(0o600)
    reject(run(arguments("verify", DECL, CSV, packet, PLAN, report_bad), root), b"differs from the pinned original")
    reject(run(arguments("verify", DECL, CSV, packet, PLAN, report, report_sha=pin(packet)), root), b"digest mismatch")
    alternate_plan = plan_for(root / "repinned different valid grid", PACKET_PIN, "19")
    reject(run(arguments("verify", DECL, CSV, packet, alternate_plan, report), root), b"differs from the pinned original")
    report_bad.chmod(0o644)
    reject(run(arguments("verify", DECL, CSV, packet, PLAN, report_bad), root), b"owner-only")
    reject(run(arguments("verify", DECL, CSV, packet, PLAN, fifo, report_sha=pin(report)), root), b"bounded regular")

    # A valid plan never substitutes for independent underlying processing grants.
    denied = root / "secret local path denied declaration"
    denied_body = json.loads(DECL.read_bytes())
    denied_body["permissions"]["derive"] = False
    denied.write_bytes(canonical(denied_body))
    reject(run(arguments("inspect", denied, fifo, packet, PLAN, new, data_sha=pin(CSV)), root),
           b"explicitly permitted before data is opened")
    assert not new.exists()

    preserved = report.read_bytes()
    reject(run(arguments("inspect", DECL, CSV, packet, PLAN, report), root), b"already exists")
    alias = root / "report symlink"
    alias.symlink_to(report)
    reject(run(arguments("inspect", DECL, CSV, packet, PLAN, alias), root), b"already exists")
    assert alias.is_symlink() and report.read_bytes() == preserved
    fake_checkout = root / "checkout marker"
    fake_checkout.mkdir(mode=0o700)
    (fake_checkout / ".git").write_text("gitdir: inert-reference\n")
    reject(run(arguments("inspect", DECL, CSV, packet, PLAN, fake_checkout / "report"), root), b"outside a checkout")
    open_dir = root / "nonprivate"
    open_dir.mkdir()
    open_dir.chmod(0o755)
    assert stat.S_IMODE(open_dir.stat().st_mode) == 0o755
    reject(run(arguments("inspect", DECL, CSV, packet, PLAN, open_dir / "report"), root), b"owner-only")

    racer = root / "concurrent create only"
    argv = arguments("inspect", DECL, CSV, packet, PLAN, racer)
    workers = [subprocess.Popen(argv, cwd=root, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
    results = [subprocess.CompletedProcess(argv, p.wait(timeout=5), *p.communicate(timeout=5)) for p in workers]
    assert sorted(x.returncode for x in results) == [0, 1]
    report_result(next(x for x in results if x.returncode == 0), racer)
    reject(next(x for x in results if x.returncode == 1), b"already exists")
    assert racer.read_bytes() == preserved and not list(root.glob(".egm-prep-*")) and pin(packet) == PACKET_PIN


if __name__ == "__main__":
    with TemporaryDirectory(prefix="egm-quote-observation-") as scratch:
        root = Path(scratch)
        packet, report = fixture(root)
        geometry(root)
        refusals(root, packet, report)
    print("PASS: private recorded-quote observation geometry, explicit unknowns, and independently pinned inputs")
