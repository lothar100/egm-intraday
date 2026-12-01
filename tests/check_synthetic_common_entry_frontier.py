"""Detached exact common frontier check; no production path reads these oracles."""
import csv
import hashlib
import io
import json
from decimal import Decimal
from pathlib import Path
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]
F=ROOT/"fixtures/synthetic-common-entry-frontier-v1"
L=ROOT/"tests/common_entry_frontier_literal"
MANIFEST="0f9c38ca012fa1bad911cbaa3de17a843550e2bdcd83d21b5591c00ecb4b3434"
PROFILES=["no-overlap","overlap-high-suffix","overlap-low-suffix"]
PINS={
    "membership.tsv":"2eda99d73daccbffd63e331ff55b720f73de8de9d41b56178116eb49720d5d78",
    "calendar.tsv":"751873e34eebfb10d3378698a926e1905bcb5da2fee9d0bdc7847f9c20328111",
    "liquidity.tsv":"a7e183b1badf7d785f70fc44cd5111cdfd6c34f805eebc5d24236a2418fb9ba4",
    "actions.tsv":"4b0565df150ce352033a2e197492381bf53a40bd9449d0d4e589e3f37e104db0",
    "metric.tsv":"35889167eb392268b46c41580fc1d18ce4625650265eb76f865bfc42ab4d829b",
    "native.tsv":"11bee0c5c7c7c490d8a069e6dc69d76a4bac65c9d1203bd6f60e59a6511a66b7",
    "terminal.tsv":"6e593011c29ec9f97f9e46755d9d00e108de972698cc0e24a2e927dc3bf3d6e5",
    "causal.tsv":"ec1eb43bcb181fe47f5956c322352aaa5e6266b764b5d04dce2e33b393b7b649",
    "witnesses.tsv":"4c9ce22915afaadaae817e3a161a3fc83b0527fa163e7cab9e7b0b496590dddb",
    "distinctions.tsv":"e4d60e06f6b8cf4d80a2269277e6127d232b3521783ce418303154c54b142fff",
    "clocks.tsv":"dd4930cc1b2f4720ba5948f66e18c806874def43f97564907daefeafeda6ce21",
    "earlierExact.tsv":"300e1abf5a111e2272f08804c35435043b6986d8770f53bf984dc8af6b2d4799",
    "negative.tsv":"83b06f5725d73acdc6a2e556610befa4a609d6adee738b77a9c7e184890d9b77",
    "negative-splices.jsonl":"a51a19144c9e0f03b392a89524ae5b70cf34ae7ba971d9f40ce5cbdf404a60d5",
    "refuse.stderr":"ca340c79bffafb5e115593d93758f05adb1a2d13fde94aa1a387831d57a01848",
}

def sha(x):
    return hashlib.sha256(x).hexdigest()

def tab(b):
    return list(csv.DictReader(io.StringIO(b.decode("ascii")),delimiter="\t"))

def optional(s,transform=str):
    return None if s=="-" else transform(s)

def at(s):
    assert s.startswith("2034-11-05T05:") and s.endswith("Z")
    hh,mm,ss=s[11:-1].split(":")
    sec,_,frac=ss.partition(".")
    return ((int(hh)-5)*3600+(int(mm)-29)*60+int(sec)-59)*10_000_000+int(frac.ljust(7,"0"))

def position(got,x):
    assert got=={"held":int(x["held"]),"leaves":int(x["leaves"]),"working":optional(x["working"]),
                 "diagnosticPrincipal":int(x["diagnosticPrincipal"])}
    assert all(type(got[k]) is int for k in ("held","leaves","diagnosticPrincipal"))

