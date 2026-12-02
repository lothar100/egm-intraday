#!/usr/bin/env python3
"""Independent locked in-flight amendment guard; literal oracles never enter the study."""
import csv
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

host, product, witness, destination = sys.argv[1:]
out = Path(destination)
out.mkdir(mode=0o700)
root = Path(__file__).resolve().parents[1]
fixtures = root / "fixtures/synthetic-funded-inflight-amendment-v1"
tests = root / "tests/funded_inflight_amendment_literal"
rehearse = "rehearse-funded-inflight-amendment"
refusal = b"Invalid sealed synthetic funded in-flight amendment evidence.\n"


def need(p, note):
    if not p:
        raise AssertionError(note)


def sha(data):
    return sha256(data).hexdigest()


def capture(path, directory, count, expected):
    body = path.read_bytes()
    need(sha(body) == expected and body.endswith(b"\n"), path)
    collection = {}
    for line in body.decode("ascii").splitlines():
        rel, count_bytes, pin = line.split("\t")
        member = directory / rel
        got = member.read_bytes()
        need(rel not in collection and len(got) == int(count_bytes) and sha(got) == pin, rel)
        collection[rel] = (member, got, pin)
    need(len(collection) == count, path)
    return collection


inputs = capture(fixtures / "manifest.tsv", fixtures / "roles", 26,
                 "e0986c4a8fb90054b7aa6ea9f5a8ae3deaa1132437fb0c73c08a5489950054b7")
faults = capture(tests / "negative-manifest.tsv", tests / "negative", 51,
                 "7c1637abd9c157bd41008ca435f563d6587ba4dd47b3c7550fe8e997d724a82f")
oracle = capture(tests / "oracle-manifest.tsv", tests / "oracle", 14,
                 "df294b5804c85520cb225c5cb1cf03849c399f0bcd51b4d65648995c6ea27329")


def as_json(b):
    return json.loads(b, parse_float=Decimal)


def rows(n):
    return list(csv.DictReader(StringIO(oracle[n + ".tsv"][1].decode("ascii")), delimiter="\t"))


def at_cut(data, key):
    return {int(v[key]): v for v in data}


def physical_line(s):
    need(type(s) is str and s.endswith("\n") and s.count("\n") == 1, s)
    return as_json(s)


def value(s):
    return None if s == "null" else int(s)


def command(plan, mapping):
    p = as_json(plan[1])
    need(len(p["roles"]) == 21 and set(w["role"] for w in p["roles"]) == mapping.keys(), p["profile"])
    out = []
    for r in p["roles"]:
        path, b, pin = mapping[r["role"]]
        need(len(b) == r["bytes"] and pin == r["sha256"], r)
        out.extend((path, pin))
    return [*out, plan[0], plan[2]]


def invoke(tag, asm, args, expected=0, error=b""):
    r = subprocess.run([host, asm, *map(str, args)], capture_output=True, timeout=30)
    for label, data in (("stdout",r.stdout),("stderr",r.stderr),("status",f"{r.returncode}\n".encode("ascii"))):
        (out / (tag+"."+label)).write_bytes(data)
    need((r.returncode,r.stderr)==(expected,error), (tag,r.returncode,r.stdout[:100],r.stderr))
    return r.stdout


def edge(kind, book, cut, action=None):
    return dict(kind=kind,participant=book,cut=cut,action=action)


def cents(amounts):
    return dict(zip(("paidCents","workingCents","fundedCents","roomCents"),amounts))


def evidence_record(row):
    fields = ("globalPaid","globalWorking","globalFunded","globalRoom")
    return None if row[fields[0]]=="null" else cents(int(row[k]) for k in fields)


