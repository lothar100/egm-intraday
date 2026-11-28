"""Independent cent-exact fold and actual CLI checks for the synthetic equity bridge."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_strategy_exit_audit import check, good, run

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT/"fixtures/synthetic-account-equity-v1.json"
MODE = "account-equity-rehearsal"
PIN = "faa7df9c2468b67932eca284b46f333a684a94bcd3e8e5aebe24df5c1d6c9644"


def check_fold(case, report):
    book = dict(deposit=0, withdrawal=0, tradePnl=0, otherIncome=0, accountCharge=0)
    mark, start = 0, int(case["openingEquityCents"])
    gap = mismatch = None
    for i,(event,row) in enumerate(zip([None]+case["events"], report["prefixes"], strict=True)):
        if event:
            if event["amountCents"] is not None:
                book[event["kind"]] += int(event["amountCents"])
            if event["unrealizedAfterCents"] is not None:
                mark = int(event["unrealizedAfterCents"])
        flow = book["deposit"]-book["withdrawal"]
        e = start + flow + book["tradePnl"] + mark + book["otherIncome"] - book["accountCharge"]
        claims = sorted((x for x in case["checkpoints"] if x["afterSequence"]==i),key=lambda c:c["id"])
        values = {int(x["observedEquityCents"]) for x in claims}
        observed = next(iter(values)) if len(values)==1 else None
        residual = None if observed is None else observed-e
        state = "missing" if not values else "conflicting" if len(values)>1 else "matched" if residual==0 else "mismatch"
        if state in ("missing","conflicting") and gap is None: gap=i
        if state=="mismatch" and mismatch is None: mismatch=i
        check(row["afterSequence"]==i and row["appliedEvent"]==event and row["claims"]==claims and
              row["checkpointStatus"]==state and row["verifiedThroughPrefix"]==(gap is None and mismatch is None)
              and row["observedEquityCents"]==(None if observed is None else str(observed))
              and row["observedMinusProjectedCents"]==(None if residual is None else str(residual)), "evidence or residual")
        check(row["calculated"]==dict(depositsCents=str(book["deposit"]),withdrawalsCents=str(book["withdrawal"]),
               netExternalFlowCents=str(flow),realizedNetTradingCents=str(book["tradePnl"]),unrealizedMarkCents=str(mark),
               otherIncomeCents=str(book["otherIncome"]),accountChargesCents=str(book["accountCharge"]),
               projectedEquityCents=str(e),projectedEquityLessNetExternalFlowCents=str(e-flow)), "component fold")
    check(report["firstMissingOrConflictingSequence"]==gap and report["firstMismatchSequence"]==mismatch
          and report["status"]==("matchedAllPrefixes" if gap is None and mismatch is None else "unreconciled"),
          "later match concealed earlier failure")


def verify(dll, evidence):
    raw = FIXTURE.read_bytes()
    m = json.loads(raw)
    proc = run(dll, MODE, FIXTURE); report=good(proc)
    check(sha256(proc.stdout).hexdigest()==PIN and run(dll,MODE,FIXTURE,"America/New_York").stdout==proc.stdout, "frozen bytes")
    check(report["syntheticOnly"] is True and report["fixtureSha256"]==sha256(raw).hexdigest() and
          report["basis"]==m["basis"] and report["currency"]==m["currency"] and report["status"]=="matchedAllPrefixes",
          "fixture identity or complete reconciliation")
    check_fold(m,report)
    p=report["prefixes"]
    check([r["calculated"]["projectedEquityCents"] for r in p]==
          ["10000","10150","10120","15120","13120","13150","13143","13093","13128"], "independent example oracle")
    check([r["calculated"]["realizedNetTradingCents"] for r in p]==["0","0","120","120","120","120","120","120","80"] and
          p[-1]["calculated"]["unrealizedMarkCents"]=="25" and p[-1]["calculated"]["projectedEquityLessNetExternalFlowCents"]=="10128",
          "mark counted as realized, flow included, or mark repeatedly added")
    if evidence:
        with (evidence/"account-equity.json").open("xb") as target: target.write(proc.stdout)

    with TemporaryDirectory() as d:
        work=Path(d); path=work/"input.json"
        def rawrun(v):
            path.write_bytes(v if isinstance(v,bytes) else json.dumps(v).encode()); return run(dll,MODE,path)
        def variant(change):
            b=deepcopy(m);change(b);r=good(rawrun(b));check_fold(b,r);return r
        def reject(change):
            b=deepcopy(m)
            if isinstance(change,bytes): b=change
            else: change(b)
            r=rawrun(b)
            check(r.returncode==1 and not r.stdout and b"Account equity rehearsal failed" in r.stderr,(r.returncode,r.stderr))

        def different_flows(b):
            b["events"][2]["amountCents"]="10000"
            b["events"][3]["amountCents"]="25000"
            for c in b["checkpoints"]:
                i=c["afterSequence"]
                c["observedEquityCents"]=str(int(c["observedEquityCents"])+(5000 if i==3 else -18000 if i>=4 else 0))
        inverted=variant(different_flows)
        check(inverted["status"]=="matchedAllPrefixes" and all(
            a["calculated"][field]==b["calculated"][field] for a,b in zip(p,inverted["prefixes"],strict=True)
            for field in ("realizedNetTradingCents","unrealizedMarkCents","projectedEquityLessNetExternalFlowCents"))
            and inverted["prefixes"][-1]["calculated"]["projectedEquityCents"]=="-4872",
            "flow change altered trading result or arbitrarily clamped equity")

        def evidence_anomalies(b):
            cs=b["checkpoints"]
            cs[0]["observedEquityCents"]="9999"
            cs[2]["observedEquityCents"]="10121"
            cs.pop(3)
            cs.insert(0,dict(cs[3],id="conflicting-copy",observedEquityCents="13119"))
            cs.append(dict(cs[-1],id="corroborating-copy"))
            cs.reverse()
        an=variant(evidence_anomalies)
        q=an["prefixes"]
        check(an["firstMismatchSequence"]==0 and an["firstMissingOrConflictingSequence"]==3 and
              q[0]["observedMinusProjectedCents"]=="-1" and q[2]["observedMinusProjectedCents"]=="1" and
              q[0]["calculated"]["projectedEquityCents"]=="10000" and q[3]["observedEquityCents"] is None and
              q[4]["checkpointStatus"]=="conflicting" and len(q[4]["claims"])==2 and
              q[4]["observedMinusProjectedCents"] is None and q[-1]["checkpointStatus"]=="matched" and
              len(q[-1]["claims"])==2 and q[-1]["verifiedThroughPrefix"] is False, "gap, conflict, mismatch or opening")
        none=variant(lambda b:b.update(checkpoints=[]))
        check(none["firstMissingOrConflictingSequence"]==0 and all(x["observedEquityCents"] is None for x in none["prefixes"]),
              "missing opening was treated as authoritative")
        end=variant(lambda b:b.update(events=[],checkpoints=b["checkpoints"][:1]))
        check(end["status"]=="matchedAllPrefixes" and len(end["prefixes"])==1,"valid opening-only fold")

        # Derived sums can exceed both 64-bit and the cap on a single literal; don't round or truncate.
        maximum="9"*32
        def wide(b):
            b["openingEquityCents"]=maximum
            b["events"]=[dict(sequence=i+1,id=f"e{i}",kind="deposit",amountCents=maximum,unrealizedAfterCents=None) for i in range(128)]
            b["checkpoints"]=[dict(b["checkpoints"][0],id=f"claim{i}",observedEquityCents=maximum) for i in range(256)]
        wide_report=variant(wide)
        check(wide_report["prefixes"][-1]["calculated"]["projectedEquityCents"]==str(129*int(maximum)) and
              len(wide_report["prefixes"][0]["claims"])==256,"wide exact sum / equality bounds")
        def event_over(b):
            wide(b);b["events"].append(dict(b["events"][-1],sequence=129,id="overflow"))
        def claim_over(b):
            wide(b);b["checkpoints"].append(dict(b["checkpoints"][-1],id="overflow"))
        reject(event_over);reject(claim_over)
        for illegal in ["+1","01","-0","-01","-","1e2","1.0","1 "," 1","١","9"*33,1]:
            reject(lambda b:b["events"][-1].update(amountCents=illegal))
        for change in [
            lambda b:b.update(currency="USD"),
            lambda b:b.update(openingEquityCents="-1"),
            lambda b:b["events"][-1].update(sequence=9),
            lambda b:b["events"][-1].update(id=b["events"][0]["id"]),
            lambda b:b["events"][0].update(amountCents="5"),
            lambda b:b["events"][1].update(unrealizedAfterCents=None),
            lambda b:b["events"][2].update(amountCents="0"),
            lambda b:b["events"][3].update(amountCents="-1"),
            lambda b:b["events"][3].update(unrealizedAfterCents="0"),
            lambda b:b["events"][5].update(kind="tradeFee"),
            lambda b:b["checkpoints"].append(b["checkpoints"][0]),
            lambda b:b["checkpoints"][-1].update(afterSequence=9),
            lambda b:b["checkpoints"][-1].update(basis="different"),
            lambda b:b["checkpoints"][-1].update(observedEquityCents=None),
            lambda b:b["events"][-1].pop("amountCents"),
            lambda b:b["events"][-1].update(reserve=True)]:
            reject(change)
        reject(raw.replace(b'"schemaVersion": 1',b'"schemaVersion": 1,"schemaVersion": 1'))
        check(good(rawrun(raw.ljust(65536,b" ")))["status"]=="matchedAllPrefixes","valid byte boundary")
        reject(raw.ljust(65537,b" "))
        q=subprocess.run(["dotnet",dll,MODE],capture_output=True,timeout=10)
        check(q.returncode==2 and not q.stdout and b"Usage: Egm.Replay account-equity" in q.stderr,"usage")
        legacy=work/MODE
        legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes()); args=["--max-quote-age-ms","250"]
        check(subprocess.check_output(["dotnet",dll,MODE,*args],cwd=work,timeout=10)==
              subprocess.check_output(["dotnet",dll,legacy,*args],timeout=10),"legacy filename shadowed")
    print(f"PASS: exact typed synthetic equity, flow/P&L separation, atomic mark replacement and sticky gaps; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
