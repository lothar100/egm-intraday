#!/usr/bin/env python3
"""Independently reproduce the actual native dispatched subset and check owner conservation."""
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
FIX = Path(__file__).resolve().parents[1] / "fixtures"
FILES = tuple(FIX / name for name in (
    "synthetic-paper-owner-plan-v1.json", "synthetic-paper-marked-loss-quotes-v1.jsonl",
    "synthetic-paper-owner-scenario-v1.json", "synthetic-paper-owner-roster-v1.json"))
PINS = ("b98179a4e2fc67f005e1651b95766818eae1f1bf0cf83e49a1fb6b5427fd757a",
        "16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2",
        "4ddc9ba33f832ff6f0248e4998eb1a3ef6ea42f9c8ed4d6e83f13b522c2c27a9",
        "e27c11e0ae47016d1c2c805253fbb6dbbcc5eef10fdf47481365b096b2976cb5")
REFUSAL = b"Synthetic owner-scoped paper rehearsal refused: invalid or unavailable fixture evidence.\n"
PLAN, QUOTES, SCENARIO, OWNERSHIP = [x.read_bytes() for x in FILES]
ACTIONS = json.loads(SCENARIO)["actions"]
OWNERS = json.loads(OWNERSHIP)["owners"]
CLAIMS = {b["orderId"]:b["ownerId"] for b in json.loads(OWNERSHIP)["bindings"]}
ELIGIBLE_LEDGER = "163121cbbd4b4c439e235cf2ab656fee9fe588af92d7742f5f4c002628f813a0"
UNCHECKED_LEDGER = "43a88532d549aac6b8c864639cad37c7c2f08d7bc4cbbe893d34ab03628676ad"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(value):
    return json.dumps(value,separators=(",",":")).encode()+b"\n"


def submit(line,id_,order,side,qty):
    return dict(line=line,type="submit",id=id_,orderId=order,side=side,units=qty)


def fill(line,id_,order,qty):
    return dict(line=line,type="fill",id=id_,orderId=order,units=qty)


def call(dll,*args,tz="UTC"):
    return subprocess.run(["dotnet",dll,*args],capture_output=True,check=False,timeout=10,
                          env=os.environ|{"TZ":tz})


def read_out(v):
    assert (v.returncode,v.stderr)==(0,b""), v
    return v.stdout


def cli(paths,pins,**kwargs):
    return call(APP,"rehearse",*(str(x) for pair in zip(paths,pins,strict=True) for x in pair),**kwargs)


def material(work,name, *, actions=ACTIONS, quotes=QUOTES, owners=OWNERS, claims=CLAIMS, bindings=None,
             transform=lambda b:b, roster=None, plan=None, roster_raw=None):
    p=work/name
    p.mkdir(mode=0o700)
    sd=wire(json.loads(SCENARIO)|{"actions":actions,"quoteSha256":sha(quotes)})
    if bindings is None:
        bindings=[dict(actionIndex=i,physicalLine=a["line"],id=a["id"],type=a["type"],orderId=a["orderId"],
            ownerId=claims[a["orderId"]],side=a.get("side"),units=a.get("units")) for i,a in enumerate(actions,1)]
    od=wire(json.loads(OWNERSHIP)|{"owners":owners,"bindings":transform(bindings),
        "scenarioSha256":sha(sd),"quoteSha256":sha(quotes)}|(roster or {}))
    if roster_raw is not None:
        od=roster_raw(od)
    pd=wire(json.loads(PLAN)|{"scenarioSha256":sha(sd),"quoteSha256":sha(quotes),"ownershipSha256":sha(od)}|(plan or {}))
    paths=tuple(p/f.name for f in FILES)
    data=(pd,quotes,sd,od)
    for path,raw in zip(paths,data,strict=True):
        path.write_bytes(raw)
    return paths,tuple(map(sha,data))


def one(path):
    return json.loads(path.read_bytes())


def native(dll,quotes,scenario):
    result=read_out(call(dll,"paper",quotes,"--scenario",scenario,"--max-quote-age-ms","250"))
    return result,[json.loads(x) for x in result.splitlines()]


