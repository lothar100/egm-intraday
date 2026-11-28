"""Exercise the actual CLI observation boundary and compare its scorer with the frozen .NET study."""
from copy import deepcopy
from decimal import Decimal as D
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_strategy_exit_audit import FIXTURES, PROTOCOL_SHA, check, digest, good, run, ticks

MODE = "strategy-selector-report"
NAMES = ["noTrade", "fixedEntry", "trailingBid"]
PINS = {"frozen": "90c3cc7678df7d30521a384fd55c60937c51df6881ee4db6215637559447282f",
        "stress": "87c017bda1d04ffd340c00996b14992c6232174deaa0548b5b59f60f1e5c6666"}
CONTRACT = ("two-ready-bids-v1|receiptOffsetTicks<20000000|physical-order|"
            "last-2-consecutive-ready-bidCents:rising=trailingBid,flat=fixedEntry,otherwise=noTrade")


def canonical(value):
    return json.dumps(value, separators=(",", ":")).encode()


def exact_scores(report, legacy):
    check(legacy["inputSha256"] == report["inputSha256"] and
          [s["id"] for s in report["sessions"]] == [s["id"] for s in legacy["sessions"]], "session keys")
    for row, old in zip(report["sessions"], legacy["sessions"], strict=True):
        arms = {a["arm"]: a for a in old["arms"]}
        net = row["outcome"]["resolvedNet"]
        check(row["split"] == old["split"] and
              row["outcome"] == arms[row["decision"]["selectedArm"]], "selected full arm differs from frozen scorer")
        controls = row["controls"]
        check([c["constantArm"] for c in controls] == NAMES, "constant policy keys")
        for c in controls:
            arm = arms[c["constantArm"]]
            base = arm["resolvedNet"]
            check(c["outcome"] == arm and c["selectedMinusControl"] ==
                  (None if None in (net, base) else net - base), "arm identity, exposure, costs or delta")
        obs = row["decision"]["observations"]
        check(all(list(o) == ["receiptOffsetTicks", "ready", "bidCents"] and
                  0 <= o["receiptOffsetTicks"] < 20_000_000 and o["ready"] == (o["bidCents"] is not None)
                  for o in obs) and digest(canonical(obs)) == row["decision"]["observationSha256"], "input wire/hash")
    check([t["split"] for t in report["splits"]] == ["dev", "eval"], "cohorts")
    for t in report["splits"]:
        rows = [r for r in report["sessions"] if r["split"] == t["split"]]
        os = [r["outcome"] for r in rows]
        s = t["selected"]
        subtotal = sum(o["resolvedNet"] for o in os if o["resolvedNet"] is not None)
        unres = sum(o["resolvedNet"] is None for o in os)
        check(t["sessionCount"] == s["sessionCount"] == len(rows) and
              t["abstentions"] == sum(o["arm"] == "noTrade" for o in os) and
              (t["fills"], t["feesPaid"], t["slippagePaid"]) ==
              tuple(sum(o[k] for o in os) for k in ["fillCount", "feesPaid", "slippagePaid"]) and
              t["sessionsWithOpenExposure"] == unres == s["unresolvedSessions"] and
              s["resolvedSessions"] == len(rows)-unres and s["resolvedOnlySubtotal"] == subtotal and
              s["completeNet"] == (None if unres else subtotal) and
              (s["attempts"], s["entries"], s["exits"]) ==
              tuple(sum(o[k] is not None for o in os) for k in ["intent", "entry", "exit"]), "selected tally")
        check([c["constantArm"] for c in t["comparisons"]] == NAMES, "paired controls")
        for c in t["comparisons"]:
            index = NAMES.index(c["constantArm"])
            complete = [r["controls"][index]["selectedMinusControl"] for r in rows]
            omit = [r["id"] for r, v in zip(rows, complete, strict=True) if v is None]
            subtotal = sum(v for v in complete if v is not None)
            check(c["sessionCount"] == len(complete) and c["bothResolvedSessions"] == len(complete)-len(omit)
                  and c["unresolvedSessionIds"] == omit and c["bothResolvedOnlySubtotal"] == subtotal
                  and c["completeNetDifference"] == (None if omit else subtotal), "matched denominators")


