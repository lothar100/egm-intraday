"""Check the actual strictly-prior bar and quote entry seam, independently of review output."""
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
OUT = Path(sys.argv[3])
FIX = Path(__file__).resolve().parents[1]/"fixtures"
FILES = tuple(FIX/n for n in ("synthetic-quote-bar-entry-plan-v1.json","synthetic-rolling-bar-variation-v1.json",
    "synthetic-quote-bar-entry-quotes-v1.jsonl","synthetic-quote-bar-entry-scenario-v1.json"))
PINS = ("21a855bd8d0e27b4c355371f298703eeb632b0df55a2200376910570d89210b9",
        "b6e824b708ca98ea8b72ca7100afece7b8c8455fadc78ffc54f40fca253eb6da",
        "baa6ae8d81de868aca30fc964b46281951b22d63c97bd63aa523bbb980489e6b",
        "90b8706c8487d691f194a3633549957a2fdba91661675b617bdee1e98d6f1a18")
REFUSAL=b"Synthetic quote and bar entry assay refused: invalid or unavailable fixture evidence.\n"
REPLAY_PORTABLE_LIMIT=2*1024*1024
P,B,Q,S=[f.read_bytes() for f in FILES]
PLAN=json.loads(P)
BUY=json.loads(S)["actions"][0]
ROWS=[json.loads(q) for q in Q.splitlines()]
BAR=json.loads(B)


def sha(raw): return hashlib.sha256(raw).hexdigest()
def wire(value): return json.dumps(value,separators=(",",":")).encode()+b"\n"
def inside(q): return b"".join(wire(r) for r in q)
def stamp(t): return f"2026-01-05T14:30:00.{t:07d}Z"
def at(t,event=None):
    return ROWS[:-1]+[ROWS[-1]|{"eventAtUtc":stamp(t-2 if event is None else event),"receivedAtUtc":stamp(t)}]
def ratio(n,d): return dict(numerator=str(n),denominator=str(d))
def invoke(dll,*args,tz="UTC"):
    return subprocess.run(["dotnet",dll,*args],capture_output=True,timeout=10,env=os.environ|{"TZ":tz})
def ok(r):
    assert (r.returncode,r.stderr)==(0,b""),r
    return r.stdout
def pack_args(paths,pins): return ("rehearse-entry",*(str(x) for pair in zip(paths,pins,strict=True) for x in pair))
def cli(paths,pins,**kw): return invoke(APP,*pack_args(paths,pins),**kw)


def inputs(work,name,*,q=None,b=B,acts=(BUY,),cut=53,event=None,plan=None,cand=None):
    d=work/name
    d.mkdir(mode=0o700)
    if q is None: q=inside(at(cut,event))
    s=wire(json.loads(S)|{"quoteSha256":sha(q),"actions":acts})
    base_action=list(acts).index(next(a for a in acts if a["id"]==BUY["id"]))
    c=PLAN["candidate"]|{"eventTick":cut-2 if event is None else event,"strictlyPriorBarReceiptCutTick":cut,
                          "actionIndex":base_action+1,"units":acts[base_action]["units"]}|(cand or {})
    p=wire(PLAN|{"barTapeSha256":sha(b),"quoteTapeSha256":sha(q),"scenarioSha256":sha(s),"candidate":c}|(plan or {}))
    data=(p,b,q,s)
    paths=tuple(d/f.name for f in FILES)
    for f,raw in zip(paths,data,strict=True): f.write_bytes(raw)
    return paths,tuple(map(sha,data))


