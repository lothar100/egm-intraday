#!/usr/bin/env python3
"""Exact opt-in sized-expiry oracle: observe real native rows, never fixture-generated outputs."""
import csv
from decimal import Decimal
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys

HOST, STUDY, WITNESS, DETACHED, DEST = sys.argv[1:]
OUT=Path(DEST).resolve()
OUT.mkdir(mode=0o700)
ROOT=Path(__file__).resolve().parents[1]
FX=ROOT/"fixtures/synthetic-sized-expiry-v1"
L=ROOT/"tests/sized_expiry_literal"

def need(ok,label):
    if not ok:
        raise AssertionError(label)

def digest(raw):
    return sha256(raw).hexdigest()

def manifest(listing, base, extension=""):
    roles={}
    for row in listing.read_text(encoding="ascii").splitlines():
        k,l,p=row.split("\t")
        file=base/(k+extension)
        raw=file.read_bytes()
        need(k not in roles and raw.endswith(b"\n") and len(raw)==int(l) and digest(raw)==p,k)
        roles[k]=(file,raw,p)
    return roles

IN=manifest(FX/"manifest.tsv",FX/"roles",".wire")
NEG=manifest(L/"negative-manifest.tsv",L/"negative")
OR=manifest(L/"oracle-manifest.tsv",L)
need((len(IN),len(NEG),len(OR))==(25,38,9),"literal closed inventories")

def rows(key,org=OR):
    return tuple(csv.DictReader(io.StringIO(org[key][1].decode("ascii")),delimiter="\t"))

def take(arg):
    return None if arg=="-" else arg

def n(arg):
    return None if arg=="-" else int(arg)

def b(arg):
    return None if arg=="-" else arg=="true"

def read(raw):
    return json.loads(raw,parse_float=Decimal)

def raw_line(line):
    need(type(line) is str and line.count("\n")==1 and line.endswith("\n"),"physical single LF")
    return read(line)

def call(tag,dll,args,rc=0,err=b""):
    p=subprocess.run([HOST,dll,*args],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=25)
    for suffix,data in (("stdout",p.stdout),("stderr",p.stderr),("status",f"{p.returncode}\n".encode("ascii"))):
        (OUT/f"{tag}.{suffix}").write_bytes(data)
    need((p.returncode,p.stderr)==(rc,err),(tag,p.returncode,p.stderr))
    return p.stdout

def args_for(plan_item,rebound=None):
    rebound={} if rebound is None else rebound
    p=read(plan_item[1])
    values=p["roles"]
    need(len(values)==10 and len({x["role"] for x in values})==10 and "plan" not in {x["role"] for x in values},"ten roles")
    args=[]
    for x in values:
        k=x["role"]
        file,raw,pin=rebound[k] if k in rebound else IN[k]
        need((len(raw),pin)==(x["bytes"],x["sha256"]),(k,"plan actual pin"))
        args.extend([str(file),pin])
    return args+[str(plan_item[0]),plan_item[2]]

profiles={r["alias"]:r for r in rows("profiles.tsv")}
physical={int(r["cut"]):r for r in rows("physical.tsv")}
controls={r["profile"]:r for r in rows("clock-and-replay.tsv")}
terms={r["order"]:r for r in rows("roles-and-terms.tsv")}
frontier={int(r["cut"]):r for r in rows("fixture-typed-edges.tsv")}
proposals={(r["profile"],int(r["cut"])):r for r in rows("proposal.tsv")}
order_roster=rows("final-order-roster.tsv")
oracle_edges=rows("native-edges.tsv")
raw_quotes=IN["quotes"][1].splitlines(keepends=True)
need((len(profiles),len(physical),len(oracle_edges),len(proposals))==(5,9,27,14),"literal matrix")
named={"A":"SZE-ORDER-A","B":"SZE-ORDER-B","C":"SZE-ORDER-C","-":None}
initial={"held":0,"working":None,"workingTerms":None,"projectedReserveCents":0,
         "observedFillPrincipalCents":0,"projectedPrincipalCents":2500}