def check(work, name, paths, pins, ordinary, *, withheld=(), duplicates=()):
    raw=read_out(cli(paths,pins))
    report=json.loads(raw)
    assert not any(report[k] for k in ("realAccountVerified","brokerOrderSent","tradingAuthority"))
    assert report["completedFixture"] and report["syntheticOnly"]
    assert report["inputPins"]==dict(zip(("planSha256","quoteSha256","scenarioSha256","ownershipSha256"),pins,strict=True))
    assert str(paths[0]).encode() not in raw
    scenario=one(paths[2])
    roster=one(paths[3])
    assert len(scenario["actions"])==len(report["results"])==len(roster["bindings"])
    dispatch=[]
    original=set()
    for a in scenario["actions"]:
        if a["id"] in original:
            assert a["id"] in duplicates
        elif a["id"] not in withheld:
            dispatch.append(a)
        original.add(a["id"])
    actual=work/(name+" extracted expected dispatch.json")
    actual.write_bytes(wire(scenario|{"actions":dispatch}))
    native_raw, rows=native(ordinary,paths[1],actual)
    assert report["nativeDispatchedLedgerSha256"]==sha(native_raw)
    assert report["nativeApplyCount"]==rows[-1]["actionCount"]==len(dispatch)
    assert report["actualFills"]==rows[-1]["fillCount"]
    assert report["physicalQuoteCount"]==rows[-1]["quoteCount"]
    owners={o["id"]:o["kind"] for o in roster["owners"]}
    counts={id_:0 for id_ in owners}
    working=None
    working_owner=None
    native_row_iterator=iter(rows[:-1])
    seen={}

    def book():
        owners_payload=[]
        for id_, kind in sorted(owners.items()):
            reserved=working["outstanding"] if working and working["side"]=="sell" and id_==working_owner else 0
            assert counts[id_]>=reserved>=0
            owners_payload.append(dict(id=id_,kind=kind,heldUnits=counts[id_],executableSellLeaves=reserved,
                                       availableToReduce=counts[id_]-reserved))
        return dict(heldUnits=sum(counts.values()),contingentBuyUnits=working["outstanding"] if
            working and working["side"]=="buy" else 0,working=working,workingOwnerId=working_owner,owners=owners_payload)

    for idx,(d,a,b) in enumerate(zip(report["results"],scenario["actions"],roster["bindings"],strict=True),1):
        assert (d["actionIndex"],d["id"],d["type"],d["orderId"],d["physicalLine"],d["ownerId"],d["units"],d["side"]) == (
            idx,a["id"],a["type"],a["orderId"],a["line"],b["ownerId"],a.get("units"),a.get("side"))
        assert d["before"]==book()
        first=seen.get(a["id"])
        if first is not None:
            assert a["id"] in duplicates and d["originalActionIndex"]==first["actionIndex"]
            assert d["outcome"]=="duplicateOriginalDecision" and d["reason"]==first["reason"]
            assert d["nativeApplyIndex"] is None and d["fill"] is None and d["nativeOrder"] is None
        elif a["id"] in withheld:
            assert d["outcome"]=="withheldBeforeNative" and d["reason"] in ("insufficientOwnerAvailableUnits","versionNeverCreated")
            assert d["nativeApplyIndex"] is None and d["fill"] is None and d["nativeOrder"] is None
        else:
            n=next(native_row_iterator)
            assert n["id"]==a["id"] and d["nativeApplyIndex"]==n["index"]
            assert (d["outcome"],d["reason"],d["fill"],d["nativeOrder"],d["quoteResult"])==(
                n["outcome"],n["reason"],n["fill"],n["order"],n["quoteResult"])
            if n["outcome"]=="accepted":
                working = n["order"] if n["order"]["outstanding"] else None
                working_owner = b["ownerId"] if working else None
            if n["fill"] is not None:
                f=n["fill"]
                counts[b["ownerId"]]+=f["units"]*(1 if f["side"]=="buy" else -1)
            assert n["position"]==sum(counts.values())
        assert d["after"]==book()
        seen.setdefault(a["id"],d)
    assert next(native_row_iterator,None) is None
    assert report["finalBook"]==book() and report["finalBook"]["heldUnits"]==rows[-1]["position"]
    return raw,report,native_raw


