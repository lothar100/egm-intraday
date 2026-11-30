"""Independent owner accounting from every actual native Hour cut, and fail-closed acquisition."""
from collections import deque
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE,OUT=(Path(x).resolve() for x in sys.argv[1:])
sys.path.insert(0,str(ROOT/"ops"))
import omarchy_paper_hour as pub
from omarchy_paper_launcher import HOUR_OWNERS_PASS,HOUR_OWNERS_REPORT

NATIVE=EVIDENCE/pub.NATIVE/"Egm.PaperOrderTelemetryEvidence.dll"
VIEW=EVIDENCE/pub.VIEW/"Egm.Omarchy.Preview.dll"
# Independent expected owner by native physical action ordinal, including refusals.
M,R="momentum","range"
ASSIGNED=(M,M,R,M,M,M,M,M,M,M,R,R,R,M,R,R,M,M,M,R,M,M,M,M,M,R,R,R,R,R,R,M,M,M)
PROFILE="--hour-owners-proof"
SUMMARY="--native-paper-hour-owners-summary"
DETAIL="--native-paper-hour-owner-cut"


def digest(raw):return sha256(raw).hexdigest()


def call(*argv,code=0,env=None):
    p=subprocess.run(argv,capture_output=True,env=env,timeout=30)
    assert p.returncode==code,p
    assert not (p.stderr if code==0 else p.stdout),p
    return p.stdout if code==0 else p.stderr


