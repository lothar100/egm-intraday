#!/usr/bin/env python3
"""Compare closed real runs to the separately authored reducing-exit V2 lock."""
import csv
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

host, product, witness, destination = sys.argv[1:]
data = Path(__file__).resolve().parent / "funded-fenced-reducing-exit"
out = Path(destination)
out.mkdir(mode=0o700)
route = "rehearse-funded-fenced-reducing-exit"
refusal = b"Invalid sealed synthetic funded fenced reducing exit evidence.\n"

def need(test, note):
    if not test:
        raise AssertionError(note)

def sha(raw):
    return sha256(raw).hexdigest()

def closed(kind, count, expected):
    directory = data / kind
    members = {}
    for file in sorted(directory.rglob("*")):
        need(not file.is_symlink(), file)
        if file.is_file():
            raw = file.read_bytes()
            members[file.relative_to(directory).as_posix()] = (file, raw, sha(raw))
    roster = "".join(f"{n}\t{len(b)}\t{h}\n" for n, (_, b, h) in sorted(members.items())).encode("ascii")
    need(len(members) == count and sha(roster) == expected, (kind, len(members), sha(roster)))
    (out / f"{kind}-checked.tsv").write_bytes(roster)
    return members

inputs = closed("inputs", 29, "05e6349da51a457c0486315213d5a0db629a6f8b72a170523c126f1fc4cb22e8")
faults = closed("negative", 51, "4f7488a40013ac2525bb545f58b723e9b01ad5a0bae18480fd14bb00e46db5ab")
oracles = closed("oracle", 18, "c1f8a4c80f0b75de8d98a0b25d0633bb75580719ca7c7b3a4edc3b5ec868645f")

def parse(x):
    return json.loads(x, parse_float=Decimal)

def physical(raw):
    need(type(raw) is bytes and raw.endswith(b"\n") and raw.count(b"\n") == 1, raw)
    return parse(raw)

def table(name):
    return list(csv.DictReader(StringIO(oracles[name + ".tsv"][1].decode("ascii")), delimiter="\t"))

def ordinal(name, column):
    return {int(r[column]): r for r in table(name)}

def read_value(x):
    return None if x == "null" else int(x)

def prove(tag, asm, arguments, expected=0, stderr=b""):
    r = subprocess.run([host, asm, *map(str, arguments)], capture_output=True, timeout=30)
    for label, raw in (("stdout",r.stdout),("stderr",r.stderr),("status",f"{r.returncode}\n".encode("ascii"))):
        (out / (tag + "." + label)).write_bytes(raw)
    need((r.returncode,r.stderr)==(expected,stderr),(tag,r.returncode,r.stderr,r.stdout[:150]))
    return r.stdout

def command(plan, mapping):
    p = physical(plan[1])
    need(len(p["roles"]) == len(mapping) == 22 and set(w["role"] for w in p["roles"]) == mapping.keys(), p["profile"])
    # The one frozen ordered-role fault is rebound in *its* physical order,
    # so all bytes/pins succeed and the product's role-order check refuses it.
    result = []
    for r in p["roles"]:
        path, raw, pin = mapping[r["role"]]
        need(len(raw)==r["bytes"] and pin==r["sha256"],r)
        result.extend((path,pin))
    return [*result,plan[0],plan[2]]

def edge(kind, book, cut, action=None):
    return dict(kind=kind,participant=book,cut=cut,action=action)

def state_tuple(value):
    w = value["working"]
    return (value["held"], value["actualPaidCents"], w["outstanding"] if w and w["side"]=="buy" else 0,
            value["workingCommitmentCents"])

