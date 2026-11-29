"""Exercise actual native slots, shared cap and exact independent lane ledgers."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

APP, REPLAY = (Path(path).resolve() for path in sys.argv[1:3])
REPORT = Path(sys.argv[3])
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PATHS = tuple(FIXTURES / ("synthetic-replacement-overlap-v1-" + name) for name in
              ("plan.json", "quotes.jsonl", "scenario.json", "roster.json"))
PINS = (
    "4d6cf28dc7bc20ba3806fa3e341324611491576f94a74a9c3d4ede9501a06a63",
    "a1068e0f0c9de14872ba45c32e0c82e79dcbf6047b826f3424d0732aa483da84",
    "eb8be5bcdc0bd1d647b08b9adfb2ef3d206882a62ca9f1c32399c2e1068688f4",
    "5611262095fddda184596f392a0643424b9a6dec49761496432e6c462edd2d98",
)
BASE_REPORT = "385599a1fd5ceb51d500ce7629a9aef947ee34480a05d81fca4982233e65034a"
REFUSAL = b"Synthetic native replacement overlap refused: invalid or unavailable fixture evidence.\n"
PLAN, QUOTES, SCENARIO, ROSTER = (p.read_bytes() for p in PATHS)
ACTIONS = json.loads(SCENARIO)["actions"]


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(value):
    return json.dumps(value, separators=(",", ":")).encode("ascii") + b"\n"


def call(dll, *args, tz="UTC"):
    return subprocess.run(["dotnet", str(dll), *map(str, args)], timeout=12, capture_output=True,
                          env=os.environ | {"TZ": tz})


def ok(result):
    assert (result.returncode, result.stderr) == (0, b""), result
    return result.stdout


def cli(paths, pins, **opts):
    return call(APP, "rehearse-replacement", *(x for pair in zip(paths, pins, strict=True) for x in pair), **opts)


def material(work, label, *, actions=ACTIONS, quotes=QUOTES, roster=None, plan=None, change=lambda a:a,
             roster_raw=lambda raw:raw):
    p = work / label
    p.mkdir(mode=0o700)
    roles = {"OLD": "original", "REPLACEMENT": "replacement"}
    scenario = wire(dict(schemaVersion=1, quoteSha256=sha(quotes), actions=actions))
    bindings = [dict(actionIndex=i, physicalLine=a["line"], id=a["id"], type=a["type"],
                     role=roles.get(a["orderId"], "replacement"), orderId=a["orderId"], ownerId="alpha",
                     side=a.get("side"), units=a.get("units")) for i,a in enumerate(actions, 1)]
    bound = roster_raw(wire(json.loads(ROSTER) | dict(quoteSha256=sha(quotes), scenarioSha256=sha(scenario),
                                                   bindings=change(bindings)) | (roster or {})))
    choice = wire(json.loads(PLAN) | dict(quoteSha256=sha(quotes), scenarioSha256=sha(scenario),
                                         rosterSha256=sha(bound)) | (plan or {}))
    paths = tuple(p / f.name for f in PATHS)
    buffers = (choice, quotes, scenario, bound)
    for f, data in zip(paths, buffers, strict=True):
        f.write_bytes(data)
    return paths, tuple(map(sha, buffers))


def patched(id_, **changes):
    return [a | changes if a["id"] == id_ else a for a in ACTIONS]


def anchors(quotes, line, **updates):
    rows = quotes.splitlines(keepends=True)
    rows[line - 1] = wire(json.loads(rows[line - 1]) | updates)
    return b"".join(rows)


def first(results, id_):
    return next(x for x in results if x["id"] == id_)


def at(book):
    return book["held"], book["grossWorkingBuyLeaves"], book["potential"]


def verify_against_actual_native(work, label, ordinary, paths, pins, *, absent=(False, True), skips=()):
    observed = ok(cli(paths, pins))
    report = json.loads(observed)
    scenario = json.loads(paths[2].read_bytes())
    assert report["inputPins"] == dict(zip(("planSha256", "quoteSha256", "scenarioSha256", "rosterSha256"), pins, strict=True))
    assert report["completeFixture"] and report["syntheticOnly"] and not any(report[k] for k in
        ("actualAccountVerified", "brokerEffect", "tradingAuthority"))
    assert str(work).encode() not in observed
    for arm_index, (arm, no_replacement) in enumerate(zip(report["arms"], absent, strict=True)):
        cap = json.loads(paths[0].read_bytes())["comparedCaps"][arm_index]
        assert arm["maxPotentialUnits"] == cap
        expected = {"original": [], "replacement": []}
        indexed = []
        first_position = {}
        for i, action in enumerate(scenario["actions"], 1):
            role = "original" if action["orderId"] == "OLD" else "replacement"
            prior = first_position.get(action["id"])
            enter = prior is None and action["id"] not in skips and not (role == "replacement" and no_replacement)
            if enter:
                expected[role].append(action)
            indexed.append((i, action, role, len(expected[role]) if enter else None, prior))
            first_position.setdefault(action["id"], i)
        lanes = {}
        for role, dispatch in expected.items():
            derived = work / f"{label}-{cap}-{role}.json"
            derived.write_bytes(wire(scenario | {"actions": dispatch}))
            native = ok(call(ordinary, "paper", paths[1], "--scenario", derived, "--max-quote-age-ms", "250"))
            rows = list(map(json.loads, native.splitlines()))
            assert rows[-1]["kind"] == "complete" and rows[-1]["actionCount"] == len(dispatch)
            assert arm["native"][role] == dict(applyCount=len(dispatch), fills=rows[-1]["fillCount"], ledgerSha256=sha(native))
            lanes[role] = rows[:-1]

        # An independent fold of the separately executed native ledgers, not a projection
        # inferred from the combined report's own accept/reject flags.
        state = {r: dict(orderId=key, held=0, workingBuyLeaves=0, order=None)
                 for r,key in (("original","OLD"), ("replacement","REPLACEMENT"))}
        def book():
            held = sum(row["held"] for row in state.values())
            leaves = sum(row["workingBuyLeaves"] for row in state.values())
            assert held + leaves <= cap
            return state | dict(held=held, grossWorkingBuyLeaves=leaves, potential=held+leaves)
        assert len(arm["results"]) == len(indexed)
        for row,(i, action, role, native_idx, prior) in zip(arm["results"], indexed, strict=True):
            assert row["index"] == i and row["id"] == action["id"] and row["versionRole"] == role and row["orderId"] == action["orderId"]
            assert row["physicalLine"] == action["line"] and row["before"] == book() and row["nativeApplyIndex"] == native_idx
            assert row["earlierActionIndex"] == prior
            if native_idx is None:
                assert row["nativeOutcome"] is None and row["nativeReason"] is None and row["fill"] is None
                assert row["outcome"] == ("duplicate" if prior else "withheld")
            else:
                actual = lanes[role][native_idx-1]
                assert row["outcome"] == "nativeObservation" and row["physicalLine"] == actual["line"]
                assert [row["nativeOutcome"],row["nativeReason"],row["fill"],row["quoteResult"]] == [
                    actual["outcome"], actual["reason"], actual["fill"], actual["quoteResult"]]
                if actual["outcome"] == "accepted":
                    state[role] = dict(orderId=action["orderId"], held=actual["position"],
                                       workingBuyLeaves=actual["order"]["outstanding"], order=actual["order"])
            assert row["after"] == book()
        assert arm["terminal"] == book()
    return observed, report


def spy_build(work):
    p = work / "probe"
    p.mkdir(mode=0o700)
    for name in (APP.name, REPLAY.name, "Egm.Snapshot.dll"):
        shutil.copyfile(APP.parent / name, p / name)
    (p / "NuGet.Config").write_text("<configuration><packageSources><clear/></packageSources><auditSources><clear/></auditSources></configuration>")
    (p / "Probe.csproj").write_text(f"""<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>
