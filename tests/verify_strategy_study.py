"""Offline black-box verification of timestamps, frozen study, fills, costs, unknown exits and bounds."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures/synthetic-strategy-study-v1.json"
PROTOCOL = ROOT / "egm/strategy-comparison.md"
FIXTURE_SHA = "ac8206d56a0c1ec25d408e20b68902397b20e35f6243b4499f096aa2ab7a24c3"
PROTOCOL_SHA = "e260a8dbbc9d8cd593b1fa7eca54214dd72e7baa1684a300a36f853a1976f634"
REPORT_SHA = "da7565ac97454054cb6534bdafbf0d1529364e5b8b0e20d3a3fb2c4eb068d67e"


def check(condition, error):
    if not condition:
        raise AssertionError(error)


def digest(data):
    return sha256(data).hexdigest()


def encoded(x):
    return json.dumps(x, separators=(",", ":")).encode()


def session(id, split, rows, t0):
    def ts(ms):
        return (t0 + timedelta(milliseconds=ms)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    quotes = []
    for n, row in enumerate(rows):
        received, bid, *opt = row
        age = opt[0] if opt else 0
        status = opt[1] if len(opt) > 1 else "open"
        seq = opt[2] if len(opt) > 2 else n + 1
        kind = opt[3] if len(opt) > 3 else "snapshot" if n == 0 else "update"
        ask = opt[4] if len(opt) > 4 else bid + 2
        quotes.append(dict(schemaVersion=1, source="synthetic-strategy", instrument="DEMO", sequence=seq,
                           kind=kind, receivedAtUtc=ts(received), eventAtUtc=ts(received-age),
                           bid=bid/100, ask=ask/100, marketStatus=status))
    return dict(id=id, split=split, startAtUtc=ts(0), quotes=quotes)


def verify(dll, temp):
    source = temp / "fixture.json"
    def run(raw, zone="UTC"):
        source.write_bytes(raw)
        return subprocess.run(["dotnet", dll, "strategy-study", source], capture_output=True,
                              env=dict(os.environ, TZ=zone, LANG="C"))

    def parse(raw):
        p = run(raw)
        check(p.returncode == 0 and not p.stderr, p)
        check(p.stdout.count(b"\n") == 1 and p.stdout.endswith(b"\n"), "Report framing")
        return json.loads(p.stdout, parse_float=D)

    def fail(raw, case):
        p = run(raw)
        check(p.returncode == 1 and not p.stdout and case.lower().encode() in p.stderr.lower(), (case, p))

    raw = FIXTURE.read_bytes()
    check(digest(raw) == FIXTURE_SHA and digest(PROTOCOL.read_bytes()) == PROTOCOL_SHA, "Frozen pre-run files changed")
    frozen = parse(raw)
    check(digest(run(raw).stdout) == REPORT_SHA and run(raw).stdout == run(raw, "America/New_York").stdout,
          "Frozen report bytes or timezone changed")
    check(frozen["inputSha256"] == FIXTURE_SHA and frozen["protocolSha256"] == PROTOCOL_SHA and frozen["syntheticOnly"],
          "Report provenance")
    all_sessions = {s["id"]: {a["arm"]: a for a in s["arms"]} for s in frozen["sessions"]}
    totals = {(g["split"], g["arm"]): g for g in frozen["totals"]}
    for split in ("dev", "eval"):
        check(totals[split, "noTrade"]["completeNet"] == 0, "No-trade baseline not zero")
    for arm, subtotal, drawdown in [("fixedEntry", "-0.10", "0.08"), ("trailingBid", "-0.02", "0.07")]:
        t = totals["eval", arm]
        check(t["completeNet"] is None and t["resolvedSessions"] == 3 and t["unresolvedSessions"] == 1
              and t["resolvedOnlySubtotal"] == D(subtotal) and t["worstObservedDrawdown"] == D(drawdown),
              "Unresolved position was hidden or misreported")
        h = all_sessions["eval-halt"][arm]
        check(h["remainingUnits"] == 1 and h["exit"] is None and h["realizedNet"] == 0
              and h["resolvedNet"] is None and h["cashMovement"] == D("-100.10")
              and h["lastObservedMark"]["line"] == 7 and h["lastObservedMark"]["netLiquidationPnl"] == D("0.06"),
              "Later mark must not become a booked result")
    check(all_sessions["eval-chop"]["trailingBid"]["intent"] is None and
          all_sessions["eval-chop"]["fixedEntry"]["intent"] is not None, "Comparator rules converged unexpectedly")

    start = datetime(2026, 1, 6, 15, tzinfo=timezone.utc)
    unit = session("development", "dev", [(0,10000)], start)
    def study(rows):
        return dict(schemaVersion=1, sessions=[unit, session("evaluation", "eval", rows, start+timedelta(seconds=15))])
    def arms(rows):
        return parse(encoded(study(rows)))["sessions"][1]["arms"][1:]

    # Same receipt as intent and delayed pre-intent sources cannot fill. Either deadline is inclusive
    # only on receive time; equal source-to-decision time never fills.
    tie = [(0,9996),(1000,9998),(2000,10000),(2000,10000),(2100,10000,100),
           (2200,10000,251),(4000,10000),(8000,10000),(8100,10000,100),(11000,10000)]
    for a in arms(tie):
        check((a["intent"]["line"], a["entry"]["line"], a["exit"]["line"]) == (3,7,10), "Tunnel timing")
        buy, sell = a["entry"], a["exit"]
        net = sell["price"] - buy["price"] - buy["fee"] - sell["fee"]
        check((buy["price"], sell["price"], a["resolvedNet"], net, a["cashMovement"],
               a["observedDrawdown"], a["feesPaid"], a["slippagePaid"]) ==
              tuple(map(D, ["100.03","99.99","-.06","-.06","-.06",".06",".02",".02"])), "Cost arithmetic")
    for a in arms(tie[:-1] + [(11001,10000)]):
        check(a["remainingUnits"] == 1 and a["exit"] is None and a["resolvedNet"] is None, "Exit revived after expiry")
    for a in arms(tie[:6] + [(4001,10000),(5000,10100)]):
        check(a["intent"] is not None and a["entry"] is None and a["remainingUnits"] == 0 and a["resolvedNet"] == 0,
              "Entry revived after expiry")
    fresh = tie[:3] + [(2252,10000,250),(8000,10000)]
    for a in arms(fresh):
        check(a["entry"]["line"] == 4 and a["exit"]["line"] == 5, "Exact 250ms age limit rejected")
    for a in arms(tie[:3] + [(2252,10000,251),(4001,10000)]):
        check(a["entry"] is None, "Stale quote supplied a fill")
    delayed = [(0,9996),(1000,9998),(2000,10000,100),(2100,10000,150),(2200,10000),
               (6150,10000),(6250,10000,100),(6500,10000)]
    for a in arms(delayed):
        check((a["entry"]["line"],a["exit"]["line"]) == (5,8), "Usable pre-intent event supplied a fill")
    reset = [(0,9990),(1000,9993),(1900,9997,251),(2000,10000),(3000,10002),(4000,10004),
             (5000,10010),(13000,10010)]
    _, trail = arms(reset)
    check(trail["intent"]["line"] == 6 and trail["entry"]["line"] == 7, "Non-ready row failed to reset history")
    gap = [(0,9990),(1000,9993),(2000,10000,0,"open",4),
           (3000,10002,0,"open",5,"snapshot"),(4000,10004,0,"open",6),(5000,10006,0,"open",7)]
    fixed, trail = arms(gap)
    check(fixed["intent"]["line"] == 4 and trail["intent"]["line"] == 6, "Gap failed to reset history")
    # With a penny bid, subtracting slippage yields a zero sale price. A ready row still cannot sell.
    for a in arms(tie[:7] + [(9000,1),(11001,30000)]):
        check(a["exit"] is None and a["lastObservedMark"]["line"] == 9, "Nonpositive slipped sale was booked")
    for earlier, later in zip(arms(tie[:7]), arms(tie[:7] + [(9000,4000)])):
        check(all(earlier[k] == later[k] for k in ["intent","entry","exitTargetAtUtc"]) and
              earlier["marks"] == later["marks"][:len(earlier["marks"])], "Future quote rewrote earlier decisions")

    doc = study(tie)
    bad = deepcopy(doc)
    bad["sessions"][1]["startAtUtc"] = unit["startAtUtc"]
    fail(encoded(bad), "overlapping")
    bad = deepcopy(doc)
    bad["sessions"][1]["id"] = unit["id"]
    fail(encoded(bad), "unique")
    bad = deepcopy(doc)
    bad["sessions"][1]["split"] = "dev"
    fail(encoded(bad), "Both dev and eval")
    bad = deepcopy(doc)
    bad["sessions"][1]["quotes"][-1]["instrument"] = "OTHER"
    fail(encoded(bad), "quote line 10")
    fail(encoded(study(tie + [(15000,10000)])), "half-open")
    fail(encoded(study([(0,10000)] * 129)), "128 quotes")
    bad = deepcopy(doc)
    bad["sessions"][1]["quotes"][-1]["bid"] = 100.001
    fail(encoded(bad), "penny ticks")
    roundable = encoded(doc).replace(b'"bid":100.0', b'"bid":100.00000000000000000000000000001', 1)
    fail(roundable, "nativeQuotePricePrecisionV1")
    fail(encoded(doc).replace(b'"bid":100.0', b'"bid":1e-100', 1), "nativeQuotePricePrecisionV1")
    exact_time = encoded(study(tie)).replace(b'.000000Z', b'.000000000Z')
    check(parse(exact_time)["syntheticOnly"], "Trailing zeros changed exact timestamp")
    fail(exact_time.replace(b'.000000000Z', b'.000000001Z', 1), "precision exceeds")
    bad = deepcopy(doc)
    bad["sessions"][1]["quotes"][-1]["receivedAtUtc"] = bad["sessions"][1]["quotes"][-1]["receivedAtUtc"].replace(
        ".000000Z", ".000000001Z")
    fail(encoded(bad), "precision exceeds")
    exact = encoded(doc).replace(b'"bid":100.0', b'"bid":1e2', 1)
    check(parse(exact)["inputSha256"] == digest(exact), "Exact exponent notation rejected")
    fail(b'{"schemaVersion":1,"schemaVersion":1,"sessions":[]}', "duplicate")
    padded = raw.ljust(1024 * 1024)
    check(parse(padded)["inputSha256"] == digest(padded), "Exact byte ceiling")
    fail(padded + b" ", "studyByteLimit")
    legacy = subprocess.run(["dotnet", dll, "strategy-study"], capture_output=True)
    check(legacy.returncode == 2 and not legacy.stdout and b"strategy-study" in legacy.stderr, "Usage")
    (temp / "strategy-study").write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes())
    legacy = subprocess.run(["dotnet", dll, "strategy-study", "--max-quote-age-ms", "250"],
                            cwd=temp, capture_output=True)
    check(legacy.returncode == 0 and digest(legacy.stdout) ==
          "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755", "Legacy dispatch")
    print("PASS: frozen splits, causal fills, expiry, costs & drawdown, unresolved exposure, gap reset and bounds")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(td))
