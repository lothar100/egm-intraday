"""Independent CLI witness for the exact sealed synthetic response timing experiment."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

DLL = Path(sys.argv[1]).resolve()
FIXTURE = Path(__file__).resolve().parent.parent / "fixtures/synthetic-advisory-observation-v1.json"

def run(sample, cut, fixture=FIXTURE, code=0, cwd=None):
    p = subprocess.run(("dotnet", str(DLL), "synthetic-advisory-observation", str(fixture),
                        sample, "--cut", str(cut)), capture_output=True, timeout=10, cwd=cwd)
    assert p.returncode == code and (not p.stderr if not code else not p.stdout), p
    return p.stdout

def read(sample, cut=80):
    return json.loads(run(sample, cut))

a, b = read("earlier"), read("later")
assert a["frozenInputSha256"] == b["frozenInputSha256"]
assert a["observedPayloadSha256"] == b["observedPayloadSha256"]
assert (a["observedReceiptTick"], b["observedReceiptTick"]) == (15, 35)
assert a["firstNativeReadyObservation"] == dict(physicalLine=2, sequence=2, eventTick=25, receiptTick=25)
assert b["firstNativeReadyObservation"] == dict(physicalLine=5, sequence=5, eventTick=55, receiptTick=55)
assert read("blocked-tie")["firstNativeReadyObservation"] == b["firstNativeReadyObservation"]
for sample, reason in (("tie", "sharedTickOrderUnproved"), ("late", "lateReceipt"),
                       ("invalid", "identityMismatch"), ("incomplete", "incompleteObservedCoverage"),
                       ("absent", "missingAtDeadline")):
    v = read(sample)
    assert v["reason"] == reason and v["firstNativeReadyObservation"] is None, v
assert read("no-successor", 50)["reason"] == "noReadyQuoteThroughCut"
assert run("earlier", 14) == run("invalid", 14) == run("absent", 14)
assert run("absent", 80) == run("future", 80)
assert read("earlier", 15)["status"] == "validationNotYetAvailable"
assert read("earlier", 15)["observedPayloadSha256"] is None
assert read("earlier", 15)["firstNativeReadyObservation"] is None
for x in (a, b):
    assert x["syntheticOnly"] and not x["actionGenerated"]
    assert not set(x) & {"order", "fill", "pnl", "recommendation", "evidencePpm"}
fixture = json.loads(FIXTURE.read_bytes())
assert a["anchorSha256"] == sha256(fixture["quotes"][0].encode()).hexdigest()
snapshot = f'advisory-observation-v1\n{a["anchorSha256"]}\nadvisory-timing\n0:3:5:50:80'
assert a["frozenInputSha256"] == sha256(snapshot.encode()).hexdigest()
with TemporaryDirectory() as d:
    tape = Path(d) / "raw-quotes"
    tape.write_text("\n".join(fixture["quotes"]) + "\n")
    audit = subprocess.run(("dotnet", str(DLL), str(tape), "--max-quote-age-ms", "1"),
                           capture_output=True, timeout=10, check=True)
    rows = list(map(json.loads, audit.stdout.splitlines()))
    assert [q["result"] for q in rows] == ["ready", "ready", "marketHalted", "staleQuote", "ready", "ready", "ready"]
    assert rows[3]["line"] == 4 and b["observedReceiptTick"] < 45 < b["firstNativeReadyObservation"]["receiptTick"]
    p = Path(d) / "changed"
    p.write_bytes(FIXTURE.read_bytes() + b" ")
    run("earlier", 80, p, code=1)
    run("no-such-sample", 80, code=1)
    run("earlier", 81, code=1)
print("PASS: exact sealed anchor, moved native Ready observation, shared-tick abstention, prefix invisibility and no action")