pre = at_cut(rows("matched-prefix-states"), "cut")
a_actions = at_cut(rows("original-A-native-actions"), "cut")
post = {(r["profile"],int(r["cut"])):r for r in rows("post-fence-honest-scopes")}
bound = {(r["profile"],int(r["cut"]),int(r["slot"])):r for r in rows("B-actual-boundary")}
quote_joins = {(r["participant"],int(r["physical"])):r for r in rows("owned-quote-joins")}
all_calls = []
configs = {}
reports = {}
joins = fills = requests = confirms = 0
for line in inputs["plan-roster.tsv"][1].decode("ascii").splitlines():
    profile, seal, *alias = line.split("\t")
    data = {k:inputs[r] for k,r in (s.split("=",1) for s in alias)}
    plan = inputs["plans/"+profile]
    need(plan[2]==seal, profile)
    configs[profile] = (plan,data)
    args = command(plan,data)
    run = invoke(profile+".public",product,[rehearse,*args])
    used = as_json(invoke(profile+".measured",witness,["measured",product,*args]))
    need(used["report"].encode("ascii")==run,profile)
    rpt = reports[profile] = physical_line(run.decode("ascii"))
    need(rpt["profile"] == profile and rpt["schemaVersion"] == 1 and rpt["syntheticOnly"] is True and
         rpt["executionAuthority"] is False and rpt["authorizedOpeningCapCents"] == 1889 and len(rpt["cuts"]) == 9 and
         rpt["portfolio"]["policyDomain"] == "fictionalAcquisitionPrincipalWithCorrectionFence",rpt)
    wire_b = oracle["native-B-"+profile+".jsonl"][1].splitlines(keepends=True)
    fences = [as_json(s) for s in data["frontiers"][1].splitlines()]
    rquotes = {k:data[k+"/quotes"][1].splitlines(keepends=True) for k in "AB"}
    call_trace = [edge("construct",k,0) for k in "AB"]
    a_order = b_order = None
    bidx = 0

    def b_action(cut,slot,evt):
        raw = evt["rawLine"].encode("ascii")
        exact = bound[profile,cut,slot]
        expected = as_json(wire_b[bidx])
        need(raw==wire_b[bidx] and evt["actionId"]==exact["actualID"]==expected["id"] and
             evt["participant"]=="B" and evt["cut"]==cut and expected["index"]==int(exact["actualIndex"]),evt)
        for side in ("Before","After"):
            k = side.lower()
            p = evt[k]
            terms = p["actualAccepted"]
            need(p["held"]==int(exact["ownedHeld"+side]) and p["actualPaidCents"]==int(exact["paid"+side]) and
                 p["workingCommitmentCents"]==int(exact["working"+side]),(exact,p))
            need((p["working"]["cancelPending"] if p["working"] else False) is (exact["pending"+side]=="true"), p)
            if terms is not None:
                need(terms["participant"]=="B" and terms["owner"]["owner"]=="synthetic-amend-fence-owner-b" and
                     terms["nativeId"]=="AMF-SUBMIT-B6" and terms["order"]==dict(orderId="AMF-ORDER-B6",generation=4) and
                     terms["limitCents"]==105 and terms["event"]==9800000 and terms["receiver"]==10000000 and
                     terms["rawQuoteLfSha256"]==sha(rquotes["B"][5]),terms)
        need(evt["before"]["lastNativeOrder"]==b_order and evt["after"]["lastNativeOrder"]==expected["order"],evt)
        need((expected["fill"]["price"]*100 if expected["fill"] else None)==value(exact["fillPriceIfActualCents"]),expected)
        if expected["type"]=="confirmCancel":
            need(expected["fill"] is None and evt["before"]["workingCommitmentCents"]-evt["after"]["workingCommitmentCents"]==945 and
                 evt["before"]["actualPaidCents"]==evt["after"]["actualPaidCents"]==300 and
                 evt["before"]["held"]==evt["after"]["held"]==3,evt)
        if expected["type"]=="requestCancel":
            need(evt["before"]["workingCommitmentCents"]==evt["after"]["workingCommitmentCents"]==1260 and
                 evt["before"]["actualPaidCents"]==evt["after"]["actualPaidCents"]==0,evt)
        call_trace.append(edge("apply","B",cut,expected["id"]))
        return expected["order"], expected["type"]

    for cut,row in enumerate(rpt["cuts"],1):
        need(row["cut"]==cut and row["terminal"] is (cut==9) and row["receiverOffsetTicks"]==fences[cut-1]["cohortReceiverOffsetTicks"],row)
        states={k:entry["state"] for k,entry in zip("AB",row["nativeBooks"])}
        need(len(row["nativeBooks"])==2, row)
        for i,k in enumerate("AB"):
            call_trace.append(edge("quote",k,cut))
            shown=row["nativeBooks"][i]
            seen=shown["quote"]
            q=rquotes[k][cut-1]; raw=as_json(q)
            j=quote_joins[k,cut]; front=fences[cut-1]["quotes"][i]
            need(shown["participant"]==front["participant"]==k and raw["sequence"]==front["physicalQuoteLine"]==int(j["logical"])==cut and
                 raw["instrument"]==front["market"]["instrument"] and raw["source"]==front["market"]["quoteSource"] and
                 sha(q)==seen["rawLfSha256"]==j["sha256LF"]==front["rawQuoteLfSha256"] and
                 seen["result"]==j["verdict"] and seen["event"]==int(j["event"]) and
                 seen["receiver"]==int(j["receipt"])==row["receiverOffsetTicks"] and seen["askCents"]==raw["ask"]*100,shown)
            joins += 1
        e=pre[cut] if cut<=6 else post[profile,cut]
        need(row["policyStatus"]==e["policyStatus"] and row["final"]==evidence_record(e),row)
        current=row["corrections"]; prior=row["priorObservedCorrection"]
        if cut==6:
            need(current["coverage"]["throughInclusive"]==9999999 and current["coverage"]["logicalHighwater"]==0 and
                 current["first"] is None and current["repeat"] is None and prior is None,current)
            need("AMF-CORRECTION1" not in json.dumps(row),row)
        elif cut==7:
            need(current["coverage"]["throughInclusive"]==10999999 and current["coverage"]["logicalHighwater"]==1 and prior is None,current)
            first,repeat=current["first"],current["repeat"]
            need(first["physicalReceiptOffsetTicks"]==10000000 and repeat["physicalReceiptOffsetTicks"]==10850000 and
                 first["physicalOrdinal"]==1 and repeat["physicalOrdinal"]==2 and first["amendment"]==repeat["amendment"],current)
            need(first["amendment"]["parentId"]=="AMF-FILL-A" and first["amendment"]["correctedPriceCents"]==104 and
                 first["amendment"]["correctedWholeUnits"]==3,first)
            call_trace.append(edge("fence",None,7,"AMF-CORRECTION1"))
        elif cut==8:
            need(current is None and prior==rpt["cuts"][6]["corrections"],row)
        else:
            need(current is None and prior is None,row)
        if cut>6:
            need(all(row[x] is None for x in ("beforeLocal","afterLocal","final","newCandidate")),row)
        if cut in (2,6):
            booking="A" if cut==2 else "B"
            cand=row["newCandidate"]; cid="AMF-INTENT-"+booking+str(cut)
            needed_qty=9 if cut==2 else 12
            need(cand["intentId"]==cid and cand["disposition"]=="admitted" and cand["approvedLimitCents"]==105 and
                 cand["sizing"]["roundedUnits"]==str(needed_qty) and cand["grid"]["exactOrderNominalCents"]==needed_qty*105,cand)
            call_trace.extend((edge("consume",booking,cut,cid),edge("evaluate",booking,cut,cid)))
        else:
            need(row["newCandidate"] is None,row)
        if cut in a_actions:
            ar=a_actions[cut]; er=row["newCandidate"]["edge"] if cut==2 else row["local"]["edge"]
            d=physical_line(er["rawLine"])
            need(er["participant"]=="A" and er["actionId"]==ar["action"]==d["id"] and d["index"]==int(ar["index"]) and
                 d["type"]==ar["type"] and d["outcome"]=="accepted" and d["quoteResult"]==ar["quoteResult"] and
                 int(ar["ordLeaves"])==d["order"]["outstanding"] and int(ar["ordFilled"])==d["order"]["filled"] and
                 int(ar["ordCanceled"])==d["order"]["canceled"] and d["order"]["cancelPending"] is (ar["pending"]=="true") and
                 d["position"]==int(ar["knownHeld"]) and er["after"]["actualPaidCents"]==int(ar["observedPaid"]) and
                 er["before"]["lastNativeOrder"]==a_order and er["after"]["lastNativeOrder"]==d["order"],d)
            if cut==4:
                need(er["rawLine"].encode("ascii")==oracle["expected-original-A-native-fill.jsonl"][1],d)
            call_trace.append(edge("apply","A",cut,d["id"]))
            a_order=d["order"]
            fills+=d["type"]=="fill"; requests+=d["type"]=="requestCancel"; confirms+=d["type"]=="confirmCancel"
        else:
            need(row["local"] is None,row)
        if cut==6:
            need(row["nativeBooks"][1]["quote"]["event"]==9800000 and row["nativeBooks"][1]["quote"]["receiver"]==10000000,row)
            b_order,kind=b_action(6,1,row["newCandidate"]["edge"])
            need(kind=="submit" and row["bOwned"]==[],row); bidx+=1
        else:
            n=sum(k[0]==profile and k[1]==cut for k in bound)
            need(len(row["bOwned"])==n,row)
            for slot,local in enumerate(row["bOwned"],1):
                need(local["disposition"]=="accepted",local)
                b_order,kind=b_action(cut,slot,local["edge"])
                need(kind==local["type"],local)
                bidx += 1
                fills+=kind=="fill"; requests+=kind=="requestCancel"; confirms+=kind=="confirmCancel"
        for book, order in (("A",a_order),("B",b_order)):
            state=states[book]
            sample=e["Aheld" if book=="A" else "Bheld"],e["Apaid" if book=="A" else "Bpaid"]
            need(state["held"]==int(sample[0]) and state["actualPaidCents"]==int(sample[1]) and
                 state["lastNativeOrder"]==order and state["working"]==(order if order and order["outstanding"] else None),state)
        if cut>=7:
            need(states["B"]["workingCommitmentCents"]==int(e["BworkingCents"]) and
                 states["B"]["lastNativeOrder"]["outstanding"]==int(e["Bleaves"]) and
                 states["B"]["lastNativeOrder"]["canceled"]==int(e["Bcancelled"]) and
                 states["B"]["lastNativeOrder"]["cancelPending"] is (e["Bpending"]=="true"),row)
    need(bidx==len(wire_b),profile)
    for i,book in enumerate("AB"):
        entry=rpt["terminals"][i]
        k="native-A-Complete.jsonl" if book=="A" else "native-B-Complete-"+("request" if profile=="request-fill-confirm" else "open")+".jsonl"
        need(entry["participant"]==book and entry["rawComplete"].encode("ascii")==oracle[k][1] and
             entry["final"]==rpt["cuts"][-1]["nativeBooks"][i]["state"],entry)
        call_trace.append(edge("complete",book,9))
    need(used["edges"]==call_trace, (profile,used["edges"],call_trace))
    all_calls.extend(used["edges"])

