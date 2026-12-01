#!/usr/bin/env python3
"""Opt-in focused guard; detached literal expectations are not product inputs."""
from csv import DictReader
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"fixtures/synthetic-flow-neutral-entry-stop-v1"
LITERAL=ROOT/"tests/flow_neutral_entry_stop_literal"
HOST,STUDY,WITNESS=map(str,sys.argv[1:4])
OUT=Path(sys.argv[4]).resolve()
OUT.mkdir(mode=0o700)

def need(value,label):
    if not value:
        raise AssertionError(label)

def sha(b):
    return sha256(b).hexdigest()

def table(name):
    return tuple(DictReader(StringIO((LITERAL/f"{name}.tsv").read_text(encoding="ascii")),delimiter="\t"))

def n(value):
    return None if value=="-" else int(value)

def rawval(value):
    return None if value=="-" else value

def flag(value):
    return None if value=="-" else value=="true"

def call(tag,dll,args,status=0,err=b""):
    p=subprocess.run([HOST,dll,*args],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=20)
    (OUT/f"{tag}.stdout").write_bytes(p.stdout)
    (OUT/f"{tag}.stderr").write_bytes(p.stderr)
    (OUT/f"{tag}.status").write_text(f"{p.returncode}\n",encoding="ascii")
    need(p.returncode==status and p.stderr==err,tag)
    return p.stdout

def from_line(v):
    need(type(v) is str and v.endswith("\n") and v.count("\n")==1,"native physical line")
    return json.loads(v,parse_float=Decimal)

PATHS={}
BYTES={}
for v in (FIX/"manifest.tsv").read_text(encoding="ascii").splitlines():
    role,ln,d=v.split("\t")
    p=FIX/"roles"/f"{role}.wire"
    x=p.read_bytes()
    need(role not in BYTES and (len(x),sha(x))==(int(ln),d),role)
    PATHS[role]=p
    BYTES[role]=x
need(len(BYTES)==9,"raw role count")
quotes_raw=BYTES["quotes"].splitlines(keepends=True)
settled={int(row["physicalCut"]):row for row in table("settlement")}
profiles=("settled-equality","no-flow-equality","settled-one-below")
result={}

def enrolled(profile,roles,paths):
    target=f"plans/{profile}"
    plan=json.loads(roles[target])
    pairs=[]
    need(len(plan["roles"])==4,profile)
    for v in plan["roles"]:
        role=v["role"];raw=roles[role]
        need((len(raw),sha(raw))==(v["bytes"],v["sha256"]),(profile,role))
        pairs.extend((str(paths[role]),v["sha256"]))
    return [*pairs,str(paths[target]),sha(roles[target])]

def phase_key(p):
    return f'{p["cut"]}-{p["phase"]}'

