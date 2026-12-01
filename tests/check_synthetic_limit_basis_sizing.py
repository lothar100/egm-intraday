#!/usr/bin/env python3
"""Opt-in proof using sealed roles, independent literal assertions, and the actual native edge."""
from csv import DictReader
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
F = ROOT / "fixtures/synthetic-limit-basis-sizing-v1"
L = ROOT / "tests/limit_basis_sizing_literal"
HOST, STUDY, WITNESS, DETACHED, OUT = sys.argv[1:]
out = Path(OUT).resolve()
out.mkdir(mode=0o700)

def need(value, tag):
    if not value:
        raise AssertionError(tag)

def pin(b):
    return sha256(b).hexdigest()

def capture(base, name, field_suffix=""):
    blobs = {}
    for row in (base / name).read_text(encoding="ascii").splitlines():
        key, raw_len, digest = row.split("\t")
        path = base / (key + field_suffix)
        raw = path.read_bytes()
        need(key not in blobs and raw.endswith(b"\n") and len(raw) == int(raw_len) and pin(raw) == digest, key)
        blobs[key] = path, raw, digest
    return blobs

ROLES = capture(F / "roles", "../manifest.tsv", ".wire")
FAULTS = capture(L / "faults", "../semantic-manifest.tsv")
ORACLE = capture(L, "oracle-manifest.tsv")

def table(group, name, key):
    records = tuple(DictReader(StringIO(group[name][1].decode("ascii")), delimiter="\t"))
    selected = {r[key]:r for r in records}
    need(len(selected) == len(records), name)
    return selected

def num(value):
    return None if value == "-" else int(value)

def read(raw):
    return json.loads(raw, parse_float=Decimal)

def line(raw):
    need(type(raw) is str and raw.count("\n")==1 and raw.endswith("\n"), "native LF")
    return read(raw)

def call(tag, dll, args, rc=0, err=b""):
    p = subprocess.run([HOST, dll, *args], stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=25,check=False)
    for name, data in (("stdout",p.stdout),("stderr",p.stderr),("status",f"{p.returncode}\n".encode("ascii"))):
        (out / f"{tag}.{name}").write_bytes(data)
    need(p.returncode==rc and p.stderr==err,(tag,p.returncode,p.stderr))
    return p.stdout

def role_args(plan_item, changed={}):
    plan = read(plan_item[1])
    roles = plan["roles"]
    need(len(roles)==9 and len({role["role"] for role in roles})==9,"nine payload roles")
    args=[]
    for role in roles:
        name=role["role"]
        path, raw, digest = changed.get(name,ROLES[name])
        need((name,len(raw),digest)==(role["role"],role["bytes"],role["sha256"]),(name,"plan role byte binding"))
        args.extend([str(path),digest])
    return args+[str(plan_item[0]),plan_item[2]]

def order(oid, size, after_fill):
    return {"orderId":oid,"side":"buy","original":size,"filled":size if after_fill else 0,
            "canceled":0,"outstanding":0 if after_fill else size,
            "lifecycle":"filled" if after_fill else "open","cancelPending":False}

def action(raw, expected_index, cut, command, oid, aid, size, price):
    after_fill=command=="fill"
    need(tuple(raw[k] for k in ("schemaVersion","kind","index","line","quoteResult","type","id","orderId",
        "side","units","outcome","reason","originalIndex","position"))==
        (1,"action",expected_index,cut,"ready",command,aid,oid,None if after_fill else "buy",size,"accepted",None,None,
            size if after_fill else 0),(aid,"actual raw action"))
    need(raw["order"]==order(oid,size,after_fill),(aid,"actual raw order"))
    if after_fill:
        f=raw["fill"]
        need((f["id"],f["orderId"],f["side"],f["units"],f["price"]*100)==(aid,oid,"buy",size,price),(aid,"own fill"))
    else:
        need(raw["fill"] is None,(aid,"submit is not fill"))

def complete(row, calls, size, oid):
    need(row=={"schemaVersion":1,"kind":"complete","index":calls+1,"quoteSha256":ROLES["quotes"][2],
        "maxQuoteAgeMs":250,"quoteCount":6,"actionCount":calls,"fillCount":int(bool(size)),"position":size,
        "workingOrderId":None,"orders":[order(oid,size,True)] if size else []}, ("native complete",row))

def state(s, held, working, leaves, reserve, principal):
    need(s=={"held":held,"working":working,"leaves":leaves,"chargedLeavesCents":reserve,
        "projectedOpeningMinusPaidCents":principal},("physical state/projection",s))

