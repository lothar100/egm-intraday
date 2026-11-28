"""Check the standalone protective quote/evidence inspector, not stop execution semantics."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_barrier_labels import cmd
from verify_strategy_exit_audit import check, good

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/"fixtures/synthetic-protective-exit-v1.json"
MODE="synthetic-protective-exit"
PIN="0430aa88a8ca19fb4287fff2424acb4a3c94e6a9728f61308d82aa8979013f35"
S=10_000_000


def fields(state):
    return tuple(state[k] for k in ["observedFillUnits","derivedResidualUnits","observedWorkingLeaves","uncoveredUnits"])


def verify(dll,evidence):
    raw=FIXTURE.read_bytes(); fabric=json.loads(raw)
    p=cmd(dll,[MODE,FIXTURE]); report=good(p)
    check(sha256(p.stdout).hexdigest()==PIN and cmd(dll,[MODE,FIXTURE],"America/New_York").stdout==p.stdout,"frozen report")
    check(report["syntheticOnly"] and report["fixtureSha256"]==sha256(raw).hexdigest() and
          (report["stopBidCents"],report["observationWindowTicks"],report["maximumReceiptSpacingTicks"],
           report["maxQuoteAgeMs"])==(10000,8*S,S,250) and
          not any(report[k] for k in ("ordersGenerated","accountStateVerified","tradingAuthority")),"unsafe identity")
    cases={r["id"]:r for r in report["cases"]}
    for c in cases.values():
        check(not c["flatVerified"] and not c["serviceShutdownSafe"], "fabricated actual flat or shutdown")
    expected={
        "trigger-only":(0,4,0,4),"receipt-feed-missing":(0,4,None,None),"submit-only":(0,4,None,None),
        "working":(0,4,3,1),"partial-cancel":(1,3,0,3),"preack-fill":(1,3,2,1),
        "loss":(1,3,None,None),"loss-before-ack":(0,4,None,None),"rejected":(0,4,0,4),"full-no-ack":(4,0,None,None),
        "quote-gap":(1,3,2,1),"receipt-tie":(0,4,3,1),"quote-tie":(0,4,0,4),
        "quiet":(0,4,0,4),"halted":(0,4,0,4),"exact-bid-age":(0,4,0,4),"one-tick-stale":(0,4,0,4),
    }
    check({k:fields(c["terminal"]) for k,c in cases.items()}==expected,"fixture residual/working coverage")
    pc=cases["partial-cancel"]["receipts"]
    check([fields(x["derived"]) for x in pc]==[(0,4,None,None),(0,4,3,1),(1,3,2,1),(1,3,2,1),(1,3,0,3)] and
          pc[3]["result"]=="identicalRetry" and pc[3]["firstPhysicalRow"]==3,"request/ack/fill/cancel/retry conflated")
    check([fields(x["derived"]) for x in cases["preack-fill"]["receipts"]]==[(0,4,None,None),(1,3,None,None),(1,3,2,1)]
          and not cases["full-no-ack"]["terminal"]["workingAckObserved"] and
          cases["loss"]["terminal"]["lastKnownWorkingLeaves"]==2 and
          cases["loss-before-ack"]["terminal"]["lastKnownWorkingLeaves"] is None and
          cases["loss-before-ack"]["terminal"]["workingAckObserved"],"preack or loss state inferred")
    q0=cases["trigger-only"]["quotes"]
    check(q0["firstProvenCrossing"]==dict(receiptTick=S,sequences=[2],bidCents=[9700]) and
          q0["status"]=="firstCrossingProvedInFixture", "price gap treated as data loss or cash")
    check(all(cases[k]["quotes"]["firstProvenCrossing"] is None and
              cases[k]["quotes"]["firstObservedCandidate"] is not None for k in ("quote-gap","quote-tie")) and
          not cases["quote-gap"]["submissionProvablyAfterTrigger"] and not cases["receipt-tie"]["submissionProvablyAfterTrigger"] and
          cases["working"]["submissionProvablyAfterTrigger"], "quote/cross-feed edges")
    check(cases["quiet"]["quotes"]["status"]=="noCrossingInCoveredWindow" and
          all(cases[k]["quotes"]["firstObservedCandidate"] is None for k in ("halted","one-tick-stale")) and
          cases["exact-bid-age"]["quotes"]["firstProvenCrossing"]["bidCents"]==[10000],"quote-gate or trigger boundary")
    if evidence:
        with (evidence/"protective-exit.json").open("xb") as out:out.write(p.stdout)

    with TemporaryDirectory() as d:
        work=Path(d); path=work/"fixture.json"
        def run(b):
            path.write_bytes(b if isinstance(b,bytes) else json.dumps(b).encode())
            return cmd(dll,[MODE,path])
        def vary(name,edit,only=False):
            m=deepcopy(fabric)
            c=next(c for c in m["cases"] if c["id"]==name)
            edit(c)
            if only:m["cases"]=[c]
            return m
        def row(name,edit):
            r=good(run(vary(name,edit,only=True)))
            return r["cases"][0]
        def bad(name,edit):
            p=run(vary(name,edit))
            check(p.returncode==1 and not p.stdout and b"Synthetic protective exit failed" in p.stderr,p.stderr)
        def fill_after_terminal(c):
            r=deepcopy(c["receipts"][2]);r.update(id="late-fill",sequence=5,receiptTick=6*S,cumulativeFilled=2)
            c["receipts"].append(r)
        for label,edit in [
          ("working",lambda c:c["receipts"][1].update(orderId="foreign")),
          ("working",lambda c:c["receipts"][1].update(caseId="foreign")),
          ("working",lambda c:c["receipts"][1].update(side="buy")),
          ("working",lambda c:c["receipts"][1].update(kind="ACK")),
          ("working",lambda c:c["receipts"][1].update(receiptTick=0)),
          ("working",lambda c:c["receipts"][1].update(sequence=3)),
          ("working",lambda c:c["receipts"][1].update(id=c["receipts"][0]["id"])),
          ("working",lambda c:c["receipts"][1].update(workingLeaves=2)),
          ("working",lambda c:c["receipts"][1].update(confirmed=False)),
          ("working",lambda c:c["receipts"][0].update(units=0)),
          ("working",lambda c:c["receipts"][0].update(units=-1)),
          ("working",lambda c:c["receipts"][0].update(units=5)),
          ("preack-fill",lambda c:c["receipts"][2].update(workingLeaves=3)),
          ("preack-fill",lambda c:c["receipts"][2].update(cumulativeFilled=0)),
          ("partial-cancel",lambda c:c["receipts"][-1].update(confirmed=False)),
          ("partial-cancel",lambda c:c["receipts"][-1].update(cumulativeFilled=0)),
          ("partial-cancel",lambda c:c["receipts"][2].update(units=2)),
          ("partial-cancel",lambda c:c["receipts"][2].update(units=4,cumulativeFilled=4)),
          ("partial-cancel",lambda c:c["receipts"][3].update(id="different-replay")),
          ("partial-cancel",fill_after_terminal),
          ("partial-cancel",lambda c:c["receipts"][0].update(kind="fill",units=1,cumulativeFilled=1,confirmed=True)),
          ("rejected",lambda c:c["receipts"][1].update(confirmed=False))]:
            bad(label,edit)
        def reject_after_ack(c):
            r=deepcopy(c["receipts"][-1]);r.update(id="late-reject",sequence=3,kind="reject",workingLeaves=None,cumulativeFilled=None)
            c["receipts"].append(r)
        bad("working",reject_after_ack)
        def reject_after_fill(c):
            r=deepcopy(c["receipts"][-1]);r.update(id="late-reject",kind="reject",workingLeaves=None,cumulativeFilled=None)
            c["receipts"][-1]=r
        bad("preack-fill",reject_after_fill)
        # An exact old duplicate stays a no-op after terminal evidence and after a loss.
        canceled=row("partial-cancel",lambda c:c["receipts"].append(c["receipts"][2]))
        check(canceled["terminal"]==cases["partial-cancel"]["terminal"] and canceled["receipts"][-1]["result"]=="identicalRetry",
              "terminal rejected legal retry")
        lost=row("loss",lambda c:c["quotes"].append(dict(c["quotes"][-1],sequence=3,sourceTick=2*S,receiptTick=2*S)))
        check(lost["terminal"]==cases["loss"]["terminal"],"quote restored production protection")
        alternate=row("exact-bid-age",lambda c:c["quotes"][1].update(receiptTick=S+1,sourceTick=S+1))
        check(alternate["quotes"]["firstProvenCrossing"] is None and alternate["quotes"]["firstObservedCandidate"] is not None,
              "one-tick spacing gap proved first crossing")
        noquote=row("working",lambda c:c.update(quotes=[]))
        check(noquote["quotes"]["firstObservedCandidate"] is None and noquote["terminal"]==cases["working"]["terminal"],
              "missing quote erased independent receipts")
        overlap=row("working",lambda c:c["receipts"][1].update(receiptTick=2*S))
        check(overlap["terminal"]==cases["working"]["terminal"],"explicit append order within one receipt feed was ignored")
        # A bid one cent above the trigger cannot qualify, regardless of the spread or unrelated low input.
        above=row("exact-bid-age",lambda c:c["quotes"][1].update(bidCents=10001))
        check(above["quotes"]["firstObservedCandidate"] is None,"bid threshold is not exact")
        changed=good(run(vary("trigger-only",lambda c:c.update(referenceHeldUnits=5))))
        check(changed["cases"][1:]==report["cases"][1:] and changed["cases"][0]["terminal"]["derivedResidualUnits"]==5,
              "case identity leaked across independent sessions")
        bad("quiet",lambda c:c["quotes"][0].update(kind="closed"))
        bad("quote-gap",lambda c:c["quotes"][-1].update(receiptTick=8*S+1))
        p=run(raw.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1',1))
        check(p.returncode==1 and not p.stdout,"duplicate outer property")
        check(good(run(raw.ljust(131072,b" ")))["cases"]==report["cases"],"exact file bound")
        p=run(raw.ljust(131073,b" "));check(p.returncode==1 and not p.stdout,"extra byte accepted")
        limit=row("submit-only",lambda c:c.update(receipts=[c["receipts"][0]]*128))
        check(len(limit["receipts"])==128 and limit["terminal"]==cases["submit-only"]["terminal"],"exact physical limit")
        bad("submit-only",lambda c:c.update(receipts=[c["receipts"][0]]*129))
        p=cmd(dll,[MODE]); check(p.returncode==2 and not p.stdout and b"Usage: Egm.Replay synthetic-protective-exit" in p.stderr,"usage")
        legacy=work/MODE;legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes());args=["--max-quote-age-ms","250"]
        p=cmd(dll,[MODE,*args],cwd=work);q=cmd(dll,[legacy,*args])
        check(p.returncode==q.returncode==0 and p.stdout==q.stdout and b'"line":1' in p.stdout,"legacy routing")
    print(f"PASS: independent protective quote/receipt histories, no order or authority; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
