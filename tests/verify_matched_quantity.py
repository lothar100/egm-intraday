#!/usr/bin/env python3
"""Actual local paper fill/cancel callbacks under independently authored paired evidence."""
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
manifest = Path("fixtures/synthetic-matched-intents-v1.json")
receipts = Path("fixtures/synthetic-matched-receipts-v1.json")
command = ["dotnet", dll, "synthetic-matched-quantity"]
pin = "e45214da8c98e1cbdf477bcde5471dec3a83af744aeefe1c5b8fdb2aafd9582e"

def sha(raw):
    return sha256(raw).hexdigest()

def run(path=receipts, *, source=manifest, expected=0, env=None):
    p = subprocess.run([*command, str(source), str(path)], check=False, capture_output=True, env=env)
    assert p.returncode == expected, (p.returncode,p.stdout,p.stderr)
    if expected:
        assert not p.stdout and p.stderr.startswith(b"Synthetic matched quantity failed:"), p
    else:
        assert not p.stderr and p.stdout.endswith(b"\n"), p
    return p.stdout

def summary(total, observed, canceled, open_units, finalized, exact):
    return {"intentCount":3,"requestedUnits":total,"observedFilledUnits":observed,
            "confirmedCanceledUnits":canceled,"nativeWorkingUnits":open_units,
            "finalizedIntentCount":finalized,"completeFinalFilledUnits":exact}

raw=run()
assert raw==run(env={**os.environ,"TZ":"America/New_York"})
dest.joinpath("synthetic-matched-quantity.json").write_bytes(raw)
report=json.loads(raw)
assert report["syntheticOnly"] and report["kind"]=="syntheticMatchedQuantity"
assert report["sharedManifestSha256"]==sha(manifest.read_bytes())==pin
assert report["suppliedReceiptTapeSha256"]==sha(receipts.read_bytes())
assert report["strategyId"]=="fixed-authored-buy-intents-v1"
assert report["pairingKey"]=="scenario/session/intent" and report["executionBasis"]=="existingNativePaperApply"
assert not any(report[k] for k in ("allocationOrCapacityAuthorized","liquidityEstimated",
                                  "profitLossComputed","liveExecutionObserved","externalCallsMade"))
fully, unresolved=report["scenarios"]
assert [fully["id"],unresolved["id"]]==["fully-matched","open-or-unavailable"]
# Recompute typed quote-array digest independently (fixture UTC strings have at most ms precision).
for authored, observed in zip(json.loads(manifest.read_bytes())["scenarios"], report["scenarios"], strict=True):
    for session, pair in zip(authored["sessions"], observed["pairs"], strict=True):
        for q in session["quotes"]:
            for key in ("eventAtUtc", "receivedAtUtc"):
                prefix, fraction = q[key].removesuffix("Z").split(".")
                fraction = fraction.rstrip("0")
                q[key] = prefix + ("." + fraction if fraction else "") + "Z"
        assert pair["quoteTapeSha256"] == sha(json.dumps(session["quotes"],separators=(",",":")).encode())
for s in (fully,unresolved):
    assert s["matchedIntentCount"]==3 and s["reference"]==summary(9,9,0,0,3,9)
    assert all(p["intentId"]=="entry-intent" and p["orderId"]=="paper-entry" for p in s["pairs"])
    assert len({p["quoteTapeSha256"] for p in s["pairs"]})==3
    for p in s["pairs"]:
        assert p["requestedUnits"]==3 and p["intentQuoteLine"]==1
        assert p["quoteTapeSha256"].islower() and len(p["quoteTapeSha256"])==64
        for lane in (p["reference"],p["stress"]):
            assert lane["requestedUnits"]==3
            assert lane["observedFilledUnits"]+lane["confirmedCanceledUnits"]+lane["nativeWorkingUnits"]==3
            native=lane["nativeProof"]
            start=native[0]
            assert (start["receiptId"],start["type"],start["quoteLine"],start["quoteResult"],
                    start["nativeFilledUnits"],start["nativeCanceledUnits"],start["nativeWorkingUnits"],
                    start["nativeCancelPending"],start["nativeHeldUnits"],start["nativeFillUnits"])==(
                        None,"submit",1,"ready",0,0,3,False,0,None)
            last=native[-1]
            assert (last["nativeFilledUnits"],last["nativeCanceledUnits"],last["nativeWorkingUnits"],
                    last["nativeCancelPending"],last["nativeHeldUnits"])==(
                        lane["observedFilledUnits"],lane["confirmedCanceledUnits"],lane["nativeWorkingUnits"],
                        lane["nativeCancelPending"],lane["observedFilledUnits"])
            assert [r["quoteLine"] for r in native]==sorted(set(r["quoteLine"] for r in native))
            assert sum(r["nativeFillUnits"] or 0 for r in native)==lane["observedFilledUnits"]