def verify(dll, evidence):
    reports = {}
    for key, path in FIXTURES.items():
        proc = run(dll, MODE, path)
        r = good(proc)
        check(digest(proc.stdout) == PINS[key] and run(dll, MODE, path, "America/New_York").stdout == proc.stdout,
              "unstable regression report")
        check(r["syntheticOnly"] and not r["rankingsComputed"] and r["kind"] == "syntheticStrategySelectorReport" and
              r["schemaVersion"] == 1 and r["inputSha256"] == digest(path.read_bytes()) and
              r["protocolSha256"] == PROTOCOL_SHA and r["policyContract"] == CONTRACT and
              r["policySha256"] == digest(CONTRACT.encode()) and r["policy"] == "two-ready-bids-v1" and
              r["cutoffExclusiveTicks"] == 20_000_000 and r["feePerFill"] == r["slippagePerFill"] == D(".01") and
              r["quoteAgeMs"] == 250, "provenance")
        exact_scores(r, good(run(dll, "strategy-study", path)))
        reports[key] = r
        if evidence:
            with (evidence / f"strategy-selector-{key}.json").open("xb") as out:
                out.write(proc.stdout)

    stress = json.loads(FIXTURES["stress"].read_bytes())
    trio = [r for r in reports["stress"]["sessions"] if r["id"].startswith("eval-reopen-")]
    decisions = [r["decision"] for r in trio]
    check(len(trio) == 3 and decisions[0] == decisions[1] == decisions[2] and
          decisions[0]["selectedArm"] == "trailingBid" and decisions[0]["observations"] ==
          [dict(receiptOffsetTicks=t, ready=True, bidCents=c) for t, c in [(0, 10000), (10000000, 10002)]],
          "same causal tape must make identical choices")
    check([r["outcome"]["resolvedNet"] for r in trio] == [D(".06"), D(".06"), None] and
          trio[-1]["outcome"]["remainingUnits"] == 1 and trio[-1]["outcome"]["lastObservedMark"]["netLiquidationPnl"] ==
          D(".06") and all(c["selectedMinusControl"] is None for c in trio[-1]["controls"]), "mark substituted for net")
    # Deliberately leak the final normalized receipt in a TEST-ONLY observation to prove this family detects leakage.
    leaking = [dict(observations=decisions[0]["observations"],
                    illicitFinalReceipt=ticks(s["quotes"][-1]["receivedAtUtc"])-ticks(s["startAtUtc"]))
               for s in stress["sessions"] if s["id"].startswith("eval-reopen-")]
    check([x["illicitFinalReceipt"] for x in leaking] == [99_999_999, 100_000_000, 100_000_001] and
          len({digest(canonical(x)) for x in leaking}) == 3, "insensitive adversarial control")
    with TemporaryDirectory() as temp:
        path = Path(temp) / "variant.json"
        def evaluate(fixture, index=1):
            path.write_text(json.dumps(fixture))
            r = good(run(dll, MODE, path))
            exact_scores(r, good(run(dll, "strategy-study", path)))
            return r["sessions"][index]

        # Two positive controls alter only an in-window price; all three routing branches are reachable.
        for bid, expected in [(100.00, "fixedEntry"), (99.99, "noTrade")]:
            m = deepcopy(stress)
            m["sessions"][1]["quotes"][1]["bid"] = bid
            d = evaluate(m)["decision"]
            check(d["observationSha256"] != decisions[0]["observationSha256"] and d["selectedArm"] == expected,
                  "in-window sensitivity")
        # Change only final receipt across whole-manifest runs; compare the decision, not report metadata.
        m = deepcopy(stress)
        q = m["sessions"][1]["quotes"][-1]
        q["receivedAtUtc"] = "2026-01-06T15:00:25.0000001Z"
        row = evaluate(m)
        check(row["decision"] == decisions[0] and row["outcome"]["resolvedNet"] is None, "different future changed choice")
        # The older SOURCE event is identical; only receipt crosses the decision boundary, one tick at a time.
        for end, admitted in [("16.9999999", True), ("17.0000000", False), ("17.0000001", False)]:
            m = deepcopy(stress)
            qs = m["sessions"][1]["quotes"]
            qs[1].update(receivedAtUtc=f"2026-01-06T15:00:{end}Z", eventAtUtc="2026-01-06T15:00:16.9900000Z")
            # On/after cutoff, retain two tied late rows in valid receipt order.
            qs[2]["receivedAtUtc"] = "2026-01-06T15:00:17.0000001Z"
            d = evaluate(m)["decision"]
            check(len(d["observations"]) == 1+admitted and
                  d["selectedArm"] == ("trailingBid" if admitted else "noTrade"), "receipt tick boundary")
        # Equal receipt times preserve PHYSICAL order. Reverse payloads, not sequence validity.
        for bids, selected in [([99.99, 100.01], "trailingBid"), ([100.01, 99.99], "noTrade")]:
            m = deepcopy(stress)
            qs = m["sessions"][1]["quotes"]
            for q, bid in zip(qs[:2], bids, strict=True):
                q.update(receivedAtUtc="2026-01-06T15:00:16.0Z", eventAtUtc="2026-01-06T15:00:16.0Z", bid=bid)
            d = evaluate(m)["decision"]
            check([x["receiptOffsetTicks"] for x in d["observations"]] == [10_000_000]*2 and
                  [x["bidCents"] for x in d["observations"]] == [round(100*b) for b in bids] and
                  d["selectedArm"] == selected, "equal receipt tie")
        # A blocked physical row cannot be skipped to combine two ready bids across the interruption.
        m = deepcopy(stress)
        qs = m["sessions"][1]["quotes"]
        qs[1]["marketStatus"] = "halted"
        qs[2].update(receivedAtUtc="2026-01-06T15:00:16.9Z", eventAtUtc="2026-01-06T15:00:16.9Z")
        d = evaluate(m)["decision"]
        check([o["bidCents"] for o in d["observations"]] == [10000, None, 10004] and
              d["selectedArm"] == "noTrade", "blocked observation reset")
        qs[3].update(receivedAtUtc="2026-01-06T15:00:16.95Z", eventAtUtc="2026-01-06T15:00:16.95Z")
        check(evaluate(m)["decision"]["selectedArm"] == "trailingBid", "two consecutive ready arrivals recover")
        # Empty input is legitimate. Constant arm can remain open while selected abstains.
        m = deepcopy(stress)
        qs = m["sessions"][3]["quotes"]
        for q in qs[:2]:
            q.update(receivedAtUtc="2026-01-06T15:00:47.0Z", eventAtUtc="2026-01-06T15:00:47.0Z")
        row = evaluate(m, 3)
        check(row["decision"] == dict(observations=[], observationSha256=digest(b"[]"), selectedArm="noTrade") and
              row["outcome"]["resolvedNet"] == 0 and row["controls"][1]["outcome"]["remainingUnits"] == 1 and
              row["controls"][1]["selectedMinusControl"] is None, "empty prefix or one-sided null")
        # IDs, split and absolute time are scorer metadata, not features. Shift all UTC strings by one day.
        m = json.loads(json.dumps(stress).replace("2026-01-06T", "2026-01-07T"))
        m["sessions"][1].update(id="renamed", split="dev")
        check(evaluate(m)["decision"] == decisions[0], "metadata leaked into decision")
        # Input must validate fully before any stdout, even for damage only at the end.
        m["sessions"][-1]["quotes"][-1]["instrument"] = "WRONG"
        path.write_text(json.dumps(m))
        p = run(dll, MODE, path)
        check(p.returncode == 1 and not p.stdout and b"failed" in p.stderr, "published invalid fixture")
        for argv in ([MODE], [MODE, str(path), "extra"]):
            p = subprocess.run(["dotnet", dll, *argv], capture_output=True, timeout=10)
            check(p.returncode == 2 and not p.stdout and f"Usage: Egm.Replay {MODE}".encode() in p.stderr, "CLI usage")
    print("PASS: one causal receipt-only selection per session; exact constant controls, negative/positive leak tests, matched nulls")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