<OutputType>Exe</OutputType><TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>
<Nullable>enable</Nullable></PropertyGroup><ItemGroup><Reference Include="Egm.PaperOwnerEvidence">
<HintPath>{APP.name}</HintPath></Reference></ItemGroup></Project>""")
    (p / "Program.cs").write_text(r"""
using System.Reflection;
var method = Assembly.Load("Egm.PaperOwnerEvidence").GetType("Egm.PaperOwnerEvidence.ReplacementOverlap")!
    .GetMethod("WriteCaptured", BindingFlags.Static | BindingFlags.NonPublic)!;
var data = args[..4].Select(File.ReadAllBytes).ToArray();
try {
    method.Invoke(null, new object[] { data,args[4..],Console.OpenStandardOutput(),
        (Action<int,string,string,string?>)((cap,role,stage,id) =>
          Console.Error.WriteLine($"{cap}:{role}:{stage}:{id}")) });
    return 0;
} catch (TargetInvocationException) {
    Console.Error.WriteLine("refused");
    return 1;
}
""")
    result = subprocess.run(["dotnet", "build", "-c", "Release", "--configfile", "NuGet.Config",
        "-p:NuGetAudit=false", "-p:UseSharedCompilation=false", "-m:1", "-nr:false", "--warnaserror"], cwd=p,
        check=False, capture_output=True, timeout=60)
    assert result.returncode == 0, result
    released = p / "bin/Release/net10.0"
    for name in (REPLAY.name, "Egm.Snapshot.dll"):
        shutil.copyfile(p / name, released / name)
    return released / "Probe.dll"


def verify(work):
    assert tuple(sha(p.read_bytes()) for p in PATHS) == PINS
    assert APP.parent != REPLAY.parent and REPLAY.stat().st_size <= 2_097_152
    for name in (REPLAY.name, "Egm.Snapshot.dll"):
        assert (APP.parent/name).read_bytes() == (REPLAY.parent/name).read_bytes()
    old = work / "old released layout"
    old.mkdir()
    for name in (REPLAY.name, "Egm.Replay.deps.json", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll"):
        shutil.copyfile(REPLAY.parent / name, old / name)
    ordinary = old / REPLAY.name

    assert sha(ok(call(APP, "rehearse", *(x for f in (
        "synthetic-paper-owner-plan-v1.json", "synthetic-paper-marked-loss-quotes-v1.jsonl",
        "synthetic-paper-owner-scenario-v1.json", "synthetic-paper-owner-roster-v1.json")
        for x in (FIXTURES / f, sha((FIXTURES / f).read_bytes())))))) == "0709ebf403b66db6843b4d367d1e14e302321a32bc3e509a26131181f49d20c5"

    cap_path = work / "combined ordinary policy"
    cap_path.write_bytes(wire(dict(schemaVersion=1, quoteSha256=PINS[1], scenarioSha256=PINS[2], maxPotentialUnits=8)))
    legacy = ok(call(ordinary, "risk-rehearsal", PATHS[1], "--scenario", PATHS[2], "--policy", cap_path, "--max-quote-age-ms", "250"))
    assert sha(legacy) == "20d45fc169605a6e37d04ea2a9981730f64f3cb01b48f01c416ea3cb794d9b7f"
    assert [x for x in map(json.loads,legacy.splitlines()) if x.get("id") == "submit-new"][0]["reason"] == "workingOrderExists"

    raw, report = verify_against_actual_native(work, "primary", ordinary, PATHS, PINS)
    assert sha(raw) == BASE_REPORT and ok(cli(PATHS,PINS,tz="Pacific/Honolulu")) == raw
    upper, lower = (arm["results"] for arm in report["arms"])
    attempt = first(upper, "submit-new")
    assert at(attempt["before"]) == (2,3,5) and at(attempt["after"]) == (2,6,8)
    assert attempt["before"]["original"]["order"]["cancelPending"] and attempt["after"]["replacement"]["order"]["outstanding"] == 3
    assert attempt["aggregateCap"] == dict(cap=8, proposedPotential=8, passed=True)
    assert first(lower,"submit-new")["aggregateCap"] == dict(cap=7, proposedPotential=8, passed=False)
    assert first(lower,"submit-new")["reason"] == "combinedUnitCap"
    stale = first(upper,"stale-new")
    assert datetime.fromisoformat(stale["eventAtUtc"]) > datetime.fromisoformat(attempt["receivedAtUtc"]) and stale["quoteResult"] == "staleQuote"
    assert stale["nativeReason"] == "quoteNotReady" and stale["fill"] is None and at(stale["after"]) == (2,6,8)
    x, y = first(upper,"fill-old-B"), first(upper,"fill-new-A")
    assert x["physicalLine"] == y["physicalLine"] == 6 and y["before"] == x["after"]
    assert [x["fill"]["units"],y["fill"]["units"],x["fill"]["price"], y["fill"]["price"]] == [1,2,101,101]
    assert at(x["after"]) == (3,5,8) and at(y["after"]) == (5,3,8) and y["after"]["original"]["order"]["cancelPending"]
    terminal_old = first(upper,"confirm-old")
    assert at(terminal_old["after"]) == (5,1,6) and terminal_old["after"]["original"]["order"]["canceled"] == 2
    assert terminal_old["before"]["replacement"] == terminal_old["after"]["replacement"]
    assert first(upper,"terminal-old")["nativeReason"] == "terminalOrder"
    later = lower[9]
    assert later["id"] == "submit-new" and later["outcome"] == "duplicate" and later["earlierActionIndex"] == 4
    assert at(later["before"]) == (3,0,3) and later["before"] == later["after"] and later["nativeApplyIndex"] is None
    assert at(report["arms"][0]["terminal"]) == (6,0,6) and at(report["arms"][1]["terminal"]) == (3,0,3)

    spy = spy_build(work)
    checked = call(spy, *PATHS, *PINS)
    assert checked.returncode == 0 and checked.stdout == raw
    explicit = [
        "8:original:apply:submit-old", "8:original:apply:fill-old-A", "8:original:apply:request-old",
        "8:replacement:apply:submit-new", "8:replacement:apply:stale-new", "8:original:apply:fill-old-B",
        "8:replacement:apply:fill-new-A", "8:original:apply:confirm-old", "8:original:apply:terminal-old",
        "8:replacement:apply:fill-new-B", "8:original:complete:", "8:replacement:complete:",
        "7:original:apply:submit-old", "7:original:apply:fill-old-A", "7:original:apply:request-old",
        "7:original:apply:fill-old-B", "7:original:apply:confirm-old", "7:original:apply:terminal-old",
        "7:original:complete:", "7:replacement:complete:",
    ]
    assert checked.stderr.decode().splitlines() == explicit

    # Alternate controls: source equality or same physical quote is distinct from
    # the old engine's true stale result; a fresh compatible callback really fills.
    opts = [
        ("causal equality", dict(quotes=anchors(QUOTES,5,eventAtUtc="2026-01-05T14:30:04.000Z")),
         ("stale-new","fillSourceNotAfterSubmit")),
        ("same physical", dict(actions=patched("stale-new",line=4)), ("stale-new","fillNotLaterPhysicalQuote")),
        ("fresh later", dict(quotes=anchors(QUOTES,5,eventAtUtc="2026-01-05T14:30:04.950Z")), None),
        ("no confirm", dict(actions=[a for a in ACTIONS if a["id"] not in ("confirm-old","terminal-old")]), None),
        ("original fills before confirm", dict(actions=patched("fill-old-B",units=3)), None),
        ("replacement overfill", dict(actions=patched("fill-new-A",units=4)), None),
        ("reversed shared tick", dict(actions=ACTIONS[:5]+[ACTIONS[6],ACTIONS[5]]+ACTIONS[7:]), None),
    ]
    for name, settings, skipped in opts:
        paths,pins = material(work,name, **settings)
        snap, merged = verify_against_actual_native(work,name,ordinary,paths,pins,skips=(skipped[0],) if skipped else ())
        trace = call(spy,*paths,*pins)
        assert trace.returncode == 0 and trace.stdout == snap
        result = merged["arms"][0]["results"]
        if skipped:
            assert first(result,skipped[0])["reason"] == skipped[1]
            assert f"8:replacement:apply:{skipped[0]}" not in trace.stderr.decode().splitlines()
        elif name == "fresh later":
            assert first(result,"stale-new")["fill"]["units"] == 1
            assert first(result,"fill-new-B")["nativeReason"] == "terminalOrder"
        elif name == "no confirm":
            final = merged["arms"][0]["terminal"]
            assert at(final) == (6,2,8) and final["original"]["order"]["cancelPending"]
        elif name == "original fills before confirm":
            assert first(result,"confirm-old")["nativeReason"] == "terminalOrder"
            assert at(merged["arms"][0]["terminal"]) == (8,0,8)
        elif name == "replacement overfill":
            assert first(result,"fill-new-A")["nativeReason"] == "overfill"
            assert at(merged["arms"][0]["terminal"]) == (4,2,6)
        else:
            assert at(first(result,"fill-new-A")["after"]) == (4,4,8)
            assert at(first(result,"fill-old-B")["after"]) == (5,3,8)

    paths,pins = material(work,"old terminal before replacement",actions=patched("fill-old-A",units=5))
    _, closed = verify_against_actual_native(work,"no true cancel pending",ordinary,paths,pins,absent=(True,True))
    assert first(closed["arms"][0]["results"],"request-old")["nativeReason"] == "terminalOrder"
    denied = first(closed["arms"][0]["results"],"submit-new")
    assert denied["reason"] == "originalNotCancelPending" and denied["aggregateCap"] is None

    bad = []
    def last(**updates):
        return lambda a: a[:-1]+[a[-1]|updates]
    for name,variant in [
        ("malformed final quote", dict(quotes=QUOTES + b'{"schemaVersion":1}\n')),
        ("foreign final quote", dict(quotes=anchors(QUOTES,11,instrument="ALT"))),
        ("subtick final receipt", dict(quotes=anchors(QUOTES,11,receivedAtUtc="2026-01-05T14:30:11.00000001Z"))),
        ("final binding case", dict(change=last(ownerId="Alpha"))),
        ("final role alias", dict(change=last(role="original"))),
        ("foreign final binding action id", dict(change=last(id="different"))),
        ("wrong physical cross binding", dict(change=last(physicalLine=10))),
        ("null binding", dict(change=lambda a:a[:-1]+[None])),
        ("wrong ownership for role", dict(roster={"replacement":json.loads(ROSTER)["replacement"]|{"ownerId":"other"}})),
        ("wrong original linkage", dict(roster={"replacement":json.loads(ROSTER)["replacement"]|{"predecessorOrderId":"old"}})),
        ("role alias version", dict(roster={"replacement":json.loads(ROSTER)["replacement"]|{"orderId":"old"}})),
        ("late out of bounds line", dict(actions=patched("fill-new-B",line=12))),
        ("global changed duplicate", dict(actions=ACTIONS+[ACTIONS[-1]|{"orderId":"OLD"}])),
        ("case changed duplicate", dict(actions=ACTIONS+[ACTIONS[-1]|{"id":"Fill-new-B"}])),
        ("fresh replacement retry identifier", dict(actions=ACTIONS+[ACTIONS[3]|{"id":"again","line":11}])),
        ("time boundary reopened version", dict(actions=ACTIONS[:2]+ACTIONS[3:])),
        ("sell forbidden", dict(actions=patched("submit-new",side="sell"))),
        ("equal comparison caps", dict(plan={"comparedCaps":[8,8]})),
        ("numeric impersonation", dict(plan={"comparedCaps":[8,False]})),
        ("duplicate plan address label represented in roster", dict(roster_raw=lambda b:b.replace(
            b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1',1))),
    ]:
        bad.append(material(work,name,**variant))
    for paths,pins in bad:
        refusal = cli(paths,pins)
        assert (refusal.returncode,refusal.stdout,refusal.stderr) == (1,b"",REFUSAL),refusal
        observed = call(spy,*paths,*pins)
        assert (observed.returncode,observed.stdout,observed.stderr) == (1,b"",b"refused\n"),observed
    fifo = work / "no blocked read"
    os.mkfifo(fifo)
    alias = work / "not a trusted roster"
    alias.symlink_to(PATHS[3])
    for paths,pins in [((*PATHS[:3],fifo),PINS),((*PATHS[:3],alias),PINS),(PATHS,(*PINS[:3],"0"*64)),
                       (PATHS,(PINS[3],*PINS[1:3],PINS[0]))]:
        err = cli(paths,pins)
        assert (err.returncode,err.stdout,err.stderr) == (1,b"",REFUSAL),err
    REPORT.write_bytes(raw)
    print("PASS: native cancel-pending replacement overlap, shared cap and true per-version fills; no phantom capacity")


with tempfile.TemporaryDirectory(prefix="native-replacement-overlap-") as where:
    verify(Path(where))