def make_spy(work):
    p=work/"native Apply spy"
    p.mkdir(mode=0o700)
    for name in (APP.name,REPLAY.name,"Egm.Snapshot.dll"):
        shutil.copyfile(APP.parent/name,p/name)
    (p/"NuGet.Config").write_text("<configuration><packageSources><clear/></packageSources>"
                                 "<auditSources><clear/></auditSources></configuration>")
    (p/"Spy.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework>'
        '<ImplicitUsings>enable</ImplicitUsings></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.PaperOwnerEvidence"><HintPath>Egm.PaperOwnerEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>')
    (p/"Program.cs").write_text("""
using System.Reflection;
var method = Assembly.Load("Egm.PaperOwnerEvidence").GetType("Egm.PaperOwnerEvidence.OwnerRehearsal")!
    .GetMethod("WriteCaptured", BindingFlags.Static | BindingFlags.NonPublic)!;
var captured = args[..4].Select(File.ReadAllBytes).ToArray();
try {
    method.Invoke(null, new object[] { captured,args[4..],Console.OpenStandardOutput(),
        (Action<string,string>)((stage,id) => Console.Error.WriteLine(stage+":"+id)) });
    return 0;
} catch (TargetInvocationException) {
    Console.Error.WriteLine("refused");
    return 1;
}
""")
    b=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false",
        "-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],cwd=p,capture_output=True,check=False,timeout=40)
    assert b.returncode==0,b
    release=p/"bin/Release/net10.0"
    for name in (REPLAY.name,"Egm.Snapshot.dll"):
        shutil.copyfile(p/name,release/name)
    return release/"Spy.dll"


def index(report,id_):
    return next(d for d in report["results"] if d["id"]==id_)


def owner(book,id_):
    return next(item for item in book["owners"] if item["id"]==id_)


