"""Exercise real paper -> verified saved ledger -> pinned, read-only headless client."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
QUOTES = FIXTURES / "synthetic-quotes.jsonl"
CASES = {"flat": FIXTURES / "synthetic-paper-scenario.json",
         "open": FIXTURES / "synthetic-paper-recap-open-scenario.json"}
PINS = {
    "flat": ("6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b",
             "cc0ee65bda7bca5b07b1fcbf6795b1c15aaa67452966669cfef7a6563d9d08d7",
             "d7285cd2c1d259c34d6dc2c1e7cada4cc7965002f7d212d2af9127342a7ef554"),
    "open": ("d5f8602fcb00c3cb769eddf13f8414d112b5f5012403f92a2c6e541be3eeb962",
             "d37624a64ef4f87f3d8bfc28c6d4f863ec585a9518d06e9617adcb20536c425e",
             "0a080320d073dbd7ed038f3d77a79e16502090d18009c55a9a12c5bf28e0979f"),
}


def h(raw):
    return sha256(raw).hexdigest()


def check(ok, reason):
    if not ok:
        raise AssertionError(reason)


def exact(obj):
    return (json.dumps(obj, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def run(dll, *args, zone="UTC"):
    return subprocess.run(["dotnet", dll, *args], capture_output=True, timeout=10,
                          env=dict(os.environ, TZ=zone, LANG="C", DISPLAY="", WAYLAND_DISPLAY=""))


def good(p):
    check(p.returncode == 0 and not p.stderr and p.stdout.count(b"\n") == 1 and p.stdout.endswith(b"\n"),
          (p.returncode, p.stderr))
    return json.loads(p.stdout)


def bad(p, status, reason):
    check(p.returncode == status and not p.stdout and reason.lower().encode() in p.stderr.lower(),
          (status, reason, p.returncode, p.stderr))


def verify(dll, client, evidence):
    with TemporaryDirectory() as td:
        tmp = Path(td)
        ledger, recap, wrong = (tmp / name for name in ("paper.jsonl", "recap.json", "tampered.json"))
        args = ["--max-quote-age-ms", "250"]
        def rp(scenario, *, raw_ledger=ledger, q=QUOTES, age=args, zone="UTC"):
            return run(dll, "paper-recap", q, "--scenario", scenario, "--ledger", raw_ledger, *age, zone=zone)
        def view(path, pin, *, zone="UTC"):
            return run(client, "--paper-recap", path, "--sha256", pin, zone=zone)
        qscan = run(dll, QUOTES, *args)
        check(qscan.returncode == 0 and not qscan.stderr, qscan.stderr)
        want_gate = Counter(json.loads(line)["result"] for line in qscan.stdout.splitlines())
        builds = {}
        for case, scenario in CASES.items():
            raw = run(dll, "paper", QUOTES, "--scenario", scenario, *args)
            check(raw.returncode == 0 and not raw.stderr, raw.stderr)
            ledger.write_bytes(raw.stdout)
            verified = good(run(dll, "verify-ledger", QUOTES, "--scenario", scenario, "--ledger", ledger, *args))
            rp_result = rp(scenario)
            payload = good(rp_result)
            recap.write_bytes(rp_result.stdout)
            presented = view(recap, PINS[case][1])
            report = good(presented)
            cash = good(run(dll, "cash-report", ledger))
            check(tuple(map(h, (raw.stdout, rp_result.stdout, presented.stdout))) == PINS[case], "Pinned output drift")
            check(rp(scenario, zone="America/New_York").stdout == rp_result.stdout and
                  view(recap, PINS[case][1], zone="America/New_York").stdout == presented.stdout, "Timezone drift")
            check(payload["ledgerSha256"] == verified["ledgerSha256"] == h(raw.stdout) and
                  payload["ledgerByteCount"] == verified["byteCount"] == len(raw.stdout) and
                  payload["quoteSha256"] == h(QUOTES.read_bytes()) and
                  payload["reproductionScenarioSha256"] == h(scenario.read_bytes()), "Artifact provenance")
            check(report["status"] == "endedNotCurrent" and report["readOnly"] and not report["liveAvailable"] and
                  not report["controlsAvailable"] and not report["paper"]["markAvailable"] and
                  "not profit or loss" in report["paper"]["cashLabel"], "An archive appeared live or valued")
            paper = report["paper"]
            check(paper["bookedCash"] == {k: cash[k] for k in ("grossBuyCost", "grossSellProceeds", "netCashMovement")}
                  and paper["actionCount"] == cash["actionCount"] and paper["fillCount"] == cash["fillCount"],
                  "Booked cash/units diverged from real cash report")
            terminal = paper["finalRecordedExposure"]
            check(terminal["heldUnits"] == cash["positionUnits"] and
                  (terminal["workingOrder"] or {}).get("orderId") == cash["workingOrderId"], "Exposure parity")
            gate = report["detail"]["quoteGateCounts"]
            check({x["reason"]: x["count"] for x in gate} == want_gate and
                  sum(x["count"] for x in gate) == report["detail"]["quoteCount"] == 23,
                  "Unequal gates, duplicated same-anchor counts or missing unanchored tail")
            fills = [(x["id"], x["side"], x["units"], x["price"]) for x in paper["simulatedFills"]]
            if case == "flat":
                check(terminal == dict(disposition="flatInReplay", heldUnits=0, workingOrder=None) and
                      paper["bookedCash"]["netCashMovement"] == "0.16" and
                      fills == [("F1", "buy", 2, "100.03"), ("F2", "buy", 1, "100.05"),
                                ("F3", "sell", 3, "100.09")], "Flat completed run differs from expected paper fills")
            else:
                check(terminal == dict(disposition="unresolvedAtReplayEnd", heldUnits=2,
                                       workingOrder=dict(orderId="B", side="buy", outstandingUnits=3, cancelPending=True))
                      and fills == [("F1", "buy", 2, "100.03")] and paper["bookedCash"]["netCashMovement"] == "-200.06",
                      "Ended run incorrectly erased its residual units or cancellation")
                check(report["detail"]["rejectedActions"] == [dict(actionIndex=4, quoteLine=4, actionType="fill",
                      reason="quoteNotReady", quoteResult="duplicate")], "Missing gate diagnosis")
            builds[case] = (raw.stdout, rp_result.stdout, payload)
            if evidence:
                for suffix, data in (("ledger.jsonl", raw.stdout), ("recap.json", rp_result.stdout),
                                     ("view.json", presented.stdout)):
                    with (evidence / f"paper-archive-{case}-{suffix}").open("xb") as f:
                        f.write(data)

        scenario = CASES["open"]
        saved, artifact, payload = builds["open"]
        for mutant in (b"\n".join(saved.splitlines()[:-1]) + b"\n", saved + b"\n", saved[:-1],
                       saved.replace(b'"price":100.03', b'"price":100.08')):
            check(mutant != saved, "Mutation did not apply")
            ledger.write_bytes(mutant)
            bad(rp(scenario), 1, "ledgerMismatch")
        # All scheduled actions can run before a late quote fails. A matching
        # saved prefix still must not produce a completed archival recap.
        late_quotes = tmp / "late-invalid-quotes.jsonl"
        qbytes = QUOTES.read_bytes()
        late_quotes.write_bytes(qbytes + b"{}\n")
        late_scenario = tmp / "late-invalid-scenario.json"
        late_scenario.write_bytes(exact(dict(json.loads(scenario.read_bytes()),
                                             quoteSha256=h(late_quotes.read_bytes()))))
        partial = run(dll, "paper", late_quotes, "--scenario", late_scenario, *args)
        late_line = f"line {len(qbytes.splitlines()) + 1}"
        check(partial.returncode == 1 and late_line.encode() in partial.stderr and
              partial.stdout == b"".join(saved.splitlines(keepends=True)[:-1]),
              "Late failure did not yield the genuine full action prefix")
        ledger.write_bytes(partial.stdout)
        incomplete = rp(late_scenario, q=late_quotes)
        bad(incomplete, 1, late_line)
        check(b"ledgerMismatch" not in incomplete.stderr, "Recap hid the quote failure behind a ledger mismatch")

        ledger.write_bytes(saved)
        bad(rp(CASES["flat"]), 1, "ledgerMismatch")
        bad(rp(scenario, age=["--max-quote-age-ms", "251"]), 1, "ledgerMismatch")
        bad(rp(scenario, age=["--max-quote-age-ms", "0"]), 2, "Usage")
        reformatted = tmp / "scenario.json"
        reformatted.write_bytes(exact(json.loads(scenario.read_bytes())))
        reformatted_recap = good(rp(reformatted))
        check(reformatted_recap != payload and
              dict(reformatted_recap, reproductionScenarioSha256=payload["reproductionScenarioSha256"]) == payload,
              "Reproduction input digest claimed to authenticate original scenario bytes")

        recap.write_bytes(artifact)
        bad(run(client, "--paper-recap", recap), 2, "Usage")
        bad(view(recap, "0" * 64), 1, "expected SHA-256")
        bad(view(recap, PINS["open"][1].upper()), 1, "Expected the paper recap SHA-256")
        for raw, marker in ((artifact[:-1], "canonical"), (artifact+b"\n", "canonical"),
                            (artifact.replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1'), "duplicate"),
                            (b"x" * (512 * 1024 + 1), "paperRecapByteLimit")):
            wrong.write_bytes(raw)
            bad(view(wrong, h(raw)), 1, marker)
        for mutate, marker in [
            (lambda a: a["bookedCash"].update(netCashMovement="0"), "booked cash"),
            (lambda a: a.update(positionUnits=0), "position"),
            (lambda a: a["quoteGateCounts"][0].update(count=2), "counts"),
            (lambda a: a["fills"][0].update(price="100.030"), "fill price"),
            (lambda a: a["workingOrder"].update(outstandingUnits=0), "working order"),
            (lambda a: a["rejections"][0].update(quoteResult="ready"), "rejection"),
            (lambda a: a["rejections"][0].update(reason="definitelyUnknown"), "rejection"),
            (lambda a: a["rejections"][0].update(quoteLine=a["fills"][0]["quoteLine"]), "same quote"),
            (lambda a: a["rejections"][0].update(actionIndex=a["fills"][0]["actionIndex"]), "rejection"),
            (lambda a: a.update(liveAvailable=True), "could not be mapped"),
        ]:
            changed = deepcopy(payload)
            mutate(changed)
            raw = exact(changed)
            wrong.write_bytes(raw)
            bad(view(wrong, h(raw)), 1, marker)
        print("PASS: verified saved flat/open paper runs, pinned ended read-only client, exact cash/gates, fail-closed artifacts")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