def prove(h,x):
    assert h["stepMs"]==5000 and h["nativeTerminal"] and not h["forecastInfluencedPaper"]
    assert x["kind"]=="sealedSyntheticPaperHourOwners" and x["syntheticOnly"] and x["nativeTerminal"]
    assert not x["forecastInfluencedPaper"] and x["accountWideCapUnits"]==h["cap"]==6 and x["sharedWorkingOrderSlots"]==1
    assert x["legacyHourSha256"]==pub.REPORT and x["quoteSha256"]==h["quoteSha256"] and x["originUtc"]==h["originUtc"]
    assert x["feePolicy"]==dict(amountPerFilledUnitCents=1,appliesTo="acceptedBuyAndSellFills",hypotheticalExitFee=False)
    assert digest(f"sealed-hour-owner-v1\n{pub.REPORT}\n{x['quoteSha256']}\n{x['ownershipPlanSha256']}\n".encode())==x["runId"]
    assert len(x["cuts"])==len(h["cuts"])==721 and x["durationMs"]==3_600_000
    assert [x["key"] for x in x["owners"]]==[M,R] and x["quoteStates"]==["ready","sequenceGap","staleQuote","marketHalted"]
    assert x["cutFields"]==["index","rawQuoteSha256","quoteStateIndex","markBidCents","markedQuoteAgeMs","working","owners"]
    assert x["ownerFields"]==["heldUnits","netCashMovementCents","openBasisCents","paidFeesCents","realizedNetCents","unrealizedCents","totalCents"]
    leases={}
    lots={M:deque(),R:deque()}
    booked={M:0,R:0}; fees=booked.copy();cash=booked.copy();closed=[]
    index=0;prior=None;observed={}
    for i,(a,packed) in enumerate(zip(h["cuts"],x["cuts"],strict=True)):
        assert packed[0]==a["index"]==i and packed[1]==a["rawQuoteSha256"] and a["elapsedMs"]==i*5000
        status=x["quoteStates"][packed[2]];assert status==a["quoteStatus"]
        price=int(a["bid"]*100) if status=="ready" else None
        assert packed[3:5]==[price,20 if status=="ready" else None]
        for act in a["actions"]:
            e=x["actions"][index];key=ASSIGNED[index];index+=1
            assert e["index"]==act["index"]==index and e["physicalLine"]==i+1 and e["cut"]==i and e["owner"]==key
            for attr in ("id","orderId","type","outcome","reason","fill"):assert e[attr]==act[attr]
            assert e["nativeCap"]==act["cap"]
            assert e["priorWorkingOwner"]==(leases[prior["orderId"]] if prior else None)
            assert e["priorWorkingLeaves"]==(prior["outstanding"] if prior else 0)
            stages=["quote"]
            if status=="ready":
                stages+=["declaredAttempt"]
                if act["type"]=="submit":stages+=["nativeAdmission"]
            else:
                assert act["type"]=="submit" and act["outcome"]=="rejected" and act["reason"]=="quoteNotReady"
            if act["cap"] is not None:
                stages+=["nativeCap"]
                assert act["cap"]["heldBefore"]==sum(len(l) for l in lots.values())
                assert act["cap"]["reservedBuyBefore"]==0 and act["cap"]["cap"]==6
            if act["outcome"]=="accepted":stages+=["nativeOrder"]
            if act["fill"]:stages+=["nativeFill"]
            assert e["stages"]==stages
            if act["type"]=="submit":
                assert act["orderId"] not in leases
                if act["side"]=="sell":assert act["units"]<=len(lots[key])
                if act["outcome"]=="accepted":leases[act["orderId"]]=key
            else:
                assert prior and prior["orderId"]==act["orderId"] and leases[act["orderId"]]==key
            observed[i]=e
            if f:=act["fill"]:
                u=f["units"];p=int(f["price"]*100)
                fees[key]+=u
                if f["side"]=="buy":
                    assert f["price"]==a["ask"]
                    cash[key]-=(p+1)*u
                    lots[key].extend((f["id"],p+1) for _ in range(u))
                else:
                    assert f["side"]=="sell" and f["price"]==a["bid"]
                    cash[key]+=(p-1)*u
                    for _ in range(u):
                        lot,cost=lots[key].popleft()
                        net=p-1-cost;booked[key]+=net
                        key_fields=[i,key,lot,f["id"]]
                        if closed and closed[-1][:4]==key_fields:
                            closed[-1][4]+=1;closed[-1][5]+=net
                        else:closed.append([*key_fields,1,net])
        v=a["working"]
        assert packed[5]==(None if v is None else [leases[v["orderId"]],v["orderId"],v["side"],v["outstanding"],v["cancelPending"]])
        prior=v
        states=[]
        for key in (M,R):
            held=len(lots[key]);basis=sum(l[1] for l in lots[key])
            assert cash[key]+basis==booked[key]
            mark=0 if held==0 else None if price is None else held*price-basis
            total=None if mark is None else booked[key]+mark
            if price is not None:assert cash[key]+held*price==total
            states.append([held,cash[key],basis,fees[key],booked[key],mark,total])
        assert packed[6]==states and sum(row[0] for row in states)==a["held"]
        assert sum(r[1]+r[2] for r in states)==sum(r[4] for r in states)
        if price is not None:assert sum(r[1]+r[0]*price for r in states)==sum(r[6] for r in states)
    assert index==len(x["actions"])==x["nativeActions"]==34 and x["nativeFills"]==11 and h["cuts"][-1]["complete"]
    assert observed[11]["owner"]==M and observed[11]["reason"]=="potentialUnitCap"
    assert observed[38]["owner"]==R and observed[38]["priorWorkingOwner"]==M and observed[38]["priorWorkingLeaves"]==4
    assert observed[38]["reason"]=="workingOrderExists" and observed[38]["nativeCap"] is None
    assert observed[229]["owner"]==M and observed[229]["nativeCap"]==dict(heldBefore=5,reservedBuyBefore=0,cap=6,passed=False)
    assert x["cuts"][229][6][0][0]==0 and x["cuts"][229][6][1][0]==5
    for i in (175,364):assert observed[i]["owner"]==R and observed[i]["reason"]=="quoteNotReady" and observed[i]["stages"]==["quote"]
    assert x["cuts"][61][5]==[M,"B01","buy",1,True] and observed[61]["fill"]["units"]==1
    assert x["cuts"][450][6][0][0]==6 and x["cuts"][450][6][0][-3:]==[193,None,None]
    assert x["cuts"][450][6][1][-3:]==[-385,0,-385] and x["cuts"][451][6][0][-1]==193
    assert x["cuts"][498][3] is None and [r[-1] for r in x["cuts"][498][6]]==[311,-385]
    assert closed==x["allocations"]==[[108,M,"F01","F03",1,45],[124,M,"F01","F04",1,75],[124,M,"F02","F04",1,73],
        [268,R,"F05","F06",5,-385],[461,M,"F07","F08",4,60],[480,M,"F07","F09",2,58],[645,R,"F10","F11",2,216]]
    assert booked=={M:311,R:-169} and fees=={M:18,R:14} and not any(lots.values())


