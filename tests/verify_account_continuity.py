"""Test fixture-only account overlap recovery; no model, adapter, account or risk permission."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_barrier_labels import cmd
from verify_strategy_exit_audit import check, good

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/"fixtures/synthetic-account-continuity-v1.json"
MODE="synthetic-account-continuity"
PIN="16328afc34c1dcd8d5b6abd0a0eeff56460f235d3acfa57dc9fc010f9807f7c3"


def signature(frame):
    a=frame["lastKnown"]
    values=a["state"]
    return (a["cursor"],values["heldUnits"],[(o["id"],o["side"],o["leaves"]) for o in values["workingOrders"]])


def verify(dll,evidence):
    raw=FIXTURE.read_bytes(); src=json.loads(raw)
    p=cmd(dll,[MODE,FIXTURE]); report=good(p)
    check(sha256(p.stdout).hexdigest()==PIN and cmd(dll,[MODE,FIXTURE],"America/New_York").stdout==p.stdout,"frozen report")
    check(report["syntheticOnly"] and report["fixtureSha256"]==sha256(raw).hexdigest() and
          report["sourceAgeLimitTicks"]==20 and report["localAgeLimitTicks"]==12 and
          not any(report[k] for k in ("actualAuthorityVerified","newEntriesAllowed","transfersAllowed","reservationsReleased")),
          "invented authority")
    cases={c["id"]:c["history"] for c in report["cases"]}
    endings={
      "restores-final-only":"fixtureContinuityRestored", "missing-received-tail-middle":"missingBufferedCursor",
      "stale-zero":"staleSnapshot", "incomplete-cursor":"contestedStreamEvidence", "wrong-overlap":"conflictingSnapshotAtObservedCursor",
      "same-sum-not-identity":"conflictingSnapshotAtObservedCursor","same-set-order-invariant":"fixtureContinuityRestored",
      "contested-before-overlap":"contestedStreamEvidence","idle-and-retry":"inspectionRecoveryLocked",
      "quote-epoch-cannot-reset":"contestedStreamEvidence","valid-later-no-laundering":"fixtureContinuityRestored",
      "lone-overlap-insufficient":"missingPostOverlapEvidence","snapshot-needs-distinct-id":"snapshotSharesStreamCapture",
      "fresh-bounded-zero":"fixtureContinuityRestored",
    }
    check({k:v[-1]["result"] for k,v in cases.items()}==endings,"frozen expected gates")
    for rows in cases.values():
        for step in rows:
            check(step["lastKnownIsHistorical"]==step["recoveryLock"] and
                  step["current"]==(None if step["recoveryLock"] else step["lastKnown"]),"stale treated as current")
            check(signature(step)[0]!=13,"temporary overlap published")
    r=cases["restores-final-only"]
    check([signature(x) for x in r]==[(10,2,[("work-a","buy",1)])]+[(11,3,[("work-a","buy",1)])]*4+[(15,1,[])]
          and all(x["current"] is None for x in r[2:5]) and r[-1]["current"]["cursor"]==15,"zero overlap released retained exposure")
    check(cases["missing-received-tail-middle"][-1]["observedStreamHighWater"]==16 and
          cases["missing-received-tail-middle"][-1]["current"] is None and
          cases["contested-before-overlap"][-1]["contestedCursors"]==[14],"hidden stream high-water or disputed cursor")
    check(cases["idle-and-retry"][-1]["lastKnown"]["originalReceivedTick"]==101 and
          all(x["current"] is None for x in cases["idle-and-retry"][2:]),"an exact or new-id retry refreshed stale exposure")
    recovery=cases["valid-later-no-laundering"]
    check(recovery[-2]["result"]=="snapshotRetryNoRefresh" and recovery[-2]["current"] is None and
          recovery[-1]["current"]["cursor"]==15,"wrong retry behavior after repair")
    check(signature(cases["fresh-bounded-zero"][-1])==(15,0,[]) and
          not cases["fresh-bounded-zero"][-1]["lastKnownIsHistorical"],"known empty collapsed to missing")
    if evidence:
        with (evidence/"account-continuity.json").open("xb") as out:out.write(p.stdout)

    with TemporaryDirectory() as d:
        work=Path(d);path=work/"input.json"
        def run(m):
            path.write_bytes(m if isinstance(m,bytes) else json.dumps(m).encode())
            return cmd(dll,[MODE,path])
        def one(name,change):
            c=deepcopy(next(r for r in src["cases"] if r["id"]==name))
            change(c);return dict(src,cases=[c])
        def variant(name,change): return good(run(one(name,change)))["cases"][0]["history"]
        def bad(name,change,marker=b"Synthetic account continuity failed"):
            p=run(one(name,change))
            check(p.returncode==1 and not p.stdout and marker in p.stderr,p.stderr)
        def source_expiry(c):
            c["baseline"]["receivedTick"]=99
            c["steps"]=[dict(kind="inspect",atTick=t,observation=None) for t in [110,111]]
        b=variant("idle-and-retry",source_expiry)
        check(b[1]["current"] is not None and b[2]["current"] is None,"strict exact source age boundary")
        def local_expiry(c):
            c["steps"]=[dict(kind="inspect",atTick=t,observation=None) for t in [104,105]]
        b=variant("idle-and-retry",local_expiry)
        check(b[1]["current"] is not None and b[2]["current"] is None,"strict exact local age boundary")
        def receipt_only_stale(c):
            c["steps"][1]["observation"]["sourceTick"]=100
            snap=c["steps"][-1];snap["observation"].update(sourceTick=100,receivedTick=100)
            snap["atTick"]=113
        b=variant("restores-final-only",receipt_only_stale)
        check(b[-1]["result"]=="staleSnapshot" and b[-1]["observedStreamHighWater"]==15,"snapshot age conflated")
        def stale_tail(c):
            q=c["steps"]
            a,b_,z=q[1:4]
            a["observation"].update(sourceTick=101,receivedTick=108);a["atTick"]=108
            b_["observation"].update(sourceTick=102,receivedTick=109);b_["atTick"]=109
            z["observation"].update(sourceTick=103,receivedTick=104);z["atTick"]=104
            q[1:4]=[z,a,b_]
            q[-1]["observation"].update(sourceTick=101,receivedTick=110);q[-1]["atTick"]=117
        z=variant("restores-final-only",stale_tail)
        check(z[-1]["result"]=="staleBufferedCursor" and signature(z[-1])[0]==11,"re-issued old tail as fresh")
        def hide_already_received(c):
            r=deepcopy(c["steps"][-2])
            r.update(atTick=110)
            r["observation"].update(cursor=16,captureId="late-16",receivedTick=109)
            c["steps"].append(r)
        bad("restores-final-only",hide_already_received,b"at its receipt before an evaluation cut")
        def tied_cut(c):
            r=deepcopy(c["steps"][-2])
            r.update(atTick=109)
            r["observation"].update(cursor=16,captureId="same-tick-16",receivedTick=109)
            c["steps"].append(r)
        bad("restores-final-only",tied_cut,b"at its receipt before an evaluation cut")
        def poisoned_source(c):
            c["steps"][2]["observation"]["sourceTick"]=102
            tail=deepcopy(c["steps"][-2])
            tail["observation"].update(cursor=16,captureId="caught-16",sourceTick=109,receivedTick=110);tail["atTick"]=110
            c["steps"].insert(-1,tail)
            c["steps"][-1]["observation"].update(cursor=15,sourceTick=107,receivedTick=111,state=dict(heldUnits=1,workingOrders=[]))
            c["steps"][-1]["atTick"]=111
        x=variant("restores-final-only",poisoned_source)
        check(x[-1]["result"]=="contestedStreamEvidence" and x[-1]["contestedCursors"]==[14] and
              x[-1]["observedStreamHighWater"]==16,"later overlap laundered observed clock regression")
        def contradict_capture(c):
            r=deepcopy(c["steps"][0]);r["observation"].update(receivedTick=102,state=None);r["atTick"]=102
            c["steps"].insert(1,r)
        x=variant("restores-final-only",contradict_capture)
        check(x[2]["result"]=="changedStreamCapture" and x[-1]["contestedCursors"]==[11] and x[-1]["current"] is None,
              "same capture refreshed or rewrote normalized state")
        def update_snapshot(c,**f): c["steps"][-1]["observation"].update(f)
        for patch,expect in [({"account":"FOREIGN"},"foreignSnapshotScope"),({"instrument":"OTHER"},"foreignSnapshotScope"),
                             ({"epoch":"Next"},"foreignSnapshotScope"),({"cursor":12},"missingSnapshotOverlap"),
                             ({"state":dict(heldUnits=0,workingOrders=None)},"incompleteSnapshot")]:
            x=variant("restores-final-only",lambda c:update_snapshot(c,**patch))
            check(x[-1]["result"]==expect and x[-1]["current"] is None and signature(x[-1])[0]==11,"snapshot passed on mismatched scope")
        def current_snapshot(c,conflict):
            witness=deepcopy(c["steps"][0]["observation"])
            witness.update(captureId="separate-current",receivedTick=102)
            if conflict: witness["state"]=dict(heldUnits=0,workingOrders=[])
            c["steps"].insert(1,dict(kind="snapshot",atTick=102,observation=witness))
        x=variant("restores-final-only",lambda c:current_snapshot(c,True))
        check(x[2]["result"]=="conflictingSnapshotAtCurrentCursor" and x[2]["current"] is None and
              signature(x[2])==(11,3,[("work-a","buy",1)]) and x[-1]["current"] is None and
              x[-1]["contestedCursors"]==[11],"fresh conflicting snapshot did not lock current or was laundered")
        x=variant("restores-final-only",lambda c:current_snapshot(c,False))
        check(x[2]["result"]=="alreadyFixtureContinuous" and x[2]["current"]["originalReceivedTick"]==101 and
              not x[2]["recoveryLock"] and x[-1]["result"]=="fixtureContinuityRestored","equivalent snapshot refreshed state")
        def conflict_inverts_zero(c):
            current_snapshot(c,False)
            c["steps"][0]["observation"]["state"]=dict(heldUnits=0,workingOrders=[])
        x=variant("restores-final-only",conflict_inverts_zero)
        check(x[2]["result"]=="conflictingSnapshotAtCurrentCursor" and x[2]["current"] is None and
              signature(x[2])==(11,0,[]) and x[-1]["current"] is None and x[-1]["contestedCursors"]==[11],
              "a contested known zero remained current or later overlapped away the conflict")
        def reuse_denied(c,reason):
            good_obs=deepcopy(c["steps"][-1]["observation"])
            denied=deepcopy(good_obs)
            if reason=="foreignSnapshotScope":denied["account"]="OTHER"
            else:denied["state"]=None
            c["steps"][-1]["observation"]=denied
            c["steps"].append(dict(kind="snapshot",atTick=110,observation=deepcopy(denied)))
            good_obs["receivedTick"]=111
            c["steps"].append(dict(kind="snapshot",atTick=111,observation=good_obs))
            c["steps"].append(dict(kind="snapshot",atTick=112,observation=dict(good_obs,captureId="fresh-proof",receivedTick=112)))
        for reason in ("foreignSnapshotScope","incompleteSnapshot"):
            x=variant("restores-final-only",lambda c:reuse_denied(c,reason))
            check([r["result"] for r in x[-4:]]==[reason,"snapshotRetryNoRefresh","changedSnapshotCapture",
                                                 "fixtureContinuityRestored"] and all(r["current"] is None for r in x[-4:-1])
                  and all(r["lastKnown"]["originalReceivedTick"]==101 for r in x[-4:-1]),
                  "denied capture reused as independent witness or successfully re-dated")
        def pure_snapshot(o,at,id="witness-14"):
            return dict(kind="snapshot",atTick=at,observation=dict(o,captureId=id,receivedTick=at))
        def conflicting_buffer_later_match(c):
            update_snapshot(c,state=dict(heldUnits=2,workingOrders=[]))
            c["steps"].append(pure_snapshot(c["steps"][2]["observation"],110))
        x=variant("restores-final-only",conflicting_buffer_later_match)
        check(x[-2]["result"]=="conflictingSnapshotAtObservedCursor" and x[-1]["result"]=="contestedStreamEvidence"
              and x[-1]["contestedCursors"]==[13] and x[-1]["current"] is None,"later a C14 match hid contradictory C13")
        def past_healthy(c):
            a,b=deepcopy(c["steps"][0]),deepcopy(c["steps"][1])
            b["atTick"]=102; b["observation"].update(cursor=12,captureId="stream-12",sourceTick=102,receivedTick=102)
            snap=pure_snapshot(a["observation"],103,"bad-old-cursor")
            snap["observation"]["state"]=dict(heldUnits=0,workingOrders=[])
            c["steps"]=[a,b,snap]+c["steps"][1:]
        x=variant("restores-final-only",past_healthy)
        check(x[3]["result"]=="conflictingSnapshotAtObservedCursor" and x[3]["current"] is None
              and signature(x[3])[0]==12 and x[-1]["contestedCursors"]==[11],"previously trusted older cursor contradiction ignored")
        def snapshot_first(c):
            snap=pure_snapshot(c["steps"][1]["observation"],103,"before-stream")
            snap["observation"]["state"]=dict(heldUnits=3,workingOrders=[])
            c["steps"].insert(1,snap)
        x=variant("restores-final-only",snapshot_first)
        check(x[3]["result"]=="streamConflictsWithPriorSnapshot" and x[-1]["contestedCursors"]==[13]
              and x[-1]["current"] is None,"a snapshot-first contradiction did not hold recovery lock")
        def noncredible_claim(c,kind):
            snapshot_first(c)
            s=c["steps"][1]["observation"]
            if kind=="foreign":s["account"]="FOREIGN"
            if kind=="incomplete":s["state"]=dict(heldUnits=3,workingOrders=None)
            if kind=="stale":
                s.update(sourceTick=82,receivedTick=102)
        for kind in ("foreign","incomplete","stale"):
            x=variant("restores-final-only",lambda c:noncredible_claim(c,kind))
            check(x[2]["current"]["cursor"]==11 and x[-1]["result"]=="fixtureContinuityRestored" and not x[-1]["contestedCursors"],
                  "noncredible foreign, incomplete, or stale snapshot imposed lag or poisoned corroborated stream")
        def competing_snapshots(c,disagree,cut=False):
            x=deepcopy(c["steps"][0]["observation"])
            x.update(cursor=12,sourceTick=102)
            a=pure_snapshot(x,102,"first-separate-12")
            b=pure_snapshot(x,103,"second-separate-12")
            if disagree:b["observation"]["state"]=dict(heldUnits=0,workingOrders=[])
            c["steps"][1:1]=[a,b]
            if cut:c["steps"]=c["steps"][:3]
            elif not disagree:
                match=dict(x,captureId="stream-12",receivedTick=104)
                c["steps"].insert(3,dict(kind="stream",atTick=104,observation=match))
        x=variant("restores-final-only",lambda c:competing_snapshots(c,True))
        check(x[3]["result"]=="conflictingAdmissibleSnapshots" and x[3]["observedStreamHighWater"]==11 and
              x[3]["current"] is None and x[3]["contestedCursors"]==[12] and x[-1]["result"]=="contestedStreamEvidence"
              and x[-1]["contestedCursors"]==[12] and x[-1]["current"] is None,
              "two contradictory fresh snapshots were laundered through later C13 overlap")
        x=variant("restores-final-only",lambda c:competing_snapshots(c,False,cut=True))
        check(x[-1]["current"] is None and signature(x[-1])[0]==11 and x[-1]["observedStreamHighWater"]==11
              and x[-1]["result"]=="aheadSnapshotAwaitingStream" and not x[-1]["contestedCursors"],
              "agreeing ahead snapshots by themselves advanced current or the stream watermark")
        x=variant("restores-final-only",lambda c:competing_snapshots(c,False))
        check(x[-1]["result"]=="fixtureContinuityRestored" and x[-1]["current"]["cursor"]==15,
              "agreeing same-cursor separate claims blocked legitimate recovery")
        def single_ahead(c,caught_up):
            q=c["steps"]
            a=dict(q[0]["observation"],cursor=12,sourceTick=102)
            q.insert(1,pure_snapshot(a,102,"only-ahead"))
            if caught_up:q.insert(2,dict(kind="stream",atTick=103,observation=dict(a,receivedTick=103,captureId="stream-12")))
        x=variant("restores-final-only",lambda c:single_ahead(c,False))
        check(x[2]["result"]=="aheadSnapshotAwaitingStream" and x[2]["current"] is None and
              x[2]["observedStreamHighWater"]==11 and not x[2]["contestedCursors"] and
              x[-1]["result"]=="missingAheadStreamWitness" and signature(x[-1])[0]==11,
              "an ahead snapshot advanced current or a later cursor hid the missing witness")
        x=variant("restores-final-only",lambda c:single_ahead(c,True))
        check(x[2]["current"] is None and x[3]["observedStreamHighWater"]==12 and
              x[3]["current"] is None and x[-1]["current"]["cursor"]==15 and not x[-1]["contestedCursors"],
              "benign catch-up either moved current too early or stayed improperly locked")
        bad("restores-final-only",lambda c:update_snapshot(c,streamHighWater=13))
        bad("restores-final-only",lambda c:c["steps"][-1].update(atTick=108))
        bad("restores-final-only",lambda c:update_snapshot(c,sourceTick=110))
        bad("restores-final-only",lambda c:c["baseline"].update(state=None))
        bad("restores-final-only",lambda c:c["baseline"]["state"]["workingOrders"].append(c["baseline"]["state"]["workingOrders"][0]))
        p=run(raw.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1',1));check(p.returncode==1 and not p.stdout,"duplicate property")
        check(good(run(raw.ljust(131072,b" ")))["cases"]==report["cases"],"exact byte bound")
        p=run(raw.ljust(131073,b" "));check(p.returncode==1 and not p.stdout,"too-large input")
        x=variant("idle-and-retry",lambda c:c.update(steps=[dict(kind="inspect",atTick=104,observation=None)]*128))
        check(len(x)==129,"exact step cap")
        bad("idle-and-retry",lambda c:c.update(steps=[dict(kind="inspect",atTick=104,observation=None)]*129))
        p=cmd(dll,[MODE]);check(p.returncode==2 and not p.stdout and b"Usage: Egm.Replay synthetic-account-continuity" in p.stderr,"usage")
        legacy=work/MODE;legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes());opts=["--max-quote-age-ms","250"]
        a=cmd(dll,[MODE,*opts],cwd=work);b=cmd(dll,[legacy,*opts])
        check(a.returncode==b.returncode==0 and a.stdout==b.stdout and b'"line":1' in b.stdout,"legacy replay changed")
    print(f"PASS: separate synthetic account overlap and stream-tail evidence, sticky coverage, no authority; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