need(len(ROLES)==51 and len(FAULTS)==39 and len(ORACLE)==7,"closed raw inventories")
decision = table(ORACLE,"decisions.tsv","profile")
terms = table(ORACLE,"terms.tsv","profile")
expected_ledger = table(ORACLE,"paired-ledger.tsv","profile")
cuts = table(ORACLE,"physical.tsv","cut")
gates = table(ORACLE,"sole-veto.tsv","profile")
detached = table(ORACLE,"detached.tsv","nativeScenario")
bad = table(FAULTS,"negative-index.tsv","case")
qlines=ROLES["quotes"][1].splitlines(keepends=True)
need(len(qlines)==6 and set(decision)==set(expected_ledger) and len(decision)==17,"closed profiles")
calls_total=fills_total=comp_total=0
for profile, w in decision.items():
    qargs=role_args(ROLES["plans/"+profile])
    stdout=call(profile,STUDY,["rehearse",*qargs])
    need(stdout.count(b"\n")==1 and stdout.endswith(b"\n"),(profile,"single terminal report"))
    witness=read(call("edge-"+profile,WITNESS,["measure",STUDY,*qargs]))
    need(witness["report"].encode("ascii")+b"\n"==stdout,(profile,"production/witness byte equality"))
    report=read(stdout)
    need(report["syntheticOnly"] is True and report["executionAuthority"] is False and
        report["profile"]==profile and len(report["cuts"])==6,(profile,"report authority and shape"))
    target=int(w["cut"])
    x=report["cuts"][target-1]["decision"]
    a=x["arithmetic"]
    need((x["reason"],x["authorization"],a["status"],a["roundedUnits"])==
        (w["decision"],w["authorization"],w["arithmetic"],None if w["rounded"]=="-" else w["rounded"]),(profile,"size decision"))
    need(a["binders"]==(None if w["binders"]=="-" else w["binders"].split(",")),(profile,"binder order"))
    need((None if x["grid"] is None else x["grid"]["exactOrderNominalCents"])==num(w["candidateNominalCents"]),
        (profile,"grid authority and actual immutable limit"))
    obs=x["gates"]
    if w["gates"]=="notEvaluated":
        need(obs is None,(profile,"no false gate"))
    elif w["gates"]=="allSatisfied":
        eq={"membership":"observedApproval","calendar":"inEntryWindow","prints":"liquidityEligible"}
        need(all((obs[k]["state"],obs[k]["reason"])==("satisfied",v) for k,v in eq.items()) and
              (obs["prints"]["count"],obs["prints"]["lots"])==(2,5),(profile,"separate actual observations"))
    else:
        v=gates[profile]
        need((obs["membership"]["reason"],obs["calendar"]["reason"],obs["prints"]["count"],obs["prints"]["lots"],
              obs["prints"]["reason"])==(v["member"],v["calendar"],int(v["printCount"]),int(v["printLots"]),v["printResult"]) and
              len([item for item in obs.values() if item["state"]=="rejected"])==1,(profile,"sole typed gate veto"))
    if profile in terms:
        names=("risk","notional","buyingPower","participation")
        exp=terms[profile]
        need(a["bounds"]==[{"name":k,"numerator":exp[(k if k!="buyingPower" else "power")+"Numerator"],
              "denominator":exp[(k if k!="buyingPower" else "power")+"Denominator"]} for k in names],(profile,"exact rational denominators"))
    else:
        need(a["bounds"] is None,(profile,"unavailable is not zero"))
    qty=num(w["actualNativeSubmitUnits"]) or 0
    ordered=expected_ledger[profile]
    oid="SIZE-NATIVE-ORDER-1"
    expected_edges=[{"kind":"construct","cut":0,"action":None}]
    if qty:
        expected_edges += [{"kind":"submit","cut":target,"action":ordered["submitId"]},
            {"kind":"fill","cut":5,"action":ordered["fillId"]}]
    expected_edges += [{"kind":"complete","cut":6,"action":None}]
    need(witness["edges"]==expected_edges,(profile,"actual physical edge sequence"))
    for cut, expected in cuts.items():
        at=int(cut)
        v=report["cuts"][at-1]
        raw=v["quote"]
        need(v["cut"]==at and tuple(raw[k] for k in ("result","event","receiver","bidCents","askCents","rawLfSha256"))==
            (expected["result"],int(expected["eventTicks"]),int(expected["receiptTicks"]),int(expected["bidCents"]),
             int(expected["askCents"]),pin(qlines[at-1])),(profile,at,"raw physical quote"))
        if at>=5 and qty:
            state(v["book"],qty,None,0,0,int(ordered["projectedOpeningMinusPaidCents"]))
        elif at>=target and qty:
            state(v["book"],0,oid,qty,int(ordered["submitReserveCents"]),2500)
        else:
            state(v["book"],0,None,0,0,2500)
        if at not in (target,5):
            need(v["decision"] is None,(profile,at,"no inferred new candidate"))
    f=report["cuts"][4]["decision"]
    need(f is not None and f["gates"] is None and f["arithmetic"]["status"]=="notEvaluated",(profile,"no new candidate on fill"))
    if qty:
        for index, at, command, view, key in ((1,target,"submit",x,"submitId"),(2,5,"fill",f,"fillId")):
            edge=view["native"]
            action(line(edge["ledgerLine"]),index,at,command,oid,ordered[key],qty,num(ordered["fillActualAskCents"]))
            binding=view["accepted"]
            need(binding["limitCents"]==105 and binding["units"]==qty and binding["acceptedCut"]==target and
                 binding["acceptedQuoteLfSha256"]==pin(qlines[target-1]) and binding["market"]==report["market"] and
                 binding["owner"]==report["owner"],(profile,"genuine immutable terms binding"))
        need(f["reason"]=="actualNativeFill" and f["native"]["actualAskCents"]==104 and
             f["native"]["projectedPaidCents"]==int(ordered["fillPaidCents"]) and
             f["native"]["priorSubmitReceipt"]==x["accepted"]["acceptedReceipt"] and
             min(f["native"]["event"],f["native"]["receipt"])>x["accepted"]["acceptedReceipt"],(profile,"own actual full fill"))
    else:
        need(x["native"] is None and f["native"] is None and f["reason"]=="noAcceptedOrigin",(profile,"no inferred acceptance or fill"))
    tail=report["terminal"]
    need((tail["physicalCuts"],tail["nativeApplies"],tail["nativeFills"])==(6,2 if qty else 0,int(bool(qty))), (profile,"native counts"))
    complete(line(tail["ledgerComplete"]),tail["nativeApplies"],qty,oid)
    state(tail["book"],qty,None,0,0,int(ordered["projectedOpeningMinusPaidCents"]))
    calls_total+=tail["nativeApplies"]
    fills_total+=tail["nativeFills"]
    comp_total+=1
