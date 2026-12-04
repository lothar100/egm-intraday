"""Actual native frame/rule parity, frozen causal association and headless + fake GTK evidence."""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from verify_recorded_forecast import mock_env

root = Path(__file__).resolve().parents[1]
fix = root / "fixtures"
quotes = fix / "synthetic-quotes.jsonl"
scenario = fix / "synthetic-same-run-paper-v1.json"
policy = fix / "synthetic-same-run-policy-v1.json"
receipts = fix / "synthetic-same-run-receipts-v1.json"
replay, preview, out = (Path(x).resolve() for x in sys.argv[1:])
canon = "31251cfbc37b20ac2bd8b380b16427a8f5fc246eec4169540d4065e18a7a8619"
actions = ("too-large", "within-cap", "working-order")
prior_hashes = (
    "e9d3939ec1f75c8264a7364a31350982acd6f68177eb26fcc983e5aa13552437",
    "ef2dcb816dd64a654d770fb51a4931e1a0931696df5d0e61a1c81357612794aa",
    "f1f3cef7b175140f3c52983c236a9a0e8c7be814ce1af996d5f6f8521f37f15d",
)
vecs = ((500000, 500000, 0), None, (333333, 333334, 333333))
keys = ("targetFirst", "stopFirst", "timeout")
labels = ("Target first", "Stop first", "Timeout")
headless = "--native-same-run-paper-plan"
gtk = "--gtk-same-run-paper"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def compact(doc):
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=True).encode()


