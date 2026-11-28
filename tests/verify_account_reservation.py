"""Check actual synthetic account admission and retained reservations; never run an account adapter."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_strategy_exit_audit import check, good, run

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT/"fixtures/synthetic-account-reservation-v1.json"
MODE = "account-reservation-rehearsal"
PIN = "2faec12ceca998f99b3c7023e81b04e6a8acec5e375f804ad072a3e5c57677b7"
LIMITS = ["projectedLongUnits", "grossLeavesUnits"]


def totals(h, b, s, r=0):
    return dict(heldUnits=h, buyLeavesUnits=b, sellLeavesUnits=s, newReservedBuyUnits=r,
                projectedLongUnits=h+b+r, grossLeavesUnits=b+s+r)


def reference(exposure, cohorts):
    # Verify all admission mechanics independently on an already reconciled, possibly over-cap opening.
    r = 0
    h, b, s = exposure["heldUnits"],exposure["buyLeavesUnits"],exposure["sellLeavesUnits"]
    for group in cohorts:
        check(group["before"] == totals(h,b,s,r), "lost prior reserved units")
        consumed = group["newlyReservedBuyUnits"]
        check(consumed == (sum(p["units"] for p in group["proposals"]) if group["decision"] == "reserved" else 0),
              "partial/reservation by an ineligible group")
        r += consumed
        check(group["after"] == totals(h,b,s,r), "after-state was changed by a failed group or netted")
    return totals(h,b,s,r)


def verify(dll, evidence):
    result = run(dll, MODE, FIXTURE)
    base = good(result)
    check(sha256(result.stdout).hexdigest() == PIN and
          result.stdout == run(dll, MODE, FIXTURE, "America/New_York").stdout, "wrong frozen bytes")
    check(base["fixtureSha256"] == sha256(FIXTURE.read_bytes()).hexdigest() and base["syntheticOnly"] is True
          and base["status"] == "reconciledFixture" and base["unknownReason"] is None and
          base["policy"] == "long-only-unit-reservations-v1", "invalid identity")
    opening, groups = base["opening"], base["cohorts"]
    check(opening == totals(7,5,4) and base["terminal"] == reference(opening,groups) == totals(7,5,4,3),
          "lost/signed working/replace leaves or attributed holdings twice")
    check([g["decision"] for g in groups] ==
          ["conflictNoEntry","reserved","reserved","limitBlocked","shortUnsupported"] and
          [g["newlyReservedBuyUnits"] for g in groups]==[0,1,2,0,0] and groups[3]["blockingCaps"]==LIMITS,
          "group, carry or equality/one-over error")
    check([p["id"] for p in groups[0]["proposals"]] == ["proposal-a","proposal-b","proposal-c"] and
          {p["bias"] for p in groups[0]["proposals"]} == {"long","short"}, "opposing rows omitted or elected a winner")
    if evidence:
        (evidence/"account-reservation.json").write_bytes(result.stdout)

    fixture = json.loads(FIXTURE.read_bytes())
    with TemporaryDirectory() as name:
        work = Path(name)
        path = work/"case.json"
        def invoke(b):
            raw = json.dumps(b).encode() if isinstance(b,dict) else b
            path.write_bytes(raw)
            return run(dll, MODE, path)

        def case(change):
            b = deepcopy(fixture)
            change(b)
            return good(invoke(b))

        def unknown(change, reason):
            r = case(change)
            check(r["status"] == "accountStateUnknown" and r["opening"] is None and r["terminal"] is None and
                  r["unknownReason"] == reason and all(g["before"] is None and g["after"] is None and
                  g["newlyReservedBuyUnits"] == 0 and g["decision"]=="accountStateUnknown" for g in r["cohorts"]),
                  (reason,r))
        def malformed(contents):
            r = invoke(contents)
            check(r.returncode==1 and not r.stdout and b"Account reservation rehearsal failed" in r.stderr,
                  (r.returncode,r.stderr))

        # Arrival order at the same tick cannot choose a winner (fixture digest alone changes).
        perm = case(lambda b:b["proposals"].__setitem__(slice(0,3), b["proposals"][2::-1]))
        check(perm["fixtureSha256"]!=base["fixtureSha256"] and perm["cohorts"]==groups, "opposition depends on row order")
        # Moving the short to a different ordered tick changes simultaneity and reservation history.
        def ordered(b):
            rows=b["proposals"]
            a=rows.pop(1); a["decisionTick"]=15; rows.insert(2,a)
        order = case(ordered)
        check(order["cohorts"][0]["decision"]=="reserved" and order["cohorts"][0]["newlyReservedBuyUnits"]==3 and
              order["cohorts"][2]["decision"]=="limitBlocked", "cross-tick rows netted or prior reservations lost")
        # Cohort is all or none even if its smaller proposal would fit individually.
        def atomic(b):
            rows=b["proposals"]; rows[3]["units"]=1;rows[4].update(decisionTick=20,units=3)
        r = case(atomic)
        check(r["cohorts"][1]["after"]==opening and r["cohorts"][1]["decision"]=="limitBlocked" and
              r["cohorts"][2]["after"]==totals(7,5,4,1), "partial cohort admit")
        for field,cap in [("maxProjectedLongUnits",15),("maxGrossLeavesUnits",12)]:
            cap_key = next(k for k in fixture["caps"] if k!=field)
            r=case(lambda b:b["caps"].update({field:cap,cap_key:100}))
            check(len(r["cohorts"][3]["blockingCaps"])==1 and
                  r["cohorts"][3]["blockingCaps"][0] == field[3].lower()+field[4:], "limit independent")

        def existing(b):
            b["caps"].update(maxProjectedLongUnits=11,maxGrossLeavesUnits=8)
        r = case(existing)
        check(r["status"]=="existingCapBreach" and r["opening"]==r["terminal"]==opening and
              r["preExistingBreaches"]==LIMITS and all(c["decision"]=="existingCapBreach" and
              c["blockingCaps"]==LIMITS for c in r["cohorts"]), "clamped breach or admitted new risk")

        def old(b):
            return b["snapshot"]["orderVersions"][0]
        pending=case(lambda b:old(b).update(state="replacePending"))
        check(pending["opening"]==opening,"a pending replace released leaves")
        canceled=case(lambda b:old(b).update(state="canceled",canceled=3,leaves=0))
        check(canceled["opening"]==totals(7,2,4) and canceled["cohorts"][3]["decision"]=="reserved",
              "definitive cancel did not release exactly remaining 3")
        def completed(b):
            old(b).update(state="filled",filled=5,leaves=0)
            b["snapshot"]["heldUnits"]=10
            b["snapshot"]["attribution"][0]["units"]=7
        filled = case(completed)
        check(filled["opening"]==totals(10,2,4) and filled["opening"]["projectedLongUnits"]==
              opening["projectedLongUnits"] and filled["opening"]["grossLeavesUnits"]==6, "fills counted twice")
        def no_pending(b):
            b["snapshot"].update(heldUnits=0,attribution=[],orderVersions=[])
        empt = case(no_pending)
        check(empt["opening"]==totals(0,0,0) and empt["cohorts"][1]["decision"]=="reserved", "known zero treated as unknown")
        unknown(lambda b:b.update(snapshot=None), "missingOrUnreconciledSnapshot")
        unknown(lambda b:b["snapshot"].update(reconciled=False), "missingOrUnreconciledSnapshot")
        unknown(lambda b:b["snapshot"].update(orderVersions=None), "missingOrUnreconciledSnapshot")
        unknown(lambda b:b["snapshot"]["attribution"].pop(), "attributionMismatch")
        unknown(lambda b:b["snapshot"]["attribution"][2].update(owner="beta"), "attributionMismatch")
        unknown(lambda b:old(b).update(owner="unattributed"), "unknownOrderOwner")
        unknown(lambda b:old(b).update(id="buy-v2"), "duplicateOrderVersion")
        unknown(lambda b:old(b).update(replaces="buy-v2"), "replacementLineageMismatch")
        def cycle(b):
            old(b).update(replaces="buy-v2")
            b["snapshot"]["orderVersions"][1]["state"]="replacePending"
        unknown(cycle,"replacementLineageMismatch")
        unknown(lambda b:b["snapshot"]["orderVersions"][1].update(owner="beta"), "replacementLineageMismatch")
        unknown(lambda b:b["snapshot"]["orderVersions"][1].update(replaces="missing"), "replacementLineageMismatch")
        unknown(lambda b:old(b).update(filled=2_147_483_647,leaves=2_147_483_647), "orderQuantityOrStateMismatch")
        unknown(lambda b:old(b).update(state="canceled"), "orderQuantityOrStateMismatch")
        # Over-encumbered sells under multiple versions of a single sell, despite each being individually covered.
        def oversold(b):
            rs=b["snapshot"]["orderVersions"]; rs[2]["state"]="replacePending"
            rs.append(dict(rs[2],id="sell-new",state="open",replaces="reduce"))
        unknown(oversold, "sellLeavesExceedHeld")
        def wide(b):
            b["caps"].update(maxProjectedLongUnits=9_000_000_000,maxGrossLeavesUnits=9_000_000_000)
            s=b["snapshot"]; s["heldUnits"]=2_147_483_647
            s["attribution"][0]["units"]=2_147_483_644
            old(b).update(requested=2_147_483_647,filled=0,leaves=2_147_483_647)
            s["orderVersions"][1].update(requested=2_147_483_647,leaves=2_147_483_647)
            s["orderVersions"][2].update(requested=2_147_483_647,leaves=2_147_483_647)
            b["proposals"][3]["units"]=2_147_483_647
        w=case(wide)
        check(w["opening"]==totals(2_147_483_647,4_294_967_294,2_147_483_647) and
              w["cohorts"][1]["after"]["grossLeavesUnits"]==8_589_934_588,"narrow sum overflow")
        def unknown_leg(b):
            old(b).update(state="submitUnknown",filled=0,leaves=5)
            b["snapshot"]["orderVersions"][1]["replaces"]=None
        check(case(unknown_leg)["opening"]==totals(7,7,4),"uncertain accepted buy does not reserve executable leaves")

        bad=deepcopy(fixture);bad["proposals"][-1]["id"]=bad["proposals"][0]["id"];malformed(bad)
        bad=deepcopy(fixture);bad["proposals"][-1]["decisionTick"]=0;malformed(bad)
        bad=deepcopy(fixture);bad["proposals"][-1]["units"]=2_147_483_648;malformed(bad)
        bad=deepcopy(fixture);bad["snapshot"]["heldUnits"]=-1;malformed(bad)
        bad=deepcopy(fixture);bad["instrument"]="REAL";malformed(bad)
        bad=deepcopy(fixture);bad["snapshot"].pop("orderVersions");malformed(bad)
        raw=FIXTURE.read_bytes()
        malformed(raw.replace(b'"schemaVersion": 1',b'"schemaVersion": 1,"schemaVersion": 1'))
        malformed(raw.replace(b'"bias":"short","units":1',b'"bias":"short","units":1,"auth":true'))
        check(good(invoke(raw.ljust(65536,b" ")))["opening"]==opening,"exact file cap rejected")
        malformed(raw.ljust(65537,b" "))
        for count in (128,129):
            b=deepcopy(fixture);b["proposals"]=[dict(id=f"p{i}",strategy="x",decisionTick=0,bias="long",units=1)
                                               for i in range(count)]
            if count==128:
                check(len(good(invoke(b))["cohorts"][0]["proposals"])==128,"exact proposal cap rejected")
            else: malformed(b)
        r=subprocess.run(["dotnet",dll,MODE],capture_output=True,timeout=10)
        check(r.returncode==2 and not r.stdout and b"Usage: Egm.Replay account-reservation" in r.stderr,"wrong usage routing")
        legacy=work/MODE
        legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes())
        args=["--max-quote-age-ms","250"]
        legacy_bytes=subprocess.check_output(["dotnet",dll,MODE,*args],cwd=work,timeout=10)
        check(legacy_bytes==subprocess.check_output(["dotnet",dll,legacy,*args],timeout=10),"new mode shadowed legacy file")
    print(f"PASS: synthetic account reservation, coherent gross commitments, atomic opposed cohorts, known vs unknown; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
