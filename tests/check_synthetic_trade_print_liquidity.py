"""Detached exact point-in-time source liquidity proof."""
import csv
import hashlib
import io
import json
from decimal import Decimal
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
F=ROOT/"fixtures/synthetic-trade-print-liquidity-v1"
L=ROOT/"tests/trade_print_liquidity_literal"
PROFILES=["timely-quantity-correction","equal-quantity-correction","equal-bust-alternate","count-below","known-quiet","incomplete-coverage","equal-coverage"]
MANIFEST="a17ed7adc3032e58d7cfe5dd85da10fcca1c1d53bcb6aee99fa9aa0e3c60ea5f"
PINS={
    "feature.tsv":"da6316d84573a91a29f9bd841156d466c39ba8d02557c38ce888014a8a8bf602",
    "routing.tsv":"7ff08526869b375ea64e981c6314439b7cbf268a0d62d448c5939bb5678c819c",
    "states.tsv":"f161061c4078aa93cd0dc7db3f0bf5a22faf9780bbafa11222d856fffd574266",
    "native.tsv":"47f793185ef638cc9ddc57cc3a02e7aa4bb67b7389b5ff607358787c1b10e5d9",
    "terminals.tsv":"25489216f5bc7ba19042dddb03028382402cfd324aebc942d9ce718ecf1472fe",
    "clocks.tsv":"c5e35dcd76aa366e765e8201b45277ab81994c4ea21f4db5b5707b5a939c9e23",
    "boundaries.tsv":"bb16265c32c1325d08dcb766f6823be86b700a79b35148bc428e142d147dbec8",
    "provenance.tsv":"ae550d8719c83128784894905edac4882dfa83dee1accf97b929ff58eb4dcfcc",
    "viable.tsv":"0d580eded5c613e00bf14aed079c2e3169edbb8b90c63498171427d7e4544913",
    "causal.tsv":"5cae71ee253bda51b9953819b4f1f27fd5365ddc8f68a6a849662e41145d3ef0",
    "negative.tsv":"1ff8a1a86297903537d5e8c0433fb4d08b4ac2617f4e98456be3f9c271f89d43",
    "negative-splices.jsonl":"2a7437fb5b31f5fd7a5da00b4690ac2fbfae7d6e2b32ee11131b732ed0b1c689",
    "refuse.stderr":"f0c1d1bd27aedcedb11660f66756e59f49d763b6c6a9d0a1bee1b8d9bdabf425",
}

def sha(data):
    return hashlib.sha256(data).hexdigest()

def table(data):
    return list(csv.DictReader(io.StringIO(data.decode("ascii")),delimiter="\t"))

def value(s):
    return None if s=="-" else int(s)

def offset(s):
    assert s[:17]=="2034-04-14T15:00:" and s.endswith("Z")
    raw=s[17:-1]
    before,_,fraction=raw.partition(".")
    return int(before)*10_000_000+int(fraction.ljust(7,"0"))

def check_position(got, expected):
    assert got=={"held":int(expected["held"]),"working":None if expected["working"]=="-" else expected["working"],
                 "leaves":int(expected["leaves"]),"diagnosticPrincipal":int(expected["diagnosticPrincipal"])}
    assert all(type(got[k]) is int for k in ("held","leaves","diagnosticPrincipal"))

def check_edge(got, expect, quote):
    needed={
        "index":int(expect["index"]),"physicalCut":int(expect["cut"]),"id":expect["actualActionId"],"order":expect["orderId"],
        "type":expect["nativeCommand"],"outcome":expect["nativeOutcome"],"orderLifecycle":expect["nativeLifecycle"],
        "fillCents":value(expect["fillCents"]),"quoteSourceTick":int(expect["quoteSourceTick"]),
        "quoteReceiptTick":int(expect["quoteReceiptTick"]),"actualSubmitReceiptTick":value(expect["actualSubmitReceiptTick"]),
    }
    assert {k:v for k,v in got.items() if k!="nativeLedgerLine"}==needed
    s=got["nativeLedgerLine"];assert s.endswith("\n") and s.count("\n")==1
    n=json.loads(s,parse_float=Decimal)
    assert n["kind"]=="action" and n["quoteResult"]=="ready" and n["outcome"]=="accepted" and n["reason"] is None
    assert n["line"]==got["physicalCut"] and n["index"]==got["index"] and n["id"]==got["id"] and n["orderId"]==got["order"]
    assert n["order"]["lifecycle"]==got["orderLifecycle"] and n["order"]["side"]=="buy"
    if got["type"]=="fill":
        assert n["side"] is None and n["fill"]["side"]=="buy" and n["fill"]["units"]==1
        assert n["fill"]["price"]*100==got["fillCents"]==quote["askCents"]!=quote["bidCents"]
        assert got["actualSubmitReceiptTick"]<quote["eventTicks"]<quote["receiptTicks"]
        assert got["fillCents"] not in {141,145,150}
    else:
        assert n["fill"] is None and n["side"]=="buy" and n["order"]["outstanding"]==1