def expected_order(oid,original,filled,canceled,leaves,lifecycle,pending):
    return {"orderId":oid,"side":"buy","original":original,"filled":filled,"canceled":canceled,
            "outstanding":leaves,"lifecycle":lifecycle,"cancelPending":pending}

def position(state,held,working,leaves,reserve,filled_principal):
    need((state["held"],state["projectedReserveCents"],state["observedFillPrincipalCents"],
        state["projectedPrincipalCents"])==(held,reserve,filled_principal,2500-filled_principal),("projected state",state))
    w=state["working"]
    t=state["workingTerms"]
    if working is None:
        need(w is None and t is None and leaves==reserve==0,"no inferred working")
    else:
        need(w["orderId"]==working and t["order"]["orderId"]==working and w["outstanding"]==leaves and
             w["original"]==t["units"] and t["immutableLimitCents"]==105 and reserve==leaves*105,
             ("immutable accepted charge",state))

def typed_proposal(g,cut):
    lit=frontier[cut]
    need(g["membership"]["state"]=="satisfied" and g["membership"]["proof"]["receiptId"]==lit["member"] and
        g["calendar"]["state"]=="satisfied" and (g["calendar"]["proof"]["open"],g["calendar"]["proof"]["cutoff"])==
        (int(lit["outerOpen"]),int(lit["outerCutoff"])),("typed membership/civil",cut))
    t=g["prints"]
    need((t["state"],t["count"],t["lots"],t["lower"],t["upper"],t["proof"]["received"])==
        ("satisfied",2,int(lit["lots"]),int(lit["measureLowerExclusive"]),int(lit["measureUpperInclusive"]),int(lit["coverageReceipt"])) and
        [a["id"] for a in t["active"]]==lit["visiblePrintIDs"].split(","),("typed coverage and prints",cut))

def proposal(row,v,profile,case):
    cut=int(v["cut"])
    need(row["intentId"]==terms[v["order"]]["intent"] and row["disposition"]==v["authenticatedDisposition"],(profile,cut,"closed decision"))
    typed_proposal(row["gates"],cut)
    c=row["calculation"]
    need(tuple(c[k] for k in ("rounded","prospectiveWhole","configuredCap","prospectiveChargeCents","projectedPrincipalCents"))==
        (take(v["rounded"]),n(v["prospectiveWhole"]),int(v["potentialCap"]),n(v["prospectiveCharge"]),int(v["fictionalPrincipal"])),(profile,cut,"actual projection"))
    kinds=[("risk","risk"),("notional","notional"),("buyingPower","power"),("participation","part")]
    if v["binder"]=="-":
        need(c["state"]=="unavailable" and c["binders"] is None and c["bounds"] is None and row["native"] is None,
             (profile,cut,"required unknown not zero"))
    else:
        need(c["state"]=="exact" and c["binders"]==[v["binder"]] and
             c["bounds"]==[{"name":name,"numerator":v[key+"N"],"denominator":v[key+"D"]} for name,key in kinds],(profile,cut,"exact allowance math"))
    need((row["native"] is not None)==(v["dispatch"]=="true"),(profile,cut,"physical dispatch"))
    if row["disposition"]=="accepted":
        t=row["acceptedTerms"]; w=terms[v["order"]]
        need(t["order"]=={"orderId":named[v["order"]],"generation":int(w["generation"])} and
             (t["actualSubmitId"],t["intentId"],t["actualCut"],t["units"],t["immutableLimitCents"],
              t["actualEvent"],t["actualReceiver"],t["rawQuoteLfSha256"],t["deadlineEvidenceId"],t["scopedExpiryRequest"])==
             (w["nativeAcceptanceId"],w["intent"],cut,int(v["rounded"]),105,int(physical[cut]["eventTicks"]),
              int(physical[cut]["receivedTicks"]),digest(raw_quotes[cut-1]),w["deadlineEvidence"],w["oneRequest"]) and
             (t["owner"],t["market"])==(case["owner"],case["market"]),(profile,cut,"actual immutable terms"))
    else:
        need(row["acceptedTerms"] is None,(profile,cut,"reject is not acceptance"))