def local_exact(row, local, state_a, state_b, active):
    pairs = (("held",state_a["held"],"Aheld"), ("paid",local["originalNativePaidCents"],"AoriginalTracedPaid"),
             ("leaves",local["workingSellLeaves"],"AworkingSellLeaves"),("consumed",local["basisConsumedCents"],"ABasisConsumed"),
             ("proceeds",local["ownProceedsCents"],"AOwnProceeds"),("residual",local["localResidualBasisCents"],"ALocalResidualBasis"),
             ("gross",local["grossOnlyCents"],"AGrossOnly"),("cash",local["globalSpendableCents"],"AGlobalSpendable"))
    for name, got, col in pairs:
        need(got==read_value(row[col]),(name,got,row[col]))
    need(state_a["actualPaidCents"]==local["originalNativePaidCents"] and state_a["workingCommitmentCents"]==0, state_a)
    need(state_tuple(state_b)==tuple(int(row[k]) for k in ("Bheld","BOriginalPaid","BworkingBuyLeaves","BworkingCents")),state_b)
    need((active or "none")==row["actualSellEdge"], active)

def receipt(witnessed, raw_expected=None):
    raw = witnessed["rawLine"].encode("ascii")
    row = physical(raw)
    need(row["id"]==witnessed["actionId"] and row["line"]==witnessed["cut"] and row["outcome"]=="accepted",row)
    need(raw_expected is None or raw==raw_expected,(witnessed["actionId"],sha(raw)))
    need(witnessed["after"]["held"]==row["position"] and witnessed["after"]["lastNativeOrder"]==row["order"], witnessed)
    return row

