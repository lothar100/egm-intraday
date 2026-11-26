"""Verify local capture provenance, clocks and quote parity; all inputs are synthetic."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


FIX = Path(__file__).resolve().parents[1] / "fixtures"
GOOD = FIX / "synthetic-capture-v1.json"
MISSING = FIX / "synthetic-capture-missing-receipt-v1.json"
REPORT = "f43f448172fed53cd3189e0499255c1c4baf923bc610ab483137c8a07f954271"
ABSENT_REPORT = "24212b630bceb9cdf55ccc9cddaf9243e6b29b31e19cfb76713e76fb7d711c3e"


def check(x, message):
    if not x:
        raise AssertionError(message)


def digest(raw):
    return sha256(raw).hexdigest()


def verify(dll, directory):
    path = directory / "capture.json"
    raw = GOOD.read_bytes()
    missing = MISSING.read_bytes()
    sample = json.loads(raw)

    def run(payload, age=250, zone="UTC"):
        path.write_bytes(payload if isinstance(payload, bytes) else json.dumps(payload, separators=(",", ":")).encode())
        return subprocess.run(["dotnet", dll, "capture-readiness", path, "--max-quote-age-ms", str(age)],
                              capture_output=True, env=dict(os.environ, TZ=zone, LANG="C"))

    def good(payload, **kwargs):
        p = run(payload, **kwargs)
        check(p.returncode == 0 and not p.stderr and p.stdout.endswith(b"\n") and p.stdout.count(b"\n") == 1, p)
        return json.loads(p.stdout)

    def bad(payload, message, code=1, **kwargs):
        p = run(payload, **kwargs)
        check(p.returncode == code and not p.stdout and message.lower().encode() in p.stderr.lower(), (message,p))

    def blocked(payload, reasons):
        d = good(payload)
        check(d["status"] == "notReplayable" and not d["replayEligible"] and d["blockers"] == reasons
                and d["audit"] is None and d["histogram"] is None and d["readyUnderDeclaredClock"] is None, d)
        return d

    p = run(raw)
    check(digest(p.stdout) == REPORT and p.stdout == run(raw, zone="America/New_York").stdout, "Frozen capture report")
    d = good(raw)
    check(d["status"] == "syntheticReplay" and d["replayEligible"] and d["captureSha256"] == digest(raw) and
          d["receivedCount"] == d["quoteCount"] == 23 and d["readyUnderDeclaredClock"] == 7, d)
    legacy = subprocess.check_output(["dotnet", dll, FIX / "synthetic-quotes.jsonl", "--max-quote-age-ms", "250"])
    check(d["audit"] == [json.loads(r) for r in legacy.splitlines()], "Existing quote-gate decisions changed")
    check(sum(x["count"] for x in d["histogram"]) == 23, "Histogram mismatch")
    m = blocked(missing, ["clockRelationUnverified","missingReceipt"])
    check(digest(run(missing).stdout) == ABSENT_REPORT and m["receivedCount"] == 0, "Missing receipts guessed")
    x = deepcopy(sample)
    x["quotes"][1]["receivedAtUtc"] = None
    check(blocked(x, ["missingReceipt"])["receivedCount"] == 22, "Incomplete receipt became eligible subsequence")
    x["quotes"][2]["receivedAtUtc"] = "2026-01-05T14:30:00Z"
    bad(x, "regressed")  # Known rows may not regress across a missing timestamp.
    x = deepcopy(sample)
    x["quotes"] = x["quotes"][:1]
    d = good(x)
    check(d["replayEligible"] and d["readyUnderDeclaredClock"] == 0, "Compatibility mislabeled as quote readiness")
    x = deepcopy(sample)
    # Branch tests for claims. Bytes are still from the synthetic fixture, never vendor observations.
    x["origin"] = "operatorDeclaredRecording"
    x["provenance"].update(reference="Test-only claimed vendor provenance", replayRights="operatorAuthorized",
                           eventClock="sourceUtc", receiptClock="providerCaptureUtc")
    d = good(x)
    check(not d["replayEligible"] and d["status"] == "providerCaptureDiagnostic" and
          d["readyUnderDeclaredClock"] == 7 and d["audit"] is None and
          d["provenance"]["receiptClock"] == "providerCaptureUtc",
          "Provider-server clock was called local replay")
    provider = d
    x["provenance"]["receiptClock"] = "localObservedUtc"
    local = good(x)
    check(local["status"] == "declaredLocalReplay" and local["replayEligible"] and
          local["audit"] == [json.loads(row) for row in legacy.splitlines()],
          "Declared local receipt clock lost the existing quote audit")
    # Same rows and age: clock provenance changes eligibility and audit visibility,
    # not the counts in the provider-clock diagnostic.
    check(all(provider[k] == local[k] for k in ("histogram","readyUnderDeclaredClock","receivedCount","quoteCount"))
          and provider["captureSha256"] != local["captureSha256"],
          "Receipt-clock declaration changed the counts or failed to change the capture identity")
    x["provenance"]["clockRelation"] = "unverified"
    blocked(x, ["clockRelationUnverified"])
    x["provenance"].update(replayRights="unknown", sequenceBasis="other", snapshotBasis="unavailable",
                           receiptClock="unavailable")
    for q in x["quotes"]:
        q.update(sequence=None, kind=None, receivedAtUtc=None, marketStatus="unknown")
    blocked(x, ["replayRightsUnconfirmed","sequenceBasisUnsupported","sequenceIncomplete",
                "snapshotBasisUnsupported","quoteKindIncomplete","clockRelationUnverified","missingReceipt"])
    x["quotes"][-1]["kind"] = "snapshot"
    bad(x, "asserts a snapshot")
    x["quotes"][-1]["kind"] = None
    x["quotes"][-1]["receivedAtUtc"] = sample["quotes"][-1]["receivedAtUtc"]
    bad(x, "receipt despite unavailable")
    x["provenance"]["receiptClock"] = "unknown"
    x["provenance"]["clockRelation"] = "declaredComparableUtc"
    bad(x, "Comparable clocks")
    for field, value, message in [("source","other","mismatch"),("instrument","other","mismatch"),
                                  ("sequence",0,"mismatch"),("schemaVersion",2,"mismatch"),
                                  ("marketStatus","unknown, open","marketStatus"),("extra",1,"extra"),
                                  ("bid",100.000000001,"precision"),("ask",1000000000.01,"range"),
                                  ("eventAtUtc","2026-01-05T14:30:01.000000001Z","100 ns")]:
        x = deepcopy(sample)
        x["quotes"][-1][field] = value
        bad(x, message)
    for field in ("receivedAtUtc","sequence","kind"):
        x = deepcopy(sample)
        del x["quotes"][-1][field]
        bad(x, field)
    bad(raw.replace(b'"sequence":1',b'"sequence":1,"sequence":2',1), "duplicate")
    bad(raw.replace(b'"bid":100.0',b'"bid":100.000000000000000000000000000001',1), "precision")
    bad(raw.replace(b'"bid":100.0',b'"bid":1e-100',1), "precision")
    x = deepcopy(sample)
    x["quotes"] = x["quotes"] * 44
    bad(x, "1000 quotes")
    pad = raw.ljust(1 << 20)
    check(good(pad)["captureSha256"] == digest(pad), "Exact byte cap")
    bad(pad+b" ", "captureByteLimit")
    bad(raw, "usage", code=2, age=0)
    legacy_path = directory / "capture-readiness"
    legacy_path.write_bytes((FIX/"synthetic-quotes.jsonl").read_bytes())
    p = subprocess.run(["dotnet", dll, "capture-readiness","--max-quote-age-ms","250"],cwd=directory,capture_output=True)
    check(p.returncode == 0 and p.stdout == legacy, "Legacy filename routing")
    print("PASS: complete/missing/local/provider clock provenance, quote decisions, exact bytes/precision, input bounds")


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(d))
