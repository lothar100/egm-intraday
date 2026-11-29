#!/usr/bin/env python3
"""Verify actual native portfolio input proof and whole-cohort reservation state."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_portfolio_scenario_cap import pack, quote, leg

EXE, REPLAY, REPORT=(Path(x).resolve() for x in sys.argv[1:])
ROOT=Path(__file__).resolve().parents[1]/"fixtures"
FILES=tuple(ROOT/f"synthetic-portfolio-{x}-v1.json" for x in ("roster","truth","detail","marks"))+tuple(
    ROOT/"synthetic-portfolio-cohorts"/f"{x}-v1.json" for x in ("plan","native-tapes"))
PINS=("4d1c32386945fe2c6f92bc7463a7ea1d9b8647e124e95862b68987eed8951019",
      "2f61e12350e3117a3ec80441cfb453757ef57f30c217d755a33eb400bd094f43",
      "1a137583d07b9bdb15b988e8b33f327ed23e109e7c76d893286bd30c739def1f",
      "c01ba26fd6c3c17d70ce89cb33a689b4bc257d493719664a6d46ba9a9363417a",
      "91f3643bf30d7a9f03729d95dce5298ee6c0ad0522d38f1d49c154a4d29defd5",
      "dac35c9a60bd08976bdc94df1721d82279f26601cc59cad8b809b79c9d97f679")
RAW=tuple(p.read_bytes() for p in FILES)
MEASURE="heldPlusGrossLeavesAndReservationsCents"
GOLDEN="80a52b60d1cd93f9948c8d83f74bb7e776fb12ce8a5efada04bbb9f91e5e36ce"
REFUSAL=b"Synthetic portfolio cohort rehearsal refused: invalid or unavailable fixture evidence.\n"
A,B="DEMO_A","DEMO_B"
TAPES={A:[quote()],B:[quote(B,bid=1.04,ask=1.05)]}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def wire(x):
    return json.dumps(x,separators=(",",":")).encode()+b"\n"


def proposal(id_,symbol=A,cohort=1,limit=30,units=1,bias="long"):
    return dict(cohort=cohort, id=id_, instrument=symbol, strategy="alpha" if symbol==A else "beta",
                bias=bias,units=units,limitCents=str(limit) if limit is not None else None)


def native_legs(legs):
    return [leg(x["id"],x["instrument"],x["units"],x["limitCents"] or 1) for x in legs]


def save(d,raw):
    d.mkdir(mode=0o700)
    paths=tuple(d/f"case {i}.json" for i in range(6))
    for p,b in zip(paths,raw,strict=True):
        p.write_bytes(b)
    return paths,tuple(map(sha,raw))


def from_plan(d,legs,cap=2800,*,tapes=None,opening=None,ages=None,alter=None):
    tapes=TAPES if tapes is None else tapes
    used={x["instrument"] for x in legs}
    docs=pack({symbol:rows for symbol,rows in tapes.items() if symbol in used},
              cap=cap,buys=native_legs(legs),opening=opening,ages=ages)
    plan,json_tapes=map(json.loads,docs[4:])
    plan["kind"]="syntheticPortfolioCohortPlan"
    plan["legs"]=legs
    del plan["hypotheticalBuys"]
    if alter is not None:
        alter(plan,json_tapes)
    docs[5]=wire(json_tapes)
    plan["quoteInventorySha256"]=sha(docs[5])
    docs[4]=wire(plan)
    return save(d,docs)


def invoke(exe,*args,tz="UTC"):
    return subprocess.run(["dotnet",exe,*args],capture_output=True,timeout=10,env=os.environ|{"TZ":tz})


def run(exe,action,files,pins,tz="UTC"):
    return invoke(exe,action,*(x for pair in zip(files,pins,strict=True) for x in pair),tz=tz)


def ok(p):
    assert (p.returncode,p.stderr,p.stdout.count(b"\n"))==(0,b"",1),p
    return p.stdout


def actual(files=FILES,pins=PINS):
    r=json.loads(ok(run(EXE,"rehearse",files,pins)))
    assert r["syntheticOnly"] and not any(r[x] for x in ("actualAccountVerified","ordersGenerated","buyingPowerVerified",
                                                          "entryAuthority","durableReservations"))
    for group in r["cohorts"]:
        if group["decision"]!="reservedInFixture":
            assert group["before"]==group["after"] and group["committedIds"]==[]
    return r


def refused(p):
    assert (p.returncode,p.stdout,p.stderr)==(1,b"",REFUSAL),p


def old_oracle(work,name,legs,cap,opening=None):
    selected={x["instrument"] for x in legs}
    args=save(work/name,pack({k:v for k,v in TAPES.items() if k in selected},
                            cap=cap,buys=native_legs(legs),opening=opening))
    raw=ok(run(REPLAY,"portfolio-scenario-cap-review",*args))
    return json.loads(raw),sha(raw)


def spy(work):
    d=work/"commit observation only"
    d.mkdir(mode=0o700)
    for name in (EXE.name,"Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(EXE.parent/name,d/name)
    (d/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
                                  "<auditSources><clear /></auditSources></configuration>\n")
    (d/"TraceCohort.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.PortfolioCohortEvidence"><HintPath>Egm.PortfolioCohortEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>\n')
    (d/"Program.cs").write_text("""
