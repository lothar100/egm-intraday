#!/usr/bin/env python3
"""Opt-in focused proof for the sealed synthetic order-TIF route."""
from csv import DictReader
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"fixtures/synthetic-native-order-tif-v1"
LITERAL=ROOT/"tests/order_tif_literal"
HOST,STUDY,WITNESS,NATIVE=sys.argv[1:5]
OUT=Path(sys.argv[5]).resolve()
OUT.mkdir(mode=0o700)

def need(ok,label):
    if not ok:
        raise AssertionError(label)

def sha(b):
    return sha256(b).hexdigest()

def table(name):
    return tuple(DictReader(StringIO((LITERAL/f"{name}.tsv").read_text(encoding="ascii")),delimiter="\t"))

def val(s):
    return None if s=="-" else s

def n(s):
    return None if s=="-" else int(s)

def flag(s):
    return None if s=="-" else s=="true"

def read_wire(raw):
    return json.loads(raw,parse_float=Decimal)

def exact_line(r):
    need(type(r) is str and r.endswith("\n") and r.count("\n")==1,"one true native physical line")
    return read_wire(r)

def call(tag,dll,args,rc=0,err=b""):
    p=subprocess.run([HOST,dll,*args],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=20)
    (OUT/f"{tag}.stdout").write_bytes(p.stdout)
    (OUT/f"{tag}.stderr").write_bytes(p.stderr)
    (OUT/f"{tag}.status").write_text(f"{p.returncode}\n",encoding="ascii")
    need(p.returncode==rc and p.stderr==err,tag)
    return p.stdout

paths={}
roles={}
for l in (FIX/"manifest.tsv").read_text(encoding="ascii").splitlines():
    name,size,pin=l.split("\t")
    path=FIX/"roles"/f"{name}.wire"; raw=path.read_bytes()
    need(name not in roles and (len(raw),sha(raw))==(int(size),pin),name)
    paths[name]=path;roles[name]=raw
need(len(roles)==10,"bounded exact roles")
quotes=roles["quotes"].splitlines(keepends=True)
frontiers=roles["frontiers"].splitlines()
profiles={"expiry-receiver-equal":"ready-expiry","expiry-stale-receiver-equal":"stale-expiry","expiry-not-observed":"not-observed"}
REPORTS={}
LIVE_NATIVE={}

def args_for(profile,content,paths):
    name=f"plans/{profile}"; raw=content[name];p=json.loads(raw);args=[]
    need(len(p["roles"])==4,"plan size")
    for a in p["roles"]:
        r=a["role"];b=content[r]
        need((len(b),sha(b))==(a["bytes"],a["sha256"]),r)
        args.extend((str(paths[r]),a["sha256"]))
    return [*args,str(paths[name]),sha(raw)]

def scope_of(row,scope):
    w=row["scope"]
    return w in ("all",scope) or w=="expired" and scope!="not-observed" or scope in w.split("+")

def anchored(expect,t,quote):
    need((t["order"]["orderId"],t["order"]["generation"],t["intentId"],t["submitId"],t["acceptingCut"],
          t["actualAcceptingReceiver"],t["immutableLimitCents"],t["deadlineReceiver"],t["acceptingQuoteLfSha256"])==
         (expect["orderId"],int(expect["generation"]),expect["intentId"],expect["actualSubmitId"],int(expect["actualSubmitCut"]),
          int(expect["actualAcceptanceReceiverTicks"]),int(expect["limitCents"]),int(expect["deadlineReceiverTicks"]),
          sha(quote[int(expect["actualSubmitCut"])-1])), "actual scoped acceptance")
    need(t["market"]==json.loads(roles["contract"])["market"] and t["owner"]==json.loads(roles["contract"])["owner"],
         "no acceptance provenance substitution")

