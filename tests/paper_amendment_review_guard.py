"""Opt-in operator reconciliation; actual canonical native outputs supplied by scoped harness."""
from copy import deepcopy
import errno
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import paper_amendment_review as r

FIXTURES = ROOT / "fixtures/paper-amendment-review-v1"
BOOK = "abb15b0838eb11f517932d1f42806b7e0550a10a6b80e58c35e4781e23346757"
MAIN = "9cc83212e7709682192e168cefee7ac50a7065209de85978c28bac4559a264bb"
PRICE = "24d9020945657196c6b11f09db6cd4b587fa2a8083c296cf3a9823b975472adf"
ORIGIN = "6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b"
O = "consistentSelectedEvidence"
A = "awaitingAmendmentBooking"
D = "bookingDiscrepancy"
U = "unknownObservation"
L = "unresolvedAmendedLongOnlyBook"
EXPECTED = {
    "normal": dict(zip((10,20,21,22,25,27,30,37,39,40,45),(O,A,A,O,A,O,O,O,O,L,L))),
    "sticky-cents-units": {22:D,24:D,27:D},
    "unexpected-id": {22:D},
    "unexpected-same-id-wrong-side": {22:D},
    "unexpected-same-id-wrong-leaves": {22:D},
    "identity-conflict": {22:D,23:D},
    "wrong-run": {22:U},
    "wrong-account": {22:U},
    "wrong-epoch": {22:U},
    "future-fence": {22:U,25:U,27:U},
    "wrong-physical-fence": {22:U},
    "future-source": {22:U},
    "unbooked": {22:U},
    "gap-then-late-row": {22:U,23:U},
    "price-only-and-receipt-expiry": {10:O,19:O,20:A,21:O,33:O,34:U},
    "price-only-and-source-expiry": {30:O,40:O,41:U},
}
BOOK_STEMS = {
    "wrong-run":"foreignObservationScope",
    "wrong-account":"foreignObservationScope",
    "wrong-epoch":"foreignObservationScope",
    "future-fence":"unsupportedAmendmentPhysicalFence",
    "wrong-physical-fence":"unsupportedAmendmentLogicalFence",
    "future-source":"impossibleOriginalReceiptClock",
    "unbooked":"missingBookedFields",
    "gap-then-late-row":"accountCursorGapOrRollback",
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(obj):
    return (json.dumps(obj,sort_keys=True,ensure_ascii=True,separators=(",", ":"))+"\n").encode("ascii")


def check_physical_receipts(dir):
    for family in (socket.AF_INET,socket.AF_INET6):
        try:
            with socket.socket(family):
                pass
        except OSError as e:
            assert e.errno == errno.EACCES
        else:
            raise AssertionError("Expected physically denied IP.")
    tasks = {"original":(0,ORIGIN,3173),"main":(0,MAIN,6448),"price":(0,PRICE,3346),
             "collision":(1,sha(b""),0)}
    for label,(status,pin,n) in tasks.items():
        out=(dir/(label+".stdout")).read_bytes()
        err=(dir/(label+".stderr")).read_bytes()
        rec=json.loads((dir/(label+".json")).read_bytes())
        assert sha(out)==pin==rec["stdoutSha256"] and len(out)==n==rec["stdoutBytes"]
        assert sha(err)==rec["stderrSha256"] and len(err)==rec["stderrBytes"] and rec["realExit"]==status
        assert rec["startedMonotonicNs"] < min(rec["stdoutEofMonotonicNs"],rec["stderrEofMonotonicNs"])
        if status:
            assert b"Conflicting amendment ID at receipt 2." in err and not out
        else:
            assert not err
    assert sha((dir/"original.stdout").read_bytes())==ORIGIN
    original=json.loads((dir/"original.stdout").read_bytes().splitlines()[-1])
    assert original["position"]==0 and original["workingOrderId"] is None and original["fillCount"]==3
    roots=json.loads((dir/"price.stdout").read_bytes())
    one=roots["receipts"][0]
    assert one["receipt"]["units"]==1 and one["receipt"]["priceCents"]==10004
    price=roots["finalExecutions"][1]
    assert price["original"]["fill"]["price"]==100.05 and price["current"]["effective"]["price"]==100.04


def literal_assertions(out):
    assert out["authority"]=="noneHistoricalFixtureOnly"
    assert out["movementMeasure"]=="grossExecutionMovementNotCashBalance"
    assert out["scope"]["run"]=="PAPER-AMENDMENT-REVIEW-A" and out["scope"]["account"]=="PAPER-RECON"
    cases={c["id"]:{x["cut"]:x for x in c["cuts"]} for c in out["cases"]}
    assert cases.keys()==EXPECTED.keys()
    for label,expect in EXPECTED.items():
        actual=cases[label]
        assert {k:v["status"] for k,v in actual.items()}==expect,(label,actual)
        for row in actual.values():
            if row["status"] in (A,U,L):
                assert row["comparableBookingAtCut"] is None and row["comparison"] is None
    for name,reason in BOOK_STEMS.items():
        assert {row["reason"] for row in cases[name].values()}=={reason}
        assert all(row["lastCompleteObservation"]["cursor"]==1 for row in cases[name].values())
    norm=cases["normal"]
    econ=[(10,0,0,0,0,16,"F2"),(20,1,1,1,1,-9987,"amend-a"),(25,2,2,2,0,17,"amend-b"),
          (30,3,2,2,0,17,"amend-b"),(40,4,4,3,-1,10021,"amend-c"),(45,5,4,3,-1,10021,"amend-c")]
    for cut,phys,applied,logical,units,gross,head in econ:
        e=norm[cut]["effective"]
        assert (e["physical"],e["last_applied_physical"],e["logical"],e["effective_net_units"],e["gross_execution_cents"],
                e["head"])==(phys,applied,logical,units,gross,head)
    assert norm[22]["comparableBookingAtCut"]["working"]==[]
    assert norm[37]["latestRetryAt"]=={"arrival":37,"capture":"next","firstWasAdmitted":True}
    assert norm[39]["comparableBookingAtCut"]["received"]==27
    assert norm[40]["lastCompleteObservation"]["capture"]=="next" and norm[45]["comparison"] is None
    sticky=cases["sticky-cents-units"]
    first=sticky[22]["firstSameFenceDiscrepancy"]
    assert first["reasons"]==["heldUnitsMismatch","grossExecutionMovementMismatch"]
    assert first["firstDifferences"]=={"bookedMinusEffectiveUnits":-1,"bookedMinusEffectiveGrossCents":10003,
                                      "unexpectedHistoricalWorkingOrders":[]}
    assert sticky[24]["firstSameFenceDiscrepancy"]==first==sticky[27]["firstSameFenceDiscrepancy"]
    assert sticky[24]["comparison"]=={"bookedMinusEffectiveUnits":0,"bookedMinusEffectiveGrossCents":0,
                                     "unexpectedHistoricalWorkingOrders":[]}
    assert sticky[24]["reason"]=="earlierSameFenceDiscrepancyRetained" and sticky[27]["comparison"] is None
    for name,(i,side,leaves) in (("unexpected-id",("X","buy",2)),("unexpected-same-id-wrong-side",("B","sell",2)),
                                ("unexpected-same-id-wrong-leaves",("B","sell",4))):
        selected=cases[name][22]
        assert selected["reason"]=="workingRosterMismatch"
        assert selected["comparison"]=={"bookedMinusEffectiveUnits":0,"bookedMinusEffectiveGrossCents":0,
                                       "unexpectedHistoricalWorkingOrders":[{"id":i,"side":side,"leaves":leaves}]}
    conflict=cases["identity-conflict"]
    assert conflict[23]["unresolvedEvidenceAt"]=={"captureIdentityConflict":23}
    assert conflict[23]["lastCompleteObservation"]==conflict[22]["lastCompleteObservation"]
    assert conflict[23]["lastCompleteObservation"]["working"]==[dict(id="B",side="buy",leaves=2)]
    assert not conflict[23]["latestRetryAt"]
    p=cases["price-only-and-receipt-expiry"]
    assert p[21]["effective"]["effective_net_units"]==p[10]["effective"]["effective_net_units"]==0
    assert p[21]["effective"]["gross_execution_cents"]==17 and p[10]["effective"]["gross_execution_cents"]==16
    assert p[33]["latestRetryAt"]=={"arrival":33,"capture":"price","firstWasAdmitted":True}
    assert p[33]["comparableBookingAtCut"]["received"]==21 and p[34]["reason"]=="receiptObservationStale"
    s=cases["price-only-and-source-expiry"]
    assert s[40]["comparison"]["bookedMinusEffectiveGrossCents"]==0 and s[41]["reason"]=="sourceObservationStale"
    for x in out["cases"]:
        b,s=x["historicalNativeTerminalOrders"]
        assert b==dict(orderId="B",side="buy",original=5,filled=3,canceled=2,outstanding=0,lifecycle="canceled",cancelPending=False)
        assert s==dict(orderId="S",side="sell",original=3,filled=3,canceled=0,outstanding=0,lifecycle="filled",cancelPending=False)
    return cases


def main():
    os.umask(0o077)
    base=Path(sys.argv[1])
    check_physical_receipts(base)
    config={k:(FIXTURES/(k+".json")) for k in ("opening","observation-clock","independent-book")}
    opened=[]
    def ronly(path, flags, *a, **kw):
        assert not flags & (os.O_CREAT|os.O_WRONLY|os.O_RDWR|os.O_TRUNC|os.O_APPEND)
        if flags & os.O_DIRECTORY == 0:
            opened.append(path)
        return oopen(path,flags,*a,**kw)

    cli=[sys.executable,"-I","-B",str(ROOT/"ops/paper_amendment_review.py")]
    required={
        "--opening":str(config["opening"]),"--clock":str(config["observation-clock"]),
        "--main-report":str(base/"main.stdout"),"--price-report":str(base/"price.stdout"),
        "--book":str(config["independent-book"]),"--book-pin":BOOK,
    }
    real_env={k:os.environ[k] for k in ["PATH","LANG","HOME","TZ"]}
    def rawcall(params):
        return subprocess.run([*cli,*params],stdin=subprocess.DEVNULL,capture_output=True,timeout=6,env=real_env)

    def flags(values):
        return [element for pair in values.items() for element in pair]

    def invoke(params=(), **replace):
        assert replace.keys()<=required.keys()
        return rawcall([*flags(required | replace),*params])

    args=[]
    actual=invoke(args)
    assert actual.returncode==0 and not actual.stderr and actual.stdout.endswith(b"\n")
    j=json.loads(actual.stdout)
    cases=literal_assertions(j)
    one=invoke([*args,"--case","sticky-cents-units","--cut","24","--text"])
    assert one.returncode==0 and not one.stderr and b"gross execution movement is not a cash balance" in one.stdout.lower()
    assert b"Booked" not in one.stderr and b"0 units, +17" not in one.stdout and b"+10003 fictional cents" in one.stdout
    assert b"earlierSameFenceDiscrepancyRetained" in one.stdout and b"cut 22" in one.stdout

    oopen=os.open
    def no_child(*_a,**_kw):
        raise AssertionError("Review attempted child process.")
    reports={p:(base/(p+".stdout")).read_bytes() for p in ("main","price")}
    book=config["independent-book"].read_bytes()
    write=wire(json.loads(book));assert write==book
    o_raw=config["opening"].read_bytes()
    c_raw=config["observation-clock"].read_bytes()
    sel=lambda b,p,case,cut:r.review(o_raw,c_raw,b,p,reports,case,cut)
    with patch("os.open",side_effect=ronly),patch("subprocess.Popen",side_effect=no_child):
        assert r.capture(str(base/"main.stdout"),65536)==reports["main"]
        assert len(opened)==1
        assert json.loads(wire(sel(book,BOOK,"sticky-cents-units",24)))["cases"][0]["cuts"][0]==cases["sticky-cents-units"][24]
        # Selection cannot retrospectively forget the disagreement at cut 22.
        assert json.loads(wire(sel(book,BOOK,"sticky-cents-units",27)))["cases"][0]["cuts"][0]==cases["sticky-cents-units"][27]
        coedited=json.loads(book)
        coedited["cases"]=[deepcopy(c) for c in coedited["cases"] if c["id"]=="normal"]
        coedited["cases"][0]["rows"]=coedited["cases"][0]["rows"][:2]
        early=wire(coedited)
        # Removing the not-yet-available tail from the book cannot change a prior cut,
        # even while the full authentic native correction/bust history remains loaded.
        assert sel(early,sha(early),"normal",22)["cases"]==sel(book,BOOK,"normal",22)["cases"]

    refused=0
    with TemporaryDirectory(prefix="paper-amendment-",dir=sys.argv[2]) as tmp:
        work=Path(tmp)
        path=work/"book.json"
        def bad(content,pin=None,override=None):
            nonlocal refused
            path.write_bytes(content)
            direct={"--book":str(path),"--book-pin":sha(content) if pin is None else pin}
            p=invoke(**(direct | (override or {})))
            assert p.returncode==1 and not p.stdout and p.stderr==b"Refused: the local synthetic evidence or selected review cut could not be verified.\n"
            refused+=1
        p=invoke([*args,"--case","unknown"])
        assert p.returncode==1 and not p.stdout
        p=invoke([*args,"--case","normal","--cut","09"])
        assert p.returncode==2 and not p.stdout
        p=invoke([*args,"--case","normal","--cut","65"])
        assert p.returncode==1 and not p.stdout
        bad(book, MAIN)
        bad(book[:-1])
        bad(book.replace(b'{"cases":',b'{"schemaVersion":1,"cases":',1))
        bad(book.replace(b'"bookedHeld":1',b'"bookedHeld":true',1))
        bad(book.replace(b'"bookedHeld":1',b'"bookedHeld":1.0',1))
        bad(book.replace(b'"bookedHeld":1',b'"bookedHeld":-1',1))
        bad(book.replace(b'"bookedGrossCents":16',b'"bookedGrossCents":1e1',1))
        bad(book.replace(b'"bookedGrossCents":16',b'"bookedGrossCents":100000000000000',1))
        bad(book.replace(b'"openingSha256":',b'"x":0,"openingSha256":',1))
        bad(book.replace(b'"cases":[',b'"cases":[[[[[[[[[[[',1))
        bad(book.replace(b'"case',b'"\\u0063ase',1))
        bad(book.replace(b'"PAPER-AMENDMENT-REVIEW-A"',b'"/tmp/foo"',1))
        update=json.loads(book)
        update["openingSha256"]="0"*64
        bad(wire(update))
        repl=json.loads(book)
        repl["cases"][0]["cuts"]=[10,10]
        bad(wire(repl))
        repl=json.loads(book)
        repl["cases"][0]["rows"][3]["arrival"]=27
        bad(wire(repl))
        repl=json.loads(book)
        repl["cases"][0]["rows"][1]["observation"]["working"]=[dict(id="B",side="buy",leaves=2),dict(id="B",side="sell",leaves=2)]
        bad(wire(repl))
        # The native profile, not a caller-retained digest, fixes which physical
        # report must be used. Neither fresh rehashes nor the no-report collision
        # fixture can look like a valid replacement.
        bad(book,override={"--main-report":str(base/"price.stdout")})
        bad(book,override={"--price-report":str(base/"collision.stdout")})
        bad(book,override={"--main-report":str(base/"original.stdout")})
        forged=work/"changed-report"
        forged.write_bytes(reports["main"].replace(b'"priceCents":10004',b'"priceCents":10006',1))
        bad(book,override={"--main-report":str(forged)})
        bad(book,override={"--clock":str(config["opening"])})
        # Bounded no-follow and absence of hidden path normalization.
        link=work/"link"
        link.symlink_to(config["independent-book"])
        hard=work/"hard";os.link(path,hard)
        pipe=work/"pipe";os.mkfifo(pipe,0o600)
        matching_dir=work/"directory";matching_dir.mkdir()
        for target in (link,hard,pipe,matching_dir,str(work)+"/../"+work.name+"/book.json"):
            p=invoke(**{"--book":str(target)})
            assert p.returncode==1 and not p.stdout
            refused+=1
    duplicate=0
    positive = rawcall([*flags({k:v for k,v in required.items() if k!="--book-pin"}), "--book-pin="+BOOK])
    assert positive.returncode==0 and positive.stdout==actual.stdout and not positive.stderr

    def refuse_repeat(opt, arguments):
        nonlocal duplicate
        p=rawcall(arguments)
        assert p.returncode==2 and not p.stdout and ("Option cannot be repeated: "+opt).encode("ascii") in p.stderr
        assert b"Refused: the local synthetic evidence" not in p.stderr
        duplicate+=1

    for opt,val in (required | {"--case":"normal","--cut":"22"}).items():
        others=flags({k:v for k,v in required.items() if k!=opt})
        # Known nonmatching pin, as in the independent reproduced issue. Other
        # evidence flags use unopenable paths, proving argument admission
        # refuses even when the first or the second value would cause IO errors.
        wrong="0"*64 if opt=="--book-pin" else "24" if opt=="--cut" else "/not-read-by-argparse"
        for tail in ([opt,wrong,opt+"="+val],[opt+"="+val,opt,wrong]):
            refuse_repeat(opt,[*others,*tail])
    refuse_repeat("--text",[*flags(required),"--text","--text"])
    # A spelling that might otherwise be an argparse abbreviation is not an alias.
    p=rawcall([*flags({k:v for k,v in required.items() if k!="--book-pin"}),"--book-p",BOOK])
    assert p.returncode==2 and not p.stdout
    assert sha((base/"original.stdout").read_bytes())==ORIGIN
    print(f"Actual native original/main/price/collision captured. Reviewed {sum(map(len,EXPECTED.values()))} cuts / {len(EXPECTED)} independent synthetic cases; {refused} strict CLI refusals.")
    print(f"{duplicate} duplicate-option admissions refused before evidence reads; abbreviations disabled.")
    print("Selected historical booking review only. No cash balance, readiness, order state mutation, or actuation.")


if __name__=="__main__":
    main()