def tick(utc):
    delta = datetime.fromisoformat(utc) - datetime(1, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 10_000_000 + delta.microseconds * 10


def run(*argv, code=0, env=None, error=None, timeout=15):
    r = subprocess.run(["dotnet", *map(str, argv)], stdin=subprocess.DEVNULL, capture_output=True,
                       env=env, check=False, timeout=timeout)
    assert r.returncode == code, (r.args, r.returncode, r.stdout, r.stderr)
    if error is None:
        assert not r.stderr, (r.args, r.stderr)
    else:
        assert not r.stdout and error in r.stderr, (r.args, r.stdout, r.stderr)
    return r.stdout


def same(sample="recorded", ins=(quotes, scenario, policy, receipts), **kwargs):
    return run(replay, "synthetic-same-run-paper", *ins, sample, **kwargs)


def risk(mode):
    return run(replay, mode, quotes, "--scenario", scenario, "--policy", policy, "--max-quote-age-ms", "250")


def require_release_inventory():
    inventory = dict(line.split()[::-1] for line in (out.parent / "demo-build.sha256").read_text().splitlines())
    expected = set()
    for dll in (replay, preview):
        for suffix in (".dll", ".deps.json", ".runtimeconfig.json"):
            expected.add(dll.with_suffix(suffix))
        expected.add(dll.parent / "Egm.Snapshot.dll")
    assert len(expected) == len(inventory) == 8
    assert {out.parent / name for name in inventory} == expected
    for rel, digest in inventory.items():
        assert sha((out.parent / rel).read_bytes()) == digest, rel


def exact_native(raw):
    assert len(raw) == 11441 and sha(raw) == canon
    report = json.loads(raw)
    native_trace = json.loads(risk("engine-rehearsal"))
    cap_report = json.loads(risk("paper-unit-cap-receipt"))
    assert report["finalRiskReportSha256"] == native_trace["finalRiskReportSha256"] == cap_report["riskReportSha256"] == sha(risk("risk-rehearsal"))
    assert report["final"] == native_trace["snapshots"][-1]["frame"]
    assert report["final"]["snapshot"]["state"]["complete"] and report["final"]["snapshot"]["state"]["workingOrderId"] == "paper-y"
    assert report["syntheticOnly"] and report["paperOnly"] and not report["controlsAvailable"] and not report["forecastInfluencedPaper"]
    assert report["runId"] == native_trace["runId"] == "d5b71ddd10f71fbfca862035d9c7de73bb35027f0cb8be0791596168cdee8cf3"
    assert [report[k] for k in ("quoteSha256", "scenarioSha256", "policySha256")] == [sha(x.read_bytes()) for x in (quotes, scenario, policy)]
    assert len(report["candidates"]) == len(cap_report["buySubmits"]) == 3
    lines = quotes.read_bytes().splitlines()
    q0, q, q2 = (json.loads(v, parse_float=Decimal) for v in lines[:3])
    assert (q0["bid"], q0["ask"]) == (q["bid"], q["ask"]) and q0["sequence"] != q["sequence"]
    contents = json.loads(scenario.read_bytes())["actions"]
    capture = json.loads(receipts.read_bytes())
    source = tick(q["receivedAtUtc"])
    previous_cut = source
    expected_gate = ((False, 0, "potentialUnitCap"), (True, 4, None), (None, 4, "workingOrderExists"))
    for i, (row, gate, fixture_case) in enumerate(zip(report["candidates"], expected_gate, capture["cases"], strict=True)):
        assert row["prior"] == native_trace["snapshots"][i]["frame"]
        assert row["after"] == native_trace["snapshots"][i+1]["frame"]
        assert row["prior"]["snapshotSha256"] == prior_hashes[i] == sha(compact(row["prior"]["snapshot"]))
        assert row["after"]["snapshotSha256"] == sha(compact(row["after"]["snapshot"]))
        assert row["paperRule"] == cap_report["buySubmits"][i]
        g = row["paperRule"]
        actual = g["evaluation"]
        assert (actual and actual["passed"], g["reservedBuyAfter"], g["reason"]) == gate
        assert not g["filled"] and g["heldAfter"] == 0
        ctx = row["input"]
        assert ctx["action"] == {**contents[i], "operator": True} and ctx["actionIndex"] == i+1
        assert ctx["priorSnapshotSha256"] == prior_hashes[i]
        assert ctx["quote"] == dict(line=2, sequence=q["sequence"], source=q["source"], instrument=q["instrument"],
                                    kind=q["kind"], marketStatus=q["marketStatus"], result="ready",
                                    eventTick=tick(q["eventAtUtc"]), receivedTick=source, bidCents=int(q["bid"]*100),
                                    askCents=int(q["ask"]*100), lineSha256=sha(lines[1]))
        assert ctx["policySha256"] == sha(policy.read_bytes())
        assert row["inputSha256"] == sha(compact(ctx)) == json.loads(fixture_case["capture"]["rawPayload"])["inputSha256"]
        assert fixture_case["actionId"] == actions[i]
        cut = ctx["applicationCutTick"]
        assert source < previous_cut+1 <= ctx["inputCutoffTick"] < ctx["requestTick"] < ctx["deadlineTick"] <= cut < tick(q2["receivedAtUtc"])
        previous_cut = cut
        f = row["forecast"]
        assert f["requestId"] == ctx["requestId"] == fixture_case["requestId"]
        assert f["asOfTick"] == cut and f["sourceAvailableTick"] == source
        assert f["observerReceivedTick"] == source+fixture_case["capture"]["observerReceivedOffset"]
        assert f["observedPayloadSha256"] == sha(fixture_case["capture"]["rawPayload"].encode())
        assert f["evidencePpm"] == (None if vecs[i] is None else dict(zip(keys, vecs[i], strict=True)))
    return report


def causal_cases(canonical):
    want = {"absent": "missingAtDeadline", "future": "missingAtDeadline", "before-deadline": None,
            "after-deadline": "lateReceipt", "at-request": None, "before-request": "receiptBeforeRequest",
            "neighbor-input": "identityMismatch", "after-frame": "identityMismatch",
            "same-prices-other-line": "identityMismatch", "other-build-contract": "identityMismatch",
            "wrong-task": "identityMismatch", "bad-vector": "invalidDistribution"}
    output = {}
    for sample, reason in want.items():
        raw = output[sample] = same(sample)
        report = json.loads(raw)
        f = report["candidates"][1].pop("forecast")
        c = canonical["candidates"][1]["forecast"]
        assert all(f[k] == c[k] for k in ("requestId", "requestTick", "deadlineTick", "sourceAvailableTick", "asOfTick"))
        assert f["abstainReason"] == reason
        if reason is None:
            assert f["evidenceStatus"] == "eligibleSyntheticEvidence" and f["distributionState"] == "valid"
            assert f["evidencePpm"] == dict(zip(keys, (999999, 1, 0), strict=True))
        else:
            assert f["evidenceStatus"] == "abstain" and f["evidencePpm"] is None
        if sample in ("future", "absent"):
            assert f["distributionState"] == "not-observed"
            assert all(f[k] is None for k in ("observerReceivedTick", "latencyTicks", "sourceAgeTicks", "observedPayloadSha256"))
        elif sample == "before-deadline":
            assert f["observerReceivedTick"] == f["deadlineTick"] - 1
        elif sample == "after-deadline":
            assert f["observerReceivedTick"] == f["deadlineTick"] + 1
        elif sample == "at-request":
            assert f["observerReceivedTick"] == f["requestTick"]
        elif sample == "before-request":
            assert f["observerReceivedTick"] == f["requestTick"] - 1
        report["candidates"][1]["forecast"] = c
        assert report == canonical, sample  # Even a "very confident" packet can't change native data or another row.
    assert output["future"] == output["absent"]
    assert b"999999" not in output["future"]


def headless_views(path, model):
    for i, aid in enumerate(actions):
        raw = run(preview, headless, path, aid)
        plan = json.loads(raw, parse_float=Decimal)
        assert plan["kind"] == "omarchySameRunSyntheticPaperPlan" and plan["actionId"] == aid
        assert plan["syntheticOnly"] and not plan["controlsAvailable"] and plan["reportSha256"] == canon
        assert plan["priorRevision"] == i and plan["priorSnapshotSha256"] == prior_hashes[i]
        assert plan["forecastInputSha256"] == model["candidates"][i]["inputSha256"]
        assert plan["runId"] == model["runId"] and plan["epoch"] == model["epoch"]
        (window,) = plan["initialWindows"]
        assert window["role"] == "sameRunPaper" and "Separate authored forecast" in window["body"]
        assert "The forecast did not affect paper execution" in window["body"]
        assert "quote line 2, sequence 2" in window["body"]
        rule = window["recordedNativeRule"]
        assert rule["percent"] == (0, 100, None)[i]
        assert rule["disposition"] == ("Block", "Pass", "Not evaluated")[i]
        forecast = window["recordedForecast"]
        if vecs[i] is None:
            assert forecast["abstainReason"] == "lateReceipt" and forecast["rows"] == [] and "No outcome distribution shown" in window["body"]
        else:
            assert forecast["abstainReason"] is None
            for label, ppm, bar in zip(labels, vecs[i], forecast["rows"], strict=True):
                percent = Decimal(ppm) / 10_000
                assert (bar["label"], bar["probabilityPpm"], bar["percent"], bar["barFraction"]) == (
                    label, ppm, percent, Decimal(ppm) / 1_000_000)
                assert bar["barText"] == f"{percent}%"
        (out / f"same-run-paper-plan-{aid}.json").write_bytes(raw)
        assert run(preview, headless, path, aid) == raw


def verify_gtk(path, bad, directory):
    live = dict(os.environ)
    live.pop("WAYLAND_DISPLAY", None)
    live.pop("WAYLAND_SOCKET", None)
    run(preview, gtk, path, actions[0], env=live, code=3, error=b"no GTK initialization was attempted")
    compiler = shutil.which("cc")
    if sys.platform != "linux" or compiler is None:
        print("SKIP: same-run fake GTK process gate needs a local Linux C compiler; no GTK process tested.")
        return
    env = mock_env(compiler, directory / "gtk")
    incomplete = mock_env(compiler, directory / "gtk-no-bars", missing_bars=True)
    for i, aid in enumerate(actions):
        trace = run(preview, gtk, path, aid, env=env)
        assert trace == run(preview, gtk, path, aid, env=env)  # Fresh process.
        t = trace.decode()
        assert t.startswith("backend:wayland\ninit\nwindow:1\n") and t.endswith("main\nactivate\npresent:1\ndestroy\nquit\nmain-return:0\n")
        assert t.count("window:") == t.count("show:") == t.count("present:") == 1
        assert f"Candidate: {aid}" in t and "Separate authored forecast:" in t and "Separate native paper rule:" in t
        assert "UNEXPECTED" not in t and "set-label:" not in t
        bars = re.findall(r"(?m)^bar:(\d+)$", t)
        expected_forecast = vecs[i] or ()
        expected_fractions = [Decimal(p)/1_000_000 for p in expected_forecast]
        expected_text = [f"{Decimal(p)/10000}%" for p in expected_forecast]
        if i < 2:
            expected_fractions.append(Decimal(i))
            expected_text.append(f"{100*i}%")
        assert len(set(bars)) == len(bars) == len(expected_text)
        for bid, fraction, text in zip(bars, expected_fractions, expected_text, strict=True):
            assert f"fraction:{bid}:{fraction:.9f}\n" in t and f"text:{bid}:{text}\n" in t and f"show-text:{bid}:1\n" in t
        if i == 1:
            assert all(f"label<{label}>" not in t for label in labels) and "No outcome distribution shown." in t
        if i == 2:
            assert "Not evaluated: Earlier native disposition: workingOrderExists." in t
        run(preview, gtk, path, aid, env=incomplete, code=3, error=b"no display initialized")
    run(preview, gtk, bad, actions[0], env=env, code=1, error=b"exact canonical")
    run(preview, gtk, path, "unknown", env=env, code=1, error=b"exact same-run candidate")
    print("PASS: actual fake GTK process bars, separate hard-rule heading, no bar for abstained/N/A, no timer or repin.")


def verifier_refusals(directory, report_file):
    bad = directory / "bad"
    good = report_file.read_bytes()
    candidates = json.loads(good)
    swap = candidates["candidates"]
    swap[0]["forecast"], swap[1]["forecast"] = swap[1]["forecast"], swap[0]["forecast"]
    for changed in (good[:-1], good+b" ", good.replace(b'"controlsAvailable":false', b'"controlsAvailable":true'),
                    good.replace(b"500000", b"499999", 1), compact(candidates)+b"\n"):
        bad.write_bytes(changed)
        run(preview, headless, bad, actions[0], code=1, error=b"exact canonical")
    for unknown in ("", "Too-large", "too-large ", "--pin"):
        run(preview, headless, report_file, unknown, code=1, error=b"exact same-run candidate")
    run(preview, headless, report_file, code=2, error=b"Usage")
    run(preview, headless, report_file, actions[0], "--sha256", canon, code=2, error=b"Usage")
    same("RECorDed", code=1, error=b"exact sealed same-run sample")
    for i, original in enumerate((quotes, scenario, policy, receipts)):
        filenames = [quotes, scenario, policy, receipts]
        bad.write_bytes(original.read_bytes() + b" ")
        filenames[i] = bad
        same(ins=filenames, code=1, error=(b"mismatch" if i < 2 else b"exact"))
    # Repinning a different quote/scenario/policy set together is still refused.
    q = directory / "renamed-quotes"
    s = directory / "renamed-scenario"
    p = directory / "renamed-policy"
    q.write_bytes(quotes.read_bytes().replace(b"100.02", b"100.03", 1))
    content = json.loads(scenario.read_bytes())
    s.write_bytes(compact(dict(content, quoteSha256=sha(q.read_bytes()))))
    content = json.loads(policy.read_bytes())
    p.write_bytes(compact(dict(content, quoteSha256=sha(q.read_bytes()), scenarioSha256=sha(s.read_bytes()))))
    same(ins=(q, s, p, receipts), code=1, error=b"exact independent")
    return bad


def pull_parity(directory, report):
    config = directory / "no-feed.config"
    config.write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    project = root / "tests/hosts/SameRunPaperParity/SameRunPaperParity.csproj"
    d = directory / "parity-build"
    build = run("build", project, "-c", "Release", "--artifacts-path", d, "--configfile", config,
                "--warnaserror", "-p:UseSharedCompilation=false", f"-p:SnapshotReleaseDirectory={replay.parent}", timeout=80)
    assert b"0 Warning(s)" in build and b"0 Error(s)" in build
    dll = d / "bin/SameRunPaperParity/release/SameRunPaperParity.dll"
    assert run(dll, replay, quotes, scenario, policy, "same-quote").startswith(b"PASS same-quote: 3")
    native = json.loads(scenario.read_bytes())
    native["actions"][-1] = dict(native["actions"][-2], units=3)
    conflicting = directory / "conflict-scenario"
    conflicting.write_bytes(compact(native))
    conflict_policy = directory / "conflict-policy"
    conflict_policy.write_bytes(compact(dict(json.loads(policy.read_bytes()), scenarioSha256=sha(conflicting.read_bytes()))))
    assert run(dll, replay, quotes, conflicting, conflict_policy, "fault").startswith(b"PASS fault: 2")
    bad_tail = directory / "tail-tape"
    bad_tail.write_bytes(quotes.read_bytes()+b"{}\n")
    tail_scenario = directory / "tail-scenario"
    tail_scenario.write_bytes(compact(dict(json.loads(scenario.read_bytes()), quoteSha256=sha(bad_tail.read_bytes()))))
    tail_policy = directory / "tail-policy"
    tail_policy.write_bytes(compact(dict(json.loads(policy.read_bytes()), quoteSha256=sha(bad_tail.read_bytes()),
                                         scenarioSha256=sha(tail_scenario.read_bytes()))))
    assert run(dll, replay, bad_tail, tail_scenario, tail_policy, "tail-fault").startswith(b"PASS tail-fault: 3")
    assert run(dll, "--quote-binding", preview, report, "accept") == b"PASS quote binding: accept\n"
    cases = (
        ("line", 7, "same candidate and prior frame"),
        ("receivedTick", None, "same candidate and prior frame"),
        ("eventTick", None, "same bound native quote clock"),
        ("eventTick", None, "Invalid bound native quote clock"),
        ("result", "marketHalted", "Invalid bound native quote clock"),
    )
    for i, (field, val, message) in enumerate(cases):
        data = json.loads(report.read_bytes())
        candidate = data["candidates"][1]
        quote = candidate["input"]["quote"]
        if field == "receivedTick":
            val = quote[field] - 1
        if field == "eventTick":
            val = quote[field] + 1 if i == 2 else quote["receivedTick"] + 1
        quote[field] = val
        candidate["inputSha256"] = sha(compact(candidate["input"]))
        changed = directory / f"below-pin-{i}.json"
        changed.write_bytes(compact(data))
        assert run(dll, "--quote-binding", preview, changed, message).startswith(b"PASS quote binding:")
    # Rebind the inner digests so each contradiction reaches its causal check.
    for fault in ("different-predecessor", "same-quote-wrong-opener", "wrong-reservation", "wrong-rejected-order"):
        data = json.loads(report.read_bytes())
        first, opening, blocked = data["candidates"]
        reason = "recorded blocking order"
        if fault == "different-predecessor":
            before = blocked["prior"]
            before["snapshot"]["state"]["workingOrderId"] = "paper-other"
            before["snapshotSha256"] = sha(compact(before["snapshot"]))
            blocked["input"]["priorSnapshotSha256"] = before["snapshotSha256"]
            reason = "one consecutive native chain"
        elif fault == "same-quote-wrong-opener":
            order = first["paperRule"]["orderId"]
            opening["input"]["action"]["orderId"] = opening["paperRule"]["orderId"] = order
        elif fault == "wrong-reservation":
            opening["paperRule"]["reservedBuyAfter"] -= 1
        else:
            order = opening["paperRule"]["orderId"]
            blocked["input"]["action"]["orderId"] = blocked["paperRule"]["orderId"] = order
        for row in (opening, blocked):
            row["inputSha256"] = sha(compact(row["input"]))
        changed = directory / (fault+".json")
        changed.write_bytes(compact(data))
        assert run(dll, "--quote-binding", preview, changed, reason).startswith(b"PASS quote binding:")
    print("PASS: four contradictory blocking-order associations refused beneath the public artifact pin.")
    print("PASS: verified Release parity host sees native published action only; rebound, stale, conflict and terminal agree.")
    print("PASS: actual detail binding rejects recomputed contradictory candidates below the outer file pin.")


def main():
    require_release_inventory()
    raw = same()
    model = exact_native(raw)
    causal_cases(model)
    path = out / "synthetic-same-run-paper.json"
    path.write_bytes(raw)
    headless_views(path, model)
    with tempfile.TemporaryDirectory(prefix="same-run-paper-", dir=out.parent) as name:
        folder = Path(name)
        bad = verifier_refusals(folder, path)
        verify_gtk(path, bad, folder)
        pull_parity(folder, path)
    print("PASS: same-run prior native frames, immutable context digests, strict forecast cut, rule/forecast independence.")


if __name__ == "__main__":
    main()