def snapshot(b):
    w=b["working"];t=b["workingTerms"]
    need(b["globalEntryControl"]=="open" and b["held"]>=0 and (w is None)==(t is None),"native global and lineage")
    if w is None:
        need(b["buyLeaves"]==b["derivedReservedCents"]==0,"no retroactive reserve")
        return (b["held"],None,0,None,0)
    need(w["orderId"]==t["order"]["orderId"] and w["side"]=="buy" and w["original"]==w["filled"]+w["canceled"]+w["outstanding"] and
         b["buyLeaves"]==w["outstanding"] and b["derivedReservedCents"]==w["outstanding"]*t["immutableLimitCents"],
         "derived exact quote-independent limit reservation, not cash")
    return b["held"],w["orderId"],w["outstanding"],w["cancelPending"],b["derivedReservedCents"]

for profile,scope in profiles.items():
    args=args_for(profile,roles,paths)
    data=call(profile,STUDY,["rehearse",*args])
    witness=json.loads(call(profile+"-witness",WITNESS,["measure",STUDY,*args]))
    need(data.endswith(b"\n") and data.count(b"\n")==1 and witness["report"]==data[:-1].decode("ascii"),profile)
    r=REPORTS[profile]=read_wire(data)
    need(r["schemaVersion"]==1 and r["syntheticOnly"] is True and r["externalAuthority"] is False and
         r["profile"]==profile and r["clockBasis"]=="exactOwnNativeQuoteReceiverOffsetTicks" and
         r["reservationBasis"]=="actualNativeBuyLeavesTimesImmutableAcceptedLimitCentsNotNativeCash",profile)
    edges=[x for x in table("real-edges") if scope_of(x,scope)]
    bindings={v["orderId"]:v for v in table("binding") if scope_of(v,scope)}
    refused={v["id"]:v for v in table("defined-refusals") if scope_of(v,scope)}
    expire=next(v for v in table("expiry") if v["profile"]==profile)
    expected=next(v for v in table("terminal") if v["profile"]==profile)
    actual=[];payload=[];events=[]
    need(len(r["cuts"])==10,profile)
    for row, qx in zip(r["cuts"],table("quotes"),strict=True):
        i=n(qx["cut"]);q=row["quote"]; qraw=json.loads(frontiers[i-1])
        need((q["cut"],q["event"],q["receiver"],q["rawBidCents"],q["rawAskCents"],q["nativeStatus"],q["rawLfSha256"])==
             (i,n(qx["eventTicks"]),n(qx["receiverTicks"]),n(qx["bidCents"]),n(qx["askCents"]),qx["nativeResult"],sha(quotes[i-1])),
             (profile,i,"own actual physical native quote"))
        due=row["expiry"]
        row_edges=[]
        if expire["firstObservedExpiryCut"]==str(i):
            need(due is not None and due["state"]=="cancelRequestedUnresolved" and due["cancelId"]=="TIF-REQ-EXPIRY",
                 (profile,i,"exact first trigger"))
            t=due["terms"];anchored(bindings[t["order"]["orderId"]],t,quotes)
            qpre=r["cuts"][i-2]["quote"]
            need((t["deadlineReceiver"],due["observedSource"],due["observedReceiver"],due["actual"]["index"])==
                 (n(expire["deadlineATicks"]),n(expire["observedExpirySource"]),n(expire["observedExpiryReceiver"]),n(expire["cancelApplyIndex"])),profile)
            need(qpre["receiver"]<t["deadlineReceiver"]==q["receiver"] and q["event"]<t["deadlineReceiver"] and
                 q["receiver"]>t["actualAcceptingReceiver"], (profile,i,"receiver equality only"))
            a=due["actual"]
            h,o,l,p,c=snapshot(a["before"]);h1,o1,l1,p1,c1=snapshot(a["after"])
            need((h,l,p,c,h1,l1,p1,c1)==
                 (n(expire["heldBeforeCancel"]),n(expire["leavesBeforeCancel"]),flag(expire["cancelPendingBefore"]),n(expire["reservedBeforeCents"]),
                  n(expire["heldAfterCancel"]),n(expire["leavesAfterCancel"]),flag(expire["cancelPendingAfter"]),n(expire["reservedAfterCents"])) and
                 o==o1=="TIF-ORDER-A1",(profile,i,"only pending, reserve retained"))
            row_edges.append(a);events.append({"kind":"expiryApply","cut":i,"action":a["id"]})
        else:
            need(due is None,(profile,i,"no duplicate/not-yet-due/EOF synthetic trigger"))
        need(len(row["ordinary"])==len(qraw["ordinaryActions"]),(profile,i,"all authored actions"))
        for written,a in zip(row["ordinary"],qraw["ordinaryActions"],strict=True):
            need((written["id"],written["kind"],written["order"])==(a["actionId"],a["kind"],a["order"]),(profile,i,"same physical intent"))
            ordinary=written["native"]; denial=refused.get(a["actionId"])
            if denial is not None:
                need(written["outcome"]==denial["result"] and ((ordinary is not None)==flag(denial["nativeApply"])),
                     (profile,i,"native rejection vs local no-dispatch"))
            if ordinary is None:
                need(i==9 and denial is not None,(profile,i,"zero measured"))
            else:
                row_edges.append(ordinary);events.append({"kind":"ordinaryApply","cut":i,"action":ordinary["id"]})
                if ordinary["outcome"]=="rejected":
                    need(ordinary["before"]==ordinary["after"],(profile,i,"genuine unchanged rejection"))
            if written["kind"]=="operatorSubmit":
                if ordinary["outcome"]=="accepted":
                    anchored(bindings[a["order"]["orderId"]],written["acceptedTerms"],quotes)
                else:
                    need(written["acceptedTerms"] is None,(profile,i,"no invented accepting state from proposal"))
        prior=r["cuts"][i-2]["after"] if i>1 else None
        for e in row_edges:
            idx=len(actual)+1; expected_edge=edges[idx-1];orig="expiryRequest" if e["type"]=="requestCancel" else (
                "ordinaryOperator" if e["type"]=="submit" else "executionNotice")
            need((e["cut"],e["index"],e["origin"],e["id"],e["type"],e["order"]["orderId"],
                  e["order"]["generation"],e["outcome"],e["reason"],e["actualFillCents"])==
                 (i,idx,orig,expected_edge["id"],expected_edge["type"],expected_edge["orderId"],
                  n(expected_edge["generation"]),expected_edge["outcome"],val(expected_edge["reason"]),n(expected_edge["actualFillCents"])),
                 (profile,i,"real edge identity"))
            need(n(expected_edge["cut"])==i and n(expected_edge["applyIndex"])==idx,(profile,i,"physical preedge index"))
            need(prior is None or e["before"]==prior,(profile,i,"native predecessor binding"))
            prior=e["after"]
            need(snapshot(prior)==(n(expected_edge["heldAfter"]),val(expected_edge["workingAfter"]),n(expected_edge["leavesAfter"]),
                  flag(expected_edge["cancelPendingAfter"]),n(expected_edge["reservedCentsAfter"])),(profile,i,"position/reserve"))
            raw=exact_line(e["exactLedgerLine"]);actual.append(raw);payload.append(e["exactLedgerLine"])
            need(tuple(raw[k] for k in ("schemaVersion","kind","index","line","quoteResult","id","type","orderId","side","units","outcome","reason","originalIndex","position"))==
                 (1,"action",idx,i,q["nativeStatus"],e["id"],e["type"],e["order"]["orderId"],e["commandSide"],e["commandUnits"],
                  e["outcome"],e["reason"],None,prior["held"]),(profile,i,"full native ledger link"))
            f=raw["fill"];need(f==e["actualFill"],(profile,i,"same native fill bytes"))
            if n(expected_edge["actualFillUnits"]):
                need((f["id"],f["orderId"],f["side"],f["units"],f["price"]*100)==
                     (e["id"],e["order"]["orderId"],"buy",n(expected_edge["actualFillUnits"]),n(expected_edge["actualFillCents"])) and
                     q["rawAskCents"]==n(expected_edge["actualFillCents"]),(profile,i,"native own executable side"))
            else:
                need(f is None,(profile,i,"no manufactured fill"))
            if e["type"]=="confirmCancel" and raw["outcome"]=="accepted":
                need(raw["order"]=={"orderId":"TIF-ORDER-A1","side":"buy","original":4,"filled":3,"canceled":1,
                                    "outstanding":0,"lifecycle":"canceled","cancelPending":False},(profile,i,"terminal one-leaf release"))
            if i==4 and e["id"]=="TIF-FILL-SAMECUT":
                need(raw["order"]["cancelPending"]==(scope=="ready-expiry") and
                     (e["index"]==n(expire["sameCutOrdinaryApplyIndex"]) if scope=="ready-expiry" else e["index"]==3),
                     (profile,i,"same actual native execution races order-only cancellation"))
        live=row["after"];snapshot(live)
        need(prior is None and i==1 or live==prior,(profile,i,"no unobserved native mutation"))
    LIVE_NATIVE[profile]=payload
    need(len(actual)==len(edges) and witness["edges"]==events,(profile,"exact actual edges"))
    end=r["terminal"];e=exact_line(end["exactNativeCompleteLine"])
    orders=[{"orderId":f["id"],"side":f["side"],"original":n(f["original"]),"filled":n(f["filled"]),
             "canceled":n(f["canceled"]),"outstanding":n(f["outstanding"]),"lifecycle":f["lifecycle"],"cancelPending":flag(f["cancelPending"])}
            for f in table("final-orders") if scope_of(f,scope)]
    need(e=={"schemaVersion":1,"kind":"complete","index":n(expected["nativeCompleteIndex"]),"quoteSha256":sha(roles["quotes"]),
             "maxQuoteAgeMs":250,"quoteCount":10,"actionCount":n(expected["nativeApplyIncludingRejected"]),
             "fillCount":n(expected["nativeActualFills"]),"position":n(expected["heldUnits"]),"workingOrderId":val(expected["workingId"]),
             "orders":orders},(profile,"actual native Complete"))
    b=end["book"]
    need((end["physicalQuotes"],end["nativeApplyIncludingRejected"],end["actualFills"],end["actualExpiryRequests"],
          end["acceptedCancelConfirmations"],end["globalEntryControlTransitions"],end["grossNativeBuyCostCents"],end["verifiedFlat"],
          b["globalEntryControl"],b["workingTerms"]["order"]["generation"])==
         (n(expected["physicalCuts"]),n(expected["nativeApplyIncludingRejected"]),n(expected["nativeActualFills"]),
          n(expected["actualExpiryCancelRequests"]),n(expected["actualAcceptedCancelConfirmations"]),0,n(expected["actualGrossNativeBuyCostCents"]),
          False,expected["entryControl"],n(expected["workingGeneration"])),(profile,"typed actual ending state"))
    need(b==r["cuts"][-1]["after"] and (b["held"],b["working"]["orderId"],b["buyLeaves"],b["derivedReservedCents"])==
         (n(expected["heldUnits"]),expected["workingId"],n(expected["actualBuyLeaves"]),n(expected["reservedCents"])),(profile,"final known exposure"))
    accepted=end["observedAcceptances"];need(len(accepted)==len(bindings),profile)
    for t in accepted:
        anchored(bindings[t["order"]["orderId"]],t,quotes)