need((calls_total,fills_total,comp_total)==(12,6,17),"actual measured applies/fills/Complete")

for role, expected in detached.items():
    index=read(ROLES[role][1])
    raw=call(role.replace("/","-"),DETACHED,[str(ROLES["quotes"][0]),str(ROLES[role][0])])
    lines=raw.splitlines(keepends=True)
    need(len(lines)==3 and all(l.count(b"\n")==1 and l.endswith(b"\n") for l in lines),role)
    qty=int(expected["actualSubmitQty"])
    first,last=index["actions"]
    action(read(lines[0]),1,int(expected["actualSubmitCut"]),"submit",first["orderId"],first["id"],qty,None)
    action(read(lines[1]),2,int(expected["actualFillCut"]),"fill",last["orderId"],last["id"],qty,int(expected["actualFillAskCents"]))
    need(int(cuts[str(first["line"])]["askCents"])==int(expected["actualSubmitAskCents"]),role)
    complete(read(lines[2]),2,qty,first["orderId"])

for case, f in bad.items():
    replacement={} if f["originalRole"]=="-" else {f["originalRole"]:FAULTS[f["exactReplacement"]]}
    args=role_args(FAULTS[f["exactPlan"]],replacement)
    refused=call("sem-"+case,WITNESS,["semantic-rebound",STUDY,*args],int(f["status"]))
    need(read(refused)=={"edges":[],"report":None},(case,"actual zero construction/Apply; no partial report"))
    std=call("enrollment-"+case,STUDY,["rehearse",*args],int(f["status"]),FAULTS["refusal.stderr"][1])
    need(len(std)==int(f["stdoutBytes"]),(case,"closed outer enrollment"))

missing = role_args(ROLES["plans/notional-low"])
missing[0]=str(out/"this-path-does-not-exist")
missing[-1]="0"*64
need(call("outer-unenrolled-with-missing-body", STUDY, ["rehearse",*missing], 2, FAULTS["refusal.stderr"][1])==b"",
    "unenrolled never admits arbitrary input")
print("17 profiles, 102 quote cuts, 12 actual Apply, 6 owned actual fills, 17 Complete, 4 separate cap18 native controls, 19 zero-edge rebounds")
