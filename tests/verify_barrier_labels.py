"""Verify anchored synthetic first-passage labels, not order fills or predictions."""
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_strategy_exit_audit import FIXTURES, SECOND as S, check, good

ROOT = Path(__file__).resolve().parents[1]
STUDY = ROOT/"fixtures/synthetic-barrier-study-v1.json"
PLAN = ROOT/"fixtures/synthetic-barrier-plan-v1.json"
MODE = "synthetic-barrier-labels"
PIN = "e48105261d292acfeb744ebb326713b185777fdc181ef910747944886b02f34c"


def cmd(dll, args, zone="UTC", cwd=None):
    return subprocess.run(["dotnet",dll,*args],env=dict(os.environ,TZ=zone,LANG="C"),
                          capture_output=True,timeout=10,cwd=cwd)


def utc(session,t):
    sec,n=divmod(t,S)
    origin=datetime.fromisoformat(session["startAtUtc"].split(".")[0])
    return (origin+timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%S.")+f"{n:07d}Z"


def verify(dll, evidence):
    raw_study,raw_plan=STUDY.read_bytes(),PLAN.read_bytes()
    proc=cmd(dll,[MODE,STUDY,PLAN]); report=good(proc)
    check(sha256(proc.stdout).hexdigest()==PIN and cmd(dll,[MODE,STUDY,PLAN],"America/New_York").stdout==proc.stdout,
          "wrong frozen evidence")
    check(report["syntheticOnly"] and report["scorerOnly"] and not report["usesForecasts"] and not report["simulatesOrders"] and
          report["studySha256"]==sha256(raw_study).hexdigest() and report["planSha256"]==sha256(raw_plan).hexdigest() and
          (report["referenceLagTicks"],report["horizonTicksFromAnchorReceipt"],report["maximumCaptureSpacingTicks"],
           report["targetDistanceCents"],report["stopDistanceCents"],report["quoteAgeMs"])==(S,7*S,4*S,4,4,250),
          "wrong scorer-only contract")
    rows={r["id"]:r for r in report["labels"]}
    truths={
        "dev-target":("TARGET_FIRST","firstObservedTarget"),"dev-stop":("STOP_FIRST","firstObservedStop"),
        "eval-timeout":("TIMEOUT","exactHorizonBid"),"eval-before-e":("TARGET_FIRST","firstObservedTarget"),
        "eval-after-e":(None,"noExactHorizonBid"),"eval-opposite-tie":(None,"ambiguousOppositeTouches"),
        "eval-touch-neutral":("TARGET_FIRST","firstObservedTarget"),"eval-ambiguous-horizon":(None,"ambiguousHorizonBid"),
        "eval-ambiguous-anchor":(None,"ambiguousAnchor"),"eval-no-anchor":(None,"noAfterResponseReference"),
        "eval-inflight":("TIMEOUT","exactHorizonBid"),"eval-block":(None,"blockedQuote"),
        "eval-jump":(None,"sequenceDiscontinuity"),"eval-gap":(None,"captureSpacingGap"),
        "eval-unattested":(None,"captureUnverified"),"eval-post-terminal":("TARGET_FIRST","firstObservedTarget"),
    }
    check({k:(v["label"],v["reason"]) for k,v in rows.items()}==truths,"frozen labels")
    for row in rows.values():
        if row["anchor"] is None:
            check(row["targetBidCents"] is None and row["stopBidCents"] is None and row["horizonOffsetTicks"] is None,
                  "made up reference")
        else:
            check(row["anchor"]["askCents"]==10002 and row["anchor"]["receiptOffsetTicks"]==3*S and
                  row["anchor"]["sourceOffsetTicks"]==3*S and row["anchor"]["quoteLine"]==(5 if row["id"]=="eval-inflight" else 4)
                  and row["targetBidCents"]==10006 and row["stopBidCents"]==9998 and row["horizonOffsetTicks"]==10*S,
                  "execution sides or anchored timing")
    check(rows["eval-timeout"]["terminal"]["bidCents"]==[9998] and rows["eval-timeout"]["terminal"]["receiptOffsetTicks"]==10*S and
          rows["eval-before-e"]["terminal"]["receiptOffsetTicks"]==10*S-1 and rows["eval-after-e"]["terminal"] is None,
          "right-open first passage not independent from terminal horizon quote")
    same_anchor=[rows[k]["anchor"] for k in ["dev-target","dev-stop","eval-timeout","eval-before-e","eval-after-e"]]
    check(all(a==same_anchor[0] for a in same_anchor),"same prefix plus divergent label path changed anchor")
    if evidence:
        with (evidence/"strategy-barrier-labels.json").open("xb") as out: out.write(proc.stdout)

    with TemporaryDirectory() as d:
        work=Path(d); study=work/"study.json"; plan=work/"plan.json"
        initial, plan_initial=json.loads(raw_study),json.loads(raw_plan)

        def run_files(orig,p,exact=None):
            study.write_bytes(exact if exact is not None else json.dumps(orig,separators=(",", ":")).encode())
            plan.write_bytes(json.dumps(p, separators=(",", ":")).encode())
            return cmd(dll,[MODE,study,plan])

        def mutated(session_id,change,change_plan=lambda p:None):
            b=deepcopy(initial); p=deepcopy(plan_initial)
            change(next(s for s in b["sessions"] if s["id"]==session_id))
            change_plan(next(s for s in p["cases"] if s["id"]==session_id))
            raw=json.dumps(b,separators=(",", ":")).encode();p["inputSha256"]=sha256(raw).hexdigest()
            r=run_files(b,p,raw)
            return next(x for x in good(r)["labels"] if x["id"]==session_id)

        def reject(pred=b"", exact=None, change=lambda p:None):
            p=deepcopy(plan_initial); change(p)
            r=run_files(initial,p,raw_study if exact is None else exact)
            check(r.returncode==1 and not r.stdout and pred in r.stderr,r.stderr)
        reject(b"exact study manifest",raw_study+b" ")
        reject(b"Missing barrier plan case",change=lambda p:p["cases"][-1].update(id="unmatched"))
        reject(b"duplicate",change=lambda p:p["cases"][-1].update(id=p["cases"][0]["id"]))
        reject(b"case count",change=lambda p:p["cases"].pop())
        reject(b"Invalid or duplicate",change=lambda p:p["cases"][-1].update(observerResponseOffsetTicks=15*S))

        # The observed ask may cross, but executable sell-side bid does not.
        ask_only=mutated("dev-target",lambda s:s["quotes"][-1].update(bid=100.04,ask=100.10))
        check(ask_only["label"] is None and ask_only["reason"]=="noExactHorizonBid","used quote ask to label long exit")
        # A valid source quote may arrive after the response but predate it at source.
        q=mutated("eval-inflight",lambda s:s["quotes"][3].update(bid=100.03,ask=100.05))
        check(q==rows["eval-inflight"],"pre-response source became action reference")
        no_coverage=mutated("dev-target",lambda s:None,lambda p:p.update(captureCompleteThroughOffsetTicks=None))
        check(no_coverage["label"] is None and no_coverage["anchor"] is None and no_coverage["reason"]=="captureUnverified",
              "created context from missing coverage")
        boundary=mutated("dev-target",lambda s:None,lambda p:p.update(captureCompleteThroughOffsetTicks=6*S))
        check(boundary["label"]=="TARGET_FIRST","one known clean touch should not require post-terminal evidence")
        before_anchor=mutated("eval-inflight",lambda s:s["quotes"][3].update(
            marketStatus="halted",eventAtUtc=utc(s,2*S+1)))
        check(before_anchor["reason"]=="blockedQuote" and before_anchor["anchor"] is None,"late clean anchor washed out pre-anchor halt")
        for edit in [dict(marketStatus="halted"),dict(ask=99.00)]:
            blocked_inflight=mutated("eval-inflight",lambda s:s["quotes"][3].update(edit))
            check(blocked_inflight["reason"]=="blockedQuote" and blocked_inflight["faultQuoteLine"]==4 and
                  blocked_inflight["anchor"] is None,"blocked in-flight evidence was silently discarded")
        def real_predecessor(s, prior):
            a, anchor, touch, *_=s["quotes"]
            for row,t in [(a,prior),(anchor,8*S),(touch,11*S)]:
                row.update(receivedAtUtc=utc(s,t),eventAtUtc=utc(s,t))
            touch.update(bid=100.06,ask=100.08)
            s["quotes"]=[a,anchor,touch]
        response_at_seven=lambda p:p.update(observerResponseOffsetTicks=7*S)
        gap=mutated("dev-target",lambda s:real_predecessor(s,0),response_at_seven)
        check(gap["reason"]=="captureSpacingGap" and gap["anchor"] is None and gap["faultQuoteLine"]==2,
              "observer response covered a gap between physical quotes")
        exact_gap=mutated("dev-target",lambda s:real_predecessor(s,4*S),response_at_seven)
        check(exact_gap["label"]=="TARGET_FIRST","actual predecessor exactly at four-second limit")
        def post_anchor_inflight(s, first_source):
            qs=s["quotes"]
            qs[3]["eventAtUtc"]=utc(s,3*S-S//20)  # reference locally received at +3 s
            qs[4].update(receivedAtUtc=utc(s,3*S+S//10),eventAtUtc=utc(s,first_source))
            for t in (6*S,9*S,10*S):
                qs.append(dict(qs[-1],sequence=len(qs)+1,receivedAtUtc=utc(s,t),eventAtUtc=utc(s,t),
                               bid=100.00,ask=100.02))
        for old in (3*S-1,3*S):
            c=mutated("dev-target",lambda s:post_anchor_inflight(s,old))
            check(c["label"]=="TIMEOUT" and c["anchor"]["receiptOffsetTicks"]==3*S and
                  c["terminal"]["receiptOffsetTicks"]==10*S,"in-flight source claimed post-anchor crossing")
        c=mutated("dev-target",lambda s:post_anchor_inflight(s,3*S+1))
        check(c["label"]=="TARGET_FIRST" and c["terminal"]["receiptOffsetTicks"]==3*S+S//10,
              "post-reference source one tick later should count")
        def reorder_tie(s):
            a,b=s["quotes"][-2:]
            x,y=(a["bid"],a["ask"]),(b["bid"],b["ask"])
            a["bid"],a["ask"]=y;b["bid"],b["ask"]=x
        swapped=mutated("eval-opposite-tie",reorder_tie)
        check(swapped==rows["eval-opposite-tie"],"ambiguous order was imposed by physical row order")
        def same_time_new_bucket(s):
            qs=s["quotes"]; qs[-1].update(receivedAtUtc=utc(s,6*S+1))
        stall=mutated("eval-touch-neutral",same_time_new_bucket)
        check(stall["label"]=="TARGET_FIRST","fault after recorded terminal was used")
        def same_time_before_crossing(s):
            reorder_tie(s)
            # First event in same-source pair is neutral at +6; second tries to cross one receipt tick later.
            s["quotes"][-1].update(receivedAtUtc=utc(s,6*S+1))
        stall=mutated("eval-touch-neutral",same_time_before_crossing)
        check(stall["reason"]=="nonAdvancingSourceAtPassage","reused source time for new passage")
        def gap_equal(s):
            s["quotes"][-1].update(receivedAtUtc=utc(s,7*S),eventAtUtc=utc(s,7*S))
        check(mutated("eval-gap",gap_equal)["label"]=="TARGET_FIRST","exact capture spacing should pass")
        def age_edge(s,delta):
            s["quotes"][-1]["eventAtUtc"]=utc(s,6*S-S//4+delta)
        check(mutated("dev-target",lambda s:age_edge(s,0))["label"]=="TARGET_FIRST","250ms age inclusive")
        check(mutated("dev-target",lambda s:age_edge(s,-1))["reason"]=="blockedQuote","stale crossing counted")
        # Existing exit stress cases book 2 fills, 2 fills and 1 fill without helping this path labeler.
        stress_path=FIXTURES["stress"]; stress_raw=stress_path.read_bytes();stress=json.loads(stress_raw)
        packet=dict(plan_initial,inputSha256=sha256(stress_raw).hexdigest(),cases=[
            dict(plan_initial["cases"][0],id=s["id"]) for s in stress["sessions"]])
        blind=good(run_files(stress,packet,stress_raw))
        names=["eval-reopen-before","eval-reopen-at","eval-reopen-after"]
        label_rows={x["id"]:x for x in blind["labels"]}
        audit=good(cmd(dll,["strategy-study",stress_path]))
        sims={x["id"]:next(a for a in x["arms"] if a["arm"]=="fixedEntry") for x in audit["sessions"]}
        check([sims[k]["fillCount"] for k in names]==[2,2,1] and
              all(label_rows[k]["label"] is None and label_rows[k]["reason"]=="blockedQuote" for k in names),
              "reserved exit disposition used as a label")
        p=cmd(dll,[MODE]); check(p.returncode==2 and b"Usage: Egm.Replay synthetic-barrier-labels" in p.stderr and
                                  not p.stdout,"usage")
        legacy=work/MODE;legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes());args=["--max-quote-age-ms","250"]
        check(cmd(dll,[MODE,*args],cwd=work).stdout==cmd(dll,[legacy,*args]).stdout and
              b'"line":1' in cmd(dll,[MODE,*args],cwd=work).stdout,"legacy routing")
    print(f"PASS: scorer-only exact anchored receipt horizon and conservative synthetic path labels; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
