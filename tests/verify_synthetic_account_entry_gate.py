"""Compare the sealed gate to independent runs of native continuity, risk and fill paths."""
import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

EMITTER, REPLAY, REPORT = (Path(s).resolve() for s in sys.argv[1:])
FIX = Path(__file__).resolve().parents[1] / "fixtures"
FILES = [FIX / "synthetic-quotes.jsonl"] + [
    FIX / f"synthetic-account-entry-gate-{part}-v1.json" for part in ("scenario", "policy", "observations")
]
CLI = "rehearse-account-reconciliation"
ISSUE = b"Synthetic account entry reconciliation refused: exact fixture evidence not available.\n"
GOLDEN = "d816a63842cad8ba454d30bc51d8d7ac0e88331cc3859d3ceb8a0a2dac9acd3a"
WITH = "8d5b3977240a3aa33e55df6fb3f5032fcac3e7f8fb4d7c18bb22cd345d91977d"
WITHOUT = "bd53bd23f99b71ee5ab4c831a5c0438c43a245c34468a641a6cb92f02ec78687"
IDS = ["C0", "C1", "F1", "C2", "F2", "A1", "C4", "C7", "A7", "C5", "F4"]
BYPASS = {"C4", "C7", "A7"}
EARLY = [
    ("match-early", "matched", []), ("other-id-early", "mismatch", ["workingOrderSet"]),
    ("other-side-early", "mismatch", ["workingOrderSet"]), ("other-leaves-early", "mismatch", ["workingOrderSet"]),
    ("other-held-early", "mismatch", ["heldUnits"]), ("unknown-early", "unknown", [])
]
SPY = r"""
using System.Reflection;
var type = Assembly.Load("Egm.PaperOrderTelemetryEvidence").GetType("PaperReconciliationGate")!;
var method = type.GetMethod("WriteCaptured", BindingFlags.NonPublic | BindingFlags.Static)!;
try
{
    method.Invoke(null, new object?[] { File.ReadAllBytes(args[0]), File.ReadAllBytes(args[1]),
        File.ReadAllBytes(args[2]), File.ReadAllBytes(args[3]), Console.OpenStandardOutput(),
        (Action<string, string, string>)((arm, kind, key) => Console.Error.WriteLine($"{arm}:{kind}:{key}")) });
    return 0;
}
catch (TargetInvocationException)
{
    Console.Error.WriteLine("refused");
    return 1;
}
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def serialize(o):
    return json.dumps(o, separators=(",", ":")).encode() + b"\n"


def run(argv, **kw):
    return subprocess.run(argv, capture_output=True, timeout=12, **kw)


def ok(p):
    assert (p.returncode, p.stderr) == (0, b""), p
    return p.stdout


def refusal(p):
    assert (p.returncode, p.stdout, p.stderr) == (1, b"", ISSUE), p


def build_spy(work):
    spy = work / "native call-site probe"
    spy.mkdir()
    for name in (EMITTER.name, REPLAY.name, "Egm.Snapshot.dll"):
        shutil.copyfile(EMITTER.parent / name, spy / name)
    (spy / "NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    (spy / "Oracle.csproj").write_text("""<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>