need(reports["request-fill-confirm"]["cuts"][:6]==reports["fill-no-request"]["cuts"][:6],"matched causal prefix")
need("AMF-BREQ7" not in json.dumps(reports["fill-no-request"]),"spurious inferred cancel request")
tie=rows("strict-own-source-witness")[1]
tied=faults["cases/coherently-bound-ready-source-tie/B/quotes"][1].splitlines(keepends=True)[6]
need(sha(tied)==tie["rawB7LfSha256"] and tie["thenOwnSource"]==tie["actualB6Receiver"] and tie["thenOwnReceipt"]=="11000000",tie)
case_rows=[as_json(x) for x in faults["cases/index.jsonl"][1].splitlines()]
neg={r["case"]:r for r in rows("malformed-actual-zero")}
need(set(neg)=={x["case"] for x in case_rows},case_rows)
for case in case_rows:
    key=case["case"]; sel=faults[case["planPath"]]; need(sel[2]==case["planSha256"],case)
    _, known=configs[case["profile"]]
    spec=known.copy()
    for replacement in case["replacementRoles"]:
        r=faults[replacement["path"]]
        need(len(r[1])==replacement["bytes"] and r[2]==replacement["sha256"],replacement)
        spec[replacement["role"]]=r
    args=command(sel,spec)
    need(invoke(key+".refusal",product,[rehearse,*args],2,refusal)==b"",key)
    actual=as_json(invoke(key+".zero",witness,["semantic-rebound",product,*args],2))
    need(actual==dict(edges=[],report=None), (key,actual))
counts=rows("underlying-edge-totals")[0]
actual=[len(reports),joins,*(sum(e["kind"]==k for e in all_calls) for k in ("construct","quote","apply")),
        fills,requests,confirms,*(sum(e["kind"]==k for e in all_calls) for k in ("complete","consume","evaluate","control")),len(case_rows)]
need(actual==list(map(int,counts.values())), (actual,counts))
print("In-flight owned amendment focused PASS: "+"/".join(map(str,actual))+
      " (profiles/joins/books/quotes/applies/fills/requests/confirms/complete/consumed/evaluated/global/refusal).")
