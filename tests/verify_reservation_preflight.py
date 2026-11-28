"""Exercise typed continuity-to-allocator join while preserving the old CLI bytes."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_barrier_labels import cmd
from verify_strategy_exit_audit import check, good
from verify_account_continuity import MODE as CONTINUITY, FIXTURE as LEGACY_CONTINUITY, PIN as CONTINUITY_PIN
from verify_account_reservation import MODE as ALLOCATOR, FIXTURE as LEGACY_ALLOCATOR, PIN as ALLOCATOR_PIN

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/"fixtures/synthetic-preflight-continuity-v1.json"
SIDECAR=ROOT/"fixtures/synthetic-preflight-sidecar-v1.json"
MODE="synthetic-reservation-preflight"
PIN="e0f57f8d6b4e98a3d8b4af8092047723cfdad0cfd47946be6a0f02e439546586"


def digest(raw):
    return sha256(raw).hexdigest()


def verify(dll,evidence):
    src_raw,side_raw=SOURCE.read_bytes(),SIDECAR.read_bytes()
    source,side=json.loads(src_raw),json.loads(side_raw)
    def cli(id,src=SOURCE,proof=SIDECAR,zone="UTC"):
        return cmd(dll,[MODE,src,id,proof],zone)
    ref=cli("matched"); report=good(ref)
    expected = {
        "matched":"counterfactualFixtureCohortsEvaluated", "reordered":"counterfactualFixtureCohortsEvaluated",
        "late-idle":"continuityLockedAtFinalCut", "locked-gap":"continuityLockedAtFinalCut",
        "active-id-conflict":"activeOrderIdentityMismatch","active-leaves-swapped":"activeOrderIdentityMismatch",
        "active-side-conflict":"activeOrderIdentityMismatch","proof-history-missing":"historicalOrderIdentityMissing",
        "proof-fork":"replacementLineageMismatch","proof-lineage":"replacementLineageMismatch",
        "proof-owner":"unknownOrderOwner","proof-quantity":"orderQuantityOrStateMismatch",
        "wrong-source":"sidecarIdentityMismatch","wrong-scope":"sidecarIdentityMismatch",
        "recovered-known-zero":"counterfactualFixtureCohortsEvaluated",
    }
    rows={}
    for name,expect in expected.items():
        r=good(cli(name)); rows[name]=r
        check(r["caseId"]==name and r["continuitySha256"]==digest(src_raw) and r["sidecarSha256"]==digest(side_raw)
              and r["verdict"]==expect and r["syntheticOnly"] and
              not any(r[k] for k in ("actualAuthorityVerified","ordersGenerated","newEntriesAllowed","reservationsReleased"))
              and (r["allocation"] is not None)==(expect=="counterfactualFixtureCohortsEvaluated"),(name,r))
    check(report==rows["matched"] and digest(ref.stdout)==PIN and cli("matched",zone="America/New_York").stdout==ref.stdout,
          "canonical receipt or local time")
    original=good(cmd(dll,[ALLOCATOR,LEGACY_ALLOCATOR]))
    a=report["allocation"]
    for f in ("caps","preExistingBreaches","opening","cohorts","terminal"):
        check(a[f]==original[f] and a[f]==rows["reordered"]["allocation"][f],"not exactly the old allocator")
    check(report["current"]["cursor"]==report["streamHighWater"]==15 and report["current"]["heldUnits"]==7 and
          [(x["id"],x["side"],x["leaves"]) for x in report["current"]["workingOrders"]]==
          [("buy-v1","buy",3),("buy-v2","buy",2),("reduce","sell",4)] and
          [x["newlyReservedBuyUnits"] for x in a["cohorts"]]==[0,1,2,0,0] and
          a["terminal"]["projectedLongUnits"]==15 and a["terminal"]["grossLeavesUnits"]==12,"final or cap checks")
    for name,cursor in [("locked-gap",11),("late-idle",15)]:
        r=rows[name]
        check(r["current"] is None and r["lastKnown"]["cursor"]==cursor and r["lastKnownIsHistorical"] and r["recoveryLock"]
              and r["allocation"] is None,"reused stale state or selected earlier frame")
    check(rows["recovered-known-zero"]["current"]["heldUnits"]==0 and
          rows["recovered-known-zero"]["current"]["workingOrders"]==[] and
          rows["recovered-known-zero"]["allocation"]["opening"]["heldUnits"]==0 and
          rows["recovered-known-zero"]["allocation"]["opening"]["grossLeavesUnits"]==0,"treated verified empty as unknown")
    # Verify that omitting a real observed order triggers semantic failure despite unchanged final active set.
    check(rows["proof-history-missing"]["current"]==rows["matched"]["current"] and
          rows["proof-history-missing"]["allocation"] is None,"buffered historical ID wasn't checked")
    if evidence:
        with (evidence/"reservation-preflight.json").open("xb") as out:out.write(ref.stdout)

    with TemporaryDirectory() as d:
        work=Path(d);edited_source=work/"stream.json";edited_sidecar=work/"sidecar.json"
        def dump(o):return json.dumps(o,separators=(",",":")).encode()
        def bad(p,marker):
            check(p.returncode==1 and not p.stdout and marker in p.stderr,p.stderr)
        bad(cli("invented-case"),b"No fixed preflight proof")
        side_modified=deepcopy(side)
        side_modified["cases"][0]["orderVersions"].pop()
        edited_sidecar.write_bytes(dump(side_modified))
        bad(cli("matched",proof=edited_sidecar),b"independently pinned complete")
        side_modified=deepcopy(side);side_modified["cases"][0]["snapshot"]=dict(reconciled=True)
        edited_sidecar.write_bytes(dump(side_modified))
        bad(cli("matched",proof=edited_sidecar),b"independently pinned complete")
        src_mutated=deepcopy(source)
        src_mutated["cases"][2]["steps"].pop()
        edited_source.write_bytes(dump(src_mutated))
        side_modified=deepcopy(side);side_modified["continuitySha256"]=digest(edited_source.read_bytes())
        edited_sidecar.write_bytes(dump(side_modified))
        bad(cli("late-idle",edited_source,edited_sidecar),b"exact frozen account continuity")
        edited_source.write_bytes(src_raw+b" ")
        bad(cli("matched",edited_source),b"exact frozen account continuity")
        edited_sidecar.write_bytes(side_raw+b" ")
        bad(cli("matched",proof=edited_sidecar),b"independently pinned complete")
        edited_source.write_bytes(src_raw);edited_sidecar.write_bytes(side_raw)
        check(cli("matched",edited_source,edited_sidecar).stdout==ref.stdout,"paths are evidence")
        # The legacy allocator and account continuity producer still have their original wire digests.
        for mode,fixture,pin in [(CONTINUITY,LEGACY_CONTINUITY,CONTINUITY_PIN),(ALLOCATOR,LEGACY_ALLOCATOR,ALLOCATOR_PIN)]:
            p=cmd(dll,[mode,fixture]);good(p)
            check(digest(p.stdout)==pin,"legacy CLI wire changed")
        p=cmd(dll,[MODE]); check(p.returncode==2 and not p.stdout and b"Usage: Egm.Replay synthetic-reservation-preflight" in p.stderr,"usage")
        legacy=work/MODE;legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes());opts=["--max-quote-age-ms","250"]
        p=cmd(dll,[MODE,*opts],cwd=work);q=cmd(dll,[legacy,*opts])
        check(p.returncode==q.returncode==0 and p.stdout==q.stdout and b'"line":1' in p.stdout,"legacy quote filename intercepted")
    print(f"PASS: genuine frozen continuity→allocator handshake, complete version proof, prior wire bytes; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
