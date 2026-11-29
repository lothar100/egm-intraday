"""Check Paused vs Draining on the actual native paper path, not inferred labels."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"
PREFIX = "synthetic-paper-controls"
K = "egm-synthetic-paper-controls-v1"
IDS = ("pause-unresolved", "drain-reduces", "pause-reconciles-and-reduces")
GOLD = "e0c824b1dc6b520c08bf530de77850bec8629e217e3fe60f8de7e92c87381a2c"
HEADS = (
    ("32fb61757e4d6bb078bef0307bc3854dbf5256e07abf8256f278e829ffcfe385",
     "a6575a9b426a0c3e61f7ff532f1cbc8eaa95526ab0b50267e4f32efc6f05299e"),
    ("57654be30660671ab0c2443300dc91d56b61996e7e2225218b85cd06940462fd",
     "75d43654bf7879ca5efc15ea501cc0bf8aae73aeb449574a8b18c865df75dcd6"),
)
MARKERS = [f"native-control:{i}" for i in IDS]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()


def invoke(argv, tz="UTC"):
    return subprocess.run(argv, capture_output=True, env=dict(os.environ, TZ=tz, LC_ALL="C"),
                          timeout=60)


def ok(p):
    assert p.returncode == 0 and not p.stderr, (p.returncode, p.stderr)
    return p.stdout


def refused(p, rc=1):
    assert p.returncode == rc and not p.stdout, (p.returncode, p.stderr, p.stdout[:200])
    assert (p.stderr.startswith(b"Usage:") if rc == 2 else
            p.stderr == b"Synthetic paper controls refused: invalid or unavailable fixture evidence.\n"), p.stderr


def build_spy(d):
    project = ROOT / "tests/hosts/PaperControlSpy/PaperControlSpy.csproj"
    config = d / "NuGet.Config"
    config.write_text("<configuration><packageSources><clear /></packageSources>"
                      "<auditSources><clear /></auditSources></configuration>")
    build = d / "build"
    for args in (["restore", project, "--artifacts-path", build, "--configfile", config, "-p:NuGetAudit=false"],
                 ["build", project, "-c", "Release", "--no-restore", "--artifacts-path", build,
                  "--warnaserror", "-p:UseSharedCompilation=false"]):
        ok(invoke(["dotnet", *args]))
    return build / "bin/PaperControlSpy/release/PaperControlSpy.dll"


def footprint(a):
    n = a["nativeAction"]
    s = a["paperState"]
    w = s["workingOrder"]
    return (n["id"], a["quoteLine"], a["quoteResult"], n["reason"], a["nativeFillApplied"],
            s["heldUnits"], s["reservedBuyUnits"], None if w is None else
            (w["orderId"], w["side"], w["original"], w["filled"], w["canceled"], w["outstanding"],
             w["lifecycle"], w["cancelPending"]))


def validate_report(result, trust, requests, opening, legacy_drain):
    assert [c["id"] for c in result["cases"]] == list(IDS)
    assert result["trustSha256"] == digest(trust.read_bytes())
    assert result["requestsSha256"] == digest(requests.read_bytes())
    for field in ("authenticationChecked", "controlsAvailable", "brokerageFlatVerified",
                  "protectionVerified", "serviceShutdownSafe", "statePersisted"):
        assert result[field] is False
    for index, case in enumerate(result["cases"]):
        expected_stop = "entriesDraining" if index == 1 else "entriesPaused"
        state_mode = "draining" if index == 1 else "paused"
        k = case["attempts"]
        assert [a["afterActions"] for a in k] == [2]*4 + [3]*5
        assert [a["outcome"] for a in k] == [
            "requestUnavailable", "requestUnavailable", "acknowledgmentNotObserved" if index == 0 else "applied",
            "originalAppliedReceipt", "originalAppliedReceipt", *["requestUnavailable"]*4]
        for a in (k[0], k[1], *k[5:]):
            assert list(a) == ["captureId", "afterActions", "outcome", "receipt"] and a["receipt"] is None
        receipt = k[3]["receipt"]
        assert k[4]["receipt"] == receipt and case["appliedControlCount"] == 1
        assert k[2]["receipt"] == (None if index == 0 else receipt)
        if index == 0:
            assert k[2]["receipt"] is None
        a = receipt["applied"]
        assert a["caseId"] == case["id"] and a["commandId"] == "original"
        assert a["beforeControlRevision"] == 0 and a["appliedControlRevision"] == 1
        assert receipt["receiptSha256"] == digest(compact(dict(domain=K, role="applied", material=a)))
        request = json.loads(requests.read_bytes())["cases"][index]["attempts"][2]
        material = {key: request[key] for key in ("intent", "confirmationRef", "expectedNative")}
        assert a["requestSha256"] == digest(compact(dict(domain=K, role="request", material=material)))
        assert a["nativeFrame"] == opening[index == 2]
        assert a["before"]["entryMode"] == "open" and a["after"]["entryMode"] == state_mode
        assert a["before"]["heldUnits"] == a["after"]["heldUnits"] == 2
        assert a["before"]["reservedBuyUnits"] == a["after"]["reservedBuyUnits"] == 2
        assert a["before"]["workingOrder"]["cancelPending"] is False
        assert a["after"]["workingOrder"] == dict(a["before"]["workingOrder"], cancelPending=index == 1)
        assert a["cancellationDisposition"] == ("buyCancelRequested" if index == 1 else "workingOrderUnchanged")
        rows = case["nativeActions"]
        assert [r["index"] for r in rows] == list(range(1,len(rows)+1))
        assert all(r["quoteLine"] == r["nativeAction"]["line"] for r in rows)
        details = {a["nativeAction"]["id"]: footprint(a) for a in rows}
        assert details["R"][1:7] == (3, "ready", expected_stop, False, 2, 2)
        assert details["F2"][1:7] == (7, "ready", None, True, 3, 1)
        assert details["F2"][-1] == ("B", "buy", 4, 3, 0, 1, "partial", index == 1)
        assert details["A1"][1:7] == (8, "sequenceGap", None if index == 1 else "cancelNotPending",
                                       False, 3, 0 if index == 1 else 1)
        assert details["G"][1:7] == (13, "ready", expected_stop, False, 3, 1 if index == 0 else 0)
        assert details["C5"][1:7] == (13, "ready", "workingOrderExists" if index == 0 else None,
                                       False, 3, 1 if index == 0 else 0)
        assert details["FS"][1:7] == (14, "staleQuote", "unknownOrder" if index == 0 else "quoteNotReady",
                                       False, 3, 1 if index == 0 else 0)
        assert details["F4"][1:7] == (18, "ready", "unknownOrder" if index == 0 else None,
                                       index != 0, 3 if index == 0 else 0, 1 if index == 0 else 0)
        if index == 2:
            assert details["PC"][1:7] == (9, "outOfOrder", None, False, 3, 1)
            assert details["PC"][-1][-1] is True
            assert details["PA"][1:8] == (10, "snapshotRequired", None, False, 3, 0, None)
            assert all(r["paperState"]["entryMode"] == "paused" for r in rows[2:])
        terminal = case["terminalFrame"]
        assert terminal["snapshotSha256"] == digest(compact(terminal["snapshot"]))
        assert terminal["snapshot"]["state"]["complete"] is True
        assert terminal["snapshot"]["revision"] == len(rows) + 1
        assert case["terminalState"]["entryMode"] == state_mode
        assert case["terminalDisposition"] == (
            "fixtureUnresolvedExposure" if index == 0 else "fixtureNoHeldOrWorkingUnits")
        assert case["terminalState"]["heldUnits"] == (3 if index == 0 else 0)
        assert case["terminalState"]["reservedBuyUnits"] == (1 if index == 0 else 0)
        assert (case["terminalState"]["workingOrder"] is None) == (index != 0)
        if index == 1:
            assert digest(legacy_drain) == case["nativeRiskReportSha256"]
    assert len({c["attempts"][3]["receipt"]["receiptSha256"] for c in result["cases"]}) == 3


def verify(dll, dest, d):
    quotes = FIX / "synthetic-quotes.jsonl"
    trust = FIX / f"{PREFIX}-trust.json"
    req = FIX / f"{PREFIX}-requests.json"
    primary = [FIX / f"{PREFIX}-primary-{k}.json" for k in ("scenario", "policy")]
    continuation = [FIX / f"{PREFIX}-continuation-{k}.json" for k in ("scenario", "policy")]
    materials = [quotes, *primary, *continuation, trust, req]
    public = ["dotnet", dll, PREFIX]

    data = json.loads(req.read_bytes())
    trust_data = json.loads(trust.read_bytes())

    def cli(paths=materials, pin=None, **env):
        return invoke([*public, *paths, pin if pin is not None else digest(paths[-1].read_bytes())], **env)

    def native(command, pair, *opts):
        return invoke(["dotnet", dll, command, quotes, "--scenario", pair[0],
                       "--policy", pair[1], *opts, "--max-quote-age-ms", "250"])

    def checkpoint(pair, path):
        path.write_bytes(ok(native("engine-checkpoint", pair, "--after-actions", "2")))
        receipt = json.loads(path.read_bytes())
        frame = json.loads(ok(native("engine-inspect-checkpoint", pair,
                                      "--checkpoint", path)))["checkpoint"]
        return (dict(runId=receipt["runId"], epoch=receipt["verificationEpoch"], revision=receipt["afterActions"],
                     snapshotSha256=receipt["snapshotSha256"]), frame)

    opening = []
    no_control = []
    for idx, pair in enumerate((primary, continuation)):
        head, frame = checkpoint(pair, d / f"start-{idx}.json")
        assert (head["runId"], head["snapshotSha256"]) == HEADS[idx]
        assert digest(compact(frame["snapshot"])) == frame["snapshotSha256"]
        opening.append(frame)
        no_control.append(json.loads(ok(native("engine-rehearsal", pair)))["finalRiskReportSha256"])

    legacy_drain = b"".join(row for row in ok(native("drain-rehearsal", primary, "--after-actions", "2")).splitlines(keepends=True)
                           if json.loads(row)["kind"] in {"riskAction", "riskComplete"})
    blob = ok(cli())
    assert digest(blob) == GOLD and ok(cli(tz="America/New_York")) == blob
    validate_report(json.loads(blob), trust, req, opening, legacy_drain)

    spy = build_spy(d)

    def run_spy(paths):
        return invoke(["dotnet", spy, dll, *paths])

    p = run_spy(materials)
    assert p.returncode == 0 and p.stdout == blob and p.stderr.decode().splitlines() == MARKERS

    def changed(path, value):
        path.write_bytes(compact(value)+b"\n")
        return path

    # The new command is perfectly approved, but by arrival the actual native
    # r2 cut is gone. Withhold both on-time bodies to distinguish this check
    # from either dedupe or the already-stopped fixture entry state.
    refused_at_cut = copy.deepcopy(data)
    for c in refused_at_cut["cases"]:
        for attempt in c["attempts"][2:4]:
            attempt["expectedNative"]["revision"] = 1
    no_apply = [*materials[:-1], changed(d/"no-apply.json", refused_at_cut)]
    baseline = json.loads(ok(cli(no_apply)))
    for idx, case in enumerate(baseline["cases"]):
        assert case["appliedControlCount"] == 0 and case["nativeRiskReportSha256"] == no_control[idx == 2]
        assert all(a["outcome"] == "requestUnavailable" and a["receipt"] is None for a in case["attempts"])
        assert case["nativeActions"][2]["nativeAction"]["reason"] == "workingOrderExists"
    p = run_spy(no_apply)
    assert p.returncode == 0 and not p.stderr and json.loads(p.stdout) == baseline

    # Different expected generation, identity or body cannot retrieve a receipt
    # even with the same ID and independently pinned new request file.
    for label, key, value in (
        ("foreign-run", "runId", "a"*64), ("foreign-epoch", "epoch", "foreign-epoch"),
        ("foreign-revision", "revision", 1), ("changed-snapshot", "snapshotSha256", "f"*64),
    ):
        modified = copy.deepcopy(data)
        modified["cases"][1]["attempts"][4]["expectedNative"][key] = value
        case = json.loads(ok(cli([*materials[:-1], changed(d/f"{label}.json", modified)])))["cases"][1]
        assert case["attempts"][4]["outcome"] == "requestUnavailable" and case["attempts"][4]["receipt"] is None
        assert case["appliedControlCount"] == 1
    for key, value in (("reasonCode", "scheduledMaintenance"), ("actor", "fixture-viewer"),
                       ("target", IDS[0]), ("action","flatten"), ("mode","wrong-mode")):
        modified = copy.deepcopy(data)
        modified["cases"][1]["attempts"][4]["intent"][key] = value
        case = json.loads(ok(cli([*materials[:-1], changed(d/f"changed-{key}.json", modified)])))["cases"][1]
        assert case["attempts"][4]["outcome"] == "requestUnavailable" and case["attempts"][4]["receipt"] is None
        assert case["appliedControlCount"] == 1

    # Fully pinned but malformed final request fails BEFORE the first native
    # control, not merely before final publication. Validate in both entry paths.
    corrupt = copy.deepcopy(data)
    del corrupt["cases"][-1]["attempts"][-1]["intent"]["expectedRevision"]
    bad = [*materials[:-1], changed(d/"malformed-final.json", corrupt)]
    refused(cli(bad))
    p = run_spy(bad)
    assert p.returncode == 1 and not p.stdout and p.stderr == b"fixture-refused\n"

    # Coherent test-only rebind of the continuation material and its exact r2
    # to a late conflicting native fill. The public compiled trust rejects it;
    # the actual implementation spy separately reaches semantic EOF preflight.
    bad_scenario = json.loads(continuation[0].read_bytes())
    bad_scenario["actions"][-1]["id"] = "FS"
    bad_scenario["actions"][-1]["units"] = 2
    cs = changed(d/"semantic-suffix.json", bad_scenario)
    policy = json.loads(continuation[1].read_bytes())
    policy["scenarioSha256"] = digest(cs.read_bytes())
    cp = changed(d/"semantic-policy.json", policy)
    bad_head, _ = checkpoint([cs, cp], d/"bad-start.json")
    fault = native("engine-rehearsal", [cs, cp])
    assert fault.returncode == 1 and "conflictingId" in json.loads(fault.stdout)["fault"]
    tc = trust_data["cases"][-1]
    tc["opening"] = bad_head
    tc["scenarioSha256"] = digest(cs.read_bytes())
    tc["policySha256"] = digest(cp.read_bytes())
    repinned = [quotes, *primary, cs, cp, changed(d/"rebound-trust.json", trust_data), req]
    refused(cli(repinned))
    p = run_spy(repinned)
    assert p.returncode == 1 and not p.stdout and p.stderr == b"fixture-refused\n"

    duplicate = d/"duplicate.json"
    duplicate.write_bytes(req.read_bytes().replace(b'"schemaVersion": 1,', b'"schemaVersion": 1, "schemaVersion": 1,', 1))
    refused(cli([*materials[:-1], duplicate]))
    refused(cli(pin=digest(trust.read_bytes())))
    refused(cli(pin="not-hash"), 2)
    bad_pin = [*materials[:-2], req, trust]
    refused(cli(bad_pin))
    not_plain = d/"unsafe-requests"
    os.mkfifo(not_plain)
    refused(cli([*materials[:-1], not_plain], pin=digest(req.read_bytes())))
    not_plain.unlink()
    not_plain.symlink_to(req)
    refused(cli([*materials[:-1], not_plain], pin=digest(req.read_bytes())))
    linked = d/"linked-directory"
    linked.symlink_to(FIX, target_is_directory=True)
    refused(cli([*materials[:-1], linked/req.name], pin=digest(req.read_bytes())))
    too_big = d/"oversize-requests"
    too_big.write_bytes(b" " * 32769)
    refused(cli([*materials[:-1], too_big]))
    dest.write_bytes(blob)


def main():
    assert len(sys.argv) == 3
    with tempfile.TemporaryDirectory(prefix="synth-controls-") as directory:
        verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory))
    print("Pinned native Pause/Drain admission, exact replay, protected reducing path, and zero effects before full preflight.")


if __name__ == "__main__":
    main()