assert fully["stress"]==summary(9,4,5,0,3,4)
assert fully["completeFinalFilledDelta"]==-5 and fully["bothFinalizedCount"]==3
assert not fully["unresolvedKeys"]
full,partial,zero=fully["pairs"]
assert [p["sessionId"] for p in (full,partial,zero)]==["full","partial","confirmed-zero"]
assert [p["finalFilledDelta"] for p in (full,partial,zero)]==[0,-2,-3]
assert [p["stress"]["finalFilledUnits"] for p in (full,partial,zero)]==[3,1,0]
assert [p["stress"]["terminalStatus"] for p in (full,partial,zero)]==[
    "fullyFilled","confirmedCancelRemainder","confirmedCancelZeroFill"]
assert partial["stress"]["ignoredIdenticalReceiptRetries"]==1
h=partial["stress"]["nativeProof"]
assert [x["type"] for x in h]==["submit","fill","requestCancel","confirmCancel"]
assert [x["nativeWorkingUnits"] for x in h]==[3,2,2,0]
assert [x["nativeCanceledUnits"] for x in h]==[0,0,0,2]
assert [x["nativeCancelPending"] for x in h]==[False,False,True,False]
assert h[-1]["quoteResult"]=="marketHalted" and h[-1]["nativeFillUnits"] is None
h=zero["stress"]["nativeProof"]
assert [x["type"] for x in h]==["submit","requestCancel","confirmCancel"]
assert [x["nativeWorkingUnits"] for x in h]==[3,3,0]
assert [x["nativeCanceledUnits"] for x in h]==[0,0,3]
assert h[-1]["quoteResult"]=="marketHalted" and h[-1]["nativeFillUnits"] is None

assert unresolved["stress"]==summary(9,1,0,8,0,None)
assert unresolved["bothFinalizedCount"]==0 and unresolved["completeFinalFilledDelta"] is None
assert unresolved["unresolvedKeys"]==[
    {"sessionId":s,"intentId":"entry-intent"} for s in ("pending","missing","unavailable")]
assert [p["finalFilledDelta"] for p in unresolved["pairs"]]==[None,None,None]
assert [p["stress"]["terminalStatus"] for p in unresolved["pairs"]]==[
    "cancelPendingNotTerminal","terminalReceiptNotObserved","receiptCoverageUnavailable"]
assert [p["stress"]["capturedThroughQuoteLine"] for p in unresolved["pairs"]]==[5,5,None]
assert [p["stress"]["nativeCancelPending"] for p in unresolved["pairs"]]==[True,False,False]
assert all(p["stress"]["finalFilledUnits"] is None for p in unresolved["pairs"])