def inspect(paths,pins):
    raw=ok(cli(paths,pins))
    assert raw.count(b"\n")==1 and raw.endswith(b"\n")
    o=json.loads(raw)
    assert o["kind"]=="syntheticQuoteBarOrderedFeatureEntry" and o["syntheticOnly"]
    assert not any(o[k] for k in ("actualClockAlignmentVerified","modelCalled","actualAccountVerified","brokerOrderSent","tradingAuthority"))
    c=o["candidate"]
    quote,bars=c["assertions"]["quote"],c["assertions"]["bars"]
    assert bars["barThroughPhysicalOrdinalAtTick"]==0 and bars["strictBeforeReceiptTick"]==quote["receiptTick"]
    assert quote["quoteLineSha256"]==sha(paths[2].read_bytes().splitlines()[quote["physicalLine"]-1])
    assert all(r["visibleOrigin"] is None or r["visibleOrigin"]["firstLocalReceiptTick"]<bars["strictBeforeReceiptTick"]
               for r in bars["scheduledCloses"])
    closes=[r["closeRaw"] for r in bars["scheduledCloses"]]
    expected=sum((Fraction(y-x,x)**2 for x,y in zip(closes,closes[1:])),Fraction(0)) if len(closes)==4 and None not in closes else None
    assert bars["exactSumSquaredSimpleReturns"]==(None if expected is None else ratio(expected.numerator,expected.denominator))
    assert o["inputPins"]==dict(zip(("planSha256","barTapeSha256","quoteTapeSha256","scenarioSha256"),pins,strict=True))
    assert not any(pin in json.dumps(c,separators=(",",":")) for pin in pins)
    if c["preApplyVeto"] is not None:
        assert c["native"] is None and o["nativeCapPercent"] is None and c["before"]==c["after"]
    else:
        native=c["native"]
        assert native is not None and native["fill"] is None
        cap=native["unitCap"]
        assert o["nativeCapPercent"]==(None if cap is None else 100 if cap["passed"] else 0)
    return raw,o


def make_spy(w):
    p=w/"native action observer"
    p.mkdir(mode=0o700)
    for n in (APP.name,REPLAY.name,"Egm.Snapshot.dll"): shutil.copyfile(APP.parent/n,p/n)
    (p/"NuGet.Config").write_text("<configuration><packageSources><clear/></packageSources><auditSources><clear/></auditSources></configuration>")
    (p/"Spy.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework>'
        '<ImplicitUsings>enable</ImplicitUsings></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.RollingBarVariation"><HintPath>Egm.RollingBarVariation.dll</HintPath></Reference>'
        '</ItemGroup></Project>')
    (p/"Program.cs").write_text("""
using System.Reflection;
var method=Assembly.Load("Egm.RollingBarVariation").GetType("Egm.RollingBarVariation.EntryFeatures")!
  .GetMethod("Write",BindingFlags.Static | BindingFlags.NonPublic)!;
try {
    method.Invoke(null,new object[] {args,Console.OpenStandardOutput(),(Action<string>)(id=>Console.Error.WriteLine(id))});
    return 0;
} catch (TargetInvocationException) { Console.Error.WriteLine("refused"); return 1; }
""")
    b=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false",
        "-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],cwd=p,capture_output=True,timeout=40)
    assert b.returncode==0,b
    release=p/"bin/Release/net10.0"
    for n in (REPLAY.name,"Egm.Snapshot.dll"): shutil.copyfile(p/n,release/n)
    return release/"Spy.dll"


def require_portable_replay_size(path):
    # A .NET PE can legitimately vary with CodeView/PDB paths and padding.
    # Retain the actual portable ceiling, not one build's observed length.
    size=path.stat().st_size
    assert 0<size<REPLAY_PORTABLE_LIMIT, f"Replay must be nonempty and below the 2 MiB portable limit: {size}"


def check_size_boundary(w):
    probe=w/"size probe, never loaded"
    for size,allowed in ((0,False),(REPLAY_PORTABLE_LIMIT-1,True),
                         (REPLAY_PORTABLE_LIMIT,False),(REPLAY_PORTABLE_LIMIT+1,False)):
        with probe.open("wb") as handle:handle.truncate(size)
        try:
            require_portable_replay_size(probe)
        except AssertionError:
            assert not allowed,size
        else:
            assert allowed,size
    probe.unlink()