quotes = {(r["book"],int(r["physical"])):r for r in table("owned-quote-LF-joins")}
prefix = ordinal("prefix-cut-state","cut")
prior_a = ordinal("unchanged-A-prior-native","cut")
post = {(r["profile"],int(r["cut"])):r for r in table("post-cuts-owned-economics")}
member = {(r["profile"],int(r["cut"])):r for r in table("membership-gate-and-causal-outcomes")}
causal = ordinal("causal-owned-A-edges","cut")
b_exact = oracles["unchanged-B-pre-fence-and-own-fill.jsonl"][1].splitlines(keepends=True)
s_exact = oracles["actual-expected-A-sell.jsonl"][1].splitlines(keepends=True)
actual_totals = dict.fromkeys(table("actual-underlying-edge-totals")[0],0)
configs = {}
reports = {}
earlier = {}
for line in inputs["plan-roster.tsv"][1].decode("ascii").splitlines():
    profile, pin, *roles = line.split("\t")
    role_map = {k:inputs[n] for k,n in (x.split("=",1) for x in roles)}
    enrolled = inputs["plans/"+profile]
    need(enrolled[2]==pin, profile)
    configs[profile] = (enrolled,role_map)
    args = command(enrolled,role_map)
    stdout = prove(profile+".public",product,[route,*args])
    observed = physical(prove(profile+".witness",witness,["measured",product,*args]))
    need(stdout==observed["report"].encode("ascii"),profile)
    report = reports[profile] = physical(stdout)
    expected_trace = [edge("construct","A",0),edge("construct","B",0)]
    a_rows = earlier[profile] = []
    b_rows = []
    roster = {"A": [], "B": []}
    need(report["schemaVersion"]==1 and report["domain"]=="egm-synthetic-funded-fenced-reducing-exit-v1/result" and
         report["profile"]==profile and report["syntheticOnly"] is True and report["executionAuthority"] is False and
         report["authorizedOpeningCapCents"]==1889 and len(report["cuts"])==10 and
         len(report["ownedReductionCuts"])==3 and len(report["terminals"])==2,profile)
    framed = [parse(x) for x in role_map["frontiers"][1].splitlines()]
    raw_quote = {k:role_map[k+"/quotes"][1].splitlines(keepends=True) for k in "AB"}
    for cut, frame in enumerate(report["cuts"],1):
        need(frame["cut"]==cut and frame["terminal"] is (cut==10) and len(frame["nativeBooks"])==2 and
             frame["receiverOffsetTicks"]==framed[cut-1]["cohortReceiverOffsetTicks"],frame)
        states = {}
        for party,native in zip("AB",frame["nativeBooks"],strict=True):
            l = raw_quote[party][cut-1]
            source = physical(l)
            q = quotes[party,cut]
            f = framed[cut-1]["quotes"]["AB".index(party)]
            s = native["quote"]
            need(native["participant"]==party==f["participant"] and source["sequence"]==cut==int(q["logical"]) and
                 f["market"]["instrument"]==source["instrument"] and f["market"]["quoteSource"]==source["source"] and
                 source["bid"]*100==int(q["bidCents"])==s["bidCents"] and source["ask"]*100==int(q["askCents"])==s["askCents"] and
                 s["result"]==q["quoteResult"] and s["event"]==int(q["event"]) and s["receiver"]==int(q["received"])==frame["receiverOffsetTicks"] and
                 sha(l)==s["rawLfSha256"]==f["rawQuoteLfSha256"]==q["quoteLF"],(profile,party,cut,s))
            expected_trace.append(edge("quote",party,cut))
            states[party]=native["state"]
            actual_totals["pairedQuoteJoins"]+=1
        correction=frame["corrections"]
        prior=frame["priorObservedCorrection"]
        if cut==6:
            need(correction["coverage"]["throughInclusive"]==9999999 and correction["coverage"]["logicalHighwater"]==0 and
                 correction["first"] is None and correction["repeat"] is None and prior is None and
                 "AMF-CORRECTION1" not in json.dumps(frame,default=str),correction)
        elif cut==7:
            need(correction["coverage"]["throughInclusive"]==10999999 and correction["coverage"]["logicalHighwater"]==1 and
                 correction["first"]["physicalReceiptOffsetTicks"]==10000000 and correction["repeat"]["physicalReceiptOffsetTicks"]==10850000 and
                 correction["first"]["amendment"]==correction["repeat"]["amendment"] and
                 correction["first"]["amendment"]["correctedPriceCents"]==104 and prior is None,correction)
            expected_trace.append(edge("fence",None,7,"AMF-CORRECTION1"))
        elif cut in (8,9):
            need(correction is None and prior==report["cuts"][6]["corrections"],frame)
        else:
            need(correction is None and prior is None,cut)
        if cut <= 7:
            p=prefix[cut]
            need(frame["policyStatus"]==p["policyStatus"],p)
            expected=None if p["GlobalRoom"]=="null" else dict(zip(
              ("paidCents","workingCents","fundedCents","roomCents"),(int(p[k]) for k in ("GlobalCentsPaid","GlobalWorking","GlobalFunded","GlobalRoom"))))
            need(frame["final"]==expected and
                 state_tuple(states["A"])[:3]==tuple(int(p[k]) for k in ("Aheld","AOriginalNativePaid","AworkingBuyLeaves")) and
                 state_tuple(states["B"])==tuple(int(p[k]) for k in ("Bheld","BActualPaid","BworkingBuyLeaves","BworkingCents")),frame)
            need(all(token not in json.dumps(frame,default=str) for token in
                ("AMF-SELL-A8","AMF-A-REDUCTION-MANDATE","AMF-SELLFILL-A9","AMF-SELL-CAPACITY-A9","AMF-ORDER-AEXIT8")),cut)
        else:
            need(frame["policyStatus"]==post[profile,cut]["policyStatus"],frame)
        if cut>=7:
            need(all(frame[k] is None for k in ("beforeLocal","afterLocal","final","newCandidate")),frame)
        pending = frame["newCandidate"]
        if cut in (2,6):
            party="A" if cut==2 else "B"
            qty=9 if cut==2 else 12
            need(pending["participant"]==party and pending["disposition"]=="admitted" and pending["approvedLimitCents"]==105 and
                 pending["sizing"]["roundedUnits"]==str(qty) and pending["grid"]["exactOrderNominalCents"]==qty*105,pending)
            expected_trace.extend((edge("consume",party,cut,pending["intentId"]),edge("evaluate",party,cut,pending["intentId"])))
        else:
            need(pending is None,frame)
        if cut in prior_a:
            p=prior_a[cut]
            witnessed=pending["edge"] if cut==2 else frame["local"]["edge"]
            anchor={4:"original-A-first-fill.jsonl",5:"original-A-closed-buy.jsonl"}.get(cut)
            row=receipt(witnessed,oracles[anchor][1] if anchor else None)
            need(witnessed["participant"]=="A" and row["id"]==p["action"] and row["index"]==int(p["index"]) and row["type"]==p["type"] and
                 row["orderId"]==p["orderId"] and row["quoteResult"]==p["quoteResult"] and row["order"]["lifecycle"]==p["nativeWorkingLifecycle"] and
                 row["order"]["filled"]==int(p["ordFilled"]) and row["order"]["canceled"]==int(p["ordCanceled"]) and
                 row["order"]["outstanding"]==int(p["ordLeaves"]) and row["order"]["cancelPending"] is (p["pending"]=="true") and
                 (row["fill"]["price"]*100 if row["fill"] else None)==read_value(p["nativeFillPriceCents"]) and
                 row["position"]==int(p["knownHeld"]) and witnessed["after"]["actualPaidCents"]==int(p["observedPaid"]),row)
            expected_trace.append(edge("apply","A",cut,row["id"]))
            a_rows.append(witnessed["rawLine"])
            roster["A"].append(row)
        elif cut!=2:
            need(frame["local"] is None,frame)
        if cut in (6,7):
            witnessed=pending["edge"] if cut==6 else frame["bOwned"][0]["edge"]
            row=receipt(witnessed,b_exact[cut-6])
            need(witnessed["participant"]=="B",witnessed)
            expected_trace.append(edge("apply","B",cut,row["id"]))
            b_rows.append(witnessed["rawLine"].encode("ascii"))
            roster["B"].append(row)
        need(len(frame["bOwned"])==(1 if cut==7 else 0),frame)
        if cut<8:
            continue
        own=report["ownedReductionCuts"][cut-8]
        need(own["cut"]==cut,own)
        witness_edge=own["edge"]
        active=witness_edge["actionId"] if witness_edge else None
        local_exact(post[profile,cut],own["localEconomics"],states["A"],states["B"],active)
        if cut==10:
            need(all(own[k] is None for k in ("membership","mandateObserved","capacityOffered","disposition","edge")),own)
            continue
        m=member[profile,cut]
        need(own["membership"]==m["currentDecisionEvidence"] and own["disposition"]==m["reductionStageResult"] and
             (active or "none")==m["actualSellNative"] and
             own["mandateObserved"] is ((m["mandateOrOffer"]!="none") if cut==8 else None) and
             own["capacityOffered"] is ((m["mandateOrOffer"]!="none") if cut==9 else None),own)
        if witness_edge is None:
            need(own["acceptedSale"] is None,own)
            continue
        c=causal[cut]
        row=receipt(witness_edge,s_exact[cut-8])
        q=frame["nativeBooks"][0]["quote"]
        terms=own["acceptedSale"]
        need(witness_edge["participant"]=="A" and row["index"]==int(c["actualIndex"]) and row["type"]==c["type"] and
             row["id"]==c["actualId"] and row["units"]==int(c["actualUnits"]) and q["event"]==int(c["actualOwnSource"]) and
             q["receiver"]==int(c["actualOwnReceiver"]) and q["bidCents"]==int(c["readyOwnBidCents"]) and
             int(c["ordinaryNewBuyCutoff"])<=q["event"]<=q["receiver"]<int(c["localReducingEndExclusive"]) and
             witness_edge["before"]["held"]==int(c["localPositionBefore"]) and witness_edge["after"]["held"]==int(c["localPositionAfter"]),row)
        need(terms["intent"]=="AMF-REDUCE-A8" and terms["authority"]=="AMF-A-REDUCTION-MANDATE" and
             terms["order"]=={"orderId":"AMF-ORDER-AEXIT8","generation":2} and terms["nativeId"]=="AMF-SELL-A8" and
             terms["index"]==5 and terms["cut"]==8 and terms["receiptPin"]==sha(s_exact[0]) and
             terms["receiver"]==13600000 and terms["quotePin"]==sha(raw_quote["A"][7]),terms)
        if cut==9:
            need(q["event"]>terms["receiver"] and q["receiver"]>terms["receiver"] and row["fill"]["side"]=="sell" and
                 row["fill"]["price"]*100==int(c["sellFillNativePriceCents"])==94 and q["askCents"]==101 and
                 frame["nativeBooks"][1]["quote"]["bidCents"]==109, row)
        expected_trace.append(edge("apply","A",cut,active))
        roster["A"].append(row)
    need(b_rows==b_exact and report["cuts"][6]["nativeBooks"][1]["state"]==report["cuts"][-1]["nativeBooks"][1]["state"],profile)
    terminals = {"A":"actual-expected-A-Complete-"+("reduce" if profile=="owned-reduce-two" else "no-mandate")+".jsonl",
                 "B":"actual-expected-B-Complete-both.jsonl"}
    for party, terminal in zip("AB",report["terminals"],strict=True):
        t=terminal["rawComplete"].encode("ascii")
        need(t==oracles[terminals[party]][1] and terminal["participant"]==party and
             terminal["final"]==report["cuts"][-1]["nativeBooks"]["AB".index(party)]["state"],(profile,party,sha(t)))
        expected_trace.append(edge("complete",party,10))
    need(observed["edges"]==expected_trace,(profile,observed["edges"],expected_trace))
    events=roster["A"]+roster["B"]
    actual_totals["allFills"]+=sum(r["fill"] is not None for r in events)
    actual_totals["allCancelRequests"]+=sum(r["type"]=="requestCancel" for r in events)
    actual_totals["allCancelConfirms"]+=sum(r["type"]=="confirmCancel" for r in events)
    actual_totals["ownSellSubmit"]+=sum(r["type"]=="submit" and r["side"]=="sell" for r in events)
    actual_totals["ownSellFill"]+=sum(r["fill"] is not None and r["fill"]["side"]=="sell" for r in events)
    for field,k in (("bookConstruct","construct"),("quoteObserve","quote"),("allApply","apply"),("complete","complete"),
                    ("oldEntriesConsumedAndEvaluated","evaluate"),("globalControls","control")):
        actual_totals[field]+=sum(e["kind"]==k for e in observed["edges"])
    need(sum(e["kind"]=="consume" for e in observed["edges"])==2,profile)
    actual_totals["profiles"]+=1