<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings><Nullable>enable</Nullable></PropertyGroup>
<ItemGroup><Reference Include="Egm.PaperOrderTelemetryEvidence"><HintPath>Egm.PaperOrderTelemetryEvidence.dll</HintPath></Reference>
<Reference Include="Egm.Replay"><HintPath>Egm.Replay.dll</HintPath></Reference>
<Reference Include="Egm.Snapshot"><HintPath>Egm.Snapshot.dll</HintPath></Reference></ItemGroup></Project>""")
    (spy / "Program.cs").write_text(SPY)
    p = subprocess.run(["dotnet", "build", "-c", "Release", "--configfile", "NuGet.Config",
                        "-p:NuGetAudit=false", "-p:UseSharedCompilation=false", "-m:1", "-nr:false", "--warnaserror"],
                       cwd=spy, timeout=50, capture_output=True)
    assert p.returncode == 0, p
    return spy / "bin/Release/net10.0/Oracle.dll"


def oracle(work):
    account = work / "authored-account.json"
    account.write_bytes(serialize(json.loads(FILES[3].read_bytes())["observations"]))
    continuity = json.loads(ok(run(["dotnet", REPLAY, "synthetic-account-continuity", account])))
    terminal = {c["id"]: c["history"][-1] for c in continuity["cases"]}
    gap = terminal["unknown-early"]
    assert gap["current"] is None and gap["lastKnownIsHistorical"] and gap["lastKnown"] == terminal["match-early"]["current"]
    risks, fills = {}, {}
    for include, expected in ((True, WITH), (False, WITHOUT)):
        scenario = json.loads(FILES[1].read_bytes())
        if not include:
            scenario["actions"] = [a for a in scenario["actions"] if a["id"] not in BYPASS]
        path = work / f"scenario-{include}.json"
        path.write_bytes(serialize(scenario))
        cap = json.loads(FILES[2].read_bytes())
        cap["scenarioSha256"] = sha(path.read_bytes())
        policy = work / f"policy-{include}.json"
        policy.write_bytes(serialize(cap))
        args = ["dotnet", REPLAY, "risk-rehearsal", FILES[0], "--scenario", path, "--policy", policy, "--max-quote-age-ms", "250"]
        risk = ok(run(args))
        assert sha(risk) == expected, (include, sha(risk))
        riskrows = [json.loads(row) for row in risk.splitlines()]
        assert riskrows[-1]["kind"] == "riskComplete"
        risks[include] = {x["id"]: x for x in riskrows[:-1]}

        # Legacy paper does not enforce the unit cap. Only use the genuinely
        # admissible dispatched suffix to get independently typed fill receipts.
        scenario["actions"] = [a for a in scenario["actions"] if a["id"] != "C0"]
        path.write_bytes(serialize(scenario))
        paper = ok(run(["dotnet", REPLAY, "paper", FILES[0], "--scenario", path, "--max-quote-age-ms", "250"]))
        rows = [json.loads(row) for row in paper.splitlines()]
        fills[include] = {r["id"]: r["fill"] for r in rows[:-1]}
        assert fills[include]["F4"] == dict(id="F4", orderId="S", side="sell", units=3, price=100.09)
    return terminal, risks, fills


def check(raw, terminals, risks, fills):
    report = json.loads(raw)
    assert report["kind"] == "sealedSyntheticAccountEntryGate"
    assert report["syntheticOnly"] and report["accountObservationsAreNotOrderInstructions"]
    assert report["clockTickNanoseconds"] == 100_000 and not report["actualAccountAuthorityVerified"] and not report["automaticReopen"]
    for key, file in zip(("quote", "scenario", "policy", "observations"), FILES, strict=True):
        assert report[key+"Sha256"] == sha(file.read_bytes())
    expected_spy = []
    for arm, (name, comparison, differences) in zip(report["arms"], EARLY, strict=True):
        assert arm["name"] == name
        allowed = comparison == "matched"
        first, later = arm["comparisons"]
        assert [first["comparison"], later["comparison"]] == [comparison, "matched"]
        assert first["differences"] == differences and later["differences"] == []
        assert [x["firstEntryFreeze"] for x in [first, later]] == [None if allowed else comparison] * 2
        assert [x["nativeControlDisposition"] for x in [first, later]] == [None if allowed else "workingOrderUnchanged", None]
        mode = "open" if allowed else "paused"
        for cut, line, truth in [(first, 3, terminals[name]), (later, 13, terminals["match-later"])]:
            assert cut["lastPhysicalQuoteLine"] == line and cut["cutTick"] == truth["atTick"]
            assert cut["streamHighWater"] == truth["observedStreamHighWater"]
            expected = truth["current"]
            if expected is not None:
                expected = {k: v for k,v in expected.items() if k != "state"} | expected["state"]
            assert cut["accountCurrent"] == expected
            assert cut["nativeAfter"] == cut["nativeBefore"] | {"entryControl": mode}
        assert first["placement"] == "afterActionsBeforeNextPhysicalQuote" and later["placement"] == "beforeActionsAtQuote"
        assert first["nativeBefore"]["entryControl"] == "open"
        assert (first["nativeBefore"]["heldUnits"], first["nativeBefore"]["workingOrder"]["outstanding"]) == (2,2)
        assert later["nativeBefore"] == dict(entryControl=mode, heldUnits=3, workingOrder=None)
        assert arm["nativeFills"] == 3 and arm["nativeActions"] == (11 if allowed else 8)
        assert arm["terminal"] == dict(entryControl=mode, heldUnits=0, workingOrder=None)
        assert arm["firstEntryFreeze"] == first["firstEntryFreeze"]
        native_index = 0
        for i, (action, key) in enumerate(zip(arm["actions"], IDS, strict=True),1):
            assert action["sealedOrdinal"] == i and action["id"] == key
            if not allowed and key in BYPASS:
                assert action["disposition"] == "notDispatched" and action["nativeOrdinal"] is None
                assert action["reason"] == ("fixtureEntryFrozen" if key == "C4" else "candidateOrderNeverAdmitted")
                assert action["before"] == action["after"] and action["unitCap"] is None and action["fill"] is None
                continue
            native_index += 1
            actual = risks[allowed][key]
            assert action["nativeOrdinal"] == native_index == actual["index"]
            assert (action["physicalLine"], action["orderId"], action["disposition"], action["reason"]) == (
                actual["line"], actual["orderId"], actual["outcome"], actual["reason"])
            assert action["after"]["heldUnits"] == actual["heldUnits"]
            order = action["after"]["workingOrder"]
            assert (order["orderId"] if order else None) == actual["workingOrderId"]
            assert (order["outstanding"] if order and order["side"] == "buy" else 0) == actual["contingentBuyUnits"]
            assert action["fill"] == fills[allowed].get(key)
            if key in ("C2", "F2"):
                assert (order["outstanding"], order["cancelPending"]) == ({"C2": (2, True), "F2": (1, True)}[key])
            if key == "A1":
                assert order is None
            if key == "C4":
                assert action["unitCap"] == dict(heldBefore=3,reservedBuyBefore=0,cap=4,passed=True)
                assert action["fill"] is None and order["outstanding"] == 1
            if key == "C5":
                assert order["side"] == "sell" and order["outstanding"] == 3 and action["fill"] is None
            expected_spy.append(f"{name}:apply:{key}")
            if key == "F1" and not allowed:
                expected_spy.append(f"{name}:pause:{name}")
        expected_spy.append(f"{name}:complete:physicalEOF")
    return expected_spy


with TemporaryDirectory(prefix="account-gate-") as scratch:
    root = Path(scratch).resolve()
    command = ["dotnet", EMITTER, CLI]
    actual = ok(run(command+FILES))
    assert sha(actual) == GOLDEN and actual == ok(run(command+FILES))
    expected_spy = check(actual,*oracle(root))
    spy = ["dotnet", build_spy(root)]
    positive = run(spy+FILES)
    assert positive.returncode == 0 and positive.stdout == actual
    assert positive.stderr.decode().splitlines() == expected_spy

    # A bad suffix even on the very last physical row cannot reach the actual
    # processor in any arm. A late changed, still well-formed account case also
    # cannot act as externally pinned evidence.
    for i,file in enumerate(FILES):
        bad = root / f"bad-{i}"
        changed = file.read_bytes() + b"{\n"
        bad.write_bytes(changed)
        replaced = list(FILES)
        replaced[i] = bad
        refusal(run(command+replaced))
        denied = run(spy+replaced)
        assert (denied.returncode, denied.stdout, denied.stderr) == (1, b"", b"refused\n")

    account = json.loads(FILES[3].read_bytes())
    for origin, mut in [
        ("future", lambda a: a["observations"]["cases"][-1]["baseline"].update(receivedTick=11001)),
        ("source", lambda a: a.update(source="synthetic")),
        ("epoch", lambda a: a["observations"]["cases"][-1]["baseline"].update(epoch="foreign-fixture")),
        ("cursor", lambda a: a["observations"]["cases"][-1]["baseline"].update(cursor=21)),
        ("hidden-case", lambda a: a["observations"]["cases"][-1]["baseline"]["state"].update(heldUnits=4))
    ]:
        a=json.loads(json.dumps(account)); mut(a)
        bad=root/origin; bad.write_bytes(serialize(a))
        refusal(run(command+FILES[:3]+[bad]))
    swapped = FILES[:1] + [FILES[2],FILES[1],FILES[3]]
    refusal(run(command+swapped))
    for kind in ("symlink","fifo","oversize"):
        path=root/kind
        if kind=="symlink":
            path.symlink_to(FILES[-1])
        elif kind=="fifo":
            os.mkfifo(path,0o600)
        else:
            path.write_bytes(b"x"*8193)
        refusal(run(command+FILES[:3]+[path]))

REPORT.write_bytes(actual)
print("PASS synthetic_account_entry_gate: independent native controls, sticky exact account mismatch/unknown, causal sell and zero pre-veto entry calls")
