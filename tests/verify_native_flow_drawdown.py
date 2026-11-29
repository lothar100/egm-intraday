#!/usr/bin/env python3
"""Compare the drawdown CLI to distinct released native quote and ledger executables."""
from datetime import datetime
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
FIX = Path(__file__).resolve().parents[1] / "fixtures"
FILES = tuple(FIX / name for name in (
    "synthetic-paper-flow-drawdown-plan-v1.json", "synthetic-paper-marked-loss-quotes-v1.jsonl",
    "synthetic-paper-marked-loss-scenario-v1.json", "synthetic-paper-flow-drawdown-transfers-v1.json"))
PINS = ("7701575ae213620f91caf92b5cc2f3b1500cc9e8777fed4fb8901aefc637ace6",
        "16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2",
        "80ef7ff7eeb6dee4deba122e1bad139c7585bc7ab2b82f038e98eb4ec9c0ab1c",
        "6991ca9a4b67d58565447900bacb5b2660eac3e3d74e77d6f292151c6cf80d1c")
BASE_LEDGER = "9a5b7293e5021c75482492bff80d46f1a9ca42e824d7db12659e2d5a9b820eb3"
BASE_RECEIPT = "4ca116ac9e28b37b14327b3d0878cb281660b4facb67d092c848d1b4bf2a8387"
REFUSAL = b"Synthetic drawdown diagnostic refused: invalid or unavailable fixture evidence.\n"
PLAN, RAW_QUOTES, SCENARIO, FLOWS = [x.read_bytes() for x in FILES]
ACTIONS = json.loads(SCENARIO)["actions"]


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(value):
    return json.dumps(value, separators=(",", ":")).encode() + b"\n"


def read(raw):
    return json.loads(raw, parse_float=Fraction)


def invoke(dll, *args, tz="UTC"):
    return subprocess.run(["dotnet", dll, *args], capture_output=True, timeout=10, check=False,
                          env=os.environ | {"TZ": tz})


def passed(run):
    assert (run.returncode, run.stderr) == (0, b""), run
    return run.stdout


def cli(paths, pins, **kwargs):
    return invoke(APP, "rehearse", *(str(a) for pair in zip(paths, pins, strict=True) for a in pair), **kwargs)


def refused(paths, pins):
    run = cli(paths, pins)
    assert (run.returncode, run.stdout, run.stderr) == (1, b"", REFUSAL), run


def anchor_receipt(row):
    at = row["receivedAtUtc"]
    parsed = datetime.fromisoformat(at)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S.%f") + "0Z"


def flow(line, id_, kind, amount, rows):
    row = rows[line - 1]
    return dict(id=id_,kind=kind,amount=amount,physicalLine=line,sequence=row["sequence"],receivedAtUtc=anchor_receipt(row))


def material(work, name, *, quotes=RAW_QUOTES, actions=ACTIONS, flows=None, fc=None, pc=None, flow_raw=None):
    dir_ = work/name
    dir_.mkdir(mode=0o700)
    sd = wire(json.loads(SCENARIO) | {"actions": actions, "quoteSha256": sha(quotes)})
    fd = wire(json.loads(FLOWS) | {"flows": [] if flows is None else flows, "quoteSha256": sha(quotes)} | (fc or {}))
    if flow_raw is not None:
        fd = flow_raw(fd)
    pd = wire(json.loads(PLAN) | {"quoteSha256": sha(quotes), "scenarioSha256": sha(sd), "flowsSha256": sha(fd)} | (pc or {}))
    files = tuple(dir_/x.name for x in FILES)
    raw = (pd,quotes,sd,fd)
    for path, data in zip(files,raw,strict=True):
        path.write_bytes(data)
    return files, tuple(map(sha,raw))


def point(line, phase, index=None):
    return dict(physicalLine=line, phase=phase, nativeActionIndex=index)