def stage(d,raw):
    out=d/"canonical build evidence";out.mkdir()
    original=(EVIDENCE/pub.MANIFEST).read_bytes()
    for row in original.decode().splitlines():
        _,leaf=row.split("  ")
        target=out/leaf;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(EVIDENCE/leaf,target)
    (out/pub.MANIFEST).write_bytes(original)
    p=out/pub.OWNERS_LEAF;p.parent.mkdir();p.write_bytes(raw)
    if (EVIDENCE/"PASS").is_file():
        for name in ("PASS","suites.log"):shutil.copyfile(EVIDENCE/name,out/name)
    else:
        roster=re.search(rb"^suite=\(\n([\s\w]+?)^\)\n",(ROOT/"tests/run_offline.sh").read_bytes(),re.M)[1].split()
        (out/"PASS").write_text(f"PASS: {len(roster)} synthetic suites; no real-market, brokerage, service or desktop verification.\n")
        (out/"suites.log").write_bytes(b"".join(b"== "+n+b" ==\nstructural guarded test only\n"+
            ((HOUR_OWNERS_PASS+"\n").encode() if n==b"verify_paper_hour" else b"")+b"\n" for n in roster[:-1])+
            b"== verify_offline_focus ==\nFocused native evidence: pinned exact recipes, true SDK-less reuse, scoped preflight, bounded delivery.\n")
    trace=(out/"suites.log").read_bytes()
    before=original+f"{digest(raw)}  {pub.OWNERS_LEAF}\n".encode()
    manifest=before+f"{digest(trace)}  suites.log\n".encode()
    (out/pub.OWNERS_MANIFEST).write_bytes(manifest)
    if (EVIDENCE/pub.OWNERS_MANIFEST).is_file():assert (EVIDENCE/pub.OWNERS_MANIFEST).read_bytes()==manifest
    return out,original,trace,before,manifest


def operator(d,raw,expected):
    work,base,trace,prefix,verified=stage(d,raw)
    args=[sys.executable,"-B",ROOT/"ops/omarchy_paper_hour.py",work]
    shim=d/"invalid EOF fake child";shim.mkdir()
    logs=shim/"calls"
    dot=shim/"dotnet"
    dot.write_text(f"#!{sys.executable}\nimport os,sys\nfrom pathlib import Path\n"
         f"with open({str(logs)!r}, 'a') as f: f.write(sys.argv[2]+'\\n')\n"
         "sys.stdout.buffer.write(Path(os.environ['TEST_CAPTURE']).read_bytes())\n")
    dot.chmod(0o700)
    stream=d/"child output"
    env=dict(os.environ,PATH=str(shim)+":"+os.environ["PATH"],TEST_CAPTURE=str(stream))
    tag=(HOUR_OWNERS_PASS+"\n").encode()
    stripped=trace.replace(tag,b"",1)
    for wrong in (stripped,trace.replace(tag,tag*2,1),stripped.replace(b"== verify_quotes ==\n",b"== verify_quotes ==\n"+tag,1)):
        assert wrong!=trace
        bad=prefix+f"{digest(wrong)}  suites.log\n".encode()
        (work/"suites.log").write_bytes(wrong);(work/pub.OWNERS_MANIFEST).write_bytes(bad)
        call(*args,digest(bad),PROFILE,code=1,env=env)
        assert not logs.exists()
    (work/"suites.log").write_bytes(trace);(work/pub.OWNERS_MANIFEST).write_bytes(verified)
    call(*args,digest(base),PROFILE,code=1,env=env)
    assert not logs.exists()
    assert b"headless only" in call(*args,digest(verified),PROFILE,"--gtk",code=2,env=env)
    assert not logs.exists()
    first,second=raw.splitlines(keepends=True)
    for broken in (first,raw[:-1],first+second+second,second+first):
        stream.write_bytes(broken)
        call(*args,digest(verified),PROFILE,code=1,env=env)
        assert logs.read_text().splitlines()==["capture-synthetic-paper-hour-owners"]
        logs.unlink()
    assert call(*args,digest(verified),PROFILE)==expected
    old=json.loads(call(*args,digest(base)))
    assert old["kind"]=="paperHourValidated" and old["nativeActions"]==34 and not old["actualElapsedPlaybackMeasured"]