def check_edge(edge,v,previous_paid,profile):
    raw=raw_line(edge["ledgerLine"])
    cut=int(v["cut"]);index=int(v["index"])
    pos=int(v["held"]); side="buy" if v["kind"]=="submit" else None
    want_raw=(1,"action",index,cut,physical[cut]["rawStatus"],v["kind"],v["actionId"],named[v["order"]],side,
        n(v["commandUnits"]),v["disposition"],take(v["reason"]),None,pos)
    keys=("schemaVersion","kind","index","line","quoteResult","type","id","orderId","side","units","outcome","reason","originalIndex","position")
    need(tuple(raw[k] for k in keys)==want_raw,(profile,cut,"real raw action"))
    need(tuple(edge[k] for k in ("kind","index","cut","type","id","orderId","side","units","outcome","reason","nativeCapEvaluated"))==
        ("actualNativeApply",index,cut,v["kind"],v["actionId"],named[v["order"]],side,n(v["commandUnits"]),v["disposition"],take(v["reason"]),b(v["nativeCapEvaluated"])),(profile,cut,"captured actual edge"))
    if v["rawOrderLifecycle"]=="-":
        need(raw["order"] is None and edge["rawOrder"] is None,(profile,cut,"no rejected own order"))
    else:
        original=int(v["quantityFilled"])+int(v["quantityCanceled"])+int(v["rawOrderLeaves"])
        work=expected_order(named[v["order"]],original,int(v["quantityFilled"]),int(v["quantityCanceled"]),
            int(v["rawOrderLeaves"]),v["rawOrderLifecycle"],b(v["rawOrderPending"]))
        need(raw["order"]==edge["rawOrder"]==work,(profile,cut,"raw native order and pending"))
    paid=previous_paid
    if v["fillUnits"]=="-":
        need(raw["fill"] is None and edge["fill"] is None,(profile,cut,"not fill"))
    else:
        f=raw["fill"]
        price=int(v["fillAskCents"]); qty=int(v["fillUnits"])
        need(f==edge["fill"] and (f["id"],f["orderId"],f["side"],f["units"],f["price"]*100)==
             (v["actionId"],named[v["order"]],"buy",qty,price) and price==int(physical[cut]["askCents"]),(profile,cut,"owned actual Ask fill"))
        paid+=price*qty
    position(edge["after"],pos,named[v["working"]],int(v["workingLeaves"]),int(v["projectedReserve"]),paid)
    if v["kind"]=="requestCancel":
        need(edge["before"]["projectedReserveCents"]==edge["after"]["projectedReserveCents"] and
             edge["before"]["held"]==edge["after"]["held"] and edge["before"]["working"]["cancelPending"] is False,
             (profile,cut,"request does not release"))
    if v["kind"]=="confirmCancel" or v["disposition"]=="rejected":
        need(edge["before"]["held"]==edge["after"]["held"] and edge["before"]["observedFillPrincipalCents"]==
            edge["after"]["observedFillPrincipalCents"],(profile,cut,"not priced by control"))
    if v["disposition"]=="rejected":
        need(edge["before"]==edge["after"],(profile,cut,"genuine rejection unchanged"))
    return paid