def native_edge(got,x,q):
    target={"ordinal":int(x["applyOrdinal"]),"cut":int(x["cut"]),"actionId":x["id"],"orderId":x["order"],"type":x["type"],
            "outcome":x["nativeOutcome"],"lifecycle":x["orderLifecycle"],"fillCents":optional(x["executedAskCents"],int),
            "source":int(x["sourceTicks"]),"receiver":int(x["receiptTicks"]),
            "priorSubmitReceiver":optional(x["submitReceiptTicks"],int)}
    assert {k:v for k,v in got.items() if k!="ledgerLine"}==target
    wire=got["ledgerLine"]; assert wire.endswith("\n") and wire.count("\n")==1
    data=json.loads(wire,parse_float=Decimal)
    assert data["kind"]=="action" and data["outcome"]=="accepted" and data["quoteResult"]=="ready" and data["reason"] is None
    assert [data[k] for k in ("index","line","id","orderId","type")] == [got[k] for k in ("ordinal","cut","actionId","orderId","type")]
    assert data["order"]["side"]=="buy" and data["order"]["lifecycle"]==target["lifecycle"]
    if x["type"]=="submit":
        assert data["side"]=="buy" and data["fill"] is None and data["order"]["outstanding"]==1
    else:
        assert data["side"] is None and data["fill"]["side"]=="buy" and data["fill"]["units"]==1
        assert data["fill"]["price"]*100==target["fillCents"]==q["askCents"]!=q["bidCents"]
        assert target["fillCents"] not in (145,150) and got["priorSubmitReceiver"]<q["source"]<q["receiver"]

def old_parity(argv):
    universe,civil,prints,paper,baseline=map(Path,argv)
    t=(L/"earlierExact.tsv").read_bytes()
    assert sha(t)==PINS["earlierExact.tsv"]
    dirs={"universe":universe,"civil":civil,"prints":prints}
    raw=paper.read_bytes(); assert raw==baseline.read_bytes()
    groups=[]
    for item in tab(t):
        if item["study"]=="legacy":
            expected=raw
        else:
            d=dirs[item["study"]]
            expected=(d/(item["profile"]+".stdout")).read_bytes()
            assert (d/(item["profile"]+".status")).read_bytes()==b"0\n"
            assert (d/(item["profile"]+".stderr")).read_bytes()==b""
            groups.append(item["study"])
        assert len(expected)==int(item["bytes"]) and sha(expected)==item["sha256"]
    assert [groups.count(k) for k in ("universe","civil","prints")]==[3,8,7]
    print("Prior exact canonical stdout byte-parity 3 universe / 8 civil / 7 print and 3173-byte native paper.")

