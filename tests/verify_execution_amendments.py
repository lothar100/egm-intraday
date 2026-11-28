"""Verify standalone synthetic corrections from the exact reproduced paper ledger."""
from copy import deepcopy
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_barrier_labels import cmd
from verify_strategy_exit_audit import check, good

ROOT=Path(__file__).resolve().parents[1]
QUOTES=ROOT/"fixtures/synthetic-quotes.jsonl"
SCENARIO=ROOT/"fixtures/synthetic-paper-scenario.json"
TAPE=ROOT/"fixtures/synthetic-execution-amendments-v1.json"
MODE="synthetic-execution-amendments"
PIN="9cc83212e7709682192e168cefee7ac50a7065209de85978c28bac4559a264bb"


def verify(dll,evidence):
    with TemporaryDirectory() as name:
        temp=Path(name); paper=temp/"paper.jsonl"
        canonical=cmd(dll,["paper",QUOTES,"--scenario",SCENARIO,"--max-quote-age-ms","250"])
        check(canonical.returncode==0 and not canonical.stderr,"original canonical paper run failed")
        paper.write_bytes(canonical.stdout)
        proc=cmd(dll,[MODE,QUOTES,SCENARIO,paper,TAPE]); result=good(proc)
        check(sha256(proc.stdout).hexdigest()==PIN and
              cmd(dll,[MODE,QUOTES,SCENARIO,paper,TAPE],"America/New_York").stdout==proc.stdout,"frozen report")
        receipt=result["receipts"]; before=result["originalDerived"]; final=result["finalDerived"]
        tape_raw=TAPE.read_bytes(); fixture=json.loads(tape_raw)
        check(result["tapeSha256"]==sha256(tape_raw).hexdigest() and result["sourceQuoteSha256"]==
              sha256(QUOTES.read_bytes()).hexdigest() and result["sourceScenarioSha256"]==sha256(SCENARIO.read_bytes()).hexdigest()
              and result["sourceLedgerSha256"]==sha256(canonical.stdout).hexdigest() and result["syntheticOnly"] is True
              and not result["accountStateVerified"] and not result["orderStateModified"] and not result["riskCapacityInferred"],
              "source pin or authority")
        check(result["uniqueAmendments"]==3 and [r["receipt"] for r in receipt]==fixture["receipts"] and
              [r["physicalReceipt"] for r in receipt]==[1,2,3,4,5] and
              [r["firstPhysicalReceipt"] for r in receipt]==[1,2,1,4,4] and
              [r["result"] for r in receipt]==["correctionApplied","correctionApplied","identicalRetry","bustApplied","identicalRetry"],
              "duplicate assigned logical sequence or lost lineage")
        check((before["effectiveNetUnits"],D(before["grossNetCashMovement"]))==(0,D(".16")) and
              [(x["derived"]["effectiveNetUnits"],D(x["derived"]["grossNetCashMovement"])) for x in receipt]==
              [(1,D("-99.87")),(0,D(".17")),(0,D(".17")),(-1,D("100.21")),(-1,D("100.21"))],
              "cash/unit reconciliation")
        original=result["originalOrders"]
        check(original[0]["lifecycle"]=="canceled" and original[0]["original"]==5 and original[0]["filled"]==3
              and original[0]["canceled"]==2 and original[0]["outstanding"]==0 and
              receipt[0]["derived"]["orders"][0]["effectiveFillUnits"]==4 and
              not receipt[0]["derived"]["orders"][0]["effectiveExceedsOriginalRequest"],
              "canceled order reopened or canceled historical quantity treated as adjusted leaves")
        fills=result["finalExecutions"]
        check([(x["original"]["fill"]["id"],x["original"]["fill"]["units"],x["original"]["fill"]["price"])
               for x in fills]==[("F1",2,D("100.03")),("F2",1,D("100.05")),("F3",3,D("100.09"))]
              and fills[1]["current"]==dict(head=dict(kind="amendment",id="amend-c"),effective=None)
              and receipt[2]["currentRoot"]["head"]["id"]=="amend-b"
              and result["fixtureEvidenceDiscrepancy"] and final["negativeDerivedUnits"] and final==receipt[-1]["derived"],
              "changed original roots or negative state hidden")
        if evidence:
            with (evidence/"execution-amendments.json").open("xb") as out:out.write(proc.stdout)

        tape=temp/"amend.json"
        def run(src,q=QUOTES,s=SCENARIO,l=paper):
            tape.write_bytes(src if isinstance(src,bytes) else json.dumps(src).encode())
            return cmd(dll,[MODE,q,s,l,tape])
        def bad(src,marker=b"",**k):
            p=run(src,**k)
            check(p.returncode==1 and not p.stdout and b"Synthetic execution amendments failed" in p.stderr
                  and marker in p.stderr,p.stderr)
        def changed(change):
            conf=deepcopy(fixture); change(conf); return conf

        # Exact terminal request is a retained discrepancy, not a fabricated rewritten old order or status.
        overflow=good(run(changed(lambda f:f.update(receipts=[dict(f["receipts"][0],units=4)]))))
        b=overflow["finalDerived"]["orders"][0]
        check(b["effectiveFillUnits"]==6 and b["effectiveExceedsOriginalRequest"] and
              overflow["fixtureEvidenceDiscrepancy"] and overflow["originalOrders"]==original and not overflow["orderStateModified"],
              "effective size was clamped or original order rewritten")
        wide=good(run(changed(lambda f:f.update(receipts=[dict(f["receipts"][0],units=2147483647,priceCents=1000000)]))))
        check(wide["finalDerived"]["effectiveNetUnits"]==2147483646 and D(wide["finalDerived"]["grossBuyCost"])==
              D(2147483647)*10000+D("200.06"),"exact wide arithmetic")
        zero=good(run(changed(lambda f:f.update(receipts=[]))))
        check(zero["finalDerived"]==before and not zero["fixtureEvidenceDiscrepancy"],"empty amendment window")
        # Typed namespaces let an amendment ID reuse the spelling of a root without meaning the root.
        def namespace(f):
            f["receipts"]=f["receipts"][:2]
            f["receipts"][0]["id"]="F2"; f["receipts"][1]["parent"]["id"]="F2"
        typed=good(run(changed(namespace)))
        check(typed["finalDerived"]==receipt[1]["derived"],"typed references collided")
        bad(changed(lambda f:f["receipts"][1].update(parent=dict(kind="rootFill",id="F2"))),b"current effective")
        bad(changed(lambda f:f["receipts"][1].update(parent=dict(kind="amendment",id="unknown"))),b"current effective")
        bad(changed(lambda f:f["receipts"][0].update(parent=dict(kind="amendment",id="F2"))),b"current effective")
        bad(changed(lambda f:f["receipts"][1].update(orderId="S")),b"immutable fill identity")
        bad(changed(lambda f:f["receipts"][1].update(side="sell")),b"immutable fill identity")
        bad(changed(lambda f:f["receipts"][1].update(rootFillId="X")),b"immutable fill identity")
        bad(changed(lambda f:f["receipts"][1].update(sequence=3)),b"sequence")
        bad(changed(lambda f:f["receipts"][2].update(sequence=3)),b"Conflicting amendment ID")
        bad(changed(lambda f:f["receipts"][2].update(units=1)),b"Conflicting amendment ID")
        bad(changed(lambda f:f["receipts"][-1].update(id="new-bust",sequence=4,parent=dict(kind="amendment",id="amend-c"))),
            b"current effective")
        bad(changed(lambda f:f["receipts"][-1].update(id="resurrect",sequence=4,operation="correct",
                    units=1,priceCents=10004,parent=dict(kind="amendment",id="amend-c"))),b"current effective")
        for change in (lambda f:f["receipts"][0].update(units=0),lambda f:f["receipts"][0].update(priceCents=1.25),
                       lambda f:f["receipts"][0].update(priceCents=1_000_001),lambda f:f["receipts"][-1].update(priceCents=1),
                       lambda f:f["receipts"][-1].update(reservation=0),lambda f:f["receipts"][0].pop("parent"),
                       lambda f:f.update(maxQuoteAgeMs=251),lambda f:f.update(ledgerSha256="0"*64),
                       lambda f:f.update(scenarioSha256="0"*64),lambda f:f.update(quoteSha256="0"*64)):
            bad(changed(change))
        bad(tape_raw.replace(b'"sequence": 1',b'"sequence": 1,"sequence": 1',1))
        check(good(run(tape_raw.ljust(65536,b" ")))["finalDerived"]==final,"exact tape byte bound")
        bad(tape_raw.ljust(65537,b" "))
        many=changed(lambda f:f.update(receipts=[f["receipts"][0]]*128))
        check(good(run(many))["uniqueAmendments"]==1,"all identical receipts unexpectedly rejected")
        many["receipts"].append(many["receipts"][0]);bad(many)
        raw_paper=temp/"wrong-paper.jsonl";raw_paper.write_bytes(canonical.stdout.replace(b'"price":100.05',b'"price":100.04',1))
        check(raw_paper.read_bytes()!=canonical.stdout,"wrong mutation")
        bad(fixture,b"pin mismatch",l=raw_paper)
        fake_s=temp/"wrong-scenario.json";fake_s.write_bytes(SCENARIO.read_bytes()+b" ")
        bad(fixture,b"pin mismatch",s=fake_s)
        fake_q=temp/"wrong-quotes.jsonl";fake_q.write_bytes(QUOTES.read_bytes()+b" ")
        bad(fixture,b"quoteSha256",q=fake_q)
        # Distinct CLI processes rebuild exact immutable history; this is not a persisted incremental checkpoint.
        for cut in range(6):
            report=good(run(changed(lambda f:f.update(receipts=f["receipts"][:cut]))))
            check(report["receipts"]==receipt[:cut] and report["finalDerived"]==(receipt[cut-1]["derived"] if cut else before),
                  "prefix replay changed previously derived rows")
        original_again=cmd(dll,["paper",QUOTES,"--scenario",SCENARIO,"--max-quote-age-ms","250"])
        check(original_again.stdout==canonical.stdout==paper.read_bytes(),"original mutable")
        p=cmd(dll,[MODE]);check(p.returncode==2 and b"Usage: Egm.Replay synthetic-execution-amendments" in p.stderr and
                                not p.stdout,"usage")
        legacy=temp/MODE;legacy.write_bytes(QUOTES.read_bytes());opts=["--max-quote-age-ms","250"]
        p=cmd(dll,[MODE,*opts],cwd=temp);q=cmd(dll,[legacy,*opts])
        check(p.returncode==q.returncode==0 and p.stdout==q.stdout and b'"line":1' in p.stdout,"legacy quote routing")
    print(f"PASS: exact original execution roots, correction and bust linkage, preserved duplicates and negative discrepancy; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