need(reports["owned-reduce-two"]["cuts"][:7]==reports["no-reducing-authority"]["cuts"][:7], "whole causal C1–7 prefix")
need(len({tuple(x) for x in earlier.values()})==1, "earlier actual A rows across all three")
for control in table("membership-observer-boundaries"):
    args=[control[k] for k in ("priorApprovalEndExclusive","priorApprovalReceipt","ownQuoteEvent","ownQuoteReceive")]
    expected=(b"approved\n" if control["expectedCurrentApproval"]=="true" else b"membershipUnavailable\n")
    actual=prove("boundary."+control["testOnlySource"],witness,["membership-boundary",product,*args])
    need(actual==expected,control)

expected_faults = {x["case"]:x for x in table("rebound-zero-edges")}
for line in faults["cases/index.jsonl"][1].splitlines(keepends=True):
    n=physical(line); case=n["case"]
    need(case in expected_faults,case)
    plan, old = configs[n["profile"]]
    mapping=dict(old)
    for replacement in n["replacementRoles"]:
        file=faults[replacement["path"]]
        need(file[2]==replacement["sha256"] and len(file[1])==replacement["bytes"],replacement)
        mapping[replacement["role"]]=file
    pinned=faults[n["planPath"]]
    need(pinned[2]==n["planSha256"] and pinned[2]!=plan[2],case)
    invoked=command(pinned,mapping)
    outer=prove(case+".public",product,[route,*invoked],expected=2,stderr=refusal)
    semantic=physical(prove(case+".measured",witness,["semantic-rebound",product,*invoked],expected=2))
    need(outer==b"" and semantic=={"edges":[],"report":None},(case,semantic))
    del expected_faults[case]
    actual_totals["malformedScopes"]+=1
need(not expected_faults, expected_faults)
expected_totals={k:int(v) for k,v in table("actual-underlying-edge-totals")[0].items()}
need(actual_totals==expected_totals,(actual_totals,expected_totals))
(out/"measured-totals.json").write_text(json.dumps(actual_totals,sort_keys=True)+"\n",encoding="ascii")
print("Owned reducing exit: 3 profiles, 60 actual quotes, 20 actual Apply, 7 fills, 6 Complete; 22 full preflight zeros.")
