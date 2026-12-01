#!/usr/bin/env python3
"""Focused, opt-in synthetic amendment-fence verification. No oracle enters the product."""
import csv
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

host, product, witness, detached, destination = sys.argv[1:]
out = Path(destination)
out.mkdir(mode=0o700)
root = Path(__file__).resolve().parents[1]
fixtures = root / "fixtures/synthetic-funded-amendment-fence-v1"
test = root / "tests/funded_amendment_fence_literal"
refusal = b"Invalid sealed synthetic funded amendment fence evidence.\n"


def digest(b):
    return sha256(b).hexdigest()


def need(cond, note):
    if not cond:
        raise AssertionError(note)


def manifest(path, container, size, pin):
    raw = path.read_bytes()
    need(digest(raw) == pin and raw.endswith(b"\n"), path)
    result = {}
    for row in raw.decode("ascii").splitlines():
        rel, count, expect = row.split("\t")
        f = container / rel
        b = f.read_bytes()
        need(rel not in result and len(b) == int(count) and digest(b) == expect, f)
        result[rel] = (f, b, expect)
    need(len(result) == size, path)
    return result


inputs = manifest(fixtures / "manifest.tsv", fixtures / "roles", 37,
                  "02ca12ed152ea5ee2217c33be75304f51f71da9e46f4ec5e8e0aca41db2a6f0c")
negative = manifest(test / "negative-manifest.tsv", test / "negative", 52,
                    "af2e412cbab853341bf4fcf2bbf2bca65deeec3236a774df95352b52ccbfb535")
oracle = manifest(test / "oracle-manifest.tsv", test / "oracle", 12,
                  "d9f5205d1ddd067dab0fb8c5f69f5c5d0510800f30ff1c8d37898251dca6f15b")


def read(b):
    return json.loads(b, parse_float=Decimal)


def rows(name):
    return list(csv.DictReader(StringIO(oracle[name + ".tsv"][1].decode("ascii")), delimiter="\t"))


def invoke(tag, assembly, args, rc=0, error=b""):
    p = subprocess.run([host, assembly, *map(str, args)], capture_output=True, timeout=25, check=False)
    for key, body in (("stdout", p.stdout), ("stderr", p.stderr), ("status", f"{p.returncode}\n".encode("ascii"))):
        (out / (tag + "." + key)).write_bytes(body)
    need((p.returncode, p.stderr) == (rc, error), (tag, p.returncode, p.stdout[:100], p.stderr))
    return p.stdout


def args_for(plan, mapping):
    config = read(plan[1])
    result = []
    need(len(config["roles"]) == 20 and len({p["role"] for p in config["roles"]}) == 20, config["profile"])
    for p in config["roles"]:
        f, raw, sha = mapping[p["role"]]
        need(len(raw) == p["bytes"] and sha == p["sha256"], p["role"])
        result.extend((f, sha))
    return [*result, plan[0], plan[2]]


def number(s):
    return None if s == "null" else int(s)


def choice(s):
    return None if s in ("none", "noIntent", "null") else s


def line(raw):
    need(type(raw) is str and raw.endswith("\n") and raw.count("\n") == 1, raw)
    return read(raw)


def money(paid, working, funded, room):
    return dict(paidCents=paid, workingCents=working, fundedCents=funded, roomCents=room)


def edge(kind, participant, cut, action=None):
    return dict(kind=kind, participant=participant, cut=cut, action=action)


def owner_order(order_id, original, filled=0, canceled=0, pending=False, lifecycle="open"):
    return dict(orderId=order_id, side="buy", original=original, filled=filled, canceled=canceled,
                outstanding=original-filled-canceled, lifecycle=lifecycle, cancelPending=pending)


