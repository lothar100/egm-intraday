"""Detached exact native civil-session evidence; product consumes no oracle."""
import csv
import hashlib
import io
import json
import os
from decimal import Decimal
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
F = ROOT / "fixtures/synthetic-civil-session-v1"
O = ROOT / "tests/civil_session_literal"
PROFILES = ["fall-first","fall-second","fall-ambiguous","fall-conflict","fall-unobserved","spring-unique","spring-proven-gap","spring-outside-coverage"]
RAW_PIN = "ea9c81591f588f855493bd4ca25e1581a4e8e0a206e63883d08dd64657c855a5"
PINS = {
    "endpoint.tsv": "a27fd07ac80a7b50b59313861c5eb66e292753f13d61e06349ce8fdf6918920e",
    "decisions.tsv": "e290b2a44d9006d3b771bca280624c7be5b795084f70e641a4a84dd68b0dae8d",
    "route.tsv": "a64fde84f3de8c446d0831f03fb509ef756bf416c98171e0a6c5a69f0ca2c1e1",
    "springRoute.tsv": "ce507cd675662dcb827f80431b112114a5cbe560fddedb5109423e1fb170e829",
    "native.tsv": "70b7807f75d9c86c13061a17dc27f8af3bcf095c4ef34fedc80b6ecfbabbca5d",
    "termini.tsv": "48ed4e99284a2196b0d51c987e06a751e06425967a0d66346aa011ce130e69ab",
    "positions.tsv": "082d9aced7325b2b052d8a944cbc03c078962fbef312d6a466256596578f2f4d",
    "detached.tsv": "cbc2527789fac24ae307c1f91db4a0f6654a7f9f78a14c3d8fe133b32542eee0",
    "boundary.tsv": "87869fbc75ae134d2c41ce985c96f9e3438c8932301f65bc4e5e50614e526522",
    "clocks.tsv": "3525a0e73d8acfc073ee1753cbef5dbee740319934099d7df79523da9b5fb03b",
    "negative.tsv": "8a33bfcaa750d84d9312703178f9a0778aeac32927564f6d570df1e1aaa27173",
    "negative-splices.jsonl": "00e34620d555fc7e451729c011823ddf8b5ee74ed59684d22720c430f9a6b05c",
    "refuse.stderr": "1d1bfe783bf6d35f9d0ae9fd0414080d79a3651f1176cc2375cb01790af4bd9a",
}

def sha(b):
    return hashlib.sha256(b).hexdigest()

def table(b):
    return list(csv.DictReader(io.StringIO(b.decode("ascii")), delimiter="\t"))

def at(date, short, utc=True):
    if short == "-":
        return None
    if "." not in short:
        short += ".0000000"
    return date + "T" + short + ("Z" if utc else "")

def strict_clock(s):
    assert s.endswith("Z")
    s = s[:-1]
    whole, _, frac = s.partition(".")
    return whole + "." + frac.ljust(7, "0") + "Z"

def position(row, expected):
    p = {k: int(expected[source]) for k, source in [("held", "held"), ("researchPrincipalCents", "principal"),
                                                     ("leaves", "leaves")]}
    p["working"] = None if expected["slot"] == "-" else expected["slot"]
    assert row == p and all(type(row[k]) is int for k in ("held", "leaves", "researchPrincipalCents"))

def phase(proof, expected, date):
    assert set(proof) == {"local", "status", "candidates", "selectedUtc"}
    assert proof["local"] == at(date, expected["local"], False) and proof["status"] == expected["decision"]
    assert proof["selectedUtc"] == at(date, expected["normalizedUtc"])
    ent = [] if expected["orderedUtcAtOffset"] == "-" else expected["orderedUtcAtOffset"].split("|")
    assert len(proof["candidates"]) == len(ent)
    for i, (got, exp) in enumerate(zip(proof["candidates"], ent, strict=True)):
        time, offset = exp.split("@")
        assert set(got) == {"fold", "offsetMinutes", "segmentId", "utc"}
        assert type(got["fold"]) is int and type(got["offsetMinutes"]) is int
        assert (got["fold"], got["offsetMinutes"], got["utc"]) == (i, int(offset), at(date, time))
        assert got["segmentId"] == ({"-240": "F-OLD", "-300": "F-NEW"}[offset] if date == "2034-11-05"
                                    else "S-BOUNDED" if expected["profile"] == "spring-outside-coverage" else "S-NEW")