def measure(profile):
    args=enrolled(profile,BYTES,PATHS)
    text=call(profile,STUDY,["rehearse",*args])
    need(text.endswith(b"\n") and text.count(b"\n")==1,profile)
    witness=json.loads(call(profile+"-edges",WITNESS,["measure",STUDY,*args]))
    need(witness["report"]==text[:-1].decode("ascii"),(profile,"mine actual built command"))
    rep=json.loads(text,parse_float=Decimal)
    need(rep["schemaVersion"]==1 and rep["profile"]==profile and rep["syntheticOnly"] is True
         and rep["financialOrDeploymentAuthority"] is False and rep["continuousCoverageClaimed"] is False
         and rep["moneyUnit"]=="fictionalIntegralCents",profile)
    contract=json.loads(BYTES["contract"])
    need(rep["market"]==contract["market"] and rep["owner"]==contract["owner"],(profile,"scope"))
    scope="one-below" if profile.endswith("one-below") else "equality"
    has_flows=profile!="no-flow-equality"
    expect=next(t for t in table("outcome") if t["profile"]==profile)
    actual_mark=[rep["openingMark"]]
    native={int(v["applyIndex"]):v for v in table("native") if v["scope"] in ("all",scope)}
    expected_stop={int(v["cut"]):v for v in table("real-authority") if v["scope"]==scope}
    stop_events=[]
    all_actions=[]
    cuts=rep["cuts"]
    need(len(cuts)==12,(profile,"physical cuts"))
    for c,v in zip(cuts,table("quotes"),strict=True):
        i=int(v["cut"]);q=c["quote"]
        need((q["cut"],q["event"],q["receipt"],q["rawBidCents"],q["rawAskCents"],q["nativeResult"],q["lfSha256"])==
             (i,n(v["eventOffsetsTicks"]),n(v["receivedOffsetsTicks"]),n(v["bidCents"]),n(v["askCents"]),
              v["nativeResult"],sha(quotes_raw[i-1])),(profile,i,"real scoped quote"))
        f=c["flow"];literal=settled.get(i) if has_flows else None
        if literal is None:
            need(f is None,(profile,i,"no invented settlement"))
        else:
            need((f["observationId"],f["flowId"],f["state"],f["direction"],f["authoredAmountCents"],f["source"],f["receipt"],
                  f["settledDeltaCents"],f["pendingParent"])==
                 (literal["observationId"],literal["flowId"],literal["state"],literal["direction"],n(literal["authoredAmountCents"]),
                  n(literal["sourceTicks"]),n(literal["receiptTicks"]),n(literal["settledDeltaCents"]),rawval(literal["pendingObservationParent"])),
                 (profile,i,"exact scoped synthetic flow"))
        actual_mark.extend([c["beforeMark"],*c["fillMarks"]])
        s=c["entryStop"]; want=expected_stop.get(i)
        if want and want["edge"]=="nativeEntryDrain":
            need((s["cut"],s["thresholdCents"],s["drawdownCents"],s["nativeDisposition"])==
                 (i,n(want["thresholdCents"]),n(want["observedDropCents"]),want["disposition"]),(profile,i,"native direct latch"))
            for tag in ("Before","After"):
                z=s[tag.lower()]
                working=z["working"]
                need((z["control"],z["held"],z["contingentBuy"],working["orderId"] if working else None,
                      working["cancelPending"] if working else None)==
                     (want["entry"+tag],n(want["held"+tag]),n(want["contingentBuy"+tag]),rawval(want["working"+tag]),flag(want["cancelPending"+tag])),
                     (profile,i,tag))
            stop_events.append(i)
        else:
            need(s is None,(profile,i,"false native control"))
            if want:
                # The no-control checkpoint may share later actions; inspect the real state before them.
                q0=c["actions"][0]["before"] if c["actions"] else c["after"]
                need(q0["control"]==want["entryBefore"] and q0["held"]==n(want["heldBefore"]) and
                     q0["contingentBuy"]==n(want["contingentBuyBefore"]),(profile,i,"no synthetic transition"))

        for a in c["actions"]:
            index=int(a["index"]);t=native[index];k=from_line(a["exactLedgerLine"])
            need((a["cut"],a["index"],a["actionId"],a["orderId"],a["orderGeneration"],a["type"],a["commandSide"],a["units"],
                  a["outcome"],a["reason"],a["executedPriceCents"])==
                 (i,n(t["applyIndex"]),t["id"],t["order"],1,t["kind"],rawval(t["commandSide"]),n(t["commandUnits"]),
                  t["outcome"],rawval(t["reason"]),n(t["fillPriceCents"])),(profile,i,"actual typed action"))
            need(tuple(k[z] for z in ("schemaVersion","kind","index","line","quoteResult","id","orderId","type","side","units","outcome","reason","originalIndex"))==
                 (1,"action",index,i,q["nativeResult"],t["id"],t["order"],t["kind"],rawval(t["commandSide"]),n(t["commandUnits"]),
                  t["outcome"],rawval(t["reason"]),None),(profile,i,"physical native line"))
            after=a["after"];w=after["working"];fill=k["fill"]
            if t["fillSide"]=="-":
                need(fill is None and a["actualFill"] is None,(profile,i,"no alleged fill"))
            else:
                need(fill==a["actualFill"] and (fill["side"],fill["price"]*100,fill["units"],fill["id"],fill["orderId"])==
                     (t["fillSide"],n(t["fillPriceCents"]),n(t["fillUnits"]),t["id"],t["order"]),
                     (profile,i,"actual owned executable fill"))
                need(a["executedPriceCents"]==(q["rawAskCents"] if fill["side"]=="buy" else q["rawBidCents"]),
                     (profile,i,"correct side"))
                corresponding=next(m for m in c["fillMarks"] if m["anchor"]["nativeIndex"]==index)
                need(corresponding["held"]==after["held"],(profile,i,"after-fill exact mark"))
            need((after["held"],after["contingentBuy"],w["orderId"] if w else None,w["side"] if w else None,
                  w["outstanding"] if w else 0,w["cancelPending"] if w else None,k["position"])==
                 (n(t["heldAfter"]),n(t["contingentBuyAfter"]),rawval(t["workingIdAfter"]),rawval(t["workingSideAfter"]),
                  n(t["workingLeavesAfter"]),flag(t["workingCancelPendingAfter"]),n(t["heldAfter"])),
                 (profile,i,"native held/contingent"))
            if t["id"]=="FLOW-CANCEL-CONF":
                need(k["order"]=={"orderId":"FLOW-B","side":"buy","original":5,"filled":4,"canceled":1,
                                  "outstanding":0,"lifecycle":"canceled","cancelPending":False},
                     (profile,i,"native terminal cancellation only actual remaining leaf"))
            all_actions.append({"kind":"nativeApply","cut":i,"action":t["id"]})

    for observed, t in zip(actual_mark,(r for r in table("marks") if r["scope"] in ("all",scope)),strict=True):
        values=(observed["anchor"]["cut"],observed["anchor"]["phase"],observed["held"],
                observed["bookedTradingCashCents"],observed["readyBidCents"],
                observed["settledDeltaCents"],observed["signedNetSettledCents"],observed["rawCents"],
                observed["neutralCents"],observed["observedHighCents"],phase_key(observed["observedHighAt"]),observed["drawdownCents"])
        expected=(n(t["cut"]),t["phase"],n(t["held"]),n(t["bookedGrossNativeTradingCashCents"]),n(t["nativeReadyBidCents"]),
                  n(t["settlementDeltaInFlowArmsCents"]) if has_flows else 0,
                  n(t["signedNetSettledInFlowArmsCents"]) if has_flows else 0,
                  n(t["rawFlowArmsCents"] if has_flows else t["rawNoFlowCents"]),n(t["flowNeutralCents"]),n(t["observedHighCents"]),
                  t["peakAnchor"],n(t["currentDrawdownCents"]))
        need(values==expected,(profile,"literal mark",values,expected))

    # The actual C9 counterfactual can submit once without triggering the latch;
    # C6 is intentionally not declared free of an existing working order.
    need(cuts[8]["actions"][0]["before"]["working"] is None,(profile,"viable C9 frontier"))
    terminal=rep["terminal"];native_complete=from_line(terminal["exactNativeCompleteLine"])
    working=terminal["endingBook"]["working"]
    maximum=terminal["observedMaximum"]
    need((rep["thresholdCents"],terminal["physicalQuotes"],terminal["declaredMarks"],terminal["unknownHeldMarks"],
          terminal["nativeApplyIncludingRejects"],terminal["nativeEntryDrainCalls"],terminal["actualNativeFills"],
          terminal["endingBook"]["control"],terminal["endingBook"]["held"],terminal["endingBook"]["contingentBuy"],
          working["orderId"] if working else None,terminal["lastKnownHighCents"],maximum["drawdownCents"],phase_key(maximum["trough"]),
          terminal["completeDeclaredMaximum"],terminal["verifiedFlat"])==
         (n(expect["thresholdCents"]),n(expect["declaredQuoteCuts"]),n(expect["declaredMarksIncludingOpeningAndActualFills"]),
          n(expect["unknownHeldMarks"]),n(expect["nativeApplyIncludingRejects"]),n(expect["nativeDrain"]),n(expect["actualNativeFills"]),
          expect["endingControl"],n(expect["endingHeld"]),n(expect["endingContingentBuys"]),rawval(expect["endingWorking"]),
          n(expect["lastKnownObservedHighCents"]),n(expect["maxKnownDropCents"]),expect["observedLargestAt"],
          n(expect["completeDeclaredMaximumCents"]),False),(profile,"literal complete"))
    need(phase_key(maximum["peak"])=="3-beforeActions" and phase_key(terminal["lastKnownHighAt"])=="9-beforeActions", (profile,"high anchors"))
    orders=[{"orderId":x["id"],"side":x["side"],"original":n(x["original"]),"filled":n(x["filled"]),"canceled":n(x["canceled"]),
             "outstanding":n(x["outstanding"]),"lifecycle":x["lifecycle"],"cancelPending":flag(x["cancelPending"])}
            for x in table("final-orders") if x["scope"] in ("all",scope)]
    need(native_complete=={"schemaVersion":1,"kind":"complete","index":n(expect["nativeCompleteIndex"]),"quoteSha256":sha(BYTES["quotes"]),
                           "maxQuoteAgeMs":250,"quoteCount":12,"actionCount":n(expect["nativeApplyIncludingRejects"]),
                           "fillCount":n(expect["actualNativeFills"]),"position":n(expect["endingHeld"]),
                           "workingOrderId":rawval(expect["endingWorking"]),"orders":orders},(profile,"full real native closure"))
    expected_trace=list(all_actions)
    if scope=="equality":
        need(stop_events==[6],(profile,"one actual native stop"))
        expected_trace.insert(2,{"kind":"nativeDrain","cut":6,"action":None})
    else:
        need(stop_events==[],(profile,"no control at 21 with threshold22"))
    need(witness["edges"]==expected_trace,(profile,"actual control/Apply ordering"))
    return rep