def main(w):
    assert tuple(sha(f.read_bytes()) for f in FILES)==PINS
    require_portable_replay_size(REPLAY)
    check_size_boundary(w)
    for n in (REPLAY.name,"Egm.Snapshot.dll"): assert (APP.parent/n).read_bytes()==(REPLAY.parent/n).read_bytes()
    legacy=w/"ordinary native"
    legacy.mkdir(mode=0o700)
    for n in (REPLAY.name,"Egm.Replay.deps.json","Egm.Replay.runtimeconfig.json","Egm.Snapshot.dll"):
        shutil.copyfile(REPLAY.parent/n,legacy/n)
    plain=legacy/REPLAY.name
    raw,base=inspect(FILES,PINS)
    c=base["candidate"]
    assert ok(cli(FILES,PINS,tz="Pacific/Honolulu"))==raw
    assert c["assertions"]["quote"]["relativeSpread"]==ratio(1,100)
    assert c["assertions"]["bars"]["exactSumSquaredSimpleReturns"]==ratio(1,441)
    assert c["assertions"]["quote"]["eventTick"]==51 and c["assertions"]["quote"]["receiptTick"]==53
    assert base["nativeCapPercent"]==100 and c["before"]["heldUnits"]==c["after"]["heldUnits"]==0
    assert c["after"]["workingOrder"]["outstanding"]==4 and base["nativeApplyCount"]==1
    reference=[json.loads(l) for l in ok(invoke(plain,"paper",FILES[2],"--scenario",FILES[3],"--max-quote-age-ms","250")).splitlines()]
    assert reference[0]["outcome"]==c["native"]["outcome"] and reference[0]["order"]==c["after"]["workingOrder"]
    assert sha(ok(invoke(APP,"compute",FILES[1],PINS[1],"52","4","3")))==(
        "5c65fdee7696623ce259fe7ec67f960de4ca17f0f1ef0b93cacb784a03faf45b")
    wrong_cut=json.loads(ok(invoke(APP,"compute",FILES[1],PINS[1],"52","6","3")))
    assert wrong_cut["sumSquaredSimpleReturns"]==ratio(1,441)

    def run(name,**kw):
        files,pins=inputs(w,name,**kw)
        _,d=inspect(files,pins)
        return d,(files,pins)

    tie,tie_args=run("watch the independent tie",cut=52)
    assert tie["candidate"]["preApplyVeto"]=="variationAboveFixtureLimit" and tie["nativeApplyCount"]==0
    assert tie["candidate"]["assertions"]["quote"]["physicalLine"]==6 # Borrowing it would include both bar corrections.
    assert tie["candidate"]["assertions"]["bars"]["exactSumSquaredSimpleReturns"]==ratio(221,12100)
    hole,hole_args=run("post-retraction",cut=55)
    assert hole["candidate"]["preApplyVeto"]=="barWindowUnavailable" and hole["nativeApplyCount"]==0
    assert hole["candidate"]["assertions"]["bars"]["scheduledCloses"][1]["state"]=="retracted"
    zero=deepcopy(BAR)
    zero["observations"][5]["version"]["prices"]={k:100 for k in zero["observations"][5]["version"]["prices"]}
    d,_=run("true known zero",b=wire(zero),plan={"maxBarVariation":ratio(0,1)})
    assert d["candidate"]["assertions"]["bars"]["exactSumSquaredSimpleReturns"]==ratio(0,1) and d["nativeCapPercent"]==100
    assert run("equality actual variation",plan={"maxBarVariation":ratio(1,441)})[0]["nativeCapPercent"]==100
    epsilon=Fraction(1,441_000_000_000)
    just_above=Fraction(1,441)+epsilon
    just_below=Fraction(1,441)-epsilon
    assert run("one rational tick above variation",plan={
        "maxBarVariation":ratio(just_above.numerator,just_above.denominator)})[0]["nativeCapPercent"]==100
    below,_=run("one rational tick below variation",plan={
        "maxBarVariation":ratio(just_below.numerator,just_below.denominator)})
    assert below["candidate"]["preApplyVeto"]=="variationAboveFixtureLimit"
    pos=Q.rfind(b'"ask":101')
    high,_=run("just above exact spread",q=Q[:pos]+Q[pos:].replace(
        b'"ask":101',b'"ask":101.00000000000000000000000001',1))
    assert high["candidate"]["preApplyVeto"]=="spreadAboveFixtureLimit" and high["nativeApplyCount"]==0
    halted,_=run("halted quote no reuse",q=inside(ROWS[:-1]+[ROWS[-1]|{"marketStatus":"halted"}]))
    assert halted["candidate"]["preApplyVeto"]=="nativeQuoteNotReady" and halted["candidate"]["assertions"]["quote"]["bid"] is None
    d,_=run("actual native cap block",acts=(BUY|{"units":5},))
    assert d["candidate"]["native"]["reason"]=="potentialUnitCap" and d["nativeCapPercent"]==0
    seed=dict(line=1,type="submit",id="seed",orderId="OPEN",side="buy",units=2)
    fill=dict(line=2,type="fill",id="acquire",orderId="OPEN",units=2)
    reduce=dict(line=7,type="submit",id="independent-sell",orderId="S",side="sell",units=2)
    close=dict(line=8,type="fill",id="independent-cover",orderId="S",units=2)
    def advanced(t):
        return ROWS[-1]|{"sequence":407+t,"eventAtUtc":stamp(56+t),"receivedAtUtc":stamp(58+t),"bid":108,"ask":109}
    d,_=run("native slot refusal not cap",acts=(seed,BUY))
    assert d["candidate"]["native"]["reason"]=="workingOrderExists" and d["nativeCapPercent"] is None
    d,manage_args=run("independent real reduce on blocked feature",cut=55,q=inside(at(55)+[advanced(0),advanced(1)]),
                      acts=(seed,fill,BUY,reduce,close))
    assert d["candidate"]["preApplyVeto"]=="barWindowUnavailable" and d["candidate"]["before"]["heldUnits"]==2
    assert d["otherNativeActions"][-1]["fill"]["price"]==108 and d["endingBook"]["heldUnits"]==0
    shorter=BAR|{"observations":BAR["observations"][:4]}
    d,_=run("unselected valid suffix removed",b=wire(shorter),cut=52)
    assert d["candidate"]==tie["candidate"] and d["candidateEvidenceSha256"]==tie["candidateEvidenceSha256"]
    d,_=run("later unrelated native quote extended",cut=52,q=inside(at(52)+[advanced(0)]))
    assert d["candidate"]==tie["candidate"] and d["candidateEvidenceSha256"]==tie["candidateEvidenceSha256"]
    assert d["inputPins"]!=tie["inputPins"]

    malformed_bar=deepcopy(BAR)
    malformed_bar["observations"][-1]["version"]["priorVersionId"]="not-parent"
    bad=[
        inputs(w,"bad late bar lineage",b=wire(malformed_bar)),
        inputs(w,"bad native suffix",q=Q+b'{"malformed":true}\n'),
        inputs(w,"ambiguous byte marker before first quote",q=b"\xef\xbb\xbf"+Q),
        inputs(w,"foreign native suffix",q=inside(ROWS+[advanced(0)|{"instrument":"OTHER"}])),
        inputs(w,"role alias",plan={"barSource":"synthetic-feature-quote"}),
        inputs(w,"bad origin",plan={"fixtureOriginUtc":stamp(1)}),
        inputs(w,"noncanonical origin",plan={"fixtureOriginUtc":"2026-01-05T14:30:00Z"}),
        inputs(w,"unproven origin",plan={"clock":"unproven"}),
        inputs(w,"wrong candidate line",cand={"physicalQuoteLine":5}),
        inputs(w,"wrong candidate receipt",cand={"strictlyPriorBarReceiptCutTick":52}),
        inputs(w,"wrong candidate sequence",cand={"sequence":6}),
        inputs(w,"role reuse",q=inside(ROWS+[advanced(0)]),acts=(BUY,dict(line=7,type="fill",id="candidate-fake-fill",orderId="B",units=4))),
        inputs(w,"new buy past gate",q=inside(ROWS+[advanced(0)]),acts=(BUY,seed|{"line":7})),
        inputs(w,"case scope alias",acts=(seed,fill|{"orderId":"open"},BUY)),
        inputs(w,"bound quote ID lies",cand={"id":"foreign"}),
        inputs(w,"wrong bar pin",plan={"barTapeSha256":"0"*64}),
        inputs(w,"unreduced threshold",plan={"maxBarVariation":ratio(2,882)}),
        inputs(w,"no positive denominator",plan={"maxRelativeSpread":ratio(1,0)}),
    ]
    spy=make_spy(w)
    for args,expected in (((FILES,PINS),b"sealed-buy\n:complete\n"),(tie_args,b":complete\n"),(hole_args,b":complete\n"),
                          (manage_args,b"seed\nacquire\nindependent-sell\nindependent-cover\n:complete\n")):
        p=invoke(spy,*pack_args(*args))
        assert (p.returncode,p.stdout,p.stderr)==(0,ok(cli(*args)),expected),p
    for paths,pins in bad:
        r=cli(paths,pins); assert (r.returncode,r.stdout,r.stderr)==(1,b"",REFUSAL),r
        r=invoke(spy,*pack_args(paths,pins)); assert (r.returncode,r.stdout,r.stderr)==(1,b"",b"refused\n"),r
    fifo=w/"nonblocking role refusal"
    os.mkfifo(fifo)
    for paths,pins in [(FILES,(PINS[0],PINS[2],PINS[1],PINS[3])),((FILES[0],fifo,*FILES[2:]),PINS)]:
        r=cli(paths,pins); assert (r.returncode,r.stdout,r.stderr)==(1,b"",REFUSAL),r
    OUT.write_bytes(raw)
    print("PASS: native quote spread and strictly prior bar path veto before actual paper cap; independent exit remains operable")


with tempfile.TemporaryDirectory(prefix="synthetic-quote-bar-entry-") as base:
    main(Path(base))