using System;
using System.IO;
using System.Linq;
using System.Reflection;
var method = Assembly.Load("Egm.PortfolioCohortEvidence").GetType("Egm.PortfolioCohortEvidence.PortfolioCohorts")!
    .GetMethod("WriteProof", BindingFlags.Static | BindingFlags.NonPublic)!;
try
{
    method.Invoke(null, new object[] { args.Take(6).ToArray(), args.Skip(6).ToArray(), Console.OpenStandardOutput(),
        (Action<int,string[]>)((group, ids) => Console.Error.WriteLine(group+":"+string.Join(",",ids))) });
    return 0;
}
catch (TargetInvocationException)
{
    Console.Error.WriteLine("refused");
    return 1;
}
""")
    build=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false",
                          "-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],
                         cwd=d,capture_output=True,timeout=40)
    assert build.returncode==0,build
    out=d/"bin/Release/net10.0"
    for name in ("Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(d/name,out/name)
    return out/"TraceCohort.dll"


def portfolio_values(r):
    return [(x["decision"],x["hypotheticalWholeCohortCents"],x["after"][MEASURE]) for x in r["cohorts"]]


def main(work):
    assert tuple(map(sha,RAW))==PINS
    assert EXE.parent!=REPLAY.parent and REPLAY.stat().st_size<2_097_152
    assert all((EXE.parent/n).read_bytes()==(REPLAY.parent/n).read_bytes() for n in (REPLAY.name,"Egm.Snapshot.dll"))
    raw=ok(run(EXE,"rehearse",FILES,PINS))
    assert sha(raw)==GOLDEN and raw==ok(run(EXE,"rehearse",FILES,PINS,tz="America/New_York"))
    first,second=proposal("A1"),proposal("B1",B,2,106)
    r=actual()
    assert r["opening"][MEASURE]=="2400"
    assert portfolio_values(r)==[("reservedInFixture","2510","2510"),("portfolioFixtureCapBlocked","2842","2510")]
    assert r["cohorts"][0]["committedIds"]==["A1"] and r["terminal"]["reservations"]==[
        dict(id="A1",instrument=A,strategy="alpha",cohort=1,units=1,limitCents="30")]
    expected_open=[(7,5,4,0,1,"25"),(4,3,3,0,2,"100")]
    assert [(s["heldUnits"],s["openingBuyLeaves"],s["openingSellLeaves"],s["reservedUnits"],s["multiplier"],s["commonBasisCents"])
            for s in r["opening"]["symbols"]]==expected_open
    assert r["terminal"]["symbols"][1]==r["opening"]["symbols"][1]
    seen=([first],[second],[first,second])
    expected=(("2510","edb5d62c6115afa805db939fce6ce2700247d50471f5ae3db57328f35edd7fe5"),
              ("2732","1c84251043b91d20e5e4e5fdaec0e3707de79539ab51adb11521ae2f32dcabcc"),
              ("2842","a9b1b67ec84251369bf6613668017859490ae3585fbb2afe9b00191637668604"))
    for i,(legs,(subtotal,pin)) in enumerate(zip(seen,expected,strict=True)):
        old,h=old_oracle(work,f"independent legacy input {i}",legs,2800)
        assert old["hypotheticalHeldPlusGrossLeavesAndBuysCents"]==subtotal and h==pin
        assert old["comparison"]==("aboveFixtureCap" if i==2 else "withinFixtureCap")

    reverse=actual(*from_plan(work/"reverse sequential groups",[second|dict(cohort=1),first|dict(cohort=2)]))
    assert portfolio_values(reverse)==[("reservedInFixture","2732","2732"),("portfolioFixtureCapBlocked","2842","2732")]
    concurrent=[first,second|dict(cohort=1)]
    accepted=None
    for delta in (-1,0,1):
        c=actual(*from_plan(work/f"both cap edge {delta}",concurrent,2842+delta))
        g=c["cohorts"][0]
        assert g["hypotheticalWholeCohortCents"]=="2842"
        if delta<0:
            assert g["decision"]=="portfolioFixtureCapBlocked" and c["opening"]==c["terminal"]
        else:
            assert g["committedIds"]==["A1","B1"] and c["terminal"][MEASURE]=="2842"
            if delta==0:
                accepted=c
    unordered=actual(*from_plan(work/"within group reversed",concurrent[::-1],2842))
    assert {k:v for k,v in unordered.items() if k!="evidence"}=={k:v for k,v in accepted.items() if k!="evidence"}

    follow=proposal("A2",A,2,30)
    rollback=actual(*from_plan(work/"whole group rollback and later independent cohort",concurrent+[follow]))
    assert portfolio_values(rollback)==[("portfolioFixtureCapBlocked","2842","2400"),("reservedInFixture","2510","2510")]
    assert [x["id"] for x in rollback["terminal"]["reservations"]]==["A2"]
    high=proposal("high",A,1,40)
    low=proposal("low",A,2,30)
    basis=actual(*from_plan(work/"previous high basis carried", [high,low],2700))
    assert portfolio_values(basis)==[("reservedInFixture","2680","2680"),("portfolioFixtureCapBlocked","2720","2680")]
    assert basis["terminal"]["symbols"][0]["commonBasisCents"]=="40"
    for i,legs in enumerate(([high],[high,low])):
        old,_=old_oracle(work,f"independent basis oracle {i}",legs,2700)
        assert old["hypotheticalHeldPlusGrossLeavesAndBuysCents"]==("2680" if i==0 else "2720")
    up=actual(*from_plan(work/"revalue earlier accepted lower basis",[low|dict(cohort=1),high|dict(cohort=2)],2720))
    assert portfolio_values(up)==[("reservedInFixture","2510","2510"),("reservedInFixture","2720","2720")]
    assert up["terminal"]["symbols"][0]["reservedUnits"]==2 and up["terminal"]["symbols"][0]["commonBasisCents"]=="40"
    poison=actual(*from_plan(work/"no high rejected price poisoning",[high|dict(limitCents="100"),low],2700))
    assert portfolio_values(poison)==[("portfolioFixtureCapBlocked","3700","2400"),("reservedInFixture","2510","2510")]

    oppose=proposal("shortA",A,1,None,bias="short")
    both=actual(*from_plan(work/"same symbol conflict aborts whole including B",[concurrent[1],oppose,first,follow]))
    g=both["cohorts"][0]
    assert g["decision"]=="conflictNoReservation" and g["blockers"]==[dict(instrument=A,reason="opposingSameSymbolBias")]
    assert g["hypotheticalWholeCohortCents"] is None and both["cohorts"][1]["committedIds"]==["A2"]
    short=actual(*from_plan(work/"different symbol short remains unsupported",[oppose,concurrent[1]]))
    assert short["cohorts"][0]["decision"]=="unsupportedBiasNoReservation" and short["terminal"]==short["opening"]
    already=actual(*from_plan(work/"known over cap",[first],2399))
    assert already["cohorts"][0]["decision"]=="existingFixtureCapBreach" and already["terminal"][MEASURE]=="2400"

    stale={**TAPES,B:[quote(B,bid=1.04,ask=1.05,receipt=49)]}
    missing=actual(*from_plan(work/"one stale target blocks whole",concurrent+[follow],tapes=stale,ages=(100,50)))
    g=missing["cohorts"][0]
    assert g["decision"]=="cohortEvidenceUnavailable" and g["hypotheticalWholeCohortCents"] is None
    assert g["blockers"]==[dict(instrument=B,reason="quoteReceiptStale")]
    assert [x["id"] for x in missing["terminal"]["reservations"]]==["A2"]
    duplicate={**stale,B:stale[B]+[quote(B,bid=1.04,ask=1.05,receipt=99)]}
    ignored=actual(*from_plan(work/"ignored duplicate may not refresh",[second|dict(cohort=1)],tapes=duplicate,ages=(100,50)))
    assert ignored["nativeEvidence"][1]["physicalQuoteLine"]==1
    assert ignored["nativeEvidence"][1]["quoteStatus"]=="quoteReceiptStale"
    assert ignored["cohorts"][0]["decision"]=="cohortEvidenceUnavailable"
    future={**duplicate,B:duplicate[B]+[quote(B,bid=1.04,ask=1.05,receipt=101)]}
    unavailable=actual(*from_plan(work/"ignored future B physical row",concurrent,tapes=future))
    assert unavailable["cohorts"][0]["blockers"]==[dict(instrument=B,reason="physicalReceiptAfterCut")]
    too_low=actual(*from_plan(work/"A below actual ask",[first|dict(limitCents="28"),concurrent[1]]))
    assert too_low["cohorts"][0]["blockers"]==[dict(instrument=A,reason="hypotheticalLimitBelowObservedAsk")]

    unpriced=list(RAW[:4])
    mark=json.loads(unpriced[3])
    mark["marks"].pop()
    unpriced[3]=wire(mark)
    hidden=actual(*from_plan(work/"unknown exposed non-target B blocks A",[first],opening=unpriced))
    assert hidden["opening"] is hidden["terminal"] is None
    assert hidden["cohorts"][0]["decision"]=="openingUnavailable" and hidden["unavailableInstruments"]==[B]
    flat=unpriced[:]
    truth,detail=map(json.loads,flat[1:3])
    truth["instruments"][1].update(heldUnits=0,working=[])
    detail["instruments"][1].update(attribution=[],orderVersions=[])
    flat[1:3]=map(wire,(truth,detail))
    flat_non_target=actual(*from_plan(work/"flat B with no mark may contribute verified zero",[first],opening=flat))
    assert flat_non_target["opening"][MEASURE]=="400" and flat_non_target["terminal"][MEASURE]=="510"
    flat_as_target=actual(*from_plan(work/"flat B as target still has no mark",concurrent,opening=flat))
    assert flat_as_target["cohorts"][0]["blockers"]==[dict(instrument=B,reason="proposedSymbolMarkUnavailable")]
    uint=2_147_483_647
    price=10**39
    scalar=2000+(16+2*uint)*price
    big=actual(*from_plan(work/"exact wide cap",
                [proposal("one",A,1,price,uint),proposal("two",A,1,price,uint)],scalar))
    assert big["terminal"][MEASURE]==str(scalar) and big["terminal"]["symbols"][0]["reservedUnits"]==2*uint

    def bad_tail(plan,inventory):
        target=next(t for t in inventory["tapes"] if t["instrument"]==B)
        expected=next(t for t in plan["expectedTapes"] if t["instrument"]==B)
        altered=base64.b64decode(target["nativeJsonlBase64"])+b"{not valid}\n"
        target["nativeJsonlBase64"]=base64.b64encode(altered).decode()
        target.update(tapeSha256=sha(altered),physicalRows=2)
        expected.update(tapeSha256=sha(altered),physicalRows=2)
    failures=[
        from_plan(work/"late malformed tape after otherwise eligible A",[first,second],alter=bad_tail),
        from_plan(work/"wrong pairing even with independently repinned plan",[first,second],
                  alter=lambda p,ts:p["openingPins"].update(marksSha256="0"*64)),
        from_plan(work/"late ID collides with opening terminal",[first,second|dict(id="B-terminal")]),
        from_plan(work/"late ID collides with earlier candidate",[first,second|dict(id="A1")]),
        from_plan(work/"skipped cohort",[first,second|dict(cohort=3)]),
        from_plan(work/"cohort retreats",[first,second,proposal("C",A,1)]),
        from_plan(work/"negative strategy tag",[first,second|dict(strategy="manual")]),
        from_plan(work/"short may not carry pseudo limit",[first,second|dict(bias="short")]),
        from_plan(work/"missing plan field",[first,second],alter=lambda p,_:p.pop("nativeMaxQuoteAgeMs")),
        from_plan(work/"source namespace alias",[first,second],alter=lambda p,_:p["expectedTapes"][1].update(source="detail-observer")),
    ]

    used_spy=spy(work)
    healthy=invoke(used_spy,*FILES,*PINS)
    assert (healthy.returncode,healthy.stdout,healthy.stderr)==(0,raw,b"1:A1\n")
    all_paths,all_pins=from_plan(work/"one actual commit for two legs",concurrent,2842)
    both=invoke(used_spy,*all_paths,*all_pins)
    assert (both.returncode,both.stderr)==(0,b"1:A1,B1\n")
    for paths,pins in failures:
        refused(run(EXE,"rehearse",paths,pins))
        traced=invoke(used_spy,*paths,*pins)
        assert (traced.returncode,traced.stdout,traced.stderr)==(1,b"",b"refused\n"),traced
    for i in range(6):
        switched=list(PINS)
        switched[i]="0"*64
        refused(run(EXE,"rehearse",FILES,switched))
    swapped=PINS[:4]+PINS[4:][::-1]
    refused(run(EXE,"rehearse",FILES,swapped))
    fifo=work/"ordinary stream not allowed"
    os.mkfifo(fifo)
    refused(run(EXE,"rehearse",FILES[:5]+(fifo,),PINS))
    sl=work/"leaf nonce"
    sl.symlink_to(FILES[-1])
    refused(run(EXE,"rehearse",FILES[:5]+(sl,),PINS))
    REPORT.write_bytes(raw)
    print("PASS: fixed native portfolio proof, atomic cohorts, preserved basis/quantity, no partial risk or authority")


with TemporaryDirectory(prefix="native-portfolio-reservation-cohorts-") as root:
    main(Path(root))