def main():
    raw=call("dotnet",NATIVE,"capture-synthetic-paper-hour-owners")
    assert 0<len(raw)<pub.LIMIT+pub.OWNERS_LIMIT and raw.count(b"\n")==2 and raw.endswith(b"\n") and digest(raw)==HOUR_OWNERS_REPORT
    first,second=raw.splitlines(keepends=True)
    assert 0<len(second)<=pub.OWNERS_LIMIT and digest(second)==pub.OWNERS_COMPANION
    assert first==call("dotnet",NATIVE,"capture-synthetic-paper-hour") and digest(first)==pub.REPORT
    h,x=(json.loads(part,parse_float=Decimal) for part in (first,second))
    prove(h,x)
    short=call("dotnet",NATIVE,"capture-synthetic-strategy-economics")
    assert digest(short)==pub.PNL_REPORT
    with tempfile.TemporaryDirectory(prefix="hour-owners-headless-") as tmp:
        d=Path(tmp);hour=d/"original Hour";owners=d/"owner companion"
        hour.write_bytes(first);owners.write_bytes(second)
        summary=call("dotnet",VIEW,SUMMARY,hour,owners)
        tag=json.loads(summary)
        assert tag["kind"]=="paperHourOwnersValidated" and tag["runId"]==x["runId"]
        assert (tag["cuts"],tag["nativeActions"],tag["nativeFills"],tag["durationMs"])==(721,34,11,3_600_000)
        assert (tag["terminalRealizedCents"],tag["terminalFeesCents"])==(142,32) and not tag["actualElapsedPlaybackMeasured"]
        for i in (0,38,61,175,229,364,450,451,498,720):
            c=json.loads(call("dotnet",VIEW,DETAIL,hour,owners,str(i)),parse_float=Decimal)["cut"]
            assert c["index"]==i and c["quoteSha256"]==h["cuts"][i]["rawQuoteSha256"]
            assert [f["totalCents"] for f in c["owners"]]==[f[-1] for f in x["cuts"][i][6]]
            assert c["attempts"]==[a for a in x["actions"] if a["cut"]==i]
        call("dotnet",VIEW,DETAIL,hour,owners,"721",code=1)
        tampered=d/"foreign"
        for bad in (first,second[:-1],second.replace(b"momentum",b"wronging",1),
                    second.replace(b"syntheticQuoteUnits",b"accountBalanceUnits",1),
                    second.replace(b"chronologicalFifo",b"randomizedLotPick",1)):
            assert bad!=second;tampered.write_bytes(bad)
            call("dotnet",VIEW,SUMMARY,hour,tampered,code=1)
        call("dotnet",VIEW,SUMMARY,owners,hour,code=1)
        operator(d,raw,summary)
    OUT.write_bytes(raw)

main()
print("PASS: one native Hour run, before-apply owner plan, exact 721-cut marks, shared cap and cut-indexed arithmetic; EOF-bound headless only.")
print(HOUR_OWNERS_PASS)
