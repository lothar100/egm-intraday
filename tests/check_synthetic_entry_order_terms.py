#!/usr/bin/env python3
"""Opt-in focused test, outside the official ordered suite. All oracles are detached from the product."""
from csv import DictReader
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT/"fixtures/synthetic-entry-order-terms-v1"
ORACLE = ROOT/"tests/entry_order_terms_literal"
DOTNET = sys.argv[1]
PROGRAM = sys.argv[2]
WITNESS = sys.argv[3]
OUT = Path(sys.argv[4])
OUT.mkdir(mode=0o700)
ROLES = {}
PINS = {}
PROFILE = ("no-overlap", "overlap-high", "overlap-low", "veto-membership", "veto-civil", "veto-print")
EXPECTED_EDGES = ("TERM-SUB-C4", "TERM-FILL-C7")

def need(ok, label):
    if not ok:
        raise AssertionError(label)

def digest(raw):
    return sha256(raw).hexdigest()

def file(path, n, h):
    raw = path.read_bytes()
    need((len(raw), digest(raw)) == (n, h), path)
    return raw

def table(name):
    return tuple(DictReader(StringIO((ORACLE/f"{name}.tsv").read_text(encoding="ascii")), delimiter="\t"))

def call(tag, dll, args, status=0, stderr=b""):
    report = subprocess.run([DOTNET, dll, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=20)
    (OUT/f"{tag}.stdout").write_bytes(report.stdout)
    (OUT/f"{tag}.stderr").write_bytes(report.stderr)
    (OUT/f"{tag}.status").write_text(f"{report.returncode}\n", encoding="ascii")
    need(report.returncode == status and report.stderr == stderr, tag)
    return report.stdout

def tableval(x):
    if x == "-":
        return None
    return int(x)

def scoped(which, name):
    return which == name or which == "all" or which == "both-overlaps" and name.startswith("overlap-") or name in which.split("+")

def obs_rows(table_name, profile):
    result = {}
    for item in table(table_name):
        if scoped(item["scope"], profile):
            k = int(item["cut"])
            need(k not in result, (table_name, profile, k))
            result[k] = item
    return result

def action_args(plan_role, data, paths):
    raw = data[plan_role]
    plan = json.loads(raw)
    args = []
    for v in plan["roles"]:
        role = v["role"]
        b = data[role]
        need((len(b), digest(b)) == (v["bytes"], v["sha256"]), (plan_role, role))
        args.extend((str(paths[role]), v["sha256"]))
    return [*args, str(paths[plan_role]), digest(raw)]

def typed(kind, raw, label):
    need(type(raw) is kind, label)
    return raw

def native_line(raw):
    need(type(raw) is str and raw.endswith("\n") and raw.count("\n") == 1, "authentic native LF")
    return typed(dict, json.loads(raw), "native object")

def check_ledger(row, truth):
    nested = native_line(row["ledgerLine"])
    life = truth["lifecycle"]
    paid = tableval(truth["fillCents"])
    order = {"orderId": truth["order"], "side": truth["side"], "original": int(truth["orderOriginal"]),
             "filled": int(truth["filled"]), "canceled": int(truth["canceled"]), "outstanding": int(truth["leaves"]),
             "lifecycle": life, "cancelPending": truth["cancelPending"] == "true"}
    require_side = None if truth["type"] == "fill" else truth["side"]
    need((row["index"], row["cut"], row["actionId"], row["order"], row["type"], row["commandSide"], row["units"],
          row["outcome"], row["paidAskCents"], row["event"], row["receipt"], row["priorSubmitReceipt"],
          row["nativeOrder"], row["held"], row["reservedBuy"]) ==
         (int(truth["applyIndex"]), int(truth["cut"]), truth["id"],
          {"orderId": truth["order"], "generation": int(truth["generation"])}, truth["type"], require_side, int(truth["units"]),
          truth["outcome"], paid, int(truth["sourceTicks"]), int(truth["receiptTicks"]), tableval(truth["acceptedSubmitReceiptTicks"]),
          order, int(truth["held"]), int(truth["reservedBuy"])), (truth["id"], "projected native edge"))
    need((nested["schemaVersion"], nested["kind"], nested["index"], nested["line"], nested["id"], nested["orderId"],
          nested["type"], nested["side"], nested["units"], nested["outcome"], nested["reason"], nested["originalIndex"], nested["order"],
          nested["position"]) ==
         (1, "action", int(truth["applyIndex"]), int(truth["cut"]), truth["id"], truth["order"], truth["type"],
          require_side, int(truth["units"]), "accepted", None, None, order, int(truth["held"])), (truth["id"], "raw native edge"))
    units = int(truth["units"])
    if paid is None:
        need(nested["fill"] is None and row["bookPaidCents"] == 0, truth["id"])
    else:
        f = nested["fill"]
        need((f["id"], f["orderId"], f["side"], f["units"], round(100*f["price"]), row["bookPaidCents"]) ==
             (truth["id"], truth["order"], truth["side"], units, paid, units*paid), truth["id"])

for line in (FIX/"manifest.tsv").read_text(encoding="ascii").splitlines():
    role, n, h = line.split("\t")
    path = FIX/"roles"/f"{role}.wire"
    ROLES[role] = file(path, int(n), h)
    PINS[role] = path
need(len(ROLES) == 21, "closed fixture inventory")
quote_pin = digest(ROLES["quotes"])
quote_rows = ROLES["quotes"].splitlines(keepends=True)
frontiers = table("frontier")
native = {int(x["cut"]):x for x in table("native") if x["scope"]=="both-overlaps"}
grid = {int(x["cut"]):x for x in table("terms") if x["for"]=="measuredGridOnly"}
gate_controls = {x["profile"]:x for x in table("veto-crux")}
control_rows = table("cut-controls")
terminals = {x["profile"]:x for x in (*table("terminal"), *table("terminal-controls"))}
reports = {}
total_calls = total_fills = 0

for profile in PROFILE:
    args = action_args("plans/"+profile, ROLES, PINS)
    physical = call(profile, PROGRAM, ("rehearse", *args))
    witness = json.loads(call(profile+"-edges", WITNESS, ("enrolled", *args)))
    want_edges = list(EXPECTED_EDGES) if profile.startswith("overlap-") else []
    need(witness == {"edges":want_edges, "report":physical.decode("ascii")[:-1]}, (profile,"measured actual dispatch"))
    need(physical.endswith(b"\n") and physical.count(b"\n")==1, profile)
    doc = reports[profile] = json.loads(physical)
    need(doc["schemaVersion"] == 1 and doc["syntheticOnly"] is True and doc["executionAuthority"] is False, profile)
    need(doc["market"] == json.loads(ROLES["contract"])["market"] and doc["owner"] == json.loads(ROLES["contract"])["owner"], profile)
    t = terminals[profile]
    end = doc["terminal"]
    total_calls += end["nativeApplies"]
    total_fills += end["nativeFills"]
    complete = native_line(end["ledgerComplete"])
    native_orders = [] if not want_edges else [native_line(doc["cuts"][6]["decision"]["native"]["ledgerLine"])["order"]]
    expect_end = (1,"complete",int(t["completeNativeIndex" if "completeNativeIndex" in t else "nativeCompleteIndex"]),
                  quote_pin,250,10,int(t["nativeApplies"]),int(t["nativeFills"]),int(t["held"]),None,native_orders)
    need(tuple(complete[k] for k in ("schemaVersion","kind","index","quoteSha256","maxQuoteAgeMs","quoteCount",
        "actionCount","fillCount","position","workingOrderId","orders")) == expect_end,(profile,"raw complete"))
    need((end["physicalCuts"],end["nativeApplies"],end["nativeFills"],end["book"]) ==
         (10,int(t["nativeApplies"]),int(t["nativeFills"]),doc["cuts"][-1]["book"]), (profile,"projected complete"))
    cut_oracle=obs_rows("cuts", profile if not profile.startswith("veto-") else "no-overlap")
    liq_oracle=obs_rows("liquidity", profile if not profile.startswith("veto-") else "no-overlap")
    need(len(doc["cuts"])==10, (profile,"count"))
    for row, f in zip(doc["cuts"],frontiers,strict=True):
        i = row["cut"]
        label=(profile,i)
        q = row["quote"]
        need((i,q["event"],q["receiver"],q["bidCents"],q["askCents"],q["result"],q["rawLfSha256"]) ==
             (int(f["cut"]),int(f["eventTicks"]),int(f["receiptTicks"]),int(f["bidCents"]),int(f["askCents"]),
              f["nativeQuote"],digest(quote_rows[i-1])),(label,"exact quote"))
        gates=row["gates"]
        m,c,l=(gates[z] for z in ("membership","calendar","prints"))
        if not profile.startswith("veto-") or i != 4:
            expected_member=f["membership"]
            expected_cal=control_rows[i-1]["civilProfileCivil"] if profile=="veto-civil" else (
                "sourceOutsideEntryWindow" if i==10 else "inEntryWindow")
            want=liq_oracle[i]
            need((m["state"],c["reason"],l["reason"],l["count"],l["lots"]) ==
                 (expected_member,expected_cal,want["reason"],tableval(want["count"]),tableval(want["lots"])),(label,"causal rules"))
        else:
            a=gate_controls[profile]
            need((m["state"],m["reason"],c["state"],c["reason"],l["state"],l["reason"],l["count"],l["lots"]) ==
                 (a["memberState"],a["memberReason"],a["calendarState"],a["calendarReason"],a["printState"],a["printReason"],
                  int(a["printCount"]),int(a["printLots"])),(label,"single isolated reject"))
        need((l["lower"],l["upper"])==(int(f["windowLowerTicks"]),int(f["windowUpperTicks"])),(label,"scope clock"))
        if l["state"]=="unknown":
            need(all(l[key] is None for key in ("count","lots","proof","active")), (label,"withheld proof"))
        else:
            want_ids=liq_oracle[i]["activePrintIds"]
            if profile.startswith("veto-") and i==4:
                want_ids="5,6"
            more=l["proof"]
            need(more["receiptId"]==f"TERM-COV-{i}" and more["received"]<q["receiver"] and
                more["fromOpen"]<=l["lower"] and more["throughInclusive"]>=l["upper"] and
                [p["id"] for p in l["active"]]==[f"TERM-PRINT-{k}" for k in want_ids.split(",")] and
                sum(p["quantity"] for p in l["active"])==l["lots"],(label,"exact evidence links"))
        if profile=="veto-membership":
            expect={"approval-1":"TERM-APPROVAL-1","retire-2":"TERM-RETIRE-2","return-3":"TERM-RETURN-3"}
            need(m["proof"]["revision"]==expect[control_rows[i-1]["membershipProfileMember"]],(label,"real observed membership"))
        want=cut_oracle[i]
        d=row["decision"]
        claim=want["decision"]
        if profile.startswith("veto-") and i==4:
            claim="withheldRejected"
        expect_terms=(want["termsStatus"])
        if d is None:
            need(claim=="none",(label,"no intent"))
        else:
            need((d["reason"],d["termsStatus"])==(claim,expect_terms),(label,"dispatch/reason"))
            if i in grid and (i==2 or want_edges):
                g=d["grid"]; t0=grid[i]
                need((g["units"],g["requestedLimitCents"],g["exactOrderNominalCents"],g["askValuedCents"],
                      g["validLimitTick"],g["validQuantityStep"],g["minOk"],g["potentialRoom"],g["capOk"],
                      g["localCeilingOk"],g["askPermitted"]) ==
                     (int(t0["proposedUnits"]),int(t0["requestedLimitCents"]),int(t0["nominalAtLimit"]),int(t0["askValued"]),
                      t0["priceTick"]=="true",t0["unitStep"]=="true",t0["minimum"]=="true",int(t0["potentialRoom"]),True,
                      t0["cashCeiling"]=="true",t0["askEligible"]=="true"),(label,"shared scalar semantics"))
            else:
                need(d["grid"] is None,(label,"no hidden terms"))
            if i==9:
                need(d["replayedOriginalCut"]==3 and d["intentId"]=="TERM-INTENT-C3",(label,"no revival"))
            if want_edges and i in (4,5,6,7):
                a=d["accepted"]
                need((a["intentId"],a["market"],a["owner"],a["contractId"],a["contractVersion"],a["orderVersion"],a["units"],
                      a["limitCents"],a["acceptedCut"],a["acceptedEvent"],a["acceptedReceipt"],a["acceptedQuoteLfSha256"]) ==
                     ("TERM-INTENT-C4",doc["market"],doc["owner"],"term-handoff-c1","grid-terms-c1",{"orderId":"TERM-ORD-C4","generation":1},
                      9,105,4,4300000,4400000,digest(quote_rows[3])),(label,"immutable native order binding"))
            else:
                need(d["accepted"] is None,(label,"no invented order binding"))
            if want_edges and i in native:
                check_ledger(d["native"],native[i])
            else:
                need(d["native"] is None,(label,"no synthetic call evidence"))
        b=row["book"]
        need((b["held"],b["leaves"],b["chargedLeavesCents"],b["fictionalPrincipalRemainingCents"],b["working"]) ==
             (int(want["held"]),int(want["workingLeaves"]),int(want["chargedLeavesCents"]),
              int(want["fictionalPrincipalRemainingCents"]),"TERM-ORD-C4" if int(want["workingLeaves"]) else None),(label,"real book"))
need((total_calls,total_fills)==(4,2),"combined measured actual totals")
a,b=reports["overlap-high"],reports["overlap-low"]
need(a["cuts"][:7]==b["cuts"][:7] and a["cuts"][7]!=b["cuts"][7] and a["terminal"]==b["terminal"],
     "no later-only evidence in early native projections")
need(reports["no-overlap"]["cuts"][:3]==a["cuts"][:3], "original distinct coverage profiles equal genuine prefix")

probe_v1=json.loads(ROLES["detached-native-probes"])["bindings"]
probe_v2=json.loads(ROLES["detached-native-probes-v2-append"])["bindings"]
standalone={int(x["cut"]):int(x["units"]) for x in table("native") if x["scope"]=="detached"}
detached=table("detached-control")[0]
standalone[4]=int(detached["quantity"])
for q in (*probe_v1,*probe_v2):
    cut=q["cut"]; p=q["proposal"]; tag=f"detached-{cut}"; units=standalone[cut]
    need(q["quoteRawLfSha256"]==digest(quote_rows[cut-1]) and units==p["units"] and p["immutableLimitCents"]==105,tag)
    raw=call(tag,WITNESS,("detached",str(PINS["quotes"]),quote_pin,str(cut),p["nativeId"],
                         p["orderVersion"]["orderId"],str(units)),stderr=(p["nativeId"]+"\n").encode("ascii"))
    received,end=map(json.loads,raw.splitlines())
    order=received["order"]
    need((received["id"],received["orderId"],received["side"],received["units"],received["index"],received["line"],
          received["outcome"],received["fill"],received["position"],order["original"],order["filled"],order["canceled"],
          order["outstanding"],order["lifecycle"],order["cancelPending"]) ==
         (p["nativeId"],p["orderVersion"]["orderId"],"buy",units,1,cut,"accepted",None,0,units,0,0,units,"open",False),tag)
    need((end["kind"],end["index"],end["quoteCount"],end["quoteSha256"],end["actionCount"],end["fillCount"],
          end["position"],end["workingOrderId"],end["orders"])==
         ("complete",2,10,quote_pin,1,0,0,p["orderVersion"]["orderId"],[order]),tag)

cases=[]
for leg in range(5):
    cases.extend(map(json.loads,(ORACLE/f"negative_{leg}.jsonl").read_bytes().splitlines()))
err=(ORACLE/"refuse.stderr").read_bytes()
for c in cases:
    rolemap=dict(ROLES); pathmap=dict(PINS)
    d=OUT/("input-"+c["id"]);d.mkdir()
    for idx,r in enumerate(c["replace"]):
        v=r["content"].encode("ascii")
        need((len(v),digest(v))==(r["bytes"],r["sha256"]),r["role"])
        f=d/f"{idx}.wire";f.write_bytes(v)
        rolemap[r["role"]]=v;pathmap[r["role"]]=f
    trace=action_args("plans/overlap-high",rolemap,pathmap)
    rejection=call("outer-"+c["id"],PROGRAM,("rehearse",*trace),status=2,stderr=err)
    need(rejection==b"", c["id"])
    edge=call("inner-"+c["id"],WITNESS,("test-structural",*trace),status=2)
    need(json.loads(edge)=={"edges":[],"report":None},c["id"])

# Separate matching hashes aren't approval: reuse another valid enrolled capture with a foreign expected pin.
swapped=action_args("plans/no-overlap", ROLES, PINS)
swapped[-1]=digest(ROLES["plans/overlap-high"])
need(call("foreign-plan",PROGRAM,("rehearse",*swapped),status=2,stderr=err)==b"","foreign plan")
need(call("default-command",PROGRAM,("paper",),status=2,stderr=err)==b"","no ordinary command")
need(len(cases)==11 and len(probe_v1+probe_v2)==4, "exact proof roster")
print("6 profiles, 60 physical Ready/closed cuts, 4 measured native Apply (2 own fills), 6 native completions; "
      "three exact sole vetoes/no-overlap zero actual calls, 4 isolated real positives and 11 genuine rebound zero-before-Apply controls.")