pair={}
total=[0,0,0,0,0]
for profile,w in profiles.items():
    cli=args_for(IN["plans/"+w["profile"]])
    stdout=call(profile,STUDY,["rehearse-sized-expiry",*cli])
    witness=read(call("edge-"+profile,WITNESS,["measure",STUDY,*cli]))
    need(stdout.count(b"\n")==1 and stdout.endswith(b"\n") and witness["report"].encode("ascii")+b"\n"==stdout,(profile,"exact product equality"))
    case=read(stdout)
    need(case["syntheticOnly"] is True and case["executionAuthority"] is False and case["profile"]==w["profile"] and
         len(case["cuts"])==9,(profile,"closed report"))
    es=[v for v in oracle_edges if v["profile"]==profile]
    ts=controls[profile]
    actions=[{"kind":"construct","cut":0,"action":None}]
    previous=initial; paid=0
    for c in case["cuts"]:
        at=c["cut"]; q=c["quote"]; physical_row=physical[at]
        raw_status=q["result"][0].lower()+q["result"][1:]
        need(tuple(q[k] for k in ("event","receiver","bidCents","askCents","rawLfSha256"))==
            (int(physical_row["eventTicks"]),int(physical_row["receivedTicks"]),int(physical_row["bidCents"]),
             int(physical_row["askCents"]),digest(raw_quotes[at-1])) and raw_status==physical_row["rawStatus"],(profile,at,"physical quote"))
        if (profile,at) in proposals:
            proposal(c["ordinary"],proposals[profile,at],profile,case)
        elif at==7:
            v=c["ordinary"]
            if ts["c7Status"]=="noProposal":
                need(v is None,(profile,at,"no variant B replay"))
            else:
                need(v["disposition"]==ts["c7Status"] and v["native"] is None and v["calculation"] is None and
                     v["gates"] is None and v["originalCut"]==5,(profile,at,"consumed not reevaluated"))
        elif at==4:
            need(c["ordinary"]["kind"]=="executionPartialFillNotice" and c["ordinary"]["gates"] is None and
                 c["ordinary"]["calculation"] is None,(profile,at,"working order is not new candidate"))
            if ts["c4Request"]=="notDue":
                need(c["expiry"] is None,(profile,at,"no expiry before receiver"))
            else:
                t=c["expiry"]["acceptedTerms"]
                need(c["expiry"]["disposition"]=="cancelRequestedUnresolved" and q["receiver"]==t["deadlineReceiver"] and
                     t["actualReceiver"]<q["event"]<t["deadlineReceiver"] and
                     c["expiry"]["linkedActualRequest"]=="SZE-EXPIRY-REQ-A",(profile,at,"actual receiver equality"))
        elif at==6:
            old=c["ordinary"]
            need(old["disposition"]==ts["c6Status"] and old["linkedActualRequest"]==take(ts["c6LinkedActualRequest"]) and
                 old["gates"] is None and old["calculation"] is None and raw_status=="staleQuote",(profile,at,"actual confirm vs expected identity"))
        else:
            need(c["ordinary"] is None,(profile,at,"no inferred action"))
        if at!=4 or ts["c4Request"]=="notDue":
            need(c["expiry"] is None,(profile,at,"only one scoped expiry"))
        actual_edges=[r["native"] for r in (c["expiry"],c["ordinary"]) if r is not None and r["native"] is not None]
        expected=[v for v in es if int(v["cut"])==at]
        need(len(actual_edges)==len(expected),(profile,at,"physical ordered apply edges"))
        for edge,v in zip(actual_edges,expected,strict=True):
            need(edge["before"]==previous,(profile,at,"immutable prior real state"))
            paid=check_edge(edge,v,paid,profile);previous=edge["after"]
            actions.append({"kind":v["kind"],"cut":at,"action":v["actionId"]})
        need(c["after"]==previous,(profile,at,"no-edge state stable"))
    actions.append({"kind":"complete","cut":9,"action":None})
    need(witness["edges"]==actions,(profile,"cold processor edges"))
    tail=case["terminal"]
    raw=raw_line(tail["ledgerComplete"])
    end_rows=[expected_order(named[x["order"]],int(x["original"]),int(x["filled"]),int(x["canceled"]),
        int(x["outstanding"]),x["lifecycle"],b(x["cancelPending"])) for x in order_roster if x["profile"]==profile]
    actual=(tail["apply"],tail["fills"],tail["expiryRequests"],tail["acceptedConfirmations"],tail["rejectedNotPending"])
    want=tuple(int(w[k]) for k in ("applyCount","fillCount","acceptedExpiry","acceptedConfirmation","rejectedNotPending"))
    need(actual==want and tail["final"]==previous and tail["quotes"]==9,profile)
    need(raw=={"schemaVersion":1,"kind":"complete","index":int(w["terminalIndex"]),"quoteSha256":IN["quotes"][2],
      "maxQuoteAgeMs":250,"quoteCount":9,"actionCount":want[0],"fillCount":want[1],"position":int(w["held"]),
      "workingOrderId":named[w["working"]],"orders":end_rows},(profile,"native Complete"))
    position(tail["final"],int(w["held"]),named[w["working"]],int(w["leaves"]),int(w["reservedCents"]),int(w["paidCents"]))
    total=[a+b for a,b in zip(total,actual,strict=True)]
    pair[profile]=case
