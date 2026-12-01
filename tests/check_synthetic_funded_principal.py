#!/usr/bin/env python3
"""Check the sealed funded-principal study via the real route and native receipts."""
import csv
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

host, product, witness, detached, output = sys.argv[1:]
out = Path(output)
out.mkdir(mode=0o700)
root = Path(__file__).resolve().parents[1]
fx = root / "fixtures/synthetic-funded-principal-v1"
scope = root / "tests/funded_principal_literal"


def need(yes, note):
    if not yes:
        raise AssertionError(note)


def digest(data):
    return sha256(data).hexdigest()


def manifest(man, directory, size, pin):
    b = man.read_bytes()
    need(digest(b) == pin and b.endswith(b"\n"), man)
    data = {}
    for line in b.decode("ascii").splitlines():
        p, n, sha = line.split("\t")
        f = directory / p
        d = f.read_bytes()
        need(p not in data and len(d) == int(n) and sha == digest(d), p)
        data[p] = (f, d, sha)
    need(len(data) == size, man)
    return data


inp = manifest(fx / "manifest.tsv", fx / "roles", 41, "7a3ad5f0ef5d5b704be2a99da200350472244d3bafeca18b9779023753c502d3")
faults = manifest(scope / "negative-manifest.tsv", scope / "negative", 48, "87939fa3847397177ce98a1a5b173b1ff0c6a4a4551f278d0274cf1edbad633e")
ora = manifest(scope / "oracle-manifest.tsv", scope / "oracle", 13, "7bb216f3fd00e72a68e6b02cb22fe55c8837d5ff4e3d9af1c319e0ab60068265")


def rows(name):
    return list(csv.DictReader(StringIO(ora[name + ".tsv"][1].decode("ascii")), delimiter="\t"))


def keyrows(name):
    return {v["profile"]: v for v in rows(name)}


def read(data):
    return json.loads(data, parse_float=Decimal)


def bounded_line(value):
    need(type(value) is str and value.endswith("\n") and value.count("\n") == 1, "expected real LF row")
    return read(value)


def n(value):
    return None if value == "null" else int(value)


def t(value):
    return value == "true"


def call(tag, assembly, args, code=0, stderr=b""):
    p = subprocess.run([host, assembly, *map(str, args)], timeout=25, capture_output=True, check=False)
    for suffix, data in (("stdout", p.stdout), ("stderr", p.stderr), ("status", f"{p.returncode}\n".encode("ascii"))):
        (out / (tag + "." + suffix)).write_bytes(data)
    need((p.returncode, p.stderr) == (code, stderr), (tag, p.returncode, p.stderr))
    return p.stdout


def command_args(plan, role_map):
    p = read(plan[1])
    need(len(p["roles"]) == len(role_map) == 18 and len({v["role"] for v in p["roles"]}) == 18, "18 payload + plan")
    result = []
    for v in p["roles"]:
        f, body, sha = role_map[v["role"]]
        need(v["bytes"] == len(body) and v["sha256"] == sha, (p["profile"], v))
        result.extend((f, sha))
    return [*result, plan[0], plan[2]]


def money(paid, working, funded, room):
    return dict(paidCents=paid, workingCents=working, fundedCents=funded, roomCents=room)


def order(ob, fields):
    need(ob is not None, fields)
    for name, val in fields.items():
        need(ob[name] == val, (name, ob, fields))


def apply_row(raw, e):
    out = bounded_line(raw)
    order_id = e["order"]
    qty = n(e["requestedCommandUnits"])
    nofill = e["type"] != "fill"
    fill = None if nofill else dict(id=e["actionId"], orderId=order_id, side="buy", units=int(e["actualFillUnits"]),
                                  price=Decimal(e["nativeFillAskCents"]) / 100)
    prev = {k: out[k] for k in out if k != "order"}
    need(prev == dict(schemaVersion=1, kind="action", index=int(e["index"]), line=int(e["cut"]),
         quoteResult=e["quoteVerdict"], type=e["type"], id=e["actionId"], orderId=order_id,
         side="buy" if e["type"] == "submit" else None, units=qty, outcome="accepted", reason=None,
         originalIndex=None, fill=fill, position=int(e["held"])), prev)
    lifecycle = "partial" if e["type"] == "fill" else "canceled" if e["type"] == "confirmCancel" else "open"
    size = int(e["workingLeaves"]) + int(e["filled"]) + int(e["canceled"])
    need(out["order"] == dict(orderId=order_id, side="buy", original=size, filled=int(e["filled"]), canceled=int(e["canceled"]),
         outstanding=int(e["workingLeaves"]), lifecycle=lifecycle, cancelPending=t(e["cancelPending"])), out["order"])
    return out["order"]