def apply(raw, before, participant, cut, evt, identifier, held, expected, result, index, qty=None, price=None):
    assert raw["participant"] == participant and raw["cut"] == cut and raw["actionId"] == identifier
    seen = line(raw["rawLine"])
    fill = None if evt != "fill" else dict(id=identifier, orderId=expected["orderId"], side="buy", units=qty,
                                           price=Decimal(price)/100)
    need(seen == dict(schemaVersion=1, kind="action", index=index, line=cut, quoteResult=result, type=evt,
         id=identifier, orderId=expected["orderId"], side="buy" if evt=="submit" else None, units=qty,
         outcome="accepted", reason=None, originalIndex=None, fill=fill, order=expected, position=held), seen)
    need(raw["before"]["lastNativeOrder"] == before and raw["after"]["lastNativeOrder"] == expected and
         raw["after"]["held"] == held, raw)
    return expected


def check_complete(raw, quote, apply_count, fills, held, order, working):
    view = line(raw)
    need(view == dict(schemaVersion=1, kind="complete", index=apply_count+1, quoteSha256=quote,
                      maxQuoteAgeMs=250, quoteCount=8, actionCount=apply_count, fillCount=fills, position=held,
                      workingOrderId=working, orders=[] if order is None else [order]), view)


prefix = rows("cut-prefix")
native = {int(r["cut"]): r for r in rows("common-A-native")}
cuts = {r["profile"]: r for r in rows("cuts-C6-C7")}
last = {r["profile"]: r for r in rows("terminal-roster")}
dispatch = {r["profile"]: r for r in rows("dispatch-new-edges")}
corrections = {r["profile"]: r for r in rows("correction-physical-receipts")}
quotes = {(r["participant"], int(r["cut"])): r for r in rows("quote-lf-bindings")}
configs, reports, all_trace = {},{},[]
joins = fills = requests = confirmations = 0
for spec in inputs["plan-roster.tsv"][1].decode("ascii").splitlines():
    name, sha, *entries = spec.split("\t")
    roles = {k: inputs[v] for k,v in (x.split("=",1) for x in entries)}
    cfg = inputs["plans/" + name]
    need(cfg[2] == sha, name)
    configs[name] = (cfg, roles)
    argv = args_for(cfg, roles)
    b = invoke(name+".public", product, ["rehearse-funded-amendment-fence", *argv])
    w = read(invoke(name+".measured", witness, ["measured", product, *argv]))
    need(w["report"].encode("ascii") == b, name)
    report = reports[name] = line(b.decode("ascii"))
    need(report["profile"] == name and report["syntheticOnly"] is True and report["executionAuthority"] is False
         and report["portfolio"]["policyDomain"] == "fictionalAcquisitionPrincipalWithCorrectionFence"
         and report["authorizedOpeningCapCents"] == 1889 and len(report["cuts"]) == 8, name)
    fds = {k: roles[k+"/quotes"][1].splitlines(keepends=True) for k in "AB"}
    physical = [read(l) for l in roles["frontiers"][1].splitlines()]
    witnesses = [edge("construct",k,0) for k in "AB"]
    known = {"A":None,"B":None}
    for i,f in enumerate(report["cuts"],1):
        saw = {k:e for k,e in zip("AB",f["nativeBooks"])}
        need(f["cut"] == i and f["terminal"] is (i==8) and f["receiverOffsetTicks"] == physical[i-1]["cohortReceiverOffsetTicks"], f)
        for j,k in enumerate("AB"):
            witnesses.append(edge("quote",k,i))
            obs = saw[k]["quote"]
            re = quotes[k,i]
            raw = fds[k][i-1]
            q = read(raw)
            fr = physical[i-1]["quotes"][j]
            need(saw[k]["participant"] == k and q["sequence"] == fr["physicalQuoteLine"] == int(re["actualLogicalSequence"]) == i
                 and q["marketStatus"] == re["marketStatus"] and q["source"] == fr["market"]["quoteSource"]
                 and q["instrument"] == fr["market"]["instrument"] and q["eventAtUtc"] == re["eventAtUtc"]
                 and q["receivedAtUtc"] == re["receivedAtUtc"]
                 and digest(raw) == fr["rawQuoteLfSha256"] == re["sha256LF"] == obs["rawLfSha256"]
                 and int(q["eventAtUtc"][17:-1].replace(".","")) == obs["event"]
                 and int(q["receivedAtUtc"][17:-1].replace(".","")) == obs["receiver"] == f["receiverOffsetTicks"]
                 and obs["askCents"] == q["ask"]*100 and obs["result"] == re["nativeVerdict"], (name,i,k))
            joins += 1
        dec, life = f["newCandidate"],f["local"]
        if i <= 5:
            literal = prefix[i-1]
            need(f["policyStatus"] == "known" and f["corrections"] is None
                 and f["final"] == money(*(int(literal[c]) for c in ("GlobalPaid","GlobalWorking","GlobalFunded","GlobalRoom"))), f)
            if i in native:
                reference = native[i]
                action, qty = reference["type"], {2:9,4:3}.get(i)
                obj = dec["edge"] if i==2 else life["edge"]
                held = int(reference["knownHeld"])
                expected = owner_order(reference["orderId"],9,int(reference["ordFilled"]),int(reference["ordCanceled"]),
                                       reference["pending"]=="true",reference["nativeWorkingLifecycle"])
                if i == 2:
                    need(dec["disposition"]=="admitted" and dec["sizing"]["roundedUnits"]=="9"
                         and dec["grid"]["exactOrderNominalCents"]==945, dec)
                    witnesses.extend([edge("consume","A",i,dec["intentId"]),edge("evaluate","A",i,dec["intentId"])])
                else:
                    need(life["disposition"]=="accepted" and life["type"]==action,f)
                known["A"] = apply(obj,known["A"],"A",i,action,reference["action"],held,expected,
                                   reference["quoteResult"],int(reference["index"]),qty,number(reference["nativeFillPriceCents"]))
                witnesses.append(edge("apply","A",i,reference["action"]))
                need(saw["A"]["quote"]["event"] == int(reference["ownedEvent"]) and
                     saw["A"]["quote"]["receiver"] == int(reference["pairedReceiver"]) and
                     obj["after"]["actualPaidCents"] == int(reference["observedPaid"]), reference)
                if i == 4:
                    authored = oracle["expected-original-native-fill.jsonl"]
                    need(obj["rawLine"].encode("ascii") == authored[1] and digest(authored[1]) == authored[2], obj)
                    fills += 1
                if i == 3:
                    requests += 1
                    need(f["beforeLocal"] == f["afterLocal"], f)
                if i == 5:
                    confirmations += 1
                    need(obj["before"]["workingCommitmentCents"] - obj["after"]["workingCommitmentCents"] == 630
                         and obj["before"]["actualPaidCents"] == obj["after"]["actualPaidCents"] == 315, obj)
        else:
            need(life is None, f)
        if i in (6,7):
            x = cuts[name]
            ch = f"C{i}"
            fix = f["corrections"]
            wm = fix["coverage"]
            origwm = roles["watermarks"][1].splitlines(keepends=True)[i-6]
            need(f["policyStatus"] == x[ch+"Policy"] and wm["throughInclusive"] == int(x[ch+"WindowThrough"])
                 and wm["logicalHighwater"] == int(x[ch+"LogicalHighwater"]) and wm["decisionCut"] == i
                 and wm["decisionReceiptOffsetTicks"] == f["receiverOffsetTicks"] and wm["receiptOffsetTicks"] < f["receiverOffsetTicks"]
                 and wm["rawLfSha256"] == digest(origwm), f)
            observed_any = False
            for role, count, ord in (("first","VisibleFirst",1),("repeat","VisibleReplay",2)):
                got = fix[role]
                need((got is not None) is bool(int(x[ch+count])), (name,ch,role))
                if got is not None:
                    observed_any = True
                    r = corrections[name]
                    event = got["amendment"]
                    dual = read(roles["corrections"][1])["deliveries"][ord-1]
                    native_object_bytes = json.dumps(dual,separators=(",",":")).encode("ascii")
                    need(got["physicalOrdinal"]==ord and got["physicalReceiptOffsetTicks"]==int(r["firstReceipt" if ord==1 else "repeatReceipt"])
                         and got["physicalReceiptOffsetTicks"] < f["receiverOffsetTicks"]
                         and got["rawDeliveryObjectSha256"] == digest(native_object_bytes)
                         and event == dict(amendmentId=r["amendmentId"],logicalSequence=int(r["logicalSequence"]),parentId=r["parentId"],
                                           sourceEventOffsetTicks=int(r["sourceEvent"]),originalObservedReceiptOffsetTicks=int(r["firstReceipt"]),
                                           correctedWholeUnits=int(r["genuineQty"]),correctedPriceCents=int(r["correctedPrice"])),got)
            if not observed_any:
                need("AMF-CORRECTION1" not in json.dumps(f,default=str), "future amendment disclosed")
            paid,room = number(x[ch+"PreB_CurrentPaid"]),number(x[ch+"PreB_Room"])
            expect = None if paid is None else money(paid,1889-room-paid,1889-room,room)
            need(f["beforeLocal"] == f["afterLocal"] == expect and (expect is not None or f["final"] is None), f)
            if i == 7:
                prev = choice(x["C7BReplay"])
                expected = None if prev is None else dict(intentId=dispatch[name]["C7ReplayedIntent"],originalCut=6,originalDisposition=prev)
                need(f["replay"] == expected, f)
                if prev is not None:
                    witnesses.append(edge("replay","B",i,expected["intentId"]))
            disp = x[ch+"BDecision"]
            if choice(disp) is None:
                need(dec is None and f["final"] == expect, f)
            else:
                did = dispatch[name][ch+"NewIntent"]
                need(dec["intentId"] == did and dec["participant"] == "B", dec)
                witnesses.append(edge("consume","B",i,did))
                if disp == "admitted12":
                    witnesses.append(edge("evaluate","B",i,did))
                    action = dispatch[name][ch+"ActualApply"]
                    g = dec["gates"]
                    need(dec["disposition"] == "admitted" and dec["approvedLimitCents"] == 105 and dec["grid"]["exactOrderNominalCents"] == 1260
                         and dec["grid"]["askCents"] == 100 and dec["sizing"]["roundedUnits"] == "12" and
                         dec["sizing"]["bounds"][-1] == dict(name="fundedPrincipalRoom",numerator="1574",denominator="105") and
                         [g[k]["state"] for k in ("membership","calendar","prints")] == ["satisfied"]*3 and
                         g["prints"]["count"] == 2 and g["prints"]["lots"] == 5, dec)
                    known["B"] = apply(dec["edge"],known["B"],"B",i,"submit",action,0,owner_order("AMF-ORDER-B"+str(i),12),"ready",1,12)
                    witnesses.append(edge("apply","B",i,action))
                    need(f["final"] == money(315,1260,1575,314),f)
                else:
                    need(dec["disposition"] == disp and expect is None,dec)
                    need(all(dec[k] is None for k in ("approvedLimitCents","sizing","grid","gates","edge")),dec)
        elif i == 8:
            need(f["policyStatus"]=="notEvaluated" and all(f[k] is None for k in
                 ("beforeLocal","afterLocal","final","newCandidate","replay","corrections")), f)
        if i not in (2,6,7):
            need(dec is None,f)
        if i != 7:
            need(f["replay"] is None,f)
        for key in "AB":
            st = saw[key]["state"]
            order = known[key]
            working = order if order is not None and order["outstanding"] > 0 else None
            paid = 315 if key=="A" and i>=4 else 0
            need(st["working"] == working and st["lastNativeOrder"] == order
                 and st["held"] == (3 if key=="A" and i>=4 else 0) and st["actualPaidCents"] == paid
                 and st["workingCommitmentCents"] == (0 if working is None else working["outstanding"]*105), st)
    for k,r in zip("AB",report["terminals"]):
        final = last[name]
        witnesses.append(edge("complete",k,8))
        work = choice(final[k+"Working"])
        check_complete(r["rawComplete"],roles[k+"/quotes"][2],int(final[k+"Count"]),int(final[k+"Fills"]),
                       int(final[k+"Held"]),known[k],work)
        need(r["participant"]==k and r["final"]==report["cuts"][-1]["nativeBooks"]["AB".index(k)]["state"],r)
    need(w["edges"] == witnesses, (name,w["edges"],witnesses))
    all_trace.extend(w["edges"])

