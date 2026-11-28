#!/usr/bin/env python3
"""Actual native paper comparator and independently pinned adaptive-transition oracles."""
import copy
import json
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import tempfile

dll=sys.argv[1]
dest=Path(sys.argv[2])
policy=Path("fixtures/synthetic-adaptive-policy-v1.json")
paper=Path("fixtures/synthetic-adaptive-paper-v1.json")
requests=Path("fixtures/synthetic-adaptive-requests-v1.json")
command=["dotnet",dll,"synthetic-adaptive-envelope"]
def sha(raw):
    return sha256(raw).hexdigest()
ppin="ffdc4f4ea819da52b6741c0f38483decf6ad5449f70a19adf521cf95a65090a0"
epin="1fff894cc1afa4b895eb6324cabc3bc725c50cd0f7fdf498ef43e9ead107189b"

def run(path=requests, *, pol=policy, pap=paper, expected=0, env=None):
    r=subprocess.run([*command,str(pol),str(pap),str(path)],capture_output=True,check=False,env=env)
    assert r.returncode==expected,(r.returncode,r.stdout,r.stderr)
    if expected:
        assert not r.stdout and r.stderr.startswith(b"Synthetic adaptive envelope failed:")
    else:
        assert not r.stderr and r.stdout.endswith(b"\n")
    return r.stdout

raw=run()
assert raw==run(env={**os.environ,"TZ":"America/New_York"})
dest.joinpath("synthetic-adaptive-envelope.json").write_bytes(raw)
report=json.loads(raw)
assert (report["kind"],report["scope"],report["instrument"],report["hardVersion"],report["hardCap"])==(
    "syntheticAdaptiveEnvelopeRehearsal","PAPER-DEMO","DEMO","immutable-paper-cap-v1",4)
assert report["policySha256"]==sha(policy.read_bytes())==ppin
assert report["paperSha256"]==sha(paper.read_bytes())==epin
assert "suppliedRequestSha256" not in report
assert report["syntheticOnly"] and not any(report[k] for k in (
    "hardCeilingChanged","versionMigrationPerformed","actualAuthorizationVerified",
    "runtimePolicyInstalled","externalActionsGenerated","implicitLiquidationGenerated"))
base_input=json.loads(requests.read_bytes())
trusted=json.loads(policy.read_bytes())
for capture,r in zip(trusted["captures"],base_input["requests"],strict=True):
    assert capture["id"]==r["captureId"]
    committed={k:r[k] for k in ("captureId","requestId","permitId","payload")}
    h=sha(json.dumps(committed,separators=(",",":"),ensure_ascii=True).encode())
    assert capture["capturedMaterialSha256"]==(h if capture["source"]=="pinnedPolicyObserver" else None)
authorized={item["id"]:item["originalCaptureId"] for item in trusted["permits"]}
assert authorized=={"lower-allowance":"capture-40","pause-allowance":"capture-60",
                    "restore-expired":"capture-120","restore-current":"capture-160"}

denied="vetoedBeforeNativeApply"
buy="workingPaperBuy"
budget_veto="approvedSubBudgetExceeded"
pause="approvedPause"
unknown="adaptiveEvidenceNotCurrent"
oracle={
    "base-one":(30,0,4,4,None,buy,"accepted",None),
    "base-cap-boundary":(30,0,4,4,None,buy,"accepted",None),
    "base-hard-cap-violation":(30,0,4,4,budget_veto,denied,"rejected","potentialUnitCap"),
    "lowered-one":(50,1,2,2,budget_veto,denied,"accepted",None),
    "lowered-with-reservation":(50,1,2,2,budget_veto,denied,"rejected","workingOrderExists"),
    "paused-one":(70,2,0,0,pause,denied,"accepted",None),
    "paused-with-reservation":(70,2,0,0,pause,denied,"rejected","workingOrderExists"),
    "forged-restore":(90,2,0,0,pause,denied,"accepted",None),
    "older-replay":(110,2,0,0,pause,denied,"accepted",None),
    "expired-approval":(130,2,0,0,pause,denied,"accepted",None),
    "wrong-policy-version":(150,2,0,0,pause,denied,"accepted",None),
    "forged-within-approval-window":(158,2,0,0,pause,denied,"accepted",None),
    "restore-time-tie":(160,2,0,None,unknown,denied,"accepted",None),
    "restored-exactly-one":(170,3,3,3,None,buy,"accepted",None),
    "restored-two-denied":(170,3,3,3,budget_veto,denied,"accepted",None),
    "restore-retry":(190,3,3,3,None,buy,"accepted",None),
    "hard-change-rejected":(210,3,3,3,budget_veto,denied,"accepted",None),
    "current-proof-expired":(230,3,3,None,unknown,denied,"accepted",None),
    "later-replay-still-expired":(250,3,3,None,unknown,denied,"accepted",None),
}
cases={r["id"]:r for r in report["cases"]}
assert list(cases)==list(oracle)
for id,(t,r,historical,current,reason,disposition,nativeOutcome,nativeReason) in oracle.items():
    x=cases[id]
    assert x["observerTick"]==t and x["hardCap"]==4
    assert (x["budget"]["revision"],x["budget"]["historicalBudget"],x["budget"]["currentBudget"])==(r,historical,current)
    assert x["budget"]["unresolvedRestrictionCaptureId"] is None
    assert x["projectedUnits"]==x["before"]["potentialUnits"]+x["requestedUnits"]
    assert (x["wrapperDenial"],x["disposition"])==(reason,disposition)
    assert all(e["observedTick"]<t for e in x["policyEvidence"])
    actual=x["independentHardCapOnlyControl"]
    assert (actual["outcome"],actual["reason"],actual["quoteResult"],actual["filledUnits"])==(
        nativeOutcome,nativeReason,"ready",None)
    if actual["hardCapEvaluation"] is not None:
        assert actual["hardCapEvaluation"]=={"heldBefore":2,"reservedBuyBefore":0,"cap":4,
                                              "passed":x["projectedUnits"]<=4}
    if disposition==denied:
        assert not x["guardedNativeApplyCalled"] and x["guardedNativeResult"] is None
        assert x["guardedAfter"]==x["before"]
    else:
        assert x["guardedNativeApplyCalled"] and x["guardedNativeResult"]==actual
        assert x["guardedAfter"]["contingentBuyUnits"]==x["requestedUnits"]
        assert x["guardedAfter"]["heldUnits"]==2

