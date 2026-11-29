#!/usr/bin/env python3
"""Exercise native Drain on quote and fill cuts; independently check gross cash and current marks."""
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

LOSS, REPLAY = (Path(p).resolve() for p in sys.argv[1:3])
REPORT = Path(sys.argv[3])
ROOT = Path(__file__).resolve().parents[1]
NAMES = ("plan-v1.json", "quotes-v1.jsonl", "scenario-v1.json")
FILES = tuple(ROOT / f"fixtures/synthetic-paper-marked-loss-{n}" for n in NAMES)
PINS = ("27a10ba3563dce63b45e60430a545d45c018716109b8420e10bce86ab1c0ceae",
        "16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2",
        "80ef7ff7eeb6dee4deba122e1bad139c7585bc7ab2b82f038e98eb4ec9c0ab1c")
GOLDEN = "8e3bbb6402247d7993531b0ff0dbb381839a25e3413da2dbe4de1e61609bcfe9"
REFUSED = b"Synthetic marked-loss rehearsal refused: invalid or unavailable fixture evidence.\n"
PLAN, QUOTES, SCENARIO = (p.read_bytes() for p in FILES)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wire(obj):
    return json.dumps(obj, separators=(",", ":")).encode() + b"\n"


def tape(rows):
    return b"".join(map(wire, rows))


def invoke(dll, *args, tz="UTC"):
    return subprocess.run(["dotnet", dll, *args], check=False, capture_output=True, timeout=8,
                          env=os.environ | {"TZ": tz})


def passed(run):
    assert (run.returncode, run.stderr) == (0, b""), run
    return run.stdout


def refused(run):
    assert (run.returncode, run.stdout, run.stderr) == (1, b"", REFUSED), run


def cli(paths, pins, *, tz="UTC"):
    return invoke(LOSS, "rehearse", *(str(x) for pair in zip(paths, pins, strict=True) for x in pair), tz=tz)


def material(work, name, *, q=QUOTES, acts=None, plan_changes=None, plan_raw=None):
    dst = work / name
    dst.mkdir(mode=0o700)
    scenario = json.loads(SCENARIO)
    if acts is not None:
        scenario["actions"] = acts
    scenario["quoteSha256"] = sha(q)
    scenario_bytes = wire(scenario)
    plan = json.loads(PLAN)
    plan.update(quoteSha256=sha(q), scenarioSha256=sha(scenario_bytes))
    plan.update(plan_changes or {})
    pb = wire(plan) if plan_raw is None else plan_raw(wire(plan))
    data = (pb, q, scenario_bytes)
    paths = tuple(dst/n for n in NAMES)
    for p, b in zip(paths, data, strict=True):
        p.write_bytes(b)
    return paths, tuple(map(sha, data))


def model_details(report):
    """Use exact independent rational arithmetic over one declared physical-cut order."""
    qrows = {q["cut"]["quote"]["line"]: q for q in report["quotes"]}
    acts_by_line = {line: [] for line in qrows}
    for a in report["actions"]:
        acts_by_line[a["quoteLine"]].append(a)
    assert list(qrows) == list(range(1, len(qrows) + 1))
    cash, held, count = Fraction(0), 0, 0
    all_marks = []
    for line, q in qrows.items():
        assert q["cut"]["afterActions"] == count
        bid = q["cut"]["quote"]["currentExecutableBid"]
        assert (q["cut"]["quote"]["result"] == "ready") == (bid is not None)
        all_marks.append((q, cash, held, bid))
        for a in acts_by_line[line]:
            count += 1
            assert a["index"] == count
            fill = a["fill"]
            assert (a["afterFill"] is not None) == (fill is not None)
            if fill is not None:
                assert a["type"] == "fill" and a["outcome"] == "accepted" and bid is not None
                delta = fill["units"] if fill["side"] == "buy" else -fill["units"]
                held += delta
                cash -= Fraction(fill["price"]) * delta
                assert a["afterFill"]["cut"]["afterActions"] == count
                assert a["afterFill"]["cut"]["quote"] == q["cut"]["quote"]
                all_marks.append((a["afterFill"], cash, held, bid))
            assert a["immediatelyAfterNativeAction"]["heldUnits"] == held

    first, previous = None, "open"
    threshold = Fraction(report["lossStop"])
    for observed, saved_cash, saved_held, current_bid in all_marks:
        totals = saved_cash if not saved_held else None if current_bid is None else saved_cash + saved_held * Fraction(current_bid)
        for value in (observed["beforeStop"], observed["afterStop"]):
            assert Fraction(value["bookedGrossCash"]) == saved_cash
            marked = value["markedGrossTradingResult"]
            assert (None if marked is None else Fraction(marked)) == totals
            book = value["position"]
            assert book["heldUnits"] == saved_held
            working = book["working"]
            assert book["contingentBuyUnits"] == (working["outstanding"] if working and working["side"] == "buy" else 0)
        assert observed["beforeStop"]["position"]["entryControl"] == previous
        if first is None and totals is not None and totals <= -threshold:
            first = observed["cut"]
            previous = "draining"
        assert observed["afterStop"]["position"]["entryControl"] == previous
    assert (report["firstStop"]["cut"] if report["firstStop"] else None) == first
    assert report["actualNativeDrainCalls"] == int(first is not None)
    assert report["terminal"]["value"]["position"]["entryControl"] == previous