def check_edge(edge, authored, date, q):
    actual = dict(index=int(authored["index"]),physicalCut=int(authored["cut"]),id=authored["id"],order=authored["orderId"],
                  type=authored["type"],outcome=authored["nativeOutcome"],orderLifecycle=authored["orderLifecycle"],
                  fillCents=None if authored["fillCents"] == "-" else int(authored["fillCents"]),
                  nativeEventUtc=at(date, authored["nativeEventUtcClock"]),
                  nativeReceiptUtc=at(date, authored["nativeReceiptUtcClock"]),
                  actualSubmitReceiptUtc=at(date, authored["actualSubmitReceiptUtcClock"]))
    assert {k:v for k,v in edge.items() if k!="nativeLedgerLine"} == actual
    assert edge["nativeEventUtc"] == q["eventUtc"] and edge["nativeReceiptUtc"] == q["receiptUtc"]
    raw = edge["nativeLedgerLine"]
    assert raw.endswith("\n") and raw.count("\n") == 1
    z=json.loads(raw,parse_float=Decimal)
    assert z["kind"]=="action" and z["quoteResult"]=="ready" and z["outcome"]=="accepted" and z["reason"] is None
    assert (z["id"],z["line"],z["index"],z["orderId"]) == (edge["id"],edge["physicalCut"],edge["index"],edge["order"])
    assert z["order"]["lifecycle"] == actual["orderLifecycle"] and z["order"]["side"]=="buy"
    if actual["type"]=="fill":
        assert z["side"] is None and z["fill"]["side"]=="buy" and z["fill"]["units"]==1
        assert z["fill"]["price"]*100 == edge["fillCents"] == q["askCents"] != q["bidCents"]
        assert edge["actualSubmitReceiptUtc"] < edge["nativeEventUtc"] < edge["nativeReceiptUtc"]
    else:
        assert z["fill"] is None and z["side"]=="buy" and z["order"]["outstanding"]==1

