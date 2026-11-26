"""Black-box checks with fabricated MBP-1-shaped data only."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

REFERENCE = "ecd9c72db566a5f7976085449421359776faeeb924c5b8e8461438c46a379c1f"


ROOT = Path(__file__).resolve().parents[1]
OPS = ROOT / "ops/inspect_mbp1_sample.py"
DATA = ROOT / "fixtures/synthetic-mbp1-handoff.csv"
INPUT = ROOT / "fixtures/synthetic-mbp1-handoff.json"


def check(condition, why):
    if not condition:
        raise AssertionError(why)


def sha(raw):
    return sha256(raw).hexdigest()


def verify(folder, evidence=None):
    orig = DATA.read_bytes()
    source_m = json.loads(INPUT.read_bytes())
    hdr, *rows = orig.splitlines()
    def command(manifest, csv, timezone="UTC"):
        return subprocess.run([sys.executable, OPS, manifest, csv], capture_output=True,
                              env=dict(os.environ, TZ=timezone, LANG="C"), timeout=12)

    path_m, path_c = folder / "manifest.json", folder / "sample.csv"
    def run(raw, changes=None, missing_csv=False):
        path_c.write_bytes(raw)
        doc = dict(source_m, csvSha256=sha(raw))
        doc.update(changes or {})
        path_m.write_text(json.dumps(doc))
        return command(path_m, folder / "should-not-be-opened" if missing_csv else path_c)

    def ok(proc):
        check(proc.returncode == 0 and not proc.stderr and proc.stdout.endswith(b"\n") and
              proc.stdout.count(b"\n") == 1, proc)
        return json.loads(proc.stdout)

    def bad(proc, msg):
        check(proc.returncode == 1 and not proc.stdout and msg.lower().encode() in proc.stderr.lower(), (msg,proc))

    reference = command(INPUT, DATA)
    ref = ok(reference)
    check(sha(reference.stdout) == REFERENCE, "Reference diagnostic bytes changed")
    check(command(INPUT, DATA, "America/New_York").stdout == reference.stdout, "Timezone affected ns")
    check(ref["origin"] == "syntheticStandIn" and ref["scope"] == "singleVenueTopOfBook" and
          ref["clockCompatibility"] == "unverified" and ref["strategyResults"] is None and
          not ref["replayEligible"] and not ref["localReceiptAvailable"] and not ref["coverageVerified"],
          "Metadata promoted the sample to executable or verified coverage")
    check(ref["csvSha256"] == sha(orig) and ref["recordedFirstCaptureNs"] == "1736953200000000000" and
          ref["recordedLastCaptureNs"] == "1736953204999999999", "Precision/half-open bounds")
    check(ref["counts"] == dict(rows=5, eventOff100NsGrid=3, captureOff100NsGrid=4, priceOffEightDecimalGrid=1,
          eventLaterThanCapture=2, captureDecreases=1, captureTies=1, sequenceDecreases=1, sequenceRepeats=2,
          sequenceNonunitIncreases=1, identicalProfileRows=1, undefinedSides=1, nonpositiveSides=0,
          zeroSizeSides=1, lockedRows=2, crossedRows=1), "Raw diagnostics changed")
    check(ref["eligibilityNotes"] == ["providerCaptureClockNotLocal","noVerifiedSnapshotStatusOrSequenceContinuity",
           "legacyPrecisionLoss","captureOrderNotMonotonic","samplingIncompleteOrUnknown"], "Guard notes")
    check(ok(run(orig.replace(b"\n", b"\r\n")))["counts"] == ref["counts"], "Valid CRLF lost data")
    # Same observations, different delivered order. A monotonic capture clock
    # does not remove the sequence anomalies or qualify provider data for replay.
    reordered = b"\n".join((hdr, rows[0], rows[3], rows[1], rows[2], rows[4])) + b"\n"
    ordered = ok(run(reordered))
    check(ordered["csvSha256"] == sha(reordered) and ordered["csvSha256"] != ref["csvSha256"] and
          ordered["counts"] == dict(ref["counts"], captureDecreases=0, sequenceDecreases=2, sequenceRepeats=1),
          "Inspector did not distinguish delivered order from observation content")
    check(ordered["eligibilityNotes"] == [note for note in ref["eligibilityNotes"]
                                          if note != "captureOrderNotMonotonic"] and
          not ordered["replayEligible"] and not ordered["localReceiptAvailable"] and
          not ordered["coverageVerified"] and ordered["strategyResults"] is None,
          "Monotonic provider capture was promoted to local replay or verified coverage")
    candidate = ok(run(orig, dict(origin="userSuppliedHistorical", rights="authorizedOfflineProcessing",
                                retention="privateNoRepo", sampling="allExportedRows")))
    check(candidate["origin"] == "userSuppliedHistorical" and not candidate["coverageVerified"] and
          not candidate["replayEligible"], "Synthetic test of operator-declaration path overclaimed")
    bad(run(orig, dict(rights="unknown"), True), "CSV not opened")
    bad(run(orig, dict(origin="userSuppliedHistorical", rights="authorizedOfflineProcessing",
                       retention="repository"), True), "private retention")
    bad(run(orig, dict(scope="consolidatedNBBO"), True), "not NBBO")
    bad(run(orig, dict(eventClock="localObservedUtc"), True), "provider-capture window")
    bad(run(orig, dict(rowOrder="sortedBySourceEvent"), True), "original export order")
    bad(run(orig, dict(csvSha256="a"*64)), "digest differs")
    bad(run(orig, dict(publisherId="8")), "unexpected publisher")
    bad(run(orig, dict(instrumentId="43")), "unexpected publisher/instrument")
    bad(run(orig, dict(schemaVersion=True), True), "manifest schema")
    bad(run(orig, dict(rightsReference=" ")), "rights evidence")
    bad(run(orig, dict(endNs=source_m["startNs"])), "positive window")
    bad(run(orig, dict(endNs=str(int(source_m["startNs"])+61_000_000_000))), "60 seconds")
    bad(run(orig.replace(b"1736953204999999999", b"1736953205000000000")), "half-open")
    bad(run(orig.replace(b"1736953200000000000", b"1736953199999999999")), "half-open")
    bad(run(orig.replace(b"100010000001", b"100010000001.0")), "invariant integer")
    bad(run(orig.replace(b"100010000001", b"9223372036854775808")), "out of range")
    bad(run(orig.replace(b"1736953204999999999", b"18446744073709551615")), "out of range")
    bad(run(orig.replace(b",9,A,B,0,0,", b",9,A,B,256,0,")), "flags")
    bad(run(orig.replace(b",7,42,9,", b",7,42,4294967296,")), "sequence")
    bad(run(orig.replace(b"ts_recv", b"event_clock", 1)), "CSV header")
    bad(run(b"\xef\xbb\xbf"+orig), "ascii")
    bad(run(orig+b"\n"), "field count")
    bad(run(hdr+b"\n"), "no quote rows")
    bad(run(orig+b"x"*(2*1024*1024)), "CSV byte count")
    repeat = hdr+b"\n"+(rows[0]+b"\n")*20_000
    check(ok(run(repeat))["counts"]["rows"] == 20_000, "Exact bounded row count rejected")
    bad(run(repeat+rows[0]+b"\n"), "row limit")
    duplicate = INPUT.read_bytes().replace(b'"schemaVersion": 1,', b'"schemaVersion": 1,"schemaVersion": 1,')
    path_m.write_bytes(duplicate)
    bad(command(path_m,folder/"should-not-be-opened"), "Duplicate manifest field")
    path_m.write_bytes(INPUT.read_bytes().ljust(8193))
    bad(command(path_m,folder/"should-not-be-opened"), "manifest byte count")
    fifo = folder / "fifo"
    os.mkfifo(fifo)
    bad(command(INPUT,fifo), "regular local CSV")
    bad(command(fifo,DATA), "regular local manifest")
    link = folder / "link"
    link.symlink_to(DATA)
    bad(command(INPUT,link), "regular local CSV")
    if evidence:
        with evidence.open("xb") as f:
            f.write(reference.stdout)
    print("PASS: raw MBP-1-shaped handoff, exact ns/integers, rights-before-open, fixed boundaries; SHA-256 "
          + sha(reference.stdout))


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        verify(Path(temp),Path(sys.argv[1]) if len(sys.argv)>1 else None)