need(total==[27,5,4,4,1],"measured aggregate")

# The scoped deadline is intentionally the only differing bound in ordinary acceptance through C3.
def omit_deadline(state):
    r=dict(state)
    if r.get("workingTerms") is not None:
        r["workingTerms"]={k:v for k,v in r["workingTerms"].items() if k!="deadlineReceiver"}
    return r
for a,b0 in zip(pair["p1"]["cuts"][:3],pair["p3"]["cuts"][:3],strict=True):
    need(a["quote"]==b0["quote"] and omit_deadline(a["after"])==omit_deadline(b0["after"]),"causal same-size prefix")
    if a["ordinary"] is not None:
        need(a["ordinary"]["native"]["ledgerLine"]==b0["ordinary"]["native"]["ledgerLine"],"real native matched submit")
det=call("detached-empty-slot",DETACHED,[str(IN["quotes"][0]),str(IN["detached/real-early-terminal-slot"][0])])
lines=det.decode("ascii").splitlines(keepends=True)
expected=rows("detached.tsv")
p1first=[pair["p1"]["cuts"][1]["ordinary"]["native"]["ledgerLine"],pair["p1"]["cuts"][3]["expiry"]["native"]["ledgerLine"],
          pair["p1"]["cuts"][3]["ordinary"]["native"]["ledgerLine"]]
need(len(lines)==len(expected)==6 and lines[:3]==p1first,"detached real exact prefix")
for line,v in zip(lines,expected,strict=True):
    r=raw_line(line)
    if v["kind"]=="complete":
        need((r["kind"],r["index"],r["actionCount"],r["fillCount"],r["position"],r["workingOrderId"],r["quoteSha256"])==
             ("complete",6,5,1,1,"SZE-ORDER-B",IN["quotes"][2]),"actual detached terminal")
    else:
        need((r["index"],r["line"],r["id"],r["type"],r["units"],r["position"],r["outcome"])==
            (int(v["index"]),int(v["cut"]),v["actionId"],v["kind"],n(v["quantity"]),int(v["held"]),"accepted"),
            ("detached true edge",v))
        need(r["order"]["outstanding"]==int(v["workingLeaves"]),("detached order leaves",v))
        if v["fillAskCents"]!="-":
            need(r["fill"]["price"]*100==int(v["fillAskCents"]),"detached actual Ask")
        else:
            need(r["fill"] is None,"no detached induced fill")

bad=rows("negative-index.tsv",NEG)
need(len(bad)==18,"closed rebound set")
for v in bad:
    changes={}
    if v["reboundRolesAndCapturedFiles"]!="-":
        changes={role:NEG[replacement] for role,replacement in
            [piece.split("=") for piece in v["reboundRolesAndCapturedFiles"].split(",")]}
    args=args_for(NEG[v["exactReboundPlan"]],changes)
    observed=read(call("semantic-"+v["case"],WITNESS,["semantic-rebound",STUDY,*args],int(v["rc"])))
    need(observed=={"edges":[],"report":None},(v["case"],"no actual construction/apply or partial"))
    out=call("enrolled-"+v["case"],STUDY,["rehearse-sized-expiry",*args],int(v["rc"]),NEG["refusal.stderr"][1])
    need(len(out)==int(v["stdoutBytes"]),"un-enrolled primary refusal")
missing=args_for(IN["plans/q9-expiry-q9-successor"])
missing[0]=str(OUT/"absent-input-role")
missing[-1]="0"*64
need(call("outer-unenrolled-before-body",STUDY,["rehearse-sized-expiry",*missing],2,NEG["refusal.stderr"][1])==b"",
    "un-enrolled before touching body")
print("Sized expiry: 5 scopes / 45 quote cuts / 27 native Apply / 5 fills / 4 actual expiry and accepted confirm / 5 Complete, 18 zero-edge rebounds")