def terminal_row(raw, quote, apply_count, fills, held, work, ordinal):
    got = bounded_line(raw)
    need(got == dict(schemaVersion=1, kind="complete", index=apply_count+1, quoteSha256=quote, maxQuoteAgeMs=250,
         quoteCount=7, actionCount=apply_count, fillCount=fills, position=held, workingOrderId=work,
         orders=[ordinal] if ordinal is not None else []), got)


cohort = keyrows("cohort")
per_cut = {(p["profile"], int(p["cut"])): p for p in rows("exact-projections")}
decision = keyrows("typed-decisions")
terminal = keyrows("terminal-roster")
out_c4 = keyrows("C4-before-after")
out_c5 = keyrows("causal-C5-C6")
expect_edge = keyrows("expected-edge-order")
known_wire = {e["witness"]: e for e in rows("native-action-and-order")}
quote_oracle = {(r["sealedRole"], int(r["cut"])): r for r in rows("quote-physical")}
typed_oracle = {(r["participant"],int(r["cut"])):r for r in rows("typed-candidate-clock")}
plans = {}
whole = []
joins = 0
retained = {}
for line in inp["plan-roster.tsv"][1].decode("ascii").splitlines():
    profile, pin, *entries = line.split("\t")
    aliases = dict(x.split("=",1) for x in entries)
    role_map = {key: inp[path] for key,path in aliases.items()}
    chosen = inp["plans/" + profile]
    need(chosen[2] == pin, profile)
    plans[profile] = (chosen, role_map)
    args = command_args(chosen, role_map)
    base = call(profile+".public", product, ["rehearse-funded-principal", *args])
    measure = read(call(profile+".measured", witness, ["measured", product, *args]))
    need(measure["report"].encode("ascii") == base, profile)
    report = bounded_line(base.decode("ascii"))
    need(report["schemaVersion"] == 1 and report["profile"] == profile and report["syntheticOnly"] is True and report["executionAuthority"] is False
         and report["portfolio"]["policyDomain"] == "fictionalFundedAcquisitionPrincipal", report)
    cfg, ex, u, d, te = cohort[profile], out_c4[profile], out_c5[profile], decision[profile], terminal[profile]
    need(report["authorizedOpeningCapCents"] == int(cfg["cap"]), profile)
    edges, local_roster = [], {"A":None,"B":None}
    first_now = {"A":0,"B":0}
    own_quotes = {p:role_map[p+"/quotes"][1].splitlines(keepends=True) for p in "AB"}
    before_replay = None

    def edge(k,p,c,identifier=None):
        edges.append(dict(kind=k,participant=p,cut=c,action=identifier))

    def observe_native(edge_d, expect, e):
        need(edge_d is not None and edge_d["cut"] == int(expect["cut"]) and edge_d["participant"] == expect["participant"]
             and edge_d["actionId"] == expect["actionId"], edge_d)
        participant = expect["participant"]
        if participant == "A":
            need(edge_d["before"]["lastNativeOrder"] == local_roster["A"], edge_d)
        own = apply_row(edge_d["rawLine"], expect)
        local_roster[participant] = own
        need(edge_d["after"]["lastNativeOrder"] == own and edge_d["after"]["held"] == e, edge_d)
        edge("apply",participant,int(expect["cut"]),expect["actionId"])
        return edge_d

    for p in "AB":
        edge("construct",p,0)
    cs = report["cuts"]
    need(len(cs) == 7, cs)
    fs = list(map(read, role_map["frontiers"][1].splitlines()))
    for c, (f,front) in enumerate(zip(cs,fs),1):
        pair = f["nativeBooks"]
        need(f["cut"] == c and f["terminal"] is (c==7) and len(pair) == 2 and front["physicalCut"] == c
             and f["receiverOffsetTicks"] == front["cohortReceiverOffsetTicks"], f)
        for i,p in enumerate("AB"):
            edge("quote",p,c)
            line = own_quotes[p][c-1]
            quote = read(line)
            seen = pair[i]["quote"]
            rr = quote_oracle[aliases[p+"/quotes"],c]
            ref = front["quotes"][i]
            need(rr["sha256LF"] == digest(line) == ref["rawQuoteLfSha256"] == seen["rawLfSha256"] and
                 quote["sequence"] == ref["physicalQuoteLine"] == int(rr["actualSeq"]) == c and pair[i]["participant"] == p and
                 quote["source"] == ref["market"]["quoteSource"] and quote["instrument"] == ref["market"]["instrument"] and
                 quote["marketStatus"] == rr["regime"] and rr["UTCReceiver"] == quote["receivedAtUtc"] and
                 rr["UTCEvent"] == quote["eventAtUtc"] and int(quote["receivedAtUtc"][17:-1].replace(".","")) ==
                 seen["receiver"] == f["receiverOffsetTicks"] and int(quote["eventAtUtc"][17:-1].replace(".","")) == seen["event"] and
                 seen["askCents"] == int(rr["askCents"]) and seen["result"] == rr["nativeVerdict"], (profile,p,c))
            joins += 1
        qq = per_cut[profile,c]
        if n(qq["globalFunded"]) is not None:
            need(f["policyStatus"] == "known" and f["final"] == money(*(int(qq[k]) for k in
                 ("globalPaid","globalLeavesCharge","globalFunded","globalRoom"))), (profile,c,f))
        else:
            if c == 5:
                edge("portfolioUnavailable",None,c,"FUN-PORT-UNKNOWN-5")
            need(f["policyStatus"] == "unavailable" and f["beforeLocal"] is None and f["afterLocal"] is None and f["final"] is None, f)

        local = f["local"]
        if c == 3:
            expect = known_wire["accepted-A3"]
            z = observe_native(local["edge"], expect, 0)
            need(local["disposition"] == "accepted" and f["beforeLocal"] == f["afterLocal"] and
                 z["before"]["workingCommitmentCents"] == z["after"]["workingCommitmentCents"] == 945 and
                 z["before"]["actualPaidCents"] == z["after"]["actualPaidCents"] == 0 and
                 not z["before"]["working"]["cancelPending"] and z["after"]["working"]["cancelPending"], f)
        elif c == 4:
            need(pair[0]["quote"]["event"] == int(ex["ownEvent"]) and pair[0]["quote"]["receiver"] == int(ex["ownReceiver"]) and
                 pair[0]["quote"]["result"] == "Ready" and pair[0]["quote"]["askCents"] == int(ex["ownAsk"]), f)
            need(f["beforeLocal"] == money(0,945,945,int(ex["roomBefore"])) and
                 f["afterLocal"] == money(int(ex["paidAfter"]),int(ex["workingCentsAfter"]),int(ex["fundedAfter"]),int(ex["roomBeforeB"])), f)
            if t(ex["applyFill"]):
                expect = known_wire["accepted-improved-A4" if ex["ownAsk"] == "100" else "accepted-at-limit-A4"]
                z = observe_native(local["edge"], expect, 3)
                need(local["disposition"] == "accepted" and z["after"]["actualPaidCents"] == int(ex["paidAfter"]) and
                     z["after"]["workingCommitmentCents"] == int(ex["workingCentsAfter"]), f)
            else:
                need(local["disposition"] == "fillQuoteUnavailable" and local["edge"] is None and
                     f["beforeLocal"] == f["afterLocal"] and int(ex["ownEvent"]) == 3200000 < int(ex["ownReceiver"]), f)
        elif c == 5:
            need(pair[0]["quote"]["result"] == u["C5AQuote"], f)
            if t(u["C5LocalConfirm"]):
                z = observe_native(local["edge"], known_wire["accepted-A5"], 3)
                need(z["before"]["workingCommitmentCents"] - z["after"]["workingCommitmentCents"] == int(u["C5OwnedReleaseOnly"]) and
                     z["before"]["actualPaidCents"] == z["after"]["actualPaidCents"] == 315 and z["after"]["working"] is None, z)
            else:
                need(local is None, f)
            if u["C5GlobalStatus"] == "known":
                need(f["beforeLocal"]["fundedCents"] == int(u["C5KnownFundedBefore"]) and
                     f["afterLocal"]["fundedCents"] == int(u["C5KnownFundedAfter"]) and
                     f["afterLocal"]["roomCents"] == int(u["C5RoomAfter"]), f)
            state_b = pair[1]["state"]["working"]
            need((state_b is None) == (u["C5BSlotAtReplay"] == "empty") and
                 f["replay"] == dict(intentId="FUN-INTENT-B3",originalCut=3,originalDisposition=u["C5ReplayOutcome"]), f)
            edge("replay","B",5,"FUN-INTENT-B3")
        else:
            need(local is None, f)
        if c != 5:
            need(f["replay"] is None, f)

        p = f["newCandidate"]
        expected_enter = {2:("A","admitted",9,int(cfg["cap"])),
                          3:("B",d["B3reason"],int(d["B3Computed"]),int(d["B3room"])),
                          4:("B",d["B4reason"],int(d["B4computed"]),int(d["B4room"])),
                          6:("B",d["B6reason"],n(d["B6computed"]),n(d["B6room"]))}.get(c)
        if expected_enter is not None and expected_enter[1] != "noIntent":
            book, outcome, amount, room = expected_enter
            intent = "FUN-INTENT-"+book+str(c)
            need(p["intentId"] == intent and p["participant"] == book and p["disposition"] == outcome, p)
            edge("consume",book,c,intent)
            if outcome == "globalUnavailable":
                need(p["sizing"] is None and p["grid"] is None and p["gates"] is None and p["edge"] is None, p)
            else:
                edge("evaluate",book,c,intent)
                m = p["sizing"]
                need(p["approvedLimitCents"] == 105 and m["status"] == "exact" and m["roundedUnits"] == str(amount) and
                     [q["name"] for q in m["bounds"]] == ["risk","notional","buyingPower","participation","fundedPrincipalRoom"] and
                     m["bounds"][-1] == dict(name="fundedPrincipalRoom",numerator=str(room),denominator="105") and
                     p["grid"]["units"] == amount and p["grid"]["exactOrderNominalCents"] == amount*105 and p["grid"]["minOk"] is (outcome=="admitted"), p)
                g, exg = p["gates"], typed_oracle[book,c]
                need([g[k]["state"] for k in ("membership","calendar","prints")] == ["satisfied"]*3 and
                     g["prints"]["lower"] == int(exg["coverageStartOpen"]) and g["prints"]["upper"] == int(exg["coverageEndInclusive"]) and
                     g["prints"]["count"] == int(exg["ownedDistinctPrints"]) and g["prints"]["lots"] == int(exg["units"]), g)
                if outcome == "admitted":
                    code = "accepted-A2" if c == 2 else "accepted-B4-improved" if c == 4 else "accepted-B6-confirmed"
                    oe = observe_native(p["edge"],known_wire[code],0)
                    ter = oe["after"]["actualAccepted"]
                    need(ter["limitCents"] == 105 and ter["units"] == amount and ter["intentId"] == intent and
                         ter["owner"]["owner"] == "synthetic-funded-owner-" + book.lower() and
                         ter["rawQuoteLfSha256"] == digest(own_quotes[book][c-1]),ter)
                else:
                    need(p["edge"] is None, p)
        else:
            need(p is None, f)
        for i,bk in enumerate("AB"):
            native = pair[i]["state"]
            natively = local_roster[bk]
            expected_work = natively if natively is not None and natively["outstanding"] else None
            need(native["lastNativeOrder"] == natively and native["working"] == expected_work and
                 native["held"] == int(qq[bk+"held"] if bk == "A" else qq["BHeld"]) and
                 native["actualPaidCents"] == (int(qq["APaid"]) if bk == "A" else 0) and
                 native["workingCommitmentCents"] == (0 if expected_work is None else expected_work["outstanding"]*105), native)

    for i,b in enumerate("AB"):
        x = report["terminals"][i]
        edge("complete",b,7)
        order_id = None if te[b+"WorkingOrder"] == "null" else te[b+"WorkingOrder"]
        terminal_row(x["rawComplete"],role_map[b+"/quotes"][2],int(te[b+"NativeActionCount"]),
                     int(te["ANativeFillCount"] if b == "A" else 0),int(te[b+"Held"]),order_id,local_roster[b])
        need(x["participant"] == b and x["final"] == report["cuts"][-1]["nativeBooks"][i]["state"],x)
    need(report["finalFunded"] == report["cuts"][-1]["final"], report)
    need(measure["edges"] == edges,(profile,measure["edges"],edges))
    expected = expect_edge[profile]
    need(sum(q["kind"]=="apply" for q in edges) == int(expected["apply"]) and
         sum(q["kind"]=="complete" for q in edges)==int(expected["complete"]), edges)
    retained[profile]=report
    whole.extend(edges)