for profile in profiles:
    result[profile]=measure(profile)
marks=("anchor","held","readyBidCents","bookedTradingCashCents","neutralCents","observedHighCents","observedHighAt","drawdownCents")
a,b=(result[p] for p in profiles[:2])
def neutral(r):
    return [tuple(v[k] for k in marks) for v in [r["openingMark"],
            *(m for q in r["cuts"] for m in [q["beforeMark"],*q["fillMarks"]])]]
need(neutral(a)==neutral(b) and [v["actions"] for v in a["cuts"]]==[v["actions"] for v in b["cuts"]] and
     [v["entryStop"] for v in a["cuts"]]==[v["entryStop"] for v in b["cuts"]] and a["terminal"]==b["terminal"],
     "settlements change only raw/exogenous values, not actual normalized decisions or edges")

cases=[]
for p in sorted(LITERAL.glob("negative_*.jsonl")):
    cases.extend(map(json.loads,p.read_bytes().splitlines()))
err=(LITERAL/"refuse.stderr").read_bytes()
for c in cases:
    roles=BYTES.copy(); paths=PATHS.copy(); d=OUT/("input-"+c["id"]);d.mkdir()
    for i,v in enumerate(c["replace"]):
        raw=v["content"].encode("ascii")
        need((len(raw),sha(raw))==(v["bytes"],v["sha256"]),c["id"])
        path=d/f"{i}.wire";path.write_bytes(raw);paths[v["role"]]=path;roles[v["role"]]=raw
    args=enrolled("settled-equality",roles,paths)
    need(call("outer-"+c["id"],STUDY,["rehearse",*args],2,err)==b"",c["id"])
    check=json.loads(call("inner-"+c["id"],WITNESS,["semantic-rebound",STUDY,*args],2))
    need(check=={"edges":[],"report":None},(c["id"],"actual preflight no detach/Apply/Drain"))
wrong=enrolled("no-flow-equality",BYTES,PATHS)
wrong[-1]=sha(BYTES["plans/settled-equality"])
need(call("other-role-plan-pin",STUDY,["rehearse",*wrong],2,err)==b"","not authenticated by a different real plan pin")
need(call("no-old-verb",STUDY,["resume"],2,err)==b"","no restart or legacy exported bypass")
need(len(cases)==17,"locked refusal roster")
need(sum(x["terminal"]["nativeApplyIncludingRejects"] for x in result.values())==25 and
     sum(x["terminal"]["actualNativeFills"] for x in result.values())==8 and
     sum(x["terminal"]["nativeEntryDrainCalls"] for x in result.values())==2,"three actual outcome counts")
print("3 matched paper profiles, 36 quotes, 25 real Apply, 2 direct native Drain, 8 real fills, 3 native Complete; "
      "17 coherent malformed rebindings with zero Apply and zero Drain.")
