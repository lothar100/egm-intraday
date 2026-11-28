"""Verify one native opening cut, exact cents and no fallback to historical or allocated values."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

DLL = Path(sys.argv[1]).resolve()
ROOT = Path(__file__).resolve().parents[1] / "fixtures"
CONTINUITY = ROOT / "synthetic-preflight-continuity-v1.json"
LINEAGE = ROOT / "synthetic-preflight-sidecar-v1.json"
MARK = ROOT / "synthetic-opening-mark-v1.json"

def run(*args, code=0):
    p = subprocess.run(("dotnet", str(DLL), *map(str, args)), capture_output=True, timeout=10)
    assert p.returncode == code and (not p.stderr if not code else not p.stdout), p
    return p.stdout

def marked(sample, case="matched", fixture=MARK):
    return run("synthetic-marked-opening", CONTINUITY, case, LINEAGE, fixture, sample)

legacy = run("synthetic-reservation-preflight", CONTINUITY, "matched", LINEAGE)
assert sha256(legacy).hexdigest() == "e0f57f8d6b4e98a3d8b4af8092047723cfdad0cfd47946be6a0f02e439546586"
old = json.loads(legacy)["allocation"]
opening, terminal = old["opening"], old["terminal"]
assert opening != terminal and opening["newReservedBuyUnits"] == 0 and terminal["newReservedBuyUnits"] > 0
raw = marked("exact")
v = json.loads(raw)
assert v["status"] == "knownFixtureOpening" and v["evaluationCutTick"] == 109
assert v["preAllocationOnly"] and v["singleInstrumentOnly"] and not v["actionsGenerated"]
assert v["markedOpening"] == dict(currency="USD", markCents=25, heldUnits=7, buyLeavesUnits=5, sellLeavesUnits=4,
                                  grossHeldCents=175, netHeldCents=175, grossContingentCents=225,
                                  signedContingentCents=25, combinedGrossCents=400)
assert raw == marked("exact", "reordered") == marked("late-conflict")
assert marked("missing") == marked("future-receipt")
for sample, reason in (("missing", "markNotObservedAtCut"), ("stale", "markNotAtOpeningSourceCut"),
                       ("future-source", "markNotAtOpeningSourceCut"), ("wrong-currency", "markIdentityMismatch"),
                       ("wrong-scope", "markIdentityMismatch"), ("wrong-cursor", "markIdentityMismatch"),
                       ("wrong-cut", "markIdentityMismatch"), ("conflicting", "markEvidenceConflict")):
    p = json.loads(marked(sample))
    assert p["status"] == "unknown" and p["reason"] == reason and p["markedOpening"] is None, p
for case, reason in (("locked-gap", "continuityLockedAtFinalCut"),
                     ("active-side-conflict", "activeOrderIdentityMismatch"),
                     ("proof-history-missing", "historicalOrderIdentityMissing"),
                     ("proof-lineage", "replacementLineageMismatch")):
    p = json.loads(marked("exact", case))
    assert p["status"] == "unknown" and p["reason"] == reason and p["markedOpening"] is None, p
zero = json.loads(marked("exact", "recovered-known-zero"))
assert zero["status"] == "knownFixtureOpening" and zero["markedOpening"]["combinedGrossCents"] == 0, zero
with TemporaryDirectory() as directory:
    changed = Path(directory) / "changed-mark"
    changed.write_bytes(MARK.read_bytes() + b" ")
    run("synthetic-marked-opening", CONTINUITY, "matched", LINEAGE, changed, "exact", code=1)
print("PASS: typed pre-allocation opening, exact gross/net cents, independent mark, zero vs unknown, legacy parity")