# Native-only detached viable C9 in a separate disposable process. First six actual
# unchanged native wire rows must equal the measured no-expiry arm. Do not call this from the product.
leaf=json.loads(roles["detached/native-limit-absence"])
need(leaf["sourcePlanSha256"]==sha(roles["plans/expiry-not-observed"]) and leaf["quoteSha256"]==sha(roles["quotes"]) and
     leaf["quoteLfSha256"]==sha(quotes[8]),"detached original proof pins")
actions=[]
types={"operatorSubmit":"submit","executionFillNotice":"fill","executionCancelConfirmNotice":"confirmCancel"}
for cut in range(1,9):
    for a in json.loads(frontiers[cut-1])["ordinaryActions"]:
        m={"line":cut,"type":types[a["kind"]],"id":a["actionId"],"orderId":a["order"]["orderId"]}
        if a["side"] is not None:m["side"]=a["side"]
        if a["units"] is not None:m["units"]=a["units"]
        actions.append(m)
actions.append({"line":9,"type":"fill","id":leaf["controlNativeFillId"],"orderId":leaf["expectedBeforeWorking"]["orderId"],"units":leaf["units"]})
test_path=OUT/"detached-native-scenario.json"
test_path.write_text(json.dumps({"schemaVersion":1,"quoteSha256":sha(roles["quotes"]),"actions":actions},separators=(",",":"))+"\n",encoding="ascii")
det=call("detached-native-only",NATIVE,["paper",str(paths["quotes"]),"--scenario",str(test_path),"--max-quote-age-ms","250"]).decode("ascii").splitlines(keepends=True)
need(det[:6]==LIVE_NATIVE["expiry-not-observed"] and len(det)==8,"same real detached prefix, separate state")
f=exact_line(det[-2]);end=exact_line(det[-1]);want=table("case-edges")[0]
need((f["id"],f["orderId"],f["line"],f["outcome"],f["fill"]["price"]*100,f["fill"]["units"],f["position"],
      f["order"]["outstanding"],f["order"]["cancelPending"],end["index"],end["actionCount"],end["fillCount"],end["workingOrderId"])==
     (want["id"],want["orderId"],n(want["cut"]),"accepted",n(want["actualPriceCents"]),n(want["quantity"]),n(want["heldAfter"]),
      0,False,n(want["nativeCompleteIndex"]),7,4,None),"native itself has no product limit")

