"""Check exact rolling bar variation against old native visibility and an independent rational oracle."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

APP, REPLAY = (Path(x).resolve() for x in sys.argv[1:3])
REPORT = Path(sys.argv[3])
FIX = Path(__file__).resolve().parents[1]/"fixtures"
SEALED = FIX/"synthetic-rolling-bar-variation-v1.json"
PIN = "b6e824b708ca98ea8b72ca7100afece7b8c8455fadc78ffc54f40fca253eb6da"
OLD = FIX/"synthetic-bar-availability-v1.json"
OLD_PIN = "b4fc2e34ffcd42e6aae2047dc2397817fec7b8d403489d12e2d23a24d08efb1d"
SEALED_OLD = {
    (52,4):"ce826c44fb92c10344448952436cd919ceabfa2bb929d45c440341ad448691ff",
    (52,5):"74a759f8dd595aea27fbf725833875c3e33a50b78f6d6de9a2152b7452a188b3",
    (52,6):"d42650cb74e35628f520af86aa912248849e32334c612ed005a4afd237aeac68",
    (53,0):"04067487112d0110bf1944c3e9b3da2d221461aca3b5e4aaa26cda83544fad16",
    (54,8):"de400d32c6122600ebcd4fe4f25d6e1bdab2483b9bd22a2774c1fedc11ba9a8a",
    (55,9):"c0a1edb6477a15c37f1c9181168516a14cd2b1d4708adf068854e398964194d4",
    (60,0):"ddc982a928ff73f0c98925082331f80289b3f2d0a7989d4f47e84ed4115f7620",
}
REFUSED = b"Synthetic rolling bar variation refused: invalid or unavailable fixture evidence.\n"
TAPE = json.loads(SEALED.read_bytes())


def sha(data): return hashlib.sha256(data).hexdigest()
def wire(value): return json.dumps(value,separators=(",",":")).encode()+b"\n"
def invoke(dll,*args,tz="UTC"):
    return subprocess.run(["dotnet",dll,*args],capture_output=True,timeout=10,env=os.environ|{"TZ":tz})
def ok(r):
    assert (r.returncode,r.stderr)==(0,b""),r
    return r.stdout
def cli(path,pin,tick,ordinal,n=3,**k):
    return invoke(APP,"compute",path,pin,str(tick),str(ordinal),str(n),**k)


def verify(native,path,pin,tick,ordinal,n=3):
    old_raw=ok(invoke(native,"synthetic-bar-availability",path,pin,str(tick),str(ordinal)))
    if path==SEALED and (tick,ordinal) in SEALED_OLD:
        assert sha(old_raw)==SEALED_OLD[tick,ordinal]
    prior=json.loads(old_raw)
    raw=ok(cli(path,pin,tick,ordinal,n))
    assert raw.count(b"\n")==1 and raw.endswith(b"\n") and pin.encode() not in raw and str(path).encode() not in raw
    given=json.loads(raw)
    assert given["kind"]=="syntheticRollingBarVariationAtCut" and given["method"]=="sumSquaredSimpleCloseReturnsV1"
    assert given["syntheticOnly"] and given["descriptiveOnly"]
    assert not any(given[k] for k in ("completenessVerified","strategyExecuted","tradingAuthority","squareRootTaken","annualized"))
    assert given["cut"]=={"localReceiptTick":tick,"throughPhysicalOrdinalAtTick":ordinal}
    assert given["clock"]==prior["clock"] and given["nanosecondsPerTick"]==100
    assert given["priceDenominator"]==prior["priceDenominator"] and given["source"]==prior["source"]
    assert given["requiredReturnCount"]==n and given["requiredCloseCount"]==n+1
    session=prior["adjacentCloseChange"]["sessionId"]
    assert given["sessionId"]==session
    scheduled=[b for b in prior["bars"] if b["slot"]["sessionId"]==session and b["endedByCut"]][-(n+1):]
    assert len(given["scheduledCloses"])==len(scheduled)
    values=[]
    for projected,legacy in zip(given["scheduledCloses"],scheduled,strict=True):
        close=(legacy["completePrices"] or {}).get("closeRaw")
        values.append(close)
        assert projected==dict(startTick=legacy["slot"]["startTick"],endExclusiveTick=legacy["slot"]["endExclusiveTick"],
                               state=legacy["state"],visibleOrigin=legacy["visibleOrigin"],closeRaw=close)
    if len(values)<n+1 or None in values:
        assert given["state"]==("insufficientEndedSlots" if len(values)<n+1 else "requiredCloseUnavailable")
        assert all(given[k] is None for k in ("simpleReturns","endpointSimpleReturn","sumSquaredSimpleReturns"))
    else:
        square=Fraction(0)
        ticks=[b["slot"]["startTick"] for b in scheduled]
        for i,(prev,now,term) in enumerate(zip(values[:-1],values[1:],given["simpleReturns"],strict=True)):
            assert term==dict(fromSlotStartTick=ticks[i],toSlotStartTick=ticks[i+1],
                              numeratorRaw=now-prev,denominatorRaw=prev)
            square+=Fraction(now-prev,prev)**2
        assert given["state"]=="computed"
        assert given["endpointSimpleReturn"]==dict(numeratorRaw=values[-1]-values[0],denominatorRaw=values[0])
        assert given["sumSquaredSimpleReturns"]==dict(numerator=str(square.numerator),denominator=str(square.denominator))
    return raw,given,prior


def material(w,name,tape):
    p=w/name
    p.write_bytes(tape if isinstance(tape,bytes) else wire(tape))
    return p,sha(p.read_bytes())


def replace_rows(tape,observations):
    return tape|{"observations":[row|{"physicalOrdinal":i} for i,row in enumerate(observations,1)]}


def put_version(start,tick,price,i):
    return dict(physicalOrdinal=i,localReceiptTick=tick,version=dict(sessionId="morning",barStartTick=start,
        versionId=f"version-{i}",priorVersionId=None,sourcePublicationTick=tick,state="closed",
        prices=dict(openRaw=price,highRaw=price,lowRaw=price,closeRaw=price)))


def main(w):
    assert sha(SEALED.read_bytes())==PIN
    assert APP.parent!=REPLAY.parent and REPLAY.stat().st_size<2_097_152
    for n in (REPLAY.name,"Egm.Snapshot.dll"): assert (APP.parent/n).read_bytes()==(REPLAY.parent/n).read_bytes()
    legacy=w/"native old CLI"
    legacy.mkdir(mode=0o700)
    for n in (REPLAY.name,"Egm.Replay.deps.json","Egm.Replay.runtimeconfig.json","Egm.Snapshot.dll"):
        shutil.copyfile(REPLAY.parent/n,legacy/n)
    native=legacy/REPLAY.name
    assert sha(ok(invoke(native,"synthetic-bar-availability",OLD,OLD_PIN,"33","5")))==(
        "635b255b8c8d3c509fa59689274db5e6c383b5f2e5af2efdfffb32aa97bc4f06")
    native_results={}
    for cut,pair,closes in (
        ((52,0),("221","12100"),[100,110,100,100]),
        ((52,4),("221","12100"),[100,110,100,100]),
        ((52,5),("0","1"),[100,100,100,100]),
        ((52,6),("1","441"),[105,100,100,100]),
        ((52,256),("1","441"),[105,100,100,100]),
        ((53,0),("1","441"),[105,100,100,100]),
        ((54,7),("1","441"),[105,100,100,100]),
        ((54,8),None,[105,None,100,100]),
        ((55,9),None,[105,None,100,100]),
        ((59,0),None,[105,None,100,100]),
        ((60,0),None,[]),
    ):
        raw,given,old=verify(native,SEALED,PIN,*cut)
        assert [x["closeRaw"] for x in given["scheduledCloses"]]==closes
        assert given["sumSquaredSimpleReturns"]==(None if pair is None else dict(zip(("numerator","denominator"),pair)))
        if cut[0]<60: assert old["adjacentCloseChange"]["simpleReturn"]==dict(numeratorRaw=0,denominatorRaw=100)
        native_results[cut]=raw,given
    a=native_results[52,4][1]
    assert a["endpointSimpleReturn"]==native_results[52,5][1]["endpointSimpleReturn"]==dict(numeratorRaw=0,denominatorRaw=100)
    for cut,pin in (((52,6),("a-correction",52,6)),((53,0),("b-correction",52,5)),((55,9),("b-retracted",54,8))):
        origin=native_results[cut][1]["scheduledCloses"][0 if pin[0].startswith("a") else 1]["visibleOrigin"]
        assert (origin["versionId"],origin["firstLocalReceiptTick"],origin["firstPhysicalOrdinal"])==pin
    assert native_results[59,0][1]["sessionId"]=="morning" and native_results[60,0][1]["sessionId"]=="after"
    assert ok(cli(SEALED,PIN,52,4,tz="Pacific/Honolulu"))==native_results[52,4][0]
    assert verify(native,SEALED,PIN,39,2,2)[1]["state"]=="insufficientEndedSlots"
    for ordinal,expected in ((2,"requiredCloseUnavailable"),(3,"computed")):
        assert verify(native,SEALED,PIN,40,ordinal,2)[1]["state"]==expected

    # A complete earlier pair cannot substitute for a missing middle slot;
    # changing not-yet-final prices neither changes output nor leaks values.
    observed=TAPE["observations"]
    plan=replace_rows(TAPE,[observed[0],observed[2],observed[3]])
    path,pin=material(w,"missing middle",plan)
    raw,missing,old=verify(native,path,pin,50,256)
    assert missing["state"]=="requiredCloseUnavailable" and missing["scheduledCloses"][1]["state"]=="noObservation"
    assert old["adjacentCloseChange"]["state"]=="computed"
    partial={"physicalOrdinal":2,"localReceiptTick":27,
             "version":{"sessionId":"morning","barStartTick":20,"versionId":"mid-partial","priorVersionId":None,
                        "sourcePublicationTick":26,"state":"partial","prices":{"openRaw":7654321,"highRaw":7654321,
                            "lowRaw":7654321,"closeRaw":7654321}}}
    path,pin=material(w,"partial middle",replace_rows(TAPE,[observed[0],partial,observed[2],observed[3]]))
    rb,out,_=verify(native,path,pin,50,256)
    assert out["scheduledCloses"][1]["state"]=="partial" and b"7654321" not in rb
    other=deepcopy(partial)
    other["version"]["prices"]={k:9876543 for k in other["version"]["prices"]}
    path,pin=material(w,"change unknown partial",replace_rows(TAPE,[observed[0],other,observed[2],observed[3]]))
    assert rb==verify(native,path,pin,50,256)[0]
    prefix=replace_rows(TAPE,observed[:4])
    path,pin=material(w,"relocated valid shorter future",prefix)
    assert native_results[52,4][0]==verify(native,path,pin,52,4)[0]
    changed=deepcopy(TAPE)
    changed["observations"][4]["version"]["prices"]={k:109 for k in changed["observations"][4]["version"]["prices"]}
    changed["observations"][8]["version"]["prices"]=dict(changed["observations"][4]["version"]["prices"])
    path,pin=material(w,"different but valid future",changed)
    assert native_results[52,4][0]==verify(native,path,pin,52,4)[0]
    assert verify(native,path,pin,52,5)[0]!=native_results[52,5][0]

    huge=[999999999989,7,999999999937,11,999999999929,13,999999999893,17,999999999877]
    window=TAPE|{"calendar":{"slotWidthTicks":10,"lastCutTick":120,
                         "sessions":[dict(id="morning",startTick=10,slotCount=9)]},
                 "observations":[put_version(10*i,10*i+10,q,i) for i,q in enumerate(huge,1)]}
    p,pin=material(w,"wide exact close values",window)
    got=verify(native,p,pin,100,9,8)[1]["sumSquaredSimpleReturns"]
    assert int(got["numerator"]).bit_length()>96 and int(got["denominator"]).bit_length()>96
    assert [s["closeRaw"] for s in verify(native,p,pin,100,9,2)[1]["scheduledCloses"]]==huge[-3:]
    scaled=deepcopy(TAPE)
    scaled["priceDenominator"]*=2
    for item in scaled["observations"]:
        if op:=item["version"]["prices"]:
            item["version"]["prices"]={k:v*2 for k,v in op.items()}
    p,pin=material(w,"equivalent common quote scale",scaled)
    assert verify(native,p,pin,52,4)[1]["sumSquaredSimpleReturns"]==a["sumSquaredSimpleReturns"]

    bad=[]
    for name,fix in (
        ("changed late retry",lambda o:o["observations"][-1]["version"]["prices"].update(openRaw=101,highRaw=101,lowRaw=101,closeRaw=101)),
        ("wrong late clock",lambda o:o["observations"][-1].update(localReceiptTick=51)),
        ("wrong physical ordinal",lambda o:o["observations"][-1].update(physicalOrdinal=10)),
        ("wrong scheduled slot",lambda o:o["observations"][-1]["version"].update(barStartTick=28)),
        ("wrong source scope",lambda o:o.update(source="outside")),
    ):
        m=deepcopy(TAPE);fix(m);bad.append(material(w,name,m))
    bad.extend((material(w,"late extra bytes",SEALED.read_bytes()+b'{}\n'),
                material(w,"extra size",b" "*(128*1024+1))))
    fifo=w/"never open FIFO"
    os.mkfifo(fifo)
    alias=w/"link at candidate"
    alias.symlink_to(SEALED)
    for path,pin in [*bad,(fifo,PIN),(alias,PIN),(SEALED,"0"*64)]:
        r=cli(path,pin,52,4)
        assert (r.returncode,r.stdout,r.stderr)==(1,b"",REFUSED),r
    for tick,ordinal in ((9,0),(101,0),(52,257),("052",4),(52,"-1")):
        r=cli(SEALED,PIN,tick,ordinal)
        assert (r.returncode,r.stdout,r.stderr)==(1,b"",REFUSED),r
    for n in (1,9,"02","2e0","-2"):
        r=cli(SEALED,PIN,52,4,n)
        assert (r.returncode,r.stdout)==(2,b""),r
    REPORT.write_bytes(native_results[52,4][0])
    print("PASS: shared native first-capture cutoff, exact rolling path and unavailable-window differences, unchanged old bytes")


with tempfile.TemporaryDirectory(prefix="synthetic-rolling-bar-variation-") as tmp:
    main(Path(tmp))