def run():
    dotnet,exe,witness,native,where=sys.argv[1:]
    out=Path(where).resolve();out.mkdir()
    def invoke(dll,args,tag):
        a=subprocess.run([dotnet,dll,*args],timeout=12,capture_output=True,check=False)
        (out/(tag+".stdout")).write_bytes(a.stdout)
        (out/(tag+".stderr")).write_bytes(a.stderr)
        (out/(tag+".status")).write_text(f"{a.returncode}\n",encoding="ascii")
        return a.returncode,a.stdout,a.stderr
    def good(dll,args,tag):
        rc,data,e=invoke(dll,args,tag)
        assert (rc,e)==(0,b"") and data.count(b"\n")==1 and data.endswith(b"\n"),(tag,e)
        return json.loads(data)
    protected={p:(L/p).read_bytes() for p in PINS}
    assert {p:sha(v) for p,v in protected.items()}==PINS
    tables={p[:-4]:tab(v) for p,v in protected.items() if p.endswith(".tsv") and p!="negative.tsv"}
    manifest=(F/"manifest.tsv").read_bytes()
    assert sha(manifest)==MANIFEST
    roles={}
    for line in manifest.decode("ascii").splitlines():
        role,sz,pin=line.split("\t")
        p=F/"roles"/(role+".wire")
        assert role not in roles and p.stat().st_size==int(sz) and sha(p.read_bytes())==pin
        roles[role]=(str(p),pin)
    assert len(roles)==13 and set((F/"roles").rglob("*.wire"))=={Path(p) for p,_ in roles.values()}
    def read(role):
        return [json.loads(l) for l in Path(roles[role][0]).read_bytes().splitlines()]
    def args(case,override=None):
        p="plans/"+case; raw=read(p)[0]
        order=[m["role"] for m in raw["roles"]]
        assert len(order)==8 and p not in order
        change={} if override is None else override
        return [v for key in [*order,p] for v in change.get(key,roles[key])]
    rc,raw,err=invoke(native,[roles["quotes"][0],"--max-quote-age-ms","250"],"native-source")
    assert rc==0 and not err
    quotes=[]
    for line,b,proof in zip(raw.splitlines(),Path(roles["quotes"][0]).read_bytes().splitlines(keepends=True),tables["clocks"],strict=True):
        data=json.loads(line,parse_float=Decimal);q=data["quote"]
        assert data["entryDataReady"] is True and data["result"]=="ready" and data["line"]==q["sequence"]==int(proof["cut"])
        assert at(q["eventAtUtc"])==int(proof["quoteEventTicks"]) and at(q["receivedAtUtc"])==int(proof["decisionReceiptTicks"])
        assert q["bid"]*100==int(proof["bidCents"]) and q["ask"]*100==int(proof["askCents"]) and sha(b)==proof["quoteLfSha256"]
        quotes.append({"cut":data["line"],"source":at(q["eventAtUtc"]),"receiver":at(q["receivedAtUtc"]),
                       "bidCents":int(q["bid"]*100),"askCents":int(q["ask"]*100),"rawLfSha256":sha(b)})
    assert len(quotes)==11
    bycase={};counts={}
    for profile in PROFILES:
        actual=good(exe,args(profile),profile)
        assert {k:v for k,v in actual.items() if k not in ("cuts","terminal")}=={
            "schemaVersion":1,"domain":"egm-synthetic-common-entry-frontier-v1/result","syntheticOnly":True,"executionAuthority":False}
        assert actual["syntheticOnly"] is True and actual["executionAuthority"] is False
        rows=actual["cuts"];bycase[profile]=rows
        assert [r["quote"] for r in rows]==quotes
        rule_case=next(x for x in tables["actions"] if x["profile"]==profile)
        bound=[x["role"] for x in read("plans/"+profile)[0]["roles"]]
        member_by_id={e["receiptId"]:e for e in read(bound[4])}
        print_by_rev={f'{e["payload"]["tradeId"]}:{e["payload"]["revision"]}':e for e in read(bound[5])}
        coverage={e["receiptId"]:e for e in read("coverage")}
        raw_actions=read("frontiers");edges=[]
        for cut,row in enumerate(rows,1):
            assert set(row)=={"cut","quote","rules","decision","position"} and row["cut"]==cut
            q=row["quote"];g=row["rules"]
            assert set(g)=={"membership","civilWindow","printLiquidity"}
            def choose(group):
                return next(r for r in tables[group] if r.get("profile","all") in {"all",profile}
                            and int(r["fromCut"])<=cut<=int(r["throughCut"]))
            m=choose("membership");c=choose("calendar");p=choose("liquidity")
            for field,ex in [("membership",m),("civilWindow",c),("printLiquidity",p)]:
                x=g[field];assert (x["state"],x["reason"])==(ex["state"],ex["reason"])
            member=g["membership"]["proof"]
            if m["selectedReceipt"]=="-":
                assert member is None
            else:
                expected=member_by_id[m["selectedReceipt"]]
                assert member=={"revision":expected["revisionId"],"receiptId":expected["receiptId"],"source":"synthetic-common-roster",
                    "published":expected["sourcePublishedOffsetTicks"],"received":expected["observedReceiptOffsetTicks"],
                    "effectiveFrom":expected["effectiveFromEventTicks"],"effectiveUntil":expected["effectiveUntilEventTicksExclusive"]}
                assert member["received"]<q["receiver"] and member["effectiveFrom"]<=q["source"]<member["effectiveUntil"]
            civil=g["civilWindow"]["proof"]
            assert civil=={"receiptId":c["selectedReceipt"],"source":"synthetic-common-calendar","published":10500000,
                            "received":10700000,"open":int(c["openTicks"]),"cutoff":int(c["entryCutoffTicks"]),"end":int(c["sessionEndTicks"])}
            assert civil["received"]<q["receiver"]
            liq=g["printLiquidity"]
            assert (liq["count"],liq["lots"])==(optional(p["count"],int),optional(p["lots"],int))
            if p["activeVersions"]=="-":
                assert liq["proof"] is None and liq["activeVersions"] is None
            else:
                assert type(liq["count"]) is int and type(liq["lots"]) is int
                proof=liq["proof"];b=coverage[proof["receiptId"]]
                assert proof=={"receiptId":b["receiptId"],"source":"synthetic-common-trade-coverage",
                                "fromOpen":b["fromSourceEventOpenTicks"],"throughInclusive":b["throughSourceEventInclusiveTicks"],
                                "published":b["sourcePublishedOffsetTicks"],"received":b["observedReceiptOffsetTicks"]}
                assert proof["received"]<q["receiver"] and proof["fromOpen"]<=q["source"]-10_000_000<q["source"]<=proof["throughInclusive"]
                for version,key in zip(liq["activeVersions"],p["activeVersions"].split(","),strict=True):
                    rawrow=print_by_rev[key];y=rawrow["payload"]
                    assert version=={"id":y["tradeId"],"revision":y["revision"],"event":y["originalEventOffsetTicks"],
                                    "firstReceipt":rawrow["observedReceiptOffsetTicks"],"quantity":y["quantity"]}
                    assert version["firstReceipt"]<q["receiver"] and q["source"]-10_000_000<version["event"]<=q["source"]
            position(row["position"],choose("metric"))
            wanted=rule_case.get("cut"+str(cut)); decision=row["decision"]; action=raw_actions[cut-1]["action"]
            if wanted is None:
                assert decision is None and action is None
                continue
            assert decision["intent"]==(action["intentId"] if action["kind"]=="entry" else action["originIntentId"])
            assert decision["ruling"]==wanted
            if wanted not in ("entrySubmitted","actualFill"):
                assert decision["actual"] is None
            else:
                spec=next(x for x in tables["native"] if int(x["cut"])==cut)
                native_edge(decision["actual"],spec,q)
                edges.append(decision["actual"]["actionId"])
        assert good(witness,["measure",exe,*args(profile)],profile+"-measured")==edges
        counts[profile]=edges
        t=actual["terminal"];o=next(x for x in tables["terminal"] if x["profile"]==profile)
        assert (t["cutCount"],t["applyCount"],t["fills"])==tuple(int(o[k]) for k in ("physicalCuts","nativeApply","nativeFills"))
        position(t["position"],{"held":o["held"],"working":o["working"],"leaves":"0","diagnosticPrincipal":o["diagnosticPrincipal"]})
        z=t["ledgerComplete"];assert z.endswith("\n") and z.count("\n")==int(o["nativeComplete"])==1
        final=json.loads(z)
        assert final["kind"]=="complete" and final["quoteSha256"]==roles["quotes"][1] and final["quoteCount"]==11
        assert final["actionCount"]==len(edges) and final["fillCount"]==t["fills"] and final["index"]==len(edges)+1
        assert final["position"]==t["position"]["held"] and final["workingOrderId"] is None and final["maxQuoteAgeMs"]==250
        assert len(final["orders"])==t["fills"] and all(x["lifecycle"]=="filled" for x in final["orders"])

    quiet=bycase["no-overlap"]
    assert not counts["no-overlap"]
    keys=("membership","civilWindow","printLiquidity")
    assert all(any(row["rules"][k]["state"]=="satisfied" for row in quiet) for k in keys)
    assert not any(all(row["rules"][k]["state"]=="satisfied" for k in keys) for row in quiet)
    assert quiet[8]["rules"]["membership"]["proof"] is None # equality at receiver 19.0m
    assert quiet[9]["rules"]["membership"]["proof"]["received"]==19_000_000
    c=tables["causal"][0];p,q=c["pair"].split("_vs_")
    start,end=int(c["sharedFrom"])-1,int(c["sharedThrough"])
    assert json.dumps(bycase[p][start:end],separators=(",",":"))==json.dumps(bycase[q][start:end],separators=(",",":"))
    assert counts[p]==counts[q]==c["exactMeasuredNativeIds"].split(",")
    assert [bycase[w][int(c["firstChangedCut"])-1]["rules"]["printLiquidity"]["lots"] for w in (p,q)]==[6,3]
    for row in tables["distinctions"]:
        actual=bycase[row["profile"]][int(row["cut"])-1]
        assert [actual["rules"][k]["state"] for k in keys]==[row[k] for k in keys]
        assert actual["decision"]["ruling"]==row["rowOutcome"]
    # Nonvacuous evidence not taken from the candidate's absent output: two received prints, only partial C2 proof.
    base=read("prints/high")[:2]
    assert sum(r["payload"]["quantity"] for r in base)==5 and all(r["observedReceiptOffsetTicks"]<12_000_000 for r in base)
    assert read("coverage")[0]["fromSourceEventOpenTicks"]>quotes[1]["source"]-10_000_000
    for control in tables["witnesses"]:
        profile=control["profile"];i=int(control["withheldPhysicalCut"])
        prior=[] if control["replayedPriorNativeIds"]=="-" else control["replayedPriorNativeIds"].split(",")
        mode="held" if prior else "flat"
        assert bycase[profile][i-1]["decision"]["actual"] is None
        z=good(witness,[f"viable-{mode}-{i}",exe,*args(profile)],profile+"-viable-"+str(i))
        assert (z["id"],z["cut"],z["outcome"],z["priorHeld"],z["priorWorking"])==(
            control["nativeOtherwiseViableId"],i,"accepted",int(control["heldBefore"]),optional(control["workingBefore"]))
        assert z["edges"]==[*prior,z["id"]] and json.loads(z["ledgerLine"])["id"]==z["id"]

    negative={(e["fault"],e["profile"],e["role"]):(int(e["bytes"]),e["sha256"]) for e in tab(protected["negative.tsv"])}
    for i,raw in enumerate(protected["negative-splices.jsonl"].splitlines(),1):
        x=json.loads(raw);case=x["profile"];mod={}
        for s in x["changes"]:
            role=s["role"];blob=Path(roles[role][0]).read_bytes()
            a=s["prefixBytes"];b=a+s["removeBytes"]
            assert s["removeSha256"]==sha(blob[a:b])
            data=blob[:a]+s["insertAscii"].encode("ascii")+blob[b:]
            size,pin=negative.pop((x["name"],case,role))
            assert len(data)==size and sha(data)==pin
            target=out/f"altered-{i}-{role.replace('/','-')}.wire";target.write_bytes(data)
            mod[role]=(str(target),pin)
        command=args(case,mod);assert len(mod)==2 and "plans/"+case in mod
        for ident,path,pin in zip(json.loads(Path(command[-2]).read_bytes())["roles"],command[:-2:2],
                                  command[1:-2:2],strict=True):
            b=Path(path).read_bytes();assert ident["bytes"]==len(b) and ident["sha256"]==sha(b)==pin
        assert invoke(exe,command,"bad-"+str(i))==(2,b"",protected["refuse.stderr"])
        assert invoke(witness,["rebound",exe,*command],"semantic-"+str(i))==(
            2,b"",b"semantic preflight refused; actual native apply count=0\n")
    assert i==10 and not negative and all(sha(Path(p).read_bytes())==digest for p,digest in roles.values())
    print(json.dumps(dict(syntheticOnly=True,profiles=len(bycase),nativeQuoteFrontiers=sum(map(len,bycase.values())),
        actualNativeApply=sum(map(len,counts.values())),actualOwnedAskFills=sum(e.count("F6") for e in counts.values()),
        nativeComplete=len(bycase),noOverlapActualApply=len(counts["no-overlap"]),equalMeasuredCuts=6,
        detachedNativeViability=len(tables["witnesses"]),semanticZeroBeforeApply=i,outerRefusals=i,manifestSha256=MANIFEST),sort_keys=True))

if __name__=="__main__":
    if sys.argv[1]=="earlier":
        old_parity(sys.argv[2:])
    else:
        run()