def check_oracle(paths, pins, ordinary):
    raw = passed(cli(paths, pins))
    result = read(raw)
    expected_pins = dict(zip(("planSha256","quoteSha256","scenarioSha256","flowsSha256"),pins,strict=True))
    assert result["inputPins"] == expected_pins
    assert result["modeledFillFees"] == "0" and result["monetaryUnit"] == "syntheticFixtureUnit"
    assert not any(result[k] for k in ("continuousCoverageClaimed","capitalPolicyApplied","tradingAuthority"))
    assert str(paths[1]).encode() not in raw
    ordinary_ledger = passed(invoke(ordinary,"paper",paths[1],"--scenario",paths[2],"--max-quote-age-ms","250"))
    ordinary_receipt = passed(invoke(ordinary,"recorded-quote-receipt",paths[1],"--max-quote-age-ms","250"))
    if pins[1:3] == PINS[1:3]:
        assert (sha(ordinary_ledger),sha(ordinary_receipt)) == (BASE_LEDGER,BASE_RECEIPT)
    assert result["native"]["ledgerSha256"] == sha(ordinary_ledger)
    native_records = list(map(read, ordinary_ledger.splitlines()))
    assert result["native"]["completed"] and native_records[-1]["kind"] == "complete"
    assert result["native"]["actualFills"] == native_records[-1]["fillCount"]
    assert result["native"]["consumedActions"] == native_records[-1]["actionCount"]
    physical = read(ordinary_receipt)["rows"]
    raw_quotes = [read(row) for row in paths[1].read_bytes().splitlines()]
    assert len(physical) == len(raw_quotes) == result["native"]["physicalQuoteCount"]

    initial = Fraction(read(paths[0].read_bytes())["openingFixtureCash"])
    schedule = {x["physicalLine"]:x for x in read(paths[3].read_bytes())["flows"]}
    cash = transfer = Fraction(0)
    held = 0
    working = None
    peak, peak_anchor = initial, point(0,"openingFlatBeforeQuotes")
    worst, worst_peak, worst_trough = 0, peak_anchor, peak_anchor
    missing = 0
    cuts = iter(result["openingAndMarkedCuts"])
    native_actions = iter(native_records)
    current = next(native_actions)
    expected_transfers = []

    def number(n):
        return None if n is None else Fraction(n)

    def book():
        return dict(heldUnits=held,contingentBuyUnits=working["outstanding"] if working and working["side"]=="buy" else 0,
                    working=working)

    def check_mark(at, q=None, fill=None, flow_id=None):
        nonlocal peak, peak_anchor, worst, worst_peak, worst_trough, missing
        p = next(cuts)
        assert p["anchor"] == at
        assert p["book"] == book()
        bid = q["bid"] if q else None
        assert p["markStatus"] == ("knownFlatCash" if held==0 else "unknownHeldWithoutCurrentReadyBid" if bid is None
                                    else "markedAtCurrentNativeReadyBid")
        if q is not None:
            expected_quote = raw_quotes[q["line"]-1]
            assert p["quote"]["sequence"] == q["sequence"] == expected_quote["sequence"] and p["quote"]["result"] == q["result"]
            assert datetime.fromisoformat(p["quote"]["receivedAtUtc"]) == datetime.fromisoformat(q["receivedAtUtc"])
            assert datetime.fromisoformat(p["quote"]["sourceAtUtc"]) == datetime.fromisoformat(expected_quote["eventAtUtc"])
            assert number(p["quote"]["currentReadyBid"]) == number(bid)
        else:
            assert p["quote"] is None
        assert p["fill"] is None if fill is None else (p["fill"] | {"price":number(p["fill"]["price"])}) == fill
        assert p["transferIdAppliedAtCut"] == flow_id
        assert number(p["bookedGrossFillCash"]) == cash and number(p["netExternalFixtureTransfers"]) == transfer
        expected = initial + cash if held == 0 else None if bid is None else initial + cash + held * Fraction(bid)
        assert number(p["flowNeutralLevel"]) == expected
        assert number(p["rawFixtureLevel"]) == (None if expected is None else expected + transfer)
        if expected is None:
            missing += 1
            assert p["dropFromObservedHighWater"] is None
        else:
            if expected > peak:
                peak, peak_anchor = expected, at
            drop = peak - expected
            if drop > worst:
                worst, worst_peak, worst_trough = drop, peak_anchor, at
            assert number(p["dropFromObservedHighWater"]) == drop
        assert (number(p["observedHighWater"]),p["observedHighWaterAt"]) == (peak,peak_anchor)

    check_mark(point(0,"openingFlatBeforeQuotes"))
    for line,q in enumerate(physical,1):
        assert line == q["line"]
        f = schedule.get(line)
        if f:
            signed = Fraction(f["amount"]) * (1 if f["kind"] == "contribution" else -1)
            transfer += signed
            expected_transfers.append((line,f["id"],f["kind"],signed))
        check_mark(point(line,"beforeNativeActions"),q,flow_id=f["id"] if f else None)
        while current.get("line") == line:
            fill = current["fill"]
            if current["outcome"] == "accepted":
                order = current["order"]
                working = order if order["outstanding"] else None
            if fill is not None:
                delta = fill["units"] * (1 if fill["side"]=="buy" else -1)
                cash -= Fraction(fill["price"]) * delta
                held += delta
                check_mark(point(line,"afterNativeFill",current["index"]),q,fill=fill)
            assert current["position"] == held
            current = next(native_actions)
    assert current == native_records[-1] and current["position"] == held
    assert next(native_actions,None) is None and next(cuts,None) is None
    assert result["native"]["endingBook"] == book()
    assert [(f["physicalLine"],f["id"],f["kind"],number(f["signedAmount"])) for f in result["fixtureTransfers"]] == expected_transfers
    assert result["allDeclaredCutsKnown"] == (missing == 0) and result["unknownHeldCuts"] == missing
    maximum = result["observedMaximumDrop"]
    assert (number(maximum["amount"]), maximum["peak"], maximum["trough"]) == (worst,worst_peak,worst_trough)
    assert result["maximumDropAtCompleteDeclaredCuts"] == (maximum if missing == 0 else None)
    last = result["openingAndMarkedCuts"][-1]
    assert (result["currentMarkedCut"],result["currentFlowNeutralLevel"],result["currentDropFromObservedHighWater"]) == (
        last["anchor"],last["flowNeutralLevel"],last["dropFromObservedHighWater"])
    return raw, result, native_records


