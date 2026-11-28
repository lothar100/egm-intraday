"""Verify a synthetic read-only submission evidence classifier without a sender or lookup."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_barrier_labels import cmd
from verify_strategy_exit_audit import check, good

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/"fixtures/synthetic-submission-history-v1.json"
MODE="synthetic-submission-history"
PIN="3c64aa3a6aecba563e21c407f11018efe2de5481f71425ad17e321fdcda644ae"


def verify(dll,evidence):
    raw=FIXTURE.read_bytes(); original=json.loads(raw)
    p=cmd(dll,[MODE,FIXTURE]); report=good(p)
    check(sha256(p.stdout).hexdigest()==PIN and cmd(dll,[MODE,FIXTURE],"America/New_York").stdout==p.stdout,
          "wire or time-zone stability")
    check(report["syntheticOnly"] and report["fixtureSha256"]==sha256(raw).hexdigest() and report["marketCallsMade"]==0 and
          report["maxEvidenceAgeTicks"]==10 and not any(report[k] for k in
          ("ordersGenerated","authorityVerified","retryAllowed","submissionAllowed","actualAccountStateVerified")),
          "published an unauthorized or invented action")
    cases={r["id"]:r for r in report["cases"]}
    expected={
        "prepared":"preparedOnly","compatible-direct-ack":"recordedPresent","timeout-hold":"unknownHold",
        "lookup-empty":"unknownHold","incomplete-unique":"unknownHold","lookup-exact":"recordedPresent",
        "lookup-multiple":"conflictingEvidenceHold","identity-mismatch":"conflictingEvidenceHold",
        "late-direct-ack":"recordedPresent","proof-then-absence":"recordedPresent",
        "later-conflicting-order":"conflictingEvidenceHold","exact-dispatch-retry":"recordedPresent",
        "changed-timeout-retry":"conflictingEvidenceHold","pre-restart-snapshot":"unknownHold",
        "late-at-age-edge":"recordedPresent","stale-despite-match":"unknownHold",
        "authored-negative":"recordedNegativeFixtureEvidence","negative-conflict":"conflictingEvidenceHold",
        "lookup-with-wrong-question":"unknownHold",
    }
    check({k:v["terminal"]["classification"] for k,v in cases.items()}==expected,"frozen outcome table")
    for c,r in zip(original["cases"],report["cases"],strict=True):
        check(c["id"]==r["id"] and c["preparedIntent"]==r["preparedIntent"] and r["intentSha256"]==
              sha256(json.dumps(c["preparedIntent"],separators=(",",":")).encode()).hexdigest(),"sealed binding")
        check(r["terminal"]["authoredDispatchesObserved"]==(0 if r["id"]=="prepared" else 1) and
              not r["terminal"]["submissionAllowed"] and all(not x["after"]["submissionAllowed"] for x in r["history"]),
              "new attempt or action after restore")
    check([x["after"]["classification"] for x in cases["lookup-exact"]["history"]]==
          ["unknownHold","unknownHold","unknownHold","recordedPresent"] and
          cases["lookup-exact"]["terminal"]["historicalExactOrderId"]=="observed-order-a" and
          cases["proof-then-absence"]["terminal"]["historicalExactOrderId"]=="observed-order-a",
          "timeout/absence was treated as rejection or post-restart evidence lost")
    check(cases["lookup-multiple"]["terminal"]["firstConflictReceiptId"]=="row-4" and
          cases["later-conflicting-order"]["terminal"]["firstConflictReceiptId"]=="row-5" and
          cases["later-conflicting-order"]["terminal"]["historicalExactOrderId"]=="observed-order-a",
          "conflict erased audit history or was cleared")
    check(cases["exact-dispatch-retry"]["history"][3]["result"]=="identicalReceiptRetry" and
          cases["exact-dispatch-retry"]["history"][3]["firstPhysicalRow"]==1 and
          cases["changed-timeout-retry"]["history"][3]["result"]=="conflictingReceiptReuse" and
          cases["changed-timeout-retry"]["history"][3]["firstPhysicalRow"]==2,
          "retry reinstated epoch/dispatch or swallowed changed receipts")
    if evidence:
        with (evidence/"submission-history.json").open("xb") as out:out.write(p.stdout)

    with TemporaryDirectory() as d:
        work=Path(d);path=work/"input.json"
        def run(b):
            path.write_bytes(b if isinstance(b,bytes) else json.dumps(b).encode())
            return cmd(dll,[MODE,path])
        def one(name,change):
            c=deepcopy(next(r for r in original["cases"] if r["id"]==name))
            change(c);return dict(original,cases=[c])
        def variant(name,change):return good(run(one(name,change)))["cases"][0]
        def bad(name,change):
            p=run(one(name,change));check(p.returncode==1 and not p.stdout and b"Synthetic submission history failed" in p.stderr,p.stderr)
        # Restart is a recorded event, not a re-issue. Independent processes can replay each authored prefix byte-neutrally.
        for n in range(5):
            v=variant("lookup-exact",lambda c:c.update(receipts=c["receipts"][:n]))
            expected_state=cases["lookup-exact"]["history"][n-1]["after"] if n else cases["prepared"]["terminal"]
            check(v["history"]==cases["lookup-exact"]["history"][:n] and v["terminal"]==expected_state,
                  "replay appended dispatch or changed observed prefix")
        for field,value in [
          ("intentId","wrong-intent"),("correlationId","wrong-client"),("attemptId","wrong-attempt"),
          ("account","OTHER"),("instrument","OTHER"),("side","sell"),("units",4),("intentSha256","0"*64)]:
            v=variant("lookup-exact",lambda c:c["receipts"][-1]["candidates"][0].update({field:value}))
            check(v["terminal"]["classification"]=="conflictingEvidenceHold","same receipt query accepted wrong identity")
        stale=variant("lookup-exact",lambda c:c["receipts"][-1].update(sourceTick=14))
        check(stale["terminal"]["classification"]=="unknownHold" and stale["history"][-1]["result"]=="unprovenPostRestartLookup",
              "tied old source was asserted after restart")
        def incomplete_conflict(c):
            rs=c["receipts"]
            rs.append(dict(deepcopy(rs[-1]),id="new-exact",sequence=5,receiptTick=16,sourceTick=16,complete=True))
            rs[-2]["candidates"].append(dict(rs[-2]["candidates"][0],orderId="distinct"))
        v=variant("incomplete-unique",incomplete_conflict)
        check(v["terminal"]["classification"]=="conflictingEvidenceHold" and v["terminal"]["firstConflictReceiptId"]=="row-4",
              "incomplete receipt containing contradictory order IDs became a later success")
        def incomplete_then(c,mode):
            rs=c["receipts"]
            b=rs[-1];b["candidates"][0]["orderId"]="observed-incomplete-b"
            if mode=="stale":b.update(receiptTick=26,sourceTick=15)
            if mode=="foreign":b.update(intentSha256="0"*64)
            d=deepcopy(b);d.update(sequence=5,id="last-witness",receiptTick=27,sourceTick=27,complete=True,
                                    intentSha256=c["intentSha256"])
            if mode=="negative":d.update(kind="negativeAcknowledgmentObserved",candidates=None)
            elif mode!="same":d["candidates"][0]["orderId"]="observed-order-a"
            rs.append(d)
        for mode in ("different","negative","same","stale","foreign"):
            v=variant("incomplete-unique",lambda c:incomplete_then(c,mode))
            check(v["history"][-2]["after"]["classification"]=="unknownHold" and
                  v["history"][-2]["after"]["historicalExactOrderId"] is None,"incomplete witness promoted")
            if mode in ("different","negative"):
                check(v["terminal"]["classification"]=="conflictingEvidenceHold" and
                      v["terminal"]["firstConflictReceiptId"]=="last-witness","credible incomplete evidence was erased")
            else:
                check(v["terminal"]["classification"]=="recordedPresent" and
                      v["terminal"]["historicalExactOrderId"]==("observed-incomplete-b" if mode=="same" else "observed-order-a"),
                      "equivalent, stale or unbound incomplete receipt poisoned legitimate exact confirmation")
        def negative_then_incomplete(c):
            last=c["receipts"][-1]
            last.update(complete=False,candidates=deepcopy(cases["lookup-exact"]["history"][-1]["receipt"]["candidates"][:1]))
        v=variant("authored-negative",negative_then_incomplete)
        check(v["terminal"]["classification"]=="conflictingEvidenceHold" and
              v["history"][-1]["result"]=="candidateConflictsWithRecordedNegative",
              "authored negative hid later credible incomplete candidate")
        def echo_after_conflict(c):
            c["receipts"].append(c["receipts"][3])
        v=variant("later-conflicting-order",echo_after_conflict)
        check(v["history"][-1]["result"]=="identicalReceiptRetry" and
              v["terminal"]==cases["later-conflicting-order"]["terminal"],"old positive retry cleared conflict")
        def late_negative(c):
            c["receipts"][-1].update(kind="negativeAcknowledgmentObserved",candidates=None)
        v=variant("proof-then-absence",late_negative)
        check(v["terminal"]["historicalExactOrderId"]=="observed-order-a" and
              v["terminal"]["classification"]=="conflictingEvidenceHold","late negative overwrote observed exact presence")
        bad("lookup-exact",lambda c:c["preparedIntent"].update(units=4))
        bad("lookup-exact",lambda c:c["receipts"][-1].update(epoch=0))
        bad("lookup-exact",lambda c:c["receipts"][-1].update(sequence=5))
        bad("lookup-exact",lambda c:c["receipts"][-1].update(receiptTick=13,sourceTick=13))
        bad("lookup-exact",lambda c:c["receipts"][-1].update(sourceTick=16))
        bad("lookup-exact",lambda c:c["receipts"][-1].update(kind="lookup"))
        bad("lookup-exact",lambda c:c["receipts"][-1].update(kind="retryDispatch"))
        bad("lookup-exact",lambda c:c["receipts"][-1].update(candidates=None))
        bad("lookup-exact",lambda c:c["receipts"][-1].update(candidates=c["receipts"][-1]["candidates"]*9))
        bad("lookup-exact",lambda c:c["receipts"].append(dict(c["receipts"][0],id="new-dispatch",sequence=5,receiptTick=16,epoch=1)))
        huge=variant("timeout-hold",lambda c:c.update(receipts=[c["receipts"][0]]*128))
        check(len(huge["history"])==128 and huge["terminal"]["authoredDispatchesObserved"]==1,"retry tape limit or dispatch count")
        bad("timeout-hold",lambda c:c.update(receipts=[c["receipts"][0]]*129))
        check(good(run(raw.ljust(131072,b" ")))["cases"]==report["cases"],"exact byte limit")
        q=run(raw.ljust(131073,b" "));check(q.returncode==1 and not q.stdout,"over-limit fixture")
        q=run(raw.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1',1))
        check(q.returncode==1 and not q.stdout,"duplicate envelope field")
        p=cmd(dll,[MODE]);check(p.returncode==2 and not p.stdout and b"Usage: Egm.Replay synthetic-submission-history" in p.stderr,"usage")
        legacy=work/MODE;legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes());args=["--max-quote-age-ms","250"]
        a=cmd(dll,[MODE,*args],cwd=work);b=cmd(dll,[legacy,*args])
        check(a.returncode==b.returncode==0 and a.stdout==b.stdout and b'"line":1' in b.stdout,"legacy replay changed")
    print(f"PASS: sealed synthetic intent and observed acceptance uncertainty, sticky conflicts, no action; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