def run():
    sdk, cli, witness, native, name = sys.argv[1:]
    out=Path(name).resolve()
    out.mkdir()
    def invoke(exe,args,name,env=None):
        ans=subprocess.run([sdk,exe,*args],timeout=12,capture_output=True,check=False,env=env)
        (out/(name+".stdout")).write_bytes(ans.stdout)
        (out/(name+".stderr")).write_bytes(ans.stderr)
        (out/(name+".status")).write_text(f"{ans.returncode}\n",encoding="ascii")
        return ans.returncode,ans.stdout,ans.stderr
    def good(exe,args,name,env=None):
        code,stdout,stderr=invoke(exe,args,name,env)
        assert (code,stderr)==(0,b"") and stdout.endswith(b"\n") and stdout.count(b"\n")==1,(name,code,stderr)
        return json.loads(stdout)

    detached={k:(O/k).read_bytes() for k in PINS}
    assert {k:sha(x) for k,x in detached.items()}==PINS
    t={k[:-4]:table(v) for k,v in detached.items() if k.endswith(".tsv") and k!="negative.tsv"}
    manifest=(F/"manifest.tsv").read_bytes()
    assert sha(manifest)==RAW_PIN
    pinned={}
    for line in manifest.decode("ascii").splitlines():
        role,size,pin=line.split("\t")
        p=F/"roles"/(role+".wire")
        assert role not in pinned and p.stat().st_size==int(size) and sha(p.read_bytes())==pin
        pinned[role]=(str(p),pin)
    assert len(pinned)==24 and set((F/"roles").rglob("*.wire"))=={Path(p) for p,_ in pinned.values()}

    def args(profile,replaced=None):
        p="plans/"+profile
        spell=json.loads(Path(pinned[p][0]).read_bytes())
        names=[r["role"] for r in spell["roles"]]+[p]
        change={} if replaced is None else replaced
        return [v for n in names for v in change.get(n,pinned[n])]

    native_views={}
    for fam,date in [("fall","2034-11-05"),("spring","2034-03-12")]:
        p,_=pinned["quotes/"+fam]
        rc,raw,err=invoke(native,[p,"--max-quote-age-ms","250"],"raw-native-"+fam)
        assert rc==0 and not err
        rows=[json.loads(x,parse_float=Decimal) for x in raw.splitlines()]
        tape=Path(p).read_bytes().splitlines(keepends=True)
        clocks=[x for x in t["clocks"] if x["family"]==fam]
        native_views[fam]=[]
        for i,(a,line,clock) in enumerate(zip(rows,tape,clocks,strict=True),1):
            q=a["quote"]
            assert a["line"]==q["sequence"]==int(clock["line"])==i and a["entryDataReady"] is True and a["result"]=="ready"
            original=json.loads(line,parse_float=Decimal)
            assert q["bid"]==original["bid"] and q["ask"]==original["ask"] and q["marketStatus"]=="open"
            event,receipt=at(date,clock["eventUtcClock"]),at(date,clock["receiptUtcClock"])
            assert strict_clock(q["eventAtUtc"])==event and strict_clock(q["receivedAtUtc"])==receipt
            assert sha(line)==clock["nativeRawLfSha256"]
            native_views[fam].append(dict(cut=i,eventUtc=event,receiptUtc=receipt,bidCents=int(q["bid"]*100),
                                          askCents=int(q["ask"]*100),rawLfSha256=sha(line)))

    seen={}
    for profile in PROFILES:
        report=good(cli,args(profile),profile)
        assert {k:v for k,v in report.items() if k not in {"cuts","terminal"}}=={
            "schemaVersion":1,"domain":"egm-synthetic-civil-session-v1/result","syntheticOnly":True,"executionAuthority":False,
            "researchPrincipalPurpose":"fictionalPrincipalFromActualNativeFillsNotBuyingPower"}
        assert report["syntheticOnly"] is True and report["executionAuthority"] is False
        fam="fall" if profile.startswith("fall") else "spring"
        date="2034-11-05" if fam=="fall" else "2034-03-12"
        rows=report["cuts"]; seen[profile]=rows
        assert [q["quote"] for q in rows]==native_views[fam]
        terminal=next(x for x in t["termini"] if x["profile"]==profile)
        routes=next(x for x in t["route" if fam=="fall" else "springRoute"] if x["profile"]==profile)
        actions=[json.loads(x) for x in Path(pinned["actions/"+fam][0]).read_bytes().splitlines()]
        lease=json.loads(Path(pinned["calendar/"+profile][0]).read_bytes())
        applies=[]
        for i,(x,physical) in enumerate(zip(rows,actions,strict=True),1):
            assert set(x)=={"cut","quote","windowState","calendar","decision","position"}
            assert x["cut"]==i
            cal=next(z for z in t["decisions"] if z["profile"]==profile and int(z["fromCut"])<=i<=int(z["untilCut"]))
            assert x["windowState"]==cal["windowState"]
            if cal["receiptObserved"]=="false":
                assert x["calendar"] is None
            else:
                observed=x["calendar"]
                assert set(observed)=={"scheduleId","receiptId","sourcePublishedAtUtc","observerReceiptUtc","calendarSource","offsetSource",
                                      "zone","open","entryCutoff","sessionEnd"}
                assert all(observed[k]==lease[k] for k in ("scheduleId","receiptId","sourcePublishedAtUtc","observerReceiptUtc"))
                assert observed["calendarSource"]=="synthetic-civil-calendar" and observed["offsetSource"]=="synthetic-civil-offset-witness"
                assert observed["zone"]=="Demo-Civil-V1" and observed["observerReceiptUtc"]<x["quote"]["receiptUtc"]
                for e in [v for v in t["endpoint"] if v["profile"]==profile]:
                    phase(observed[e["phase"]],e,date)
            possible=next((p for p in t["positions"] if p["profile"]==profile and int(p["fromCut"])<=i<=int(p["untilCut"])),None)
            if possible is None:
                possible=next(q for q in t["positions"] if q["profile"]=="allUnresolvedOrUnknownProfiles")
            position(x["position"],possible)
            ruling=routes.get("cut"+str(i))
            if ruling is None:
                assert x["decision"] is None and physical["offer"] is None
                continue
            d=x["decision"]; op=physical["offer"]
            assert d["ruling"]==ruling and d["intent"]==(op["intentId"] if op["kind"]=="entry" else op["originIntentId"])
            w=next((z for z in t["native"] if z["profile"]==profile and int(z["cut"])==i),None)
            if w is None:
                assert d["native"] is None
            else:
                check_edge(d["native"],w,date,x["quote"]);applies.append(d["native"]["id"])
        assert good(witness,["measure",cli,*args(profile)],profile+"-measured")==applies
        end=report["terminal"]
        assert (end["cuts"],end["applies"],end["fills"])==tuple(int(terminal[k]) for k in ("cuts","applies","actualFills"))
        position(end["position"],{"held":terminal["held"],"slot":terminal["working"],"leaves":"0","principal":terminal["researchPrincipalCents"]})
        line=end["nativeCompleteLine"]
        assert line.endswith("\n") and line.count("\n")==int(terminal["nativeComplete"])==1
        closing=json.loads(line)
        assert closing["kind"]=="complete" and closing["quoteSha256"]==pinned["quotes/"+fam][1]
        assert closing["quoteCount"]==end["cuts"] and closing["actionCount"]==end["applies"] and closing["fillCount"]==end["fills"]
        assert closing["index"]==end["applies"]+1 and closing["maxQuoteAgeMs"]==250 and closing["position"]==end["position"]["held"]
        assert closing["workingOrderId"] is None
        assert len(closing["orders"])==end["fills"] and all(z["lifecycle"]=="filled" for z in closing["orders"])

    fall=[seen[p] for p in PROFILES if p.startswith("fall")]
    assert all(q[:2]==fall[0][:2] for q in fall)
    for trial in t["boundary"]:
        p=trial["profile"]; i=int(trial["cut"]); z=seen[p][i-1]
        assert z["decision"]["ruling"]==trial["observedResult"]
        assert (z["decision"]["native"] is not None)==bool(int(trial["expectedApply"]))
        date="2034-11-05" if p.startswith("fall") else "2034-03-12"
        expected={e["phase"]:at(date,e["normalizedUtc"]) for e in t["endpoint"] if e["profile"]==p}
        q=z["quote"]
        assert (expected["open"]<=q["eventUtc"]<expected["entryCutoff"])==(trial["quoteEventInside"]=="yes")
        assert (expected["open"]<=q["receiptUtc"]<expected["entryCutoff"])==(trial["decisionReceiptInside"]=="yes")
        assert (z["calendar"] is not None)==(trial["calendarObservedBefore"]=="yes")

    for x in t["detached"]:
        i=int(x["actualWithheldCut"]); p=x["selectedProfile"]; cid=x["candidateNativeId"]
        cal=seen[p][i-1]
        assert cal["decision"]["native"] is None
        mode={"flat":"flat","replayActualFE3AndFE4Held1NoWorking":"early","replayActualFL9AndFL10Held1NoWorking":"late"}[x["bookBefore"]]
        expect={"flat":[],"early":["FE3","FE4"],"late":["FL9","FL10"]}[mode]
        actual=good(witness,[f"viable-{mode}-{i}",cli,*args(p)],"otherwise-viable-"+cid)
        assert (actual["cut"],actual["id"],actual["outcome"],actual["priorHeld"],actual["priorWorking"])==(
            i,cid,"accepted",int(bool(expect)),None)
        assert actual["applies"]==[*expect,cid] and json.loads(actual["receipt"])["id"]==cid

    for profile,zone in [("fall-first","America/New_York"),("fall-second","Pacific/Auckland"),("spring-proven-gap","Asia/Kathmandu")]:
        rc,here,err=invoke(cli,args(profile),profile+"-other-host-tz",dict(os.environ,TZ=zone))
        assert rc==0 and not err and here==(out/(profile+".stdout")).read_bytes()

    neg={(r["name"],r["profile"],r["role"]):(int(r["bytes"]),r["sha256"]) for r in table(detached["negative.tsv"])}
    for i,item in enumerate(detached["negative-splices.jsonl"].splitlines(),1):
        z=json.loads(item); p=z["profile"]; changes={}
        for c in z["changes"]:
            role=c["role"]; raw=Path(pinned[role][0]).read_bytes()
            lo=c["prefixBytes"];hi=lo+c["removeBytes"]
            assert sha(raw[lo:hi])==c["removeSha256"]
            data=raw[:lo]+c["insertAscii"].encode("ascii")+raw[hi:]
            length,pin=neg.pop((z["name"],p,role))
            assert len(data)==length and sha(data)==pin
            path=out/f"altered-{i}-{role.replace('/', '-')}.wire";path.write_bytes(data)
            changes[role]=(str(path),pin)
        assert len(changes)==2 and "plans/"+p in changes
        call=args(p,changes)
        plan=json.loads(Path(call[-2]).read_bytes())
        for item,path,digest in zip(plan["roles"],call[:-2:2],call[1:-2:2],strict=True):
            raw=Path(path).read_bytes();assert item["bytes"]==len(raw) and item["sha256"]==sha(raw)==digest
        assert invoke(cli,call,f"invalid-{i}")== (2,b"",detached["refuse.stderr"])
        assert invoke(witness,["rebound",cli,*call],f"semantic-{i}")==(
            2,b"",b"semantic preflight refused; actual native apply count=0\n")
    assert i==10 and not neg and all(sha(Path(p).read_bytes())==digest for p,digest in pinned.values())
    print(json.dumps(dict(syntheticOnly=True,profiles=len(seen),nativeQuoteFrontiers=78,measuredNativeApply=6,
                          observedNativeFills=3,nativeComplete=8,viableDetached=6,outerRefusals=10,
                          semanticZeroBeforeApply=10,tzParity=3,manifestSha256=RAW_PIN),sort_keys=True))

if __name__=="__main__":
    run()