bad=[]
for path in sorted(LITERAL.glob("negative_*.jsonl")):
    bad.extend(map(json.loads,path.read_bytes().splitlines()))
error=(LITERAL/"refuse.stderr").read_bytes()
for row in bad:
    raw=roles.copy(); loc=paths.copy()
    dest=OUT/("input-"+row["id"]);dest.mkdir()
    for i,x in enumerate(row["replace"]):
        b=x["content"].encode("ascii")
        need((len(b),sha(b))==(x["bytes"],x["sha256"]),row["id"])
        p=dest/f"{i}.wire";p.write_bytes(b);raw[x["role"]]=b;loc[x["role"]]=p
    args=args_for("expiry-receiver-equal",raw,loc)
    need(call("outer-"+row["id"],STUDY,["rehearse",*args],2,error)==b"",row["id"])
    seen=json.loads(call("inner-"+row["id"],WITNESS,["semantic-rebound",STUDY,*args],2))
    need(seen=={"edges":[],"report":None},(row["id"],"zero actual expiry and ordinary, no partial"))
other=args_for("expiry-not-observed",roles,paths)
other[-1]=sha(roles["plans/expiry-receiver-equal"])
need(call("other-real-plan-pin",STUDY,["rehearse",*other],2,error)==b"","wrong authorized pin")
need(call("no-bypass-normal-cli",STUDY,["semantic-rebound"],2,error)==b"","no semantic or detached CLI bypass")
need(len(bad)==14 and sum(a["terminal"]["nativeApplyIncludingRejected"] for a in REPORTS.values())==20 and
     sum(a["terminal"]["actualFills"] for a in REPORTS.values())==9,"frozen full totals")
print("3 profiles / 30 actual quotes / 20 native Apply / 9 genuine fills / 2 expiry requests / 2 confirmations / 3 Complete; "
      "14 rebound zero actual edges, 1 separate native no-limit witness and zero global control.")