def main(work):
    assert tuple(sha(f.read_bytes()) for f in FILES)==PINS
    assert APP.parent!=REPLAY.parent
    for name in (REPLAY.name,"Egm.Snapshot.dll"):
        assert (APP.parent/name).read_bytes()==(REPLAY.parent/name).read_bytes()
    assert REPLAY.stat().st_size<=2_097_152
    # Run the earlier public native verb separately with only its actual four runtime files.
    old=work/"legacy ordinary"
    old.mkdir(mode=0o700)
    for name in (REPLAY.name,"Egm.Replay.deps.json","Egm.Replay.runtimeconfig.json","Egm.Snapshot.dll"):
        shutil.copyfile(REPLAY.parent/name,old/name)
    ordinary=old/REPLAY.name
    raw,base,native_raw=check(work,"baseline",FILES,PINS,ordinary,withheld=("alpha-over",))
    assert sha(native_raw)==ELIGIBLE_LEDGER
    assert read_out(cli(FILES,PINS,tz="Pacific/Honolulu"))==raw
    unguarded,rows=native(ordinary,FILES[1],FILES[2])
    assert sha(unguarded)==UNCHECKED_LEDGER
    assert rows[6]["outcome"]=="accepted" and rows[6]["order"]["outstanding"]==3 and rows[6]["position"]==6
    existing,rows=native(ordinary,FILES[1],material(work,"unowned sale actually fills",
        actions=ACTIONS[:7]+[fill(7,"alpha-over-fill","SA-over",3)])[0][2])
    assert sha(existing)=="57e305f95d711c30474361ff402ad52f806a882bdf0d562ca1eceb9f55f5c958"
    assert rows[-2]["fill"]["units"]==3 and rows[-2]["position"]==3

    blocked=index(base,"alpha-over")
    assert (blocked["reason"],blocked["before"]["heldUnits"],owner(blocked["before"],"alpha")["heldUnits"])==(
        "insufficientOwnerAvailableUnits",6,2)
    a=index(base,"alpha-exact")["after"]
    c=index(base,"alpha-cancel")["after"]
    assert owner(a,"alpha")==dict(id="alpha",kind="strategy",heldUnits=2,executableSellLeaves=2,availableToReduce=0)
    assert c["heldUnits"]==5 and c["working"]["cancelPending"] and owner(c,"alpha")["executableSellLeaves"]==1
    assert index(base,"beta-busy")["reason"]=="workingOrderExists" and index(base,"beta-busy")["nativeApplyIndex"] is not None
    released=index(base,"alpha-confirm")["after"]
    assert released["heldUnits"]==5 and released["working"] is None and owner(released,"alpha")["availableToReduce"]==1
    stale=index(base,"beta-stale")
    assert stale["reason"]=="quoteNotReady" and stale["before"]==stale["after"] and stale["after"]["working"]["outstanding"]==3
    assert index(base,"beta-close")["fill"]["price"]==90 and base["finalBook"]["heldUnits"]==2
    assert [o["heldUnits"] for o in base["finalBook"]["owners"]]==[1,0,1]

    seams=[]
    pending_sale=submit(8,"alpha-uses-pending-leaf","SAA","sell",1)
    fake_callback=fill(7,"never-dispatched-fill","SA-over",1)
    retry=ACTIONS[7]|{"line":9}
    acts=ACTIONS[:7]+[fake_callback]+ACTIONS[7:10]+[pending_sale]+ACTIONS[10:12]+[retry]+ACTIONS[12:]
    claims=CLAIMS|{"SAA":"alpha"}
    paths,pins=material(work,"working leaves and exact retry after confirm",actions=acts,claims=claims)
    _,again,_=check(work,"retry",paths,pins,ordinary,
        withheld=("alpha-over","alpha-uses-pending-leaf","never-dispatched-fill"),duplicates=("alpha-exact",))
    assert index(again,"never-dispatched-fill")["reason"]=="versionNeverCreated"
    taken=index(again,"alpha-uses-pending-leaf")
    assert taken["reason"]=="insufficientOwnerAvailableUnits" and owner(taken["before"],"alpha")["heldUnits"]==1
    same=[d for d in again["results"] if d["id"]=="alpha-exact"]
    assert same[0]["outcome"]=="accepted" and same[1]["outcome"]=="duplicateOriginalDecision"
    assert same[1]["before"]["working"] is None and owner(same[1]["before"],"alpha")["availableToReduce"]==1
    seams.append((paths,pins,{"alpha-over":0,"alpha-uses-pending-leaf":0,"never-dispatched-fill":0,"alpha-exact":1,"beta-busy":1}))

    in_flight=fill(8,"part-after-cancel","SA",1)
    acts=ACTIONS[:10]+[in_flight,in_flight,ACTIONS[11]]
    paths,pins=material(work,"fill while cancel pending",actions=acts)
    _,fin,_=check(work,"fill after cancel",paths,pins,ordinary,withheld=("alpha-over",),duplicates=("part-after-cancel",))
    after=index(fin,"part-after-cancel")["after"]
    assert after["heldUnits"]==4 and owner(after,"alpha")["heldUnits"]==0 and after["working"] is None
    assert index(fin,"alpha-confirm")["reason"]=="terminalOrder" and fin["finalBook"]["heldUnits"]==4
    seams.append((paths,pins,{"part-after-cancel":1,"alpha-confirm":1}))

    acts=ACTIONS[:7]+[submit(7,"alpha-add","A-plus","buy",1),fill(8,"alpha-credit","A-plus",1),ACTIONS[6]|{"line":9}]
    paths,pins=material(work,"denied retry after more units",actions=acts,claims=CLAIMS|{"A-plus":"alpha"})
    _,more,_=check(work,"old denial",paths,pins,ordinary,withheld=("alpha-over",),duplicates=("alpha-over",))
    final=more["results"][-1]
    assert final["outcome"]=="duplicateOriginalDecision" and final["nativeApplyIndex"] is None
    assert final["reason"]=="insufficientOwnerAvailableUnits" and owner(final["after"],"alpha")["availableToReduce"]==3
    seams.append((paths,pins,{"alpha-over":0,"alpha-credit":1}))

    acts=ACTIONS[4:6]+[ACTIONS[6]|{"units":1},submit(7,"manual-close","SM","sell",1),fill(8,"manual-closed","SM",1)]
    paths,pins=material(work,"manual is not another owner's liquidity",actions=acts,claims=CLAIMS|{"SM":"manual"})
    _,manual,_=check(work,"manual",paths,pins,ordinary,withheld=("alpha-over",))
    denied=index(manual,"alpha-over")
    assert denied["before"]["heldUnits"]==1 and owner(denied["before"],"alpha")["availableToReduce"]==0
    assert index(manual,"manual-closed")["fill"]["units"]==1 and manual["finalBook"]["heldUnits"]==0

    def last(**delta):
        return lambda b:b[:-1]+[b[-1]|delta]
    bad=[
        material(work,"wrong final owner",transform=last(ownerId="alpha")),
        material(work,"wrong final case",transform=last(ownerId="Beta")),
        material(work,"unknown final owner",transform=last(ownerId="unbound")),
        material(work,"wrong binding unit",transform=last(units=2)),
        material(work,"wrong binding order",transform=last(orderId="SA")),
        material(work,"wrong binding physical row",transform=last(physicalLine=10)),
        material(work,"wrong binding ordinal",transform=last(actionIndex=1)),
        material(work,"wrong binding side",transform=last(side="sell")),
        material(work,"missing final binding",transform=lambda b:b[:-1]),
        material(work,"null final binding",transform=lambda b:b[:-1]+[None]),
        material(work,"duplicate binding",transform=lambda b:b[:-1]+[b[0]]),
        material(work,"missing manual",owners=OWNERS[:-1]),
        material(work,"alias Alpha",owners=OWNERS+[dict(id="Alpha",kind="strategy")]),
        material(work,"alias manual role",owners=OWNERS+[dict(id="Manual",kind="strategy")]),
        material(work,"alias final action id",actions=ACTIONS+[ACTIONS[-1]|{"id":"Beta-close"}]),
        material(work,"conflicting exact retry",actions=ACTIONS+[ACTIONS[-1]|{"units":2}]),
        material(work,"side rebind",actions=ACTIONS+[ACTIONS[7]|{"line":11,"side":"buy"}]),
        material(work,"order rebind",actions=ACTIONS+[ACTIONS[7]|{"line":11,"orderId":"A"}]),
        material(work,"version reuse",actions=ACTIONS+[ACTIONS[7]|{"line":11,"id":"new-repeat"}]),
        material(work,"manual relabel after fills",actions=ACTIONS+[ACTIONS[7]|{"line":11}],
                 transform=last(ownerId="manual")),
        material(work,"wrong source",roster={"source":"synthetic"}),
        material(work,"wrong scope",roster={"instrument":"OTHER"}),
        material(work,"wrong date",roster={"fixtureDateUtc":"2026-01-06"}),
        material(work,"wrong digest despite new pins",roster={"scenarioSha256":"0"*64}),
        material(work,"bad late row",quotes=QUOTES+b'{"not":"a quote"}\n'),
        material(work,"anchor past eof",actions=ACTIONS+[ACTIONS[-1]|{"line":12,"id":"too-late"}]),
        material(work,"duplicate top key",roster_raw=lambda x:x.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1')),
    ]
    spy=make_spy(work)
    probed=call(spy,*FILES,*PINS)
    assert (probed.returncode,probed.stdout)==(0,raw)
    expected=[f'apply:{a["id"]}' for a in ACTIONS if a["id"]!="alpha-over"]+["complete:"]
    assert probed.stderr.decode().splitlines()==expected and "apply:beta-busy" in expected
    for paths,pins,calls in seams:
        observed=call(spy,*paths,*pins)
        assert observed.returncode==0,observed
        trace=observed.stderr.decode().splitlines()
        assert trace[-1]=="complete:" and all(trace.count(f"apply:{id_}")==n for id_,n in calls.items())
    for paths,pins in bad:
        r=cli(paths,pins)
        assert (r.returncode,r.stdout,r.stderr)==(1,b"",REFUSAL), r
        s=call(spy,*paths,*pins)
        assert (s.returncode,s.stdout,s.stderr)==(1,b"",b"refused\n"), s
    fifo=work/"never opened pipe"
    os.mkfifo(fifo)
    alias=work/"file alias"
    alias.symlink_to(FILES[3])
    for paths,pins in [(FILES,(PINS[3],*PINS[1:3],PINS[0])),
                       (FILES,(*PINS[:3],"0"*64)),
                       ((*FILES[:3],fifo),PINS),((*FILES[:3],alias),PINS)]:
        r=cli(paths,pins)
        assert (r.returncode,r.stdout,r.stderr)==(1,b"",REFUSAL),r
    REPORT.write_bytes(raw)
    print("PASS: owner-scoped native paper fills, pending leaves, independent book oracle, no cross-owner sell or reissue")


with tempfile.TemporaryDirectory(prefix="native-paper-owner-") as d:
    main(Path(d))