def build_spy(work):
    path = work/"observer"
    path.mkdir(mode=0o700)
    for name in (APP.name, REPLAY.name, "Egm.Snapshot.dll"):
        shutil.copyfile(APP.parent/name,path/name)
    (path/"NuGet.Config").write_text("<configuration><packageSources><clear/></packageSources>"
                                    "<auditSources><clear/></auditSources></configuration>")
    (path/"Spy.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework>'
        '<ImplicitUsings>enable</ImplicitUsings></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.PaperFlowDrawdownEvidence"><HintPath>Egm.PaperFlowDrawdownEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>')
    (path/"Program.cs").write_text("""
using System.Reflection;
var method = Assembly.Load("Egm.PaperFlowDrawdownEvidence").GetType("Egm.PaperFlowDrawdownEvidence.FlowDrawdown")!
    .GetMethod("WriteCaptured", BindingFlags.Static | BindingFlags.NonPublic)!;
var bytes = args[..4].Select(File.ReadAllBytes).ToArray();
try {
    method.Invoke(null, new object[] { bytes[0], bytes[1], bytes[2], bytes[3], args[4..],
        Console.OpenStandardOutput(), (Action<string,long>)((stage, row) => Console.Error.WriteLine(stage + ":" + row)) });
    return 0;
} catch (TargetInvocationException) {
    Console.Error.WriteLine("preflightRefused");
    return 1;
}
""")
    result = subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config",
        "-p:NuGetAudit=false","-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],
        cwd=path, capture_output=True, timeout=40, check=False)
    assert result.returncode == 0, result
    release = path/"bin/Release/net10.0"
    for name in (REPLAY.name,"Egm.Snapshot.dll"):
        shutil.copyfile(path/name,release/name)
    return release/"Spy.dll"