need(len(retained) == 6 and joins == 84, (len(retained),joins))
for k,v in dict(construct=12,quote=84,apply=21,complete=12,consume=22,replay=6,evaluate=21,control=0,portfolioUnavailable=1).items():
    need(sum(o["kind"]==k for o in whole)==v,k)
need(retained["price-improvement"]["cuts"][:3] == retained["matched-at-limit"]["cuts"][:3], "physical equal causal passed prefix")
need(retained["actual-confirm"]["cuts"][:4] == retained["global-unknown-with-local-confirm"]["cuts"][:4],
     "later global loss cannot leak into prior realized proof")
for rr in rows("detached-native"):
    fixture = read(inp["detached/"+rr["name"]][1])
    qt, data, sha = inp["B/quotes/current"]
    cmd = fixture["command"]
    need(fixture["nativeEncodesPriceLimit"] is False and fixture["nativeCap"] == 18 and fixture["quoteSha256"] == sha and
         fixture["rawOwnQuoteLfSha256"] == digest(data.splitlines(keepends=True)[int(rr["cut"])-1]),fixture)
    stage = out/(rr["name"]+".native.json")
    stage.write_text(json.dumps(dict(schemaVersion=1,quoteSha256=sha,actions=[cmd]))+"\n",encoding="ascii")
    vals = call(rr["name"],detached,[qt,stage]).decode("ascii").splitlines(keepends=True)
    need(len(vals)==2,vals)
    exp=dict(order=cmd["orderId"],nativeFillAskCents="null",actualFillUnits="null",type="submit",actionId=cmd["id"],
             index="1",cut=rr["cut"],quoteVerdict="ready",requestedCommandUnits=rr["rawSubmitQty"],
             held="0",workingLeaves=rr["nativeLeaves"],filled="0",canceled="0",cancelPending="false")
    order = apply_row(vals[0],exp)
    terminal_row(vals[1],sha,1,0,0,cmd["orderId"],order)

cases = list(map(read,faults["cases/index.jsonl"][1].splitlines()))
need(len(cases)==21 and [x["name"] for x in cases] == [x["case"] for x in rows("malformed-edges")],cases)
for scenario in cases:
    name = scenario["name"]
    chosen = faults[scenario["planPath"]]
    need(chosen[2] == scenario["planSha256"],scenario)
    roles=plans["actual-confirm"][1].copy()
    for rep in scenario["replacementRoles"]:
        v=faults[rep["path"]]
        need(len(v[1])==rep["bytes"] and v[2]==rep["sha256"],rep)
        roles[rep["role"]] = v
    args=command_args(chosen,roles)
    need(call("refuse."+name+".public",product,["rehearse-funded-principal",*args],2,faults["cases/refusal.stderr"][1])==b"",name)
    observed=read(call("refuse."+name+".actual",witness,["semantic-rebound",product,*args],2))
    need(observed==dict(edges=[],report=None),(name, observed))

print("Funded principal exact focused PASS: 6 profiles / 84 LF joins / 21 true Apply / 5 fills / 6 requests / 2 confirmations / 12 Complete; 3 genuine detached positives and 21 malformed actual zero-before construction/no partial.")
