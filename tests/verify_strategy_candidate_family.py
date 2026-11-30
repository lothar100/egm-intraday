"""Independent opt-in proof; does not alter any retained acceptance roster."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import strategy_candidate_family as family
from paper_clocked_pilot import runtime_inventory

CASES = {
    "frozen": ("synthetic-strategy-study-v1.json", "90c3cc7678df7d30521a384fd55c60937c51df6881ee4db6215637559447282f"),
    "stress": ("synthetic-strategy-exit-stress-v1.json", "87c017bda1d04ffd340c00996b14992c6232174deaa0548b5b59f60f1e5c6666"),
}


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def cli(*tail, status=0):
    r = subprocess.run([sys.executable, "-EB", ROOT / "ops/strategy_candidate_family.py", *tail],
                       timeout=30, capture_output=True)
    assert r.returncode == status, (tail, r.returncode, r.stdout[:200], r.stderr[:500])
    if status:
        assert not r.stdout and r.stderr
        return None
    assert not r.stderr
    return json.loads(r.stdout)


def selector(release, host, case):
    dn = subprocess.run([host, release / "Egm.Replay.dll", "strategy-selector-report", ROOT / "fixtures" / CASES[case][0]],
                        capture_output=True, timeout=15, env={"PATH": "/usr/bin:/bin", "LANG": "C", "TZ": "UTC"})
    assert dn.returncode == 0 and not dn.stderr and sha(dn.stdout) == CASES[case][1]
    return dn.stdout


def cents(value):
    return None if value is None else format(Decimal(value), ".2f")


def choice(observations, threshold, below):
    eligible = [v for v in observations if v["receiptOffsetTicks"] < 20_000_000]
    if len(eligible) < 2:
        return "noTrade"
    left, right = eligible[-2:]
    if not left["ready"] or not right["ready"] or right["bidCents"] < left["bidCents"]:
        return "noTrade"
    return "trailingBid" if right["bidCents"] - left["bidCents"] >= threshold else below


def oracle(receipt, raw, case):
    s = json.loads(raw, parse_float=Decimal)
    assert receipt["verifiedNativeChildren"] == 1 and receipt["selectorReportSha256"] == CASES[case][1]
    assert not (receipt["rankingsComputed"] or receipt["promotionAllowed"] or receipt["blindHoldout"])
    observations = {}
    for entry in receipt["attempts"]:
        threshold, lower = entry["thresholdCents"], entry["belowThresholdArm"]
        if entry["rejection"] is not None:
            assert entry["status"] == "rejected" and entry["outcome"] is None and entry["evaluationId"] is None
            continue
        assert entry["status"] == "evaluated" and len(entry["evaluationId"]) == 64
        outcome = entry["outcome"]
        expected_rows = {}
        assert [x["sessionId"] for x in outcome["sessions"]] == [x["id"] for x in s["sessions"]]
        for src, row in zip(s["sessions"], outcome["sessions"], strict=True):
            actual = choice(src["decision"]["observations"], threshold, lower)
            records = {a["constantArm"]: a["outcome"] for a in src["controls"]}
            picked = records[actual]
            value = picked["resolvedNet"]
            assert row["split"] == src["split"] and row["selectedArm"] == actual
            assert row["abstained"] is (actual == "noTrade") and row["attempted"] is (picked["intent"] is not None)
            assert row["fills"] == picked["fillCount"] and row["remainingUnits"] == picked["remainingUnits"]
            assert row["resolvedNet"] == cents(value) and all(row[k] == cents(picked[k])
                   for k in ("feesPaid", "slippagePaid", "cashMovement"))
            differences = {}
            for bench in ("fixedEntry", "noTrade"):
                base = records[bench]["resolvedNet"]
                differences[bench] = None if base is None or value is None else Decimal(value) - Decimal(base)
            assert row["comparisons"] == {k: cents(v) for k, v in differences.items()}
            if (threshold, lower) == (1, "fixedEntry"):
                assert actual == src["decision"]["selectedArm"] and picked == src["outcome"]
            expected_rows[src["id"]] = row, differences
        for split in outcome["splits"]:
            rows = [(r, d) for r, d in expected_rows.values() if r["split"] == split["split"]]
            assert split["sessions"] == len(rows)
            assert split["abstentions"] == sum(r["abstained"] for r, _ in rows)
            assert split["unresolvedSelectedSessions"] == sum(r["resolvedNet"] is None for r, _ in rows)
            for bench in ("fixedEntry", "noTrade"):
                vals = [d[bench] for _, d in rows if d[bench] is not None]
                expected = dict(total=len(rows), bothResolved=len(vals),
                                unresolvedSessionIds=[r["sessionId"] for r, d in rows if d[bench] is None],
                                matchedResolvedOnlySubtotal=cents(sum(vals)) if vals else None,
                                completeMatchedNet=cents(sum(vals)) if vals and len(vals) == len(rows) else None)
                assert split["comparisons"][bench] == expected
                if case == "stress" and (threshold, lower, split["split"], bench) == (3, "noTrade", "eval", "fixedEntry"):
                    assert (expected["bothResolved"], expected["total"], expected["matchedResolvedOnlySubtotal"],
                            expected["completeMatchedNet"]) == (3, 9, "-0.18", None)
        observations[(threshold, lower)] = dict(digest=outcome["observedChoiceSequenceSha256"], rows=expected_rows)
    assert set(observations) == {(t, a) for t in range(1, 4) for a in ("fixedEntry", "noTrade")}
    assert observations[1, "fixedEntry"]["digest"] == observations[1, "noTrade"]["digest"]
    assert observations[1, "fixedEntry"]["rows"] == observations[1, "noTrade"]["rows"]
    if case == "frozen":
        for k, o in observations.items():
            rows = o["rows"]
            assert rows["eval-chop"][0]["selectedArm"] == ("trailingBid" if k[0] == 1 else k[1])
            assert rows["eval-halt"][0]["selectedArm"] == ("trailingBid" if k[0] <= 2 else k[1])
            assert rows["dev-gap"][0]["selectedArm"] == "trailingBid"
    else:
        for k, o in observations.items():
            rows = o["rows"]
            sequence = [rows["eval-reopen-" + x][0] for x in ("before", "at", "after")]
            assert len({r["selectedArm"] for r in sequence}) == 1
            assert [r["resolvedNet"] for r in sequence] == (
                ["0.00", "0.00", "0.00"] if k == (3, "noTrade") else ["0.06", "0.06", None])


def pure():
    rr = family.route
    ro = lambda x, ready, price: (x, ready, price)
    for t in (1, 2, 3):
        for below in ("fixedEntry", "noTrade"):
            assert rr([ro(0, True, 10000), ro(0, True, 10000)], t, below) == below
            assert rr([ro(0, True, 10000), ro(0, True, 9999)], t, below) == "noTrade"
            assert rr([ro(0, True, 10000), ro(0, False, None), ro(0, True, 10003)], t, below) == "noTrade"
            assert rr([ro(0, True, 10000), ro(1, True, 10001), ro(2, False, None)], t, below) == "noTrade"
            assert rr([ro(0, True, 10000)], t, below) == "noTrade"
            assert rr([ro(0, True, 10000), ro(0, True, 10003)], t, below) == "trailingBid"
    for at in (20_000_000, 20_000_001):
        raw = [{"receiptOffsetTicks": 0, "ready": True, "bidCents": 10000},
               {"receiptOffsetTicks": at, "ready": True, "bidCents": 10003}]
        digest = sha(json.dumps(raw, separators=(",", ":")).encode("ascii"))
        try:
            family.verified_prefix({"decision": {"observations": raw, "observationSha256": digest}})
        except ValueError:
            pass
        else:
            raise AssertionError("an out-of-prefix row reached family routing")
    print("PASS policy-only vectors, strict cutoff, physical tie order, blocked/missing and negative", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("release_a", type=Path)
    p.add_argument("release_b", type=Path)
    p.add_argument("dotnet", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    out, ra, rb, host = a.output.resolve(), a.release_a.resolve(strict=True), a.release_b.resolve(strict=True), a.dotnet
    assert out.is_absolute() and not out.is_relative_to(ROOT) and ra != rb and host.is_absolute()
    out.mkdir(mode=0o700)
    for filename in ("release-manifest.json", "release.sha256", "Egm.Replay.dll", "Egm.Snapshot.dll",
                     "Egm.Replay.deps.json", "Egm.Replay.runtimeconfig.json"):
        assert (ra / filename).read_bytes() == (rb / filename).read_bytes(), filename
    mb = (ra / "release-manifest.json").read_bytes()
    m = json.loads(mb)
    base = dict(schemaVersion=1, profile="synthetic-strategy-candidate-family-v1", parentVersionSha256=None,
                sourceCommit=m["gitCommit"], sourceTree=m["gitTree"], wrapperSha256=cli("wrapper-pin")["wrapperSha256"],
                releaseSha256=sha((ra / "release.sha256").read_bytes()), releaseManifestSha256=sha(mb),
                runtimeHostSha256=sha(host.read_bytes()), runtimeInventorySha256=runtime_inventory(host))
    pure()

    def sealed(name, **params):
        plan = out / (name + ".json")
        plan.write_bytes(canon(base | dict(case="frozen", seed=0, proposals=12, attemptBudget=10, admissionCap=6) | params))
        bundle = out / (name + "-seal")
        pin = sha(plan.read_bytes())
        result = cli("seal", plan, pin, bundle)
        raw = (bundle / family.SEAL).read_bytes()
        assert result["sealSha256"] == sha(raw) and json.loads(raw)["originalPlanSha256"] == pin
        return plan, bundle, sha(raw), json.loads(raw)

    old_seals = []
    for case in CASES:
        plan, bundle, pin, record = sealed(case, case=case)
        old_seals.append((plan, bundle, pin, record))
        assert record["admitted"] == 6
        assert [(r["thresholdCents"], r["belowThresholdArm"]) for r in record["attempts"][:6]] == [
            (1, "fixedEntry"), (1, "noTrade"), (2, "fixedEntry"), (2, "noTrade"), (3, "fixedEntry"), (3, "noTrade")]
        assert [r["rejection"] for r in record["attempts"]] == [None]*6 + ["duplicateRecipe"]*4 + ["attemptBudget"]*2
        assert [r["duplicateOfAttempt"] for r in record["attempts"][6:10]] == [r["attemptId"] for r in record["attempts"][:4]]
        clone = out / ("resealed-" + case)
        assert cli("seal", plan, sha(plan.read_bytes()), clone)["sealSha256"] == pin
        independent = selector(ra, host, case)
        dest = out / (case + "-terminal")
        terminal = cli("evaluate", bundle, pin, rb, host, dest)["terminalSha256"]
        assert cli("inspect", dest, pin)["status"] == "terminalUnverified"
        assert (dest / family.REPORT).read_bytes() == independent
        received = out / (case + "-received")
        shutil.copytree(dest, received)
        with patch.object(family, "child_report", side_effect=AssertionError("readback child")):
            assert family.inspect(received, pin, terminal) == cli("inspect", received, pin, "--terminal-sha", terminal)
        result = cli("inspect", received, pin, "--terminal-sha", terminal)
        oracle(result, independent, case)
        assert cli("evaluate", bundle, pin, rb, host, dest, status=2) is None
        assert cli("inspect", dest, pin, "--terminal-sha", "0"*64, status=2) is None
        (received / family.TERMINAL).write_bytes(canon(result | {"verifiedNativeChildren": 0}))
        cli("inspect", received, pin, "--terminal-sha", sha((received / family.TERMINAL).read_bytes()), status=2)
        print(f"PASS {case}: genuine pinned same-session native controls and all six variant denominators", flush=True)
    # Swap genuine, independently pinned other-case bytes into a complete bundle.
    mixed = out / "mixed-native-case"
    shutil.copytree(out / "frozen-terminal", mixed)
    (mixed / family.REPORT).write_bytes((out / "stress-terminal" / family.REPORT).read_bytes())
    frozen_pin = old_seals[0][2]
    terminal = json.loads((mixed / family.TERMINAL).read_bytes())
    terminal["selectorReportSha256"] = CASES["stress"][1]
    replacement = canon(terminal)
    (mixed / family.TERMINAL).write_bytes(replacement)
    cli("inspect", mixed, frozen_pin, "--terminal-sha", sha(replacement), status=2)
    plan, bundle, pin, record = old_seals[0]
    rawplan = plan.read_bytes()
    bad_plan = out / "bad-plan"
    bad_plan.write_bytes(rawplan.replace(b'"seed":0', b'"seed":true,"seed":0'))
    cli("seal", bad_plan, sha(bad_plan.read_bytes()), out / "bad-plan-dir", status=2)
    cli("seal", plan, "0"*64, out / "bad-plan-pin", status=2)
    assert not (out / "bad-plan-dir").exists() and not (out / "bad-plan-pin").exists()
    malformed = out / "malformed-seal"
    malformed.mkdir(mode=0o700)
    tampered = record | {"attempts": record["attempts"][1:] + record["attempts"][:1]}
    (malformed / family.SEAL).write_bytes(canon(tampered))
    cli("evaluate", malformed, sha(canon(tampered)), rb, host, out / "bad-seal", status=2)
    assert not (out / "bad-seal").exists()
    rotated = sealed("rotate", seed=7, admissionCap=1, attemptBudget=12)[3]
    assert [(r["thresholdCents"], r["belowThresholdArm"]) for r in rotated["attempts"][:3]] == [
        (1, "noTrade"), (2, "fixedEntry"), (2, "noTrade")]
    assert [r["rejection"] for r in rotated["attempts"]] == [None] + ["admissionCap"]*5 + ["duplicateRecipe"]*6
    assert rotated["attempts"][7]["duplicateOfAttempt"] == rotated["attempts"][1]["attemptId"]
    for n, params in (("zero-budget", {"attemptBudget": 0}), ("zero-proposals", {"proposals": 0}),
                      ("zero-cap", {"admissionCap": 0})):
        _, zb, zp, zs = sealed(n, **params)
        assert not zs["admitted"]
        d = out / (n + "-terminal")
        v = cli("evaluate", zb, zp, out / "absent-release", out / "absent-dotnet", d)
        assert set(p.name for p in d.iterdir()) == {family.SEAL, family.RESERVED, family.TERMINAL}
        assert cli("inspect", d, zp, "--terminal-sha", v["terminalSha256"])["verifiedNativeChildren"] == 0

    interrupted = out / "interrupted"
    def stop(host, stage, exact_size):
        assert (interrupted / family.RESERVED).is_file() and not (interrupted / family.TERMINAL).exists()
        assert json.loads((interrupted / family.RESERVED).read_bytes())["kind"] == "evaluationReserved"
        raise subprocess.TimeoutExpired("fixture-only boundary", 0)
    try:
        with patch.object(family, "child_report", side_effect=stop):
            family.evaluate(bundle, pin, rb, host, interrupted)
    except subprocess.TimeoutExpired:
        pass
    else:
        raise AssertionError("failure simulation did not stop")
    assert cli("inspect", interrupted, pin)["status"] == "evaluationReservedOutcomeUnknown"
    assert not cli("inspect", interrupted, pin)["physicalChildStartVerified"]
    cli("evaluate", bundle, pin, rb, host, interrupted, status=2)
    bad = out / "bad-release"
    shutil.copytree(rb, bad)
    (bad / "Egm.Snapshot.dll").write_bytes(b"incorrect build bytes")
    with patch.object(family, "child_report", side_effect=AssertionError("failed validation launched a child")):
        for release, runtime in ((bad,host),(rb,out / "dotnet")):
            dest = out / ("no-child-" + str(release == bad))
            try:
                family.evaluate(bundle, pin, release, runtime, dest)
            except (OSError, ValueError):
                pass
            else:
                raise AssertionError("mismatched preflight materials passed")
            assert cli("inspect", dest, pin)["status"] == "evaluationReservedOutcomeUnknown"

    # Test actual owned processes and both EOF conditions; fake executable is never
    # presented through the public runtime preflight or confused with native evidence.
    stage = out / "pipe-test-stage"
    stage.mkdir(mode=0o700)
    for name, source, expected in (
        ("clean", "import sys;sys.stdout.buffer.write(b'ab')", b"ab"),
        ("partial", "import sys;sys.stdout.buffer.write(b'a')", None),
        ("exit", "import sys;sys.stdout.buffer.write(b'ab');sys.exit(3)", None),
        ("stderr", "import sys;sys.stdout.buffer.write(b'ab');sys.stderr.write('unexpected')", None),
        ("excess", "import sys,time;sys.stdout.buffer.write(b'ab');sys.stdout.flush();time.sleep(.1);sys.stdout.buffer.write(b'c')", None),
    ):
        script = stage / name
        script.write_text(f"#!{sys.executable}\n{source}\n", encoding="ascii")
        script.chmod(0o700)
        try:
            value = family.child_report(script, stage, 2)
        except ValueError:
            assert expected is None
        else:
            assert value == expected, name

    # Concurrent CLI writers claim one fresh bundle; never reuse or replace.
    race = out / "race"
    def writer():
        return subprocess.run([sys.executable, "-EB", ROOT / "ops/strategy_candidate_family.py",
                               "seal", plan, sha(plan.read_bytes()), race], timeout=20, capture_output=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        writers = list(pool.map(lambda i: writer(), range(2)))
    assert sorted(w.returncode for w in writers) == [0, 2]
    assert (race / family.SEAL).read_bytes() == (bundle / family.SEAL).read_bytes()
    reserved_race = out / "evaluation-race"
    def contender():
        return subprocess.run([sys.executable, "-EB", ROOT / "ops/strategy_candidate_family.py",
                               "evaluate", bundle, pin, rb, host, reserved_race], timeout=20, capture_output=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        contested = list(pool.map(lambda i: contender(), range(2)))
    assert sorted(w.returncode for w in contested) == [0, 2]
    assert (reserved_race / family.TERMINAL).read_bytes() == (out / "frozen-terminal" / family.TERMINAL).read_bytes()

    print("PASS independent Release pair, unchanged selector fingerprints, exact roster/duplicates/caps, "
          "pinned EOF evidence, verify-only readback, uncertain reservation, co-writer exclusion and tamper refusal",
          flush=True)


if __name__ == "__main__":
    main()