def main(work):
    assert tuple(sha(f.read_bytes()) for f in FILES) == PINS
    assert APP.parent != REPLAY.parent
    for name in (REPLAY.name,"Egm.Snapshot.dll"):
        assert (APP.parent/name).read_bytes() == (REPLAY.parent/name).read_bytes()
    assert REPLAY.stat().st_size <= 2_097_152
    legacy = work/"separate native"
    legacy.mkdir(mode=0o700)
    for name in (REPLAY.name,"Egm.Replay.deps.json","Egm.Replay.runtimeconfig.json","Egm.Snapshot.dll"):
        shutil.copyfile(REPLAY.parent/name,legacy/name)
    ordinary = legacy/REPLAY.name

    canonical, base, actions = check_oracle(FILES,PINS,ordinary)
    assert canonical == passed(cli(FILES,PINS,tz="Pacific/Honolulu"))
    assert actions[6]["outcome"] == "accepted" and actions[6]["id"] == "under-cap-retry"
    assert actions[6]["order"]["outstanding"] == 2 and actions[6]["fill"] is None
    assert base["observedMaximumDrop"] == dict(amount="48",peak=point(7,"beforeNativeActions"),trough=point(11,"beforeNativeActions"))
    assert (base["currentFlowNeutralLevel"],base["currentDropFromObservedHighWater"],base["unknownHeldCuts"]) == ("9966","48",2)
    cut = {(p["anchor"]["physicalLine"],p["anchor"]["phase"]):p for p in base["openingAndMarkedCuts"]}
    assert [(cut[line,"beforeNativeActions"]["rawFixtureLevel"],cut[line,"beforeNativeActions"]["flowNeutralLevel"])
            for line in (3,4,5,7,8,10,11)] == [("9979","9979"),("9979","9979"),(None,None),("11014","10014"),
                                                               ("9986","9986"),(None,None),("9966","9966")]
    assert cut[4,"afterNativeFill"]["flowNeutralLevel"] == "9978"
    qrows = [read(x) for x in RAW_QUOTES.splitlines()]

    def without_flow(report):
        return (report["native"], report["observedMaximumDrop"], report["allDeclaredCutsKnown"],
                [{k:v for k,v in x.items() if k not in ("rawFixtureLevel","transferIdAppliedAtCut","netExternalFixtureTransfers")}
                 for x in report["openingAndMarkedCuts"]])

    for name, variant in (
        ("known zero schedule",[]),
        ("different sizes", [flow(7,"large","contribution","3000",qrows),flow(8,"small","withdrawal","0.0000000000000000000000000001",qrows)]),
        ("reversed cash movement", [flow(7,"before","withdrawal","1000",qrows),flow(8,"after","contribution","1000",qrows)]),
        ("both at stale quotes", [flow(5,"first","withdrawal","1234567890123456789012345678901234567890",qrows),
                                  flow(10,"second","contribution","9000000000000000000000000000000000000000.01",qrows)])):
        _, result, _ = check_oracle(*material(work,name,flows=variant),ordinary)
        assert without_flow(result) == without_flow(base)
        if name in ("different sizes","both at stale quotes"):
            assert result["openingAndMarkedCuts"][-1]["rawFixtureLevel"] != "9966"

    smaller = b"".join(RAW_QUOTES.splitlines(keepends=True)[:5])
    _, open_result, _ = check_oracle(*material(work,"held at stale EOF",quotes=smaller,actions=ACTIONS[:4]),ordinary)
    assert open_result["currentFlowNeutralLevel"] is None and open_result["currentDropFromObservedHighWater"] is None
    assert (open_result["observedMaximumDrop"]["amount"],open_result["native"]["endingBook"]["heldUnits"]) == ("22",4)

    _, known, _ = check_oracle(*material(work,"all declared cuts known with a real drop",
        quotes=b"".join(RAW_QUOTES.splitlines(keepends=True)[:4]), actions=ACTIONS[:3]),ordinary)
    assert known["allDeclaredCutsKnown"] and known["maximumDropAtCompleteDeclaredCuts"]["amount"] == "22"

    # An altered repeat sets the native conflict latch. An ordinary update
    # cannot become the mark while a snapshot is required.
    conflicts = qrows[:2] + [qrows[1] | {"ask":102}, qrows[2], qrows[3] | {"kind":"snapshot"}]
    _, recovery, _ = check_oracle(*material(work,"conflict then native snapshot recovery",
        quotes=b"".join(wire(q) for q in conflicts),actions=ACTIONS[:2]),ordinary)
    ck = [p for p in recovery["openingAndMarkedCuts"] if p["anchor"]["phase"]=="beforeNativeActions"]
    assert [p["quote"]["result"] for p in ck] == ["ready","ready","sequenceConflict","snapshotRequired","ready"]
    assert [p["flowNeutralLevel"] for p in ck[2:]] == [None,None,"9979"]

    # One receipt-time bucket contains multiple *physical* rows. A native duplicate and
    # lower sequence with working leaves must not be redrawn at their last-good bid.
    rows = qrows[:2] + [qrows[1].copy(), qrows[0] | {"receivedAtUtc":qrows[1]["receivedAtUtc"]},
                        qrows[2] | {"eventAtUtc":qrows[1]["eventAtUtc"],"receivedAtUtc":qrows[1]["receivedAtUtc"]}]
    tape = b"".join(wire(row) for row in rows)
    pair = [flow(3,"a","contribution","1",rows),flow(4,"b","withdrawal","2",rows)]
    _, tied, _ = check_oracle(*material(work,"ties duplicates lower sequence",quotes=tape,
                                         actions=ACTIONS[:2] + [ACTIONS[1]],flows=pair),ordinary)
    cuts = [p for p in tied["openingAndMarkedCuts"] if p["anchor"]["phase"]=="beforeNativeActions"]
    assert [p["quote"]["result"] for p in cuts] == ["ready","ready","duplicate","outOfOrder","ready"]
    assert [p["netExternalFixtureTransfers"] for p in cuts] == ["0","0","1","-1","-1"]
    assert [p["flowNeutralLevel"] for p in cuts][2:4] == [None,None] and tied["native"]["actualFills"] == 1

    _, double, _ = check_oracle(*material(work,"two actual fills on one row",quotes=tape,
        actions=ACTIONS[:2] + [ACTIONS[2] | {"line":2}]),ordinary)
    same_cut = [p for p in double["openingAndMarkedCuts"] if p["anchor"]["physicalLine"] == 2]
    assert [p["anchor"]["nativeActionIndex"] for p in same_cut] == [None,2,3]
    assert [p["book"]["heldUnits"] for p in same_cut] == [0,3,4]

    tail = qrows[-1] | {"sequence":12,"eventAtUtc":"2026-01-05T14:30:11.950Z",
                        "receivedAtUtc":"2026-01-05T14:30:12.000Z","marketStatus":"halted"}
    end_quotes = RAW_QUOTES + wire(tail)
    _, future, _ = check_oracle(*material(work,"future only changes",quotes=end_quotes,
        flows=json.loads(FLOWS)["flows"] + [flow(12,"tail","withdrawal","10",qrows+[tail])]),ordinary)
    assert future["openingAndMarkedCuts"][:-1] == base["openingAndMarkedCuts"]
    assert future["openingAndMarkedCuts"][-1]["markStatus"] == "knownFlatCash" and future["currentFlowNeutralLevel"] == "9966"
    _, flat, _ = check_oracle(*material(work,"always flat",quotes=end_quotes,actions=[]),ordinary)
    assert flat["allDeclaredCutsKnown"] and flat["unknownHeldCuts"] == 0
    assert flat["maximumDropAtCompleteDeclaredCuts"] == dict(amount="0",peak=point(0,"openingFlatBeforeQuotes"),
                                                            trough=point(0,"openingFlatBeforeQuotes"))

    first, second = json.loads(FLOWS)["flows"]
    bad = [
        material(work,"bad final row",quotes=RAW_QUOTES+b'{"not":"a quote"}\n'),
        material(work,"foreign final row",quotes=RAW_QUOTES+wire(tail|{"instrument":"WRONG"})),
        material(work,"bad final precision",quotes=RAW_QUOTES+wire(tail|{"eventAtUtc":"2026-01-05T14:30:11.950000001Z"})),
        material(work,"bad final date",quotes=RAW_QUOTES+wire(tail|{"receivedAtUtc":"2026-01-06T14:30:12Z"})),
        material(work,"conflicting final action",actions=ACTIONS+[ACTIONS[-1]|{"units":1}]),
        material(work,"past eof action",actions=ACTIONS+[ACTIONS[-1]|{"line":12,"id":"past"}]),
        material(work,"symbol absent",fc={"instrument":None}),
        material(work,"flow source wrong",fc={"source":"synthetic"}),
        material(work,"wrong flow quote digest",fc={"quoteSha256":"0"*64}),
        material(work,"wrong flow date",fc={"fixtureDateUtc":"2026-01-06"}),
        material(work,"null flow array",fc={"flows":None}),
        material(work,"null flow",flows=[first,None]),
        material(work,"missing flows field",flow_raw=lambda raw:raw.replace(b',"flows":[]',b'')),
        material(work,"duplicate flow key",flow_raw=lambda raw:raw.replace(b'"flows":[]',b'"flows":[],"flows":[]')),
        material(work,"duplicate transfer ID",flows=[first,second|{"id":first["id"]}]),
        material(work,"duplicate physical anchor",flows=[first,first|{"id":"another"}]),
        material(work,"decreasing anchor",flows=[second,first]),
        material(work,"contradictory final receipt",flows=[first,second|{"receivedAtUtc":"2026-01-05T14:30:08.0000001Z"}]),
        material(work,"contradictory final sequence",flows=[first,second|{"sequence":7}]),
        material(work,"past EOF transfer",flows=[first,second|{"physicalLine":12}]),
        material(work,"invalid transfer kind",flows=[first,second|{"kind":"payment"}]),
        material(work,"bad opening fixture cash",pc={"openingFixtureCash":"0"}),
        material(work,"bad bound scenario",pc={"scenarioSha256":"0"*64}),
    ]
    for i, corrupt in enumerate([None,True,"0","01","+1","-1","1e0","0.10","0."+"0"*28+"1","9"*41]):
        bad.append(material(work,f"invalid amount {i}",flows=[first,second|{"amount":corrupt}]))
    for paths,pins in bad:
        refused(paths,pins)

    refused(FILES,("0"*64,*PINS[1:]))
    refused(FILES,(PINS[0],PINS[1],PINS[3],PINS[2]))
    fifo = work/"fifo"
    os.mkfifo(fifo)
    symlink = work/"link"
    symlink.symlink_to(FILES[3])
    folder_alias = work/"parent link"
    folder_alias.symlink_to(FIX,target_is_directory=True)
    hardlink = work/"hardlinked"
    unlinked = work/"private flow copy"
    shutil.copyfile(FILES[3],unlinked)
    os.link(unlinked,hardlink)
    too_big = work/"too big"
    too_big.write_bytes(b" "*(65536+1))
    try:
        for path in (fifo,symlink,folder_alias/FILES[3].name,hardlink,work,too_big):
            refused((*FILES[:3],path),(*PINS[:3],sha(too_big.read_bytes()) if path==too_big else PINS[3]))
    finally:
        hardlink.unlink()

    spy = build_spy(work)
    observed = invoke(spy,*FILES,*PINS)
    trace = observed.stderr.decode().splitlines()
    assert (observed.returncode,observed.stdout) == (0,canonical)
    assert trace[0:3] == ["nativeQuote:1","nativeAction:1","nativeQuote:2"] and trace[-1] == "nativeComplete:11"
    assert len(trace) == 25
    for paths,pins in bad:
        run = invoke(spy,*paths,*pins)
        assert (run.returncode,run.stdout,run.stderr) == (1,b"",b"preflightRefused\n"),run

    REPORT.write_bytes(canonical)
    print("PASS: genuine native fills, ordered bid marks, contribution-neutral drawdown, exact gaps and refusal")


with tempfile.TemporaryDirectory(prefix="native-flow-drawdown-") as directory:
    main(Path(directory))