def run():
    dotnet,exe,witness,native,where=sys.argv[1:]
    out=Path(where).resolve()
    out.mkdir()
    def call(dll, args, tag):
        answer=subprocess.run([dotnet,dll,*args],timeout=12,capture_output=True,check=False)
        (out/(tag+".stdout")).write_bytes(answer.stdout)
        (out/(tag+".stderr")).write_bytes(answer.stderr)
        (out/(tag+".status")).write_text(f"{answer.returncode}\n",encoding="ascii")
        return answer.returncode,answer.stdout,answer.stderr
    def good(dll,args,tag):
        code,msg,err=call(dll,args,tag)
        assert (code,err)==(0,b"") and msg.endswith(b"\n") and msg.count(b"\n")==1,(tag,err)
        return json.loads(msg)

    m=(F/"manifest.tsv").read_bytes()
    assert sha(m)==MANIFEST
    roles={}
    for line in m.decode("ascii").splitlines():
        k,size,pin=line.split("\t")
        path=F/"roles"/(k+".wire")
        assert k not in roles and sha(path.read_bytes())==pin and path.stat().st_size==int(size)
        roles[k]=(str(path),pin)
    assert len(roles)==21 and set((F/"roles").rglob("*.wire"))=={Path(p) for p,_ in roles.values()}
    data={x:(L/x).read_bytes() for x in PINS}
    assert {k:sha(v) for k,v in data.items()}==PINS
    tbl={k[:-4]:table(val) for k,val in data.items() if k.endswith(".tsv") and k!="negative.tsv"}
    def enrollment(p):
        name="plans/"+p
        return [r["role"] for r in json.loads(Path(roles[name][0]).read_bytes())["roles"]]+[name]
    def args(profile, override=None):
        orig={} if override is None else override
        return [v for role in enrollment(profile) for v in orig.get(role,roles[role])]
    def read(key):
        return [json.loads(row) for row in Path(roles[key][0]).read_bytes().splitlines()]

    qpath=roles["quotes"][0]
    code,raw,err=call(native,[qpath,"--max-quote-age-ms","250"],"native-raw")
    assert code==0 and not err
    quotes=[]
    for i,(z,rawline,oracle) in enumerate(zip(raw.splitlines(),Path(qpath).read_bytes().splitlines(keepends=True),
                                               tbl["clocks"],strict=True),1):
        report=json.loads(z,parse_float=Decimal)
        q=report["quote"]
        assert report["line"]==q["sequence"]==int(oracle["cut"])==i and report["entryDataReady"] is True and report["result"]=="ready"
        assert offset(q["eventAtUtc"])==int(oracle["quoteSourceTicks"]) and offset(q["receivedAtUtc"])==int(oracle["quoteReceiptTicks"])
        assert q["bid"]*100==int(oracle["bidCents"]) and q["ask"]*100==int(oracle["askCents"])
        assert sha(rawline)==oracle["lfSha256"]
        quotes.append(dict(cut=i,eventTicks=int(oracle["quoteSourceTicks"]),receiptTicks=int(oracle["quoteReceiptTicks"]),
                           bidCents=int(q["bid"]*100),askCents=int(q["ask"]*100),rawLfSha256=sha(rawline)))
    assert len(quotes)==10

    results={}; calls={}; coverdata={}; observed={}; owned_origins={}
    for profile in PROFILES:
        outcome=good(exe,args(profile),profile)
        assert {k:v for k,v in outcome.items() if k not in {"cuts","terminal"}}=={
          "schemaVersion":1,"domain":"egm-synthetic-trade-print-liquidity-v1/result","syntheticOnly":True,"executionAuthority":False,
          "principalPurpose":"fictionalPrincipalFromActualNativeFillsNotBuyingPower"}
        assert outcome["syntheticOnly"] is True and outcome["executionAuthority"] is False
        rows=outcome["cuts"];results[profile]=rows
        assert [row["quote"] for row in rows]==quotes
        physical=enrollment(profile)
        encountered={}
        physical_prints=read(physical[2])
        for record in physical_prints:
            p=record["payload"]
            encountered.setdefault(f'{p["tradeId"]}:{p["revision"]}',record)
        observed[profile]=encountered
        certs={r["receiptId"]:r for r in read(physical[3])};coverdata[profile]=certs
        actions=read(physical[4])
        allcalls=[]
        routing=next(r for r in tbl["routing"] if r["profile"]==profile)
        ending=next(r for r in tbl["terminals"] if r["profile"]==profile)
        for i,(v,raw) in enumerate(zip(rows,actions,strict=True),1):
            assert set(v)=={"cut","quote","liquidity","decision","position"} and v["cut"]==i
            liq=v["liquidity"]
            assert set(liq)=={"windowOpenExclusiveTicks","windowThroughInclusiveTicks","coverage","proof",
                             "knownCount","knownLots","selectedVersions"}
            q=v["quote"]
            assert liq["windowOpenExclusiveTicks"]==q["eventTicks"]-10_000_000 and liq["windowThroughInclusiveTicks"]==q["eventTicks"]
            feature=next(r for r in tbl["feature"] if r["profile"] in {"all",profile} and
                         int(r["fromCut"])<=i<=int(r["throughCut"]))
            assert liq["coverage"]==feature["coverage"]
            assert (liq["knownCount"],liq["knownLots"])==(value(feature["knownCount"]),value(feature["knownLots"]))
            if feature["coverage"]=="unavailable":
                assert liq["proof"] is None and liq["selectedVersions"] is None
            else:
                assert type(liq["knownCount"]) is int and type(liq["knownLots"]) is int
                record=certs[feature["chosenCoverageReceipt"]]
                assert liq["proof"]=={"receiptId":record["receiptId"],"observerSource":"synthetic-print-coverage-observer",
                  "fromOpenTicks":record["fromSourceEventOpenTicks"],"throughInclusiveTicks":record["throughSourceEventInclusiveTicks"],
                  "sourcePublishedTicks":record["sourcePublishedOffsetTicks"],"observedReceiptTicks":record["observedReceiptOffsetTicks"]}
                assert record["observedReceiptOffsetTicks"]<q["receiptTicks"]
                assert record["fromSourceEventOpenTicks"]<=liq["windowOpenExclusiveTicks"]
                assert q["eventTicks"]<=record["throughSourceEventInclusiveTicks"]
                expected=[] if feature["printVersions"]=="none" else feature["printVersions"].split(",")
                assert len(liq["selectedVersions"])==len(expected)
                for got,k in zip(liq["selectedVersions"],expected,strict=True):
                    seed=encountered[k];f=seed["payload"]
                    assert got=={"id":f["tradeId"],"revision":f["revision"],"printSource":"synthetic-original-print-stream",
                       "originalEventTicks":f["originalEventOffsetTicks"],"versionSourceTicks":f["versionSourceOffsetTicks"],
                       "firstObservedReceiptTicks":seed["observedReceiptOffsetTicks"],"firstPhysicalOrdinal":seed["physicalOrdinal"],
                       "quantity":f["quantity"],"priceCents":f["priceCents"]}
                    assert got["firstObservedReceiptTicks"]<q["receiptTicks"] and liq["windowOpenExclusiveTicks"]<got["originalEventTicks"]<=q["eventTicks"]
            s=next(r for r in tbl["states"] if r["profile"] in {"all",profile} and int(r["fromCut"])<=i<=int(r["throughCut"]))
            check_position(v["position"],s)
            status=routing.get("cut"+str(i),"-")
            d=v["decision"]; authored=raw["action"]
            if status=="-":
                assert d is None and authored is None
                continue
            assert authored is not None and d["intent"]==(authored["intentId"] if authored["kind"]=="entry" else authored["originIntentId"])
            assert d["ruling"]==status
            want=next((r for r in tbl["native"] if r["profile"] in {"all",profile} and int(r["cut"])==i),None)
            if want is None:
                assert d["native"] is None
            else:
                check_edge(d["native"],want,q)
                allcalls.append(d["native"]["id"])
        calls[profile]=good(witness,["measure",exe,*args(profile)],profile+"-measured")
        assert calls[profile]==allcalls
        terminal=outcome["terminal"]; owned_origins[profile]=terminal
        assert (terminal["cuts"],terminal["applies"],terminal["fills"])==tuple(int(ending[k]) for k in ("cuts","applies","actualFills"))
        assert terminal["applies"]==len(allcalls)
        check_position(terminal["position"],{"held":ending["held"],"working":ending["slot"],"leaves":"0",
                                             "diagnosticPrincipal":ending["diagnosticPrincipal"]})
        wire=terminal["nativeCompleteLine"]; assert wire.endswith("\n") and wire.count("\n")==int(ending["complete"])==1
        eof=json.loads(wire)
        assert eof["kind"]=="complete" and eof["quoteSha256"]==roles["quotes"][1] and eof["quoteCount"]==10
        assert eof["index"]==terminal["applies"]+1 and eof["actionCount"]==terminal["applies"] and eof["fillCount"]==terminal["fills"]
        assert eof["position"]==terminal["position"]["held"] and eof["workingOrderId"] is None and eof["maxQuoteAgeMs"]==250
        assert len(eof["orders"])==terminal["fills"] and all(c["lifecycle"]=="filled" for c in eof["orders"])

    # These assertions are independent of the reports' declared eligibility.
    for leaf in tbl["boundaries"]:
        p=leaf["profile"]; i=int(leaf["cut"]); row=results[p][i-1]; q=row["quote"]
        assert q["eventTicks"]==int(leaf["upperInclusive"]) and q["receiptTicks"]==int(leaf["decisionReceipt"])
        assert row["liquidity"]["windowOpenExclusiveTicks"]==int(leaf["lowerOpen"])
        assert row["decision"]["ruling"]==leaf["actualGateResult"]
        proof=next(v for v in coverdata[p].values() if v["observedReceiptOffsetTicks"]==int(leaf["proofObservation"]))
        assert proof["fromSourceEventOpenTicks"]==int(leaf["proofFromOpen"]) and proof["throughSourceEventInclusiveTicks"]==int(leaf["proofThroughInclusive"])
        if leaf["correctionObservation"]!="-":
            alt=observed[p]["P2:2"];f=alt["payload"]
            assert f["originalEventOffsetTicks"]==int(leaf["correctedTradeOriginalEvent"])
            assert alt["observedReceiptOffsetTicks"]==int(leaf["correctionObservation"])
    for p in ("incomplete-coverage","equal-coverage"):
        visible=[observed[p][key] for key in ("P1:1","P2:1")]
        assert all(v["observedReceiptOffsetTicks"]<16_000_000 and 5_900_000<v["payload"]["originalEventOffsetTicks"]<=15_900_000 for v in visible)
        assert sum(v["payload"]["quantity"] for v in visible)==5
        assert results[p][5]["liquidity"]["knownLots"] is None
    for key in ("equal-quantity-correction","equal-bust-alternate"):
        both=[o for o in read(enrollment(key)[2]) if o["payload"]["tradeId"]=="P1"]
        assert [n["observedReceiptOffsetTicks"] for n in both]==[8_200_000,17_700_000] and both[0]["payload"]==both[1]["payload"]
        assert [v["firstObservedReceiptTicks"] for v in results[key][8]["liquidity"]["selectedVersions"] if v["id"]=="P1"]==[8_200_000]
    old=tbl["provenance"]
    for k,profile,mark in [("P0","equal-quantity-correction","P0:1"),
                           ("P1","equal-quantity-correction","P1:1"),("P2","equal-quantity-correction","P2:1"),
                           ("P2-equal-corrected","equal-quantity-correction","P2:2"),
                           ("P2-equal-busted","equal-bust-alternate","P2:2"),
                           ("P2-timely-corrected","timely-quantity-correction","P2:2"),
                           ("P1-count-below","count-below","P1:1"),("P1-quiet","known-quiet","P1:1")]:
        e=next(r for r in old if r["id"]==k); record=observed[profile][mark];x=record["payload"]
        assert [int(e[q]) for q in ("version","originalEvent","versionSource","firstReceipt","activeLots")]==[
            x["revision"],x["originalEventOffsetTicks"],x["versionSourceOffsetTicks"],record["observedReceiptOffsetTicks"],x["quantity"]]
        assert value(e["priceCents"])==x["priceCents"]

    c=tbl["causal"][0]; first,last=c["pair"].split("_vs_")
    lo,hi=int(c["exactMeasuredRowsFrom"])-1,int(c["exactMeasuredRowsThrough"])
    assert results[first][lo:hi]==results[last][lo:hi]
    assert [(v["decision"]["native"]["id"]) for v in results[first][lo:hi] if v["decision"] and v["decision"]["native"]]==c["actualSameNativeEdgesThrough"].split(",")
    assert [results[k][6]["liquidity"]["knownLots"] for k in (first,last)]==[4,2]
    assert [results[k][8]["decision"]["ruling"] for k in (first,last)]==["insufficientVolume","insufficientCountAndVolume"]

    for v in tbl["viable"]:
        p=v["profile"];i=int(v["withheldCut"])
        assert results[p][i-1]["decision"]["native"] is None
        before=results[p][i-2]["position"]
        assert before==results[p][i-1]["position"]
        actual=good(witness,[f"viable-{i}",exe,*args(p)],p+"-viable-"+str(i))
        assert (actual["cut"],actual["id"],actual["outcome"],actual["priorHeld"],actual["priorWorking"],actual["principal"])==(
            i,v["otherwiseSubmittedId"],"accepted",int(v["priorHeld"]),None,int(v["principal"]))
        assert actual["applies"]==[*v["separatePriorNativeActions"].split(","),v["otherwiseSubmittedId"]]
        assert json.loads(actual["nativeLedgerLine"])["id"]==v["otherwiseSubmittedId"]

    bad={(v["name"],v["profile"],v["role"]):(int(v["bytes"]),v["sha256"]) for v in table(data["negative.tsv"])}
    for i,raw in enumerate(data["negative-splices.jsonl"].splitlines(),1):
        n=json.loads(raw);p=n["profile"];sub={}
        for x in n["changes"]:
            k=x["role"]; old=Path(roles[k][0]).read_bytes()
            lo=x["prefixBytes"]; hi=lo+x["removeBytes"]
            assert sha(old[lo:hi])==x["removeSha256"]
            new=old[:lo]+x["insertAscii"].encode("ascii")+old[hi:]
            size,pin=bad.pop((n["name"],p,k))
            assert len(new)==size and sha(new)==pin
            target=out/f"altered-{i}-{k.replace('/', '-')}.wire";target.write_bytes(new)
            sub[k]=(str(target),pin)
        command=args(p,sub)
        assert len(sub)==2 and "plans/"+p in sub
        rebound=json.loads(Path(command[-2]).read_bytes())
        for role,path,pin in zip(rebound["roles"],command[:-2:2],command[1:-2:2],strict=True):
            actual=Path(path).read_bytes()
            assert len(actual)==role["bytes"] and sha(actual)==pin==role["sha256"]
        assert call(exe,command,f"invalid-{i}")==(2,b"",data["refuse.stderr"])
        assert call(witness,["rebound",exe,*command],f"semantic-{i}")==(
            2,b"",b"semantic preflight refused; actual native apply count=0\n")
    assert i==10 and not bad and all(sha(Path(p).read_bytes())==dig for p,dig in roles.values())
    print(json.dumps(dict(syntheticOnly=True,profiles=len(results),nativeQuoteFrontiers=sum(len(v) for v in results.values()),
      realNativeApply=sum(len(v) for v in calls.values()),nativeFills=sum(v["fills"] for v in owned_origins.values()),
      nativeComplete=len(owned_origins),detachedNativeViable=len(tbl["viable"]),coherentZeroBeforeApply=i,
      outerRefusals=i,manifestSha256=MANIFEST),sort_keys=True))

if __name__=="__main__":
    run()