for report in reports.values():
    need(report["cuts"][:5] == reports["complete-no-correction"]["cuts"][:5], "prefix must not reveal later trials")
need(reports["complete-no-correction"]["cuts"][5] == reports["at-cut-correction"]["cuts"][5], "same receiver exclusion")
discriminator = rows("fence-discriminator")
for row in discriminator:
    room = int(row["assumedCap"]) - int(row["hypotheticalMathBeforeB"])
    units = min(room//105,12)//3*3
    need(room == int(row["remaining"]) and units == int(row["ifGenuineCurrentWouldSize"]) == 12, row)

for n in rows("detached-native-B"):
    entry = read(inputs["detached/"+n["fixture"]][1])
    q = inputs["B/quotes"]
    cmd = out/(n["fixture"]+".detached-scenario.json")
    cmd.write_bytes((json.dumps(dict(schemaVersion=1,quoteSha256=q[2],actions=[entry["command"]]),separators=(",",":"))+"\n").encode("ascii"))
    cut = int(n["physicalCut"])
    q_line = q[1].splitlines(keepends=True)[cut-1]
    need(entry["quoteSha256"]==q[2] and entry["rawOwnQuoteLfSha256"]==digest(q_line)
         and read(q_line)["ask"]*100==int(n["ownAskCents"]) and entry["nativeEncodesLimit"] is False, n)
    output = invoke(n["fixture"]+".detached",detached,[q[0],cmd]).decode("ascii").splitlines(keepends=True)
    need(len(output)==2 and all(l.endswith("\n") for l in output), output)
    act = line(output[0])
    order = owner_order(entry["command"]["orderId"],12)
    need(act == dict(schemaVersion=1,kind="action",index=1,line=cut,quoteResult="ready",type="submit",
                    id=entry["command"]["id"],orderId=order["orderId"],side="buy",units=12,outcome="accepted",
                    reason=None,originalIndex=None,fill=None,order=order,position=0),act)
    check_complete(output[1],q[2],1,0,0,order,order["orderId"])

fault_index = (test/"negative-index.tsv").read_text(encoding="ascii").splitlines()
malformed_oracle = {r["case"]:r for r in rows("malformed-actual-zeros")}
for entry in fault_index:
    case,profile,*edits=entry.split("\t")
    _, roles = configs[profile]
    rebound = roles.copy()
    for edit in edits:
        role, target=edit.split("=",1)
        rebound[role]=negative[target]
    argv = args_for(negative["cases/"+case+"/plan"],rebound)
    expected = malformed_oracle[case]
    need(expected["status"]=="2" and expected["stdout"]=="empty",expected)
    need(invoke(case+".refusal",product,["rehearse-funded-amendment-fence",*argv],2,refusal)==b"",case)
    measured=read(invoke(case+".zero",witness,["semantic-rebound",product,*argv],2))
    need(measured==dict(edges=[],report=None), (case,measured))
need(len(fault_index)==len(malformed_oracle)==24,"malformed case count")
counts=rows("independent-edge-counts")[0]
actual=[len(reports),joins,*(sum(e["kind"]==k for e in all_trace) for k in ("construct","quote","apply")),
        fills,requests,confirmations, *(sum(e["kind"]==k for e in all_trace) for k in ("complete","consume","replay","control")),
        len(rows("detached-native-B")),len(fault_index)]
need(actual==list(map(int,counts.values())),(actual,counts))
print("Accepted-fill amendment fence verified: "+"/".join(map(str,actual))+
      " (profiles/quote joins/native books/quotes/applies/fills/requests/confirms/complete/intent/replay/global/detached/refusals).")