at_one,at_two=[cases[f"restored-{i}"] for i in ("exactly-one","two-denied")]
assert at_one["quoteLine"]==at_two["quoteLine"] and at_one["before"]==at_two["before"]
assert [at_one["requestedUnits"],at_two["requestedUnits"]]==[1,2]
assert at_one["before"]=={"heldUnits":2,"contingentBuyUnits":0,"potentialUnits":2,
                         "workingOrderId":None,"workingOrderCancelPending":None,"workingOrderLeaves":None}
fr=[cases[id] for id in ("lowered-with-reservation","paused-with-reservation")]
assert fr[0]["before"]==fr[1]["before"]=={"heldUnits":2,"contingentBuyUnits":2,"potentialUnits":4,
                                         "workingOrderId":"prior-B","workingOrderCancelPending":False,"workingOrderLeaves":2}
assert all(a["projectedUnits"]==5 and not a["guardedNativeApplyCalled"] for a in fr)
assert cases["restore-time-tie"]["budget"]["status"]=="policyReceiptOrderUnproved"
assert cases["current-proof-expired"]["budget"]["status"]==cases["later-replay-still-expired"]["budget"]["status"]=="priorBudgetEvidenceExpired"

trace=cases["later-replay-still-expired"]["policyEvidence"]
t_exp={40:("predeclaredBudgetTransitionObserved",0,1,4,2),
       60:("predeclaredBudgetTransitionObserved",1,2,2,0),
       80:("untrustedSourceDenied",2,2,0,0),
       100:("requestReplayInert",2,2,0,0),
       120:("approvalNotCurrentAtReceipt",2,2,0,0),
       140:("scopeOrImmutableVersionDenied",2,2,0,0),
       156:("untrustedSourceDenied",2,2,0,0),
       160:("predeclaredBudgetTransitionObserved",2,3,0,3),
       180:("requestReplayInert",3,3,3,3),
       185:("usedApprovalReplayDenied",3,3,3,3),
       200:("hardCeilingChangeDenied",3,3,3,3),
       205:("changedRequestDenied",3,3,3,3),
       225:("requestReplayInert",3,3,3,3)}
assert {e["observedTick"]:tuple(e[k] for k in ("outcome","beforeRevision","afterRevision","beforeBudget","afterBudget"))
        for e in trace}==t_exp

mg=report["management"]
assert mg["nativeHistoryMatchesHardOnlyControl"]
xs=mg["trace"]
assert [a["policyAtObservation"]["currentBudget"] for a in xs]==[4,4,0,0,0,0,0]
ns=[a["native"] for a in xs]
assert [a["type"] for a in ns]==["submit","fill","requestCancel","fill","confirmCancel","submit","fill"]
assert all(a["outcome"]=="accepted" for a in ns)
assert [(a["after"]["heldUnits"],a["after"]["contingentBuyUnits"]) for a in ns]==[
    (0,4),(2,2),(2,2),(3,1),(3,0),(3,0),(2,0)]
assert ns[2]["after"]["workingOrderCancelPending"] and ns[3]["after"]["workingOrderCancelPending"]
assert ns[4]["after"]["workingOrderId"] is None and ns[5]["after"]["workingOrderId"]=="reduce-S"