def loss(paths, pins):
    result = json.loads(passed(cli(paths, pins)))
    assert result["pins"] == dict(zip(("planSha256", "quoteSha256", "scenarioSha256"), pins))
    assert result["syntheticOnly"]
    assert not any(result[k] for k in ("accountLossVerified", "maximumLossGuaranteed", "tradingAuthority"))
    model_details(result)
    return result


def quote(i, bid, ask, *, seq=None, at=None, receive=None, status="open"):
    return dict(schemaVersion=1, source="synthetic", instrument="DEMO", sequence=seq or i,
                kind="snapshot" if i == 1 else "update",
                eventAtUtc=at or f"2026-01-05T14:30:{i - 1:02}.950Z",
                receivedAtUtc=receive or f"2026-01-05T14:30:{i:02}.000Z",
                bid=bid, ask=ask, marketStatus=status)


def action(line, type_, id_, order, units, side=None):
    a = dict(line=line, type=type_, id=id_, orderId=order, units=units)
    if side is not None:
        a["side"] = side
    return a


def build_spy(work):
    directory = work/"native drain seam"
    directory.mkdir(mode=0o700)
    tested = directory/"tested"
    tested.mkdir(mode=0o700)
    for name in (LOSS.name, REPLAY.name, "Egm.Snapshot.dll"):
        shutil.copyfile(LOSS.parent/name, tested/name)
    (directory/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
                                         "<auditSources><clear /></auditSources></configuration>\n")
    (directory/"Spy.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.PaperLossStopEvidence"><HintPath>tested/Egm.PaperLossStopEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>\n')
    (directory/"Program.cs").write_text("""
using System;
using System.IO;
using System.Reflection;
var type = Assembly.Load("Egm.PaperLossStopEvidence").GetType("Egm.PaperLossStopEvidence.LossStopRehearsal")!;
var method = type.GetMethod("WriteCaptured", BindingFlags.Static | BindingFlags.NonPublic)!;
var bytes = new[] { File.ReadAllBytes(args[0]), File.ReadAllBytes(args[1]), File.ReadAllBytes(args[2]) };
var pins = new[] { args[3], args[4], args[5] };
try
{
    method.Invoke(null, new object[] {bytes[0], bytes[1], bytes[2], pins, Console.OpenStandardOutput(),
        (Action)(() => Console.Error.WriteLine("nativeDrainEntry"))});
    return 0;
}
catch (TargetInvocationException)
{
    Console.Error.WriteLine("preflightRefused");
    return 1;
}
""")
    result = subprocess.run(["dotnet", "build", "-c", "Release", "--configfile", "NuGet.Config",
                             "-p:NuGetAudit=false", "-p:UseSharedCompilation=false", "-m:1", "-nr:false", "--warnaserror"],
                            cwd=directory, capture_output=True, check=False, timeout=40)
    assert result.returncode == 0, result
    release = directory/"bin/Release/net10.0"
    for name in (REPLAY.name, "Egm.Snapshot.dll"):
        shutil.copyfile(tested/name, release/name)
    return release/"Spy.dll"


def main(work):
    assert tuple(map(sha, (PLAN, QUOTES, SCENARIO))) == PINS
    assert LOSS.parent != REPLAY.parent
    for name in (REPLAY.name, "Egm.Snapshot.dll"):
        assert (LOSS.parent/name).read_bytes() == (REPLAY.parent/name).read_bytes()
    assert REPLAY.stat().st_size < 2_097_152
    assert sha(REPLAY.with_suffix(".deps.json").read_bytes()) == "b0c3a611438db407ac11fd2bd2a9a539278943ec1065fb1748ec6b07e52f7bf8"
    assert sha(REPLAY.with_suffix(".runtimeconfig.json").read_bytes()) == "9950d4583cfc9a106857c0d5b8a75b53e8774852b57b80bc3823a74d44a4d87f"
    assert not any("LossStop" in p.name for p in REPLAY.parent.iterdir())
    canonical = passed(cli(FILES, PINS))
    assert sha(canonical) == GOLDEN and passed(cli(FILES, PINS, tz="America/New_York")) == canonical
    report = loss(FILES, PINS)
    stop = report["firstStop"]
    assert (stop["cut"]["afterActions"], stop["cut"]["phase"], stop["cut"]["quote"]["line"]) == (2, "beforeActionsAtQuote", 3)
    assert stop["cancellationDisposition"] == "buyCancelRequested"
    assert stop["before"]["bookedGrossCash"] == "-303" and stop["before"]["markedGrossTradingResult"] == "-21"
    before, after = stop["before"]["position"], stop["after"]["position"]
    assert (before["heldUnits"], before["contingentBuyUnits"], before["working"]["cancelPending"]) == (3, 2, False)
    assert after == before | {"entryControl": "draining", "working": before["working"] | {"cancelPending": True}}
    assert [q["beforeStop"]["markedGrossTradingResult"] for q in report["quotes"]] == (
        ["0", "0", "-21", "-21", None, "2", "14", "-14", "-30", None, "-34"])
    a = {a["id"]: a for a in report["actions"]}
    assert a["first-fill"]["afterFill"]["beforeStop"]["markedGrossTradingResult"] == "-3"
    in_flight = a["inflight-fill"]
    assert in_flight["afterFill"]["afterStop"]["markedGrossTradingResult"] == "-22"
    state = in_flight["immediatelyAfterNativeAction"]
    assert state["heldUnits"] == 4 and state["working"]["cancelPending"] and state["working"]["outstanding"] == 1
    assert a["stale-fill"]["fill"] is None and a["stale-fill"]["reason"] == "quoteNotReady"
    assert a["request-old"]["reason"] == "alreadyPending"
    assert a["confirm-old"]["outcome"] == "accepted" and a["confirm-old"]["immediatelyAfterNativeAction"]["working"] is None
    assert a["under-cap-retry"]["reason"] == "entriesDraining" and a["under-cap-retry"]["unitCap"] is None
    assert a["reduce-intent"]["outcome"] == "accepted"
    assert [a[id_]["fill"]["price"] for id_ in ("reduce-partial", "reduce-final")] == ["92", "90"]
    assert a["reduce-stale"]["reason"] == "quoteNotReady" and a["reduce-stale"]["fill"] is None
    assert report["terminal"]["value"] == {
        "bookedGrossCash":"-34", "markedGrossTradingResult":"-34",
        "position":{"entryControl":"draining", "heldUnits":0, "contingentBuyUnits":0, "working":None}}

    # Independent native ordinary process, without LossStop executable or reference.
    legacy = work/"separate replay"
    legacy.mkdir(mode=0o700)
    for name in ("Egm.Replay.dll", "Egm.Replay.deps.json", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll"):
        shutil.copyfile(REPLAY.parent/name, legacy/name)
    ordinary = legacy/REPLAY.name
    policy = work/"legacy policy.json"
    policy.write_bytes(wire(dict(schemaVersion=1, quoteSha256=PINS[1], scenarioSha256=PINS[2], maxPotentialUnits=8)))
    assert sha(policy.read_bytes()) == "4eab64651e0dbaf938777a665b3a9c6d0a6f6f6c6ccd3f0abae837dd5c651a72"
    native = passed(invoke(ordinary, "risk-rehearsal", FILES[1], "--scenario", FILES[2],
                           "--policy", policy, "--max-quote-age-ms", "250"))
    assert sha(native) == "9cb1191e0d3b337af03d1f99dfe30f16a9bb75e8b3d563e197ccff441ede8537"
    rows = list(map(json.loads, native.splitlines()))
    cut = next(r for r in rows if r.get("id") == "under-cap-retry")
    assert cut["outcome"] == "accepted" and (cut["heldUnits"], cut["potentialUnits"]) == (4, 6)
    ledger = passed(invoke(ordinary, "paper", FILES[1], "--scenario", FILES[2], "--max-quote-age-ms", "250"))
    assert sha(ledger) == "9a5b7293e5021c75482492bff80d46f1a9ca42e824d7db12659e2d5a9b820eb3"

    later = loss(*material(work, "one tick over", plan_changes={"lossStop":"21.0000001"}))
    assert [(later["firstStop"]["cut"][k]) for k in ("phase", "afterActions")] == ["afterNativeFill", 3]
    assert later["firstStop"]["cut"]["quote"]["line"] == 4
    assert later["quotes"][2]["afterStop"]["position"]["entryControl"] == "open"
    assert later["actions"][2]["immediatelyAfterNativeAction"]["working"]["cancelPending"] is False
    assert later["actions"][2]["afterFill"]["afterStop"]["position"]["working"]["outstanding"] == 1
    no_cross = loss(*material(work, "threshold not crossed", plan_changes={"lossStop":"34.00000000000000000000000001"}))
    assert no_cross["firstStop"] is None and no_cross["actions"][6]["outcome"] == "accepted"

    inline = [action(1,"submit","initial","B",1,"buy"), action(2,"fill","entry","B",1),
              action(2,"fill","entry","B",1), action(2,"submit","second","X",1,"buy")]
    qrows = [quote(1,100,101), quote(2,80,100)]
    same = loss(*material(work, "same physical quote", q=tape(qrows), acts=inline, plan_changes={"lossStop":"20"}))
    assert same["firstStop"]["cut"]["phase"] == "afterNativeFill"
    assert same["firstStop"]["cut"]["afterActions"] == 2 and same["firstStop"]["cancellationDisposition"] == "noWorkingOrder"
    assert same["quotes"][1]["afterStop"]["position"]["entryControl"] == "open"
    assert same["actions"][2]["outcome"] == "duplicate" and same["actions"][2]["afterFill"] is None
    assert same["actions"][3]["reason"] == "entriesDraining"
    same_comparator = loss(*material(work, "same quote comparator", q=tape(qrows), acts=inline,
                                     plan_changes={"lossStop":"20.00000000000000000000000001"}))
    assert same_comparator["firstStop"] is None and same_comparator["actions"][3]["outcome"] == "accepted"

    pending = json.loads(SCENARIO)["actions"]
    pending.insert(2, dict(line=2,type="requestCancel",id="earlier-cancel",orderId="B"))
    already_pending = loss(*material(work,"already pending",acts=pending))
    assert already_pending["firstStop"]["cancellationDisposition"] == "buyCancelAlreadyPending"
    assert already_pending["firstStop"]["before"]["position"]["working"]["cancelPending"]
    assert already_pending["actions"][6]["immediatelyAfterNativeAction"]["working"] is None

    qrows = [quote(1,100,101), quote(2,100,101)]
    qrows += [dict(qrows[1]), qrows[0] | {"receivedAtUtc":qrows[1]["receivedAtUtc"]},
              quote(5,90,91,seq=3,at=qrows[1]["eventAtUtc"],receive=qrows[1]["receivedAtUtc"]),
              quote(6,85,86,seq=4), quote(7,85,86,seq=5,status="halted")]
    exit_acts = [action(1,"submit","seed","B",2,"buy"), action(2,"fill","seed-fill","B",2),
                 action(2,"submit","reduce","S",2,"sell"), action(6,"fill","close","S",2)]
    tie_case = loss(*material(work, "one receipt bucket with sell working", q=tape(qrows), acts=exit_acts,
                              plan_changes={"lossStop":"22"}))
    assert [o["cut"]["quote"]["result"] for o in tie_case["quotes"][1:5]] == ["ready","duplicate","outOfOrder","ready"]
    assert len({o["cut"]["quote"]["receiptAtUtc"] for o in tie_case["quotes"][1:5]}) == 1
    assert [o["beforeStop"]["markedGrossTradingResult"] for o in tie_case["quotes"][2:5]] == [None,None,"-22"]
    assert tie_case["firstStop"]["cut"]["quote"]["line"] == 5
    assert tie_case["firstStop"]["cancellationDisposition"] == "workingSellUntouched"
    assert tie_case["firstStop"]["after"]["position"]["working"] == tie_case["firstStop"]["before"]["position"]["working"]
    assert tie_case["terminal"]["lastQuote"]["currentExecutableBid"] is None
    assert tie_case["terminal"]["value"]["markedGrossTradingResult"] == "-32"

    qrows = [quote(1,10**28,3*10**28), quote(2,3*10**28-1,3*10**28)]
    wide = loss(*material(work, "wide arithmetic", q=tape(qrows),
                           acts=[action(1,"submit","seed","B",3,"buy"), action(2,"fill","seed-fill","B",3)],
                           plan_changes={"lossStop":"3"}))
    assert wide["terminal"]["value"]["bookedGrossCash"] == str(-9*10**28)
    assert wide["firstStop"]["before"]["markedGrossTradingResult"] == "-3"

    no_actions = loss(*material(work, "no actions", acts=[]))
    assert not no_actions["actions"] and no_actions["terminal"]["value"]["markedGrossTradingResult"] == "0"
    open_held = loss(*material(work, "open stale terminal", q=b"\n".join(QUOTES.splitlines()[:5])+b"\n",
                                acts=json.loads(SCENARIO)["actions"][:4]))
    assert open_held["terminal"]["value"]["position"]["heldUnits"] == 4
    assert open_held["terminal"]["value"]["markedGrossTradingResult"] is None

    for i, value in enumerate(["0", "-1", "01", "21.0", "1e0", "0."+"0"*28+"1", True, None]):
        refused(cli(*material(work, f"bad threshold {i}", plan_changes={"lossStop":value})))
    refused(cli(*material(work, "duplicate plan key",
                           plan_raw=lambda raw: raw.replace(b'"lossStop":"21"',b'"lossStop":"21","lossStop":"21"'))))
    refused(cli(*material(work, "unsupported plan key", plan_changes={"extra":0})))
    refused(cli(*material(work, "misbound plan", plan_changes={"scenarioSha256":"0"*64})))
    refused(cli(FILES, ("0"*64,PINS[1],PINS[2])))
    refused(cli(FILES, (PINS[0],PINS[2],PINS[1])))
    paths = list(FILES)
    fifo = work/"pipe"
    os.mkfifo(fifo)
    paths[1] = fifo
    refused(cli(paths,PINS))
    link = work/"quote symlink"
    link.symlink_to(FILES[1])
    paths[1] = link
    refused(cli(paths,PINS))
    refuses = [
        material(work,"invalid terminal quote",q=QUOTES+b'{not-json}\n'),
        material(work,"foreign terminal quote",q=QUOTES+wire(quote(12,90,91)|{"instrument":"FOREIGN"})),
        material(work,"foreign date terminal quote",
                 q=QUOTES+wire(quote(12,90,91)|{"receivedAtUtc":"2026-01-06T14:30:12Z"})),
        material(work,"late past EOF anchor",acts=json.loads(SCENARIO)["actions"]+[action(12,"fill","past","S",1)]),
        material(work,"contradictory final identity",
                 acts=json.loads(SCENARIO)["actions"]+[action(11,"fill","reduce-final","Y",1)]),
        material(work,"nonexact quote tail",
                 q=QUOTES+wire(quote(12,90,91)).replace(b'11.950Z',b'11.950000001Z')),
    ]
    for paths,pins in refuses:
        refused(cli(paths,pins))
    spy = build_spy(work)
    positive = invoke(spy,*FILES,*PINS)
    assert (positive.returncode, positive.stdout, positive.stderr) == (0,canonical,b"nativeDrainEntry\n"), positive
    for paths,pins in refuses:
        probed = invoke(spy,*paths,*pins)
        assert (probed.returncode,probed.stdout,probed.stderr) == (1,b"",b"preflightRefused\n"),probed
    REPORT.write_bytes(canonical)
    print("PASS: actual native loss-triggered Drain, same-row fill ordering, exact marked cash, pending leaves, and exits")


with tempfile.TemporaryDirectory(prefix="native-paper-marked-loss-") as temp:
    main(Path(temp))