original=json.loads(receipts.read_bytes())
with tempfile.TemporaryDirectory() as td:
    p=Path(td)/"receipts.json"
    m=Path(td)/"manifest.json"
    def scenario(body, session, branch="stress"):
        return next(s for s in body["streams"] if s["sessionId"]==session and s["branch"]==branch)

    def edit(change, expected=0):
        body=copy.deepcopy(original)
        change(body)
        p.write_text(json.dumps(body),encoding="utf-8")
        return run(p,expected=expected)

    # A known observed fill while cancel-pending still reduces native leaves. No release
    # is inferred from its earlier request, and only the later confirmed 2 removes them.
    def late_fill(d):
        r=scenario(d,"partial")["receipts"]
        r[0]["quoteLine"],r[1]["quoteLine"],r[-1]["quoteLine"]=3,2,3
        r[0],r[1]=r[1],r[0]
    late=json.loads(edit(late_fill))["scenarios"][0]["pairs"][1]["stress"]
    assert late["finalFilledUnits"]==1 and late["confirmedCanceledUnits"]==2
    assert [s["nativeWorkingUnits"] for s in late["nativeProof"]]==[3,3,2,0]
    assert late["nativeProof"][2]["nativeCancelPending"]

    # Even actual observed terminal callbacks don't upgrade an explicitly unavailable
    # aggregate observation window to complete or rewrite the denominator.
    def unavailable_with_observation(d):
        row=scenario(d,"full")
        row.update(coverage="receiptCoverageUnavailable",capturedThroughQuoteLine=None)
    alt=json.loads(edit(unavailable_with_observation))["scenarios"][0]
    assert alt["stress"]["observedFilledUnits"]==4
    assert alt["stress"]["completeFinalFilledUnits"] is None
    assert alt["pairs"][0]["stress"]["nativeWorkingUnits"]==0
    assert alt["pairs"][0]["stress"]["finalFilledUnits"] is None

    # Transport order of collection is not the pairing key.
    reversed_report=json.loads(edit(lambda d:d["streams"].reverse()))
    assert reversed_report.pop("suppliedReceiptTapeSha256")!=report["suppliedReceiptTapeSha256"]
    assert reversed_report=={k:v for k,v in report.items() if k!="suppliedReceiptTapeSha256"}

    # Unknown metadata, scope/orphan, missing or duplicate pairs, quantities and terminal controls.
    edit(lambda d:d["streams"].pop(),1)
    edit(lambda d:d["streams"].append(copy.deepcopy(d["streams"][0])),1)
    def orphan_stream(d):
        r=copy.deepcopy(scenario(d,"missing"))
        r.update(sessionId="orphan")
        d["streams"].append(r)
    edit(orphan_stream,1)
    for field,val in (("scenarioId","foreign-scenario"),("sessionId","full"),("intentId","foreign-intent"),
                      ("branch","reference"),("orderId","foreign-order"),("quoteLine",1),("units",4),
                      ("requestedUnits",99),("kind","expire")):
        edit(lambda d:scenario(d,"partial")["receipts"][0].update({field:val}),1)
    edit(lambda d:scenario(d,"full")["receipts"][0].update(quoteLine=4),1) # readied prices never inferred on halt
    edit(lambda d:scenario(d,"partial")["receipts"][2].update(units=1),1)
    edit(lambda d:scenario(d,"partial")["receipts"].pop(1),1)
    edit(lambda d:scenario(d,"partial")["receipts"][1].update(quoteLine=2),1)
    edit(lambda d:scenario(d,"partial")["receipts"][-1].update(units=2),1)
    edit(lambda d:scenario(d,"full")["receipts"][0].update(id="full-reference-1"),1)
    edit(lambda d:scenario(d,"pending").update(capturedThroughQuoteLine=4),1)
    edit(lambda d:scenario(d,"unavailable").update(capturedThroughQuoteLine=5),1)

    m.write_bytes(manifest.read_bytes())
    assert run(source=m)==raw
    m.write_bytes(manifest.read_bytes()+b"\n")
    run(source=m,expected=1)
    changed=json.loads(manifest.read_bytes())
    changed["scenarios"][0]["sessions"][0]["intent"]["requestedUnits"]=4
    m.write_text(json.dumps(changed),encoding="utf-8")
    forged={**original,"manifestSha256":sha(m.read_bytes())}
    p.write_text(json.dumps(forged),encoding="utf-8")
    run(p,source=m,expected=1)

usage=subprocess.run(command,capture_output=True,check=False)
assert usage.returncode==2 and not usage.stdout and b"Usage:" in usage.stderr
print("PASS: six matched intents/twelve native paper streams, fixed denominators, full/partial/confirmed zero, "
      "pending and unavailable nulls, source pin, late fill and scoped invalid-receipt refusal.")