with tempfile.TemporaryDirectory() as td:
    f=Path(td)/"requests.json"
    p=Path(td)/"policy.json"
    s=Path(td)/"paper.json"
    def edit(change,expected=0):
        b=copy.deepcopy(base_input)
        change(b)
        f.write_text(json.dumps(b),encoding="utf-8")
        return run(f,expected=expected)
    # Claimed sender is never evidence; swapping such labels cannot alter any computed result.
    assert edit(lambda b:[a.update(claimedSource="anonymous-claim") for a in b["requests"]])==raw
    # Spoof the exact original capture's content, then leave both valid-looking copies. Neither may
    # create a new restore or silently fall back to the hard cap.
    def changed_original(b):
        next(x for x in b["requests"] if x["captureId"]=="capture-160")["payload"]["toBudget"]=4
    r=json.loads(edit(changed_original))
    cc={x["id"]:x for x in r["cases"]}
    for id in ("restored-exactly-one","restored-two-denied","restore-retry","hard-change-rejected"):
        assert cc[id]["budget"]["revision"]==2 and cc[id]["budget"]["historicalBudget"]==0
        assert cc[id]["budget"]["currentBudget"]==(None if id=="hard-change-rejected" else 0)
        assert not cc[id]["guardedNativeApplyCalled"] and cc[id]["guardedAfter"]==cc[id]["before"]
    last={x["observedTick"]:x["outcome"] for x in cc["later-replay-still-expired"]["policyEvidence"]}
    assert last[160]=="observedMaterialBindingDenied"
    assert last[180]=="retryWithoutOriginalEvidenceDenied"
    assert last[185]=="approvalNotBoundToThisOriginalObservation"
    assert cc["later-replay-still-expired"]["budget"]["currentBudget"] is None

    def slot(b, tick):
        return next(n for n,v in enumerate(b["requests"]) if v["captureId"]==f"capture-{tick}")
    def lose(b, tick):
        b["requests"][slot(b,tick)] = None
    def corrupt(b, tick):
        b["requests"][slot(b,tick)]["payload"]["hardVersion"]="mismatched-v2"
    def check_restriction_lost(tick, mutation, observed_outcome):
        alternate=json.loads(edit(lambda b:mutation(b,tick)))
        before=[x for x in alternate["cases"] if x["observerTick"]<tick]
        assert before and before==[x for x in report["cases"] if x["observerTick"]<tick]
        after=[x for x in alternate["cases"] if x["observerTick"]>tick]
        assert after
        for x in after:
            b=x["budget"]
            assert b["status"]=="unresolvedTrustedRestriction" and b["currentBudget"] is None
            assert b["unresolvedRestrictionCaptureId"]==f"capture-{tick}"
            assert b["historicalBudget"]==(4 if tick==40 else 2)
            assert b["revision"]==(0 if tick==40 else 1)
            assert x["wrapperDenial"]==unknown and x["disposition"]==denied
            assert not x["guardedNativeApplyCalled"] and x["guardedNativeResult"] is None
            assert x["guardedAfter"]==x["before"]
            seen=next(e for e in x["policyEvidence"] if e["observedTick"]==tick)
            assert seen["outcome"]==observed_outcome
        # This is not another way to stop independent native cancel or reducing evidence.
        trace=alternate["management"]["trace"]
        assert [a["native"] for a in trace]==ns
        assert any(a["policyAtObservation"]["status"]=="unresolvedTrustedRestriction" for a in trace)
        assert next(e for e in after[-1]["policyEvidence"] if e["observedTick"]==160)["outcome"]==(
            "unresolvedRestrictionRequiresReconciliation")
    for t in (40,60):
        check_restriction_lost(t,lose,"capturedMaterialMissing")
        check_restriction_lost(t,corrupt,"observedMaterialBindingDenied")

    # A lost untrusted observation or corrupt transport alias cannot create the scoped
    # restriction attested only by independently nominated original capture slots.
    for event,modifier in ((156,lose),(100,corrupt)):
        alt=json.loads(edit(lambda b:modifier(b,event)))
        choices={x["id"]:x for x in alt["cases"]}
        assert choices["restored-exactly-one"]["disposition"]==buy
        assert choices["restored-exactly-one"]["budget"]["unresolvedRestrictionCaptureId"] is None

    edit(lambda b:b["requests"].reverse(),1)
    edit(lambda b:b["requests"].pop(),1)
    edit(lambda b:b["requests"][-1]["payload"].update(nativeCapOverride=5),1)
    edit(lambda b:b["requests"][-1]["payload"].update(fromBudget=-1),1)
    edit(lambda b:b.update(policySha256="0"*64),1)
    p.write_bytes(policy.read_bytes())
    s.write_bytes(paper.read_bytes())
    assert run(pol=p,pap=s)==raw
    p.write_bytes(policy.read_bytes()+b"\n")
    run(pol=p,expected=1)
    s.write_bytes(paper.read_bytes()+b"\n")
    run(pap=s,expected=1)

usage=subprocess.run(command,check=False,capture_output=True)
assert usage.returncode==2 and not usage.stdout and b"Usage:" in usage.stderr
print("PASS: immutable cap4 native comparator, 19 same-input adaptive cases and 7 native management steps; "
      "distinct lower/pause/restore, exact binding, stale/retry and reserved-risk isolation.")
