"""Distinguish modeled allowances from direct fills, actual liquidity or deadline cancellation."""
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

FIX = Path(__file__).resolve().parents[1] / "fixtures"
TAG = "synthetic-paper-match"
NATIVE_OPEN = "c4396fecb07171376becae62d29d71e75a7e30bbb6bae543c978611058a2b571"
GOLD = "e77f7f91f0ab55ab330cb26bec403fad1abceec0562df6390ad3713fce3c89ea"
NAMES = ["buy-touch", "buy-one-tick-short", "buy-short-confirm", "buy-between-sides", "buy-limited-leaves",
         "sell-touch", "sell-between-sides", "sell-one-tick-short", "buy-long-native-check"]
KEYS = ["quotes", "allowances", "opening", "plan"]
EXT = ["jsonl", "json", "json", "json"]


def h(raw):
    return sha256(raw).hexdigest()


def encode(item):
    return json.dumps(item, separators=(",", ":"), ensure_ascii=True).encode() + b"\n"


def run(args, zone="UTC"):
    return subprocess.run(args, capture_output=True, env=dict(os.environ, TZ=zone, LC_ALL="C"), timeout=25)


def ok(p):
    assert p.returncode == 0 and not p.stderr, p
    return p.stdout


def refuse(p, code=1):
    assert p.returncode == code and not p.stdout, p
    assert (p.stderr.startswith(b"Usage:") if code == 2 else
            p.stderr == b"Synthetic paper match refused: invalid or unavailable fixture evidence.\n"), p.stderr


def normal(doc):
    return json.loads(doc, parse_float=Decimal)


def byline(arm, line):
    return next(r for r in arm["rows"] if r["line"] == line)


def evidence(report, q, allow):
    assert list(a["id"] for a in report["arms"]) == NAMES
    assert report["modeledAuthoredAllowances"] and report["syntheticOnly"]
    for k in ("inferredLiquidity", "venueCalibrated", "tradingAuthority", "actualExternalOrders", "pnlComputed"):
        assert report[k] is False
    allq = q.splitlines()
    allowances = json.loads(allow)["rows"]
    arms = {a["id"]: a for a in report["arms"]}
    expected = [(3, 3, 0), (1, 1, 2), (1, 1, 0), (0, 0, 3), (2, 2, 0),
                (3, 0, 0), (0, 3, 0), (1, 2, 0), (5, 5, 3)]
    for arm, (matched, held, reserve) in zip(report["arms"], expected, strict=True):
        buy = arm["side"] == "buy"
        direction = 1 if buy else -1
        assert (arm["totalSimulatedMatchedUnits"], arm["terminal"]["heldUnits"],
                arm["terminal"]["reservedBuyUnits"]) == (matched, held, reserve)
        assert arm["openingHeldUnits"] == (0 if buy else 3)
        assert arm["openingNativeLedgerSha256"] == (None if buy else NATIVE_OPEN)
        assert [r["line"] for r in arm["rows"]] == list(range(arm["submitLine"], len(allq)+1))
        assert sum(r["filledUnits"] for r in arm["rows"]) == matched
        fills = {n["quoteLine"]: n for n in arm["nativeActions"] if n["actualFixtureFill"] is not None}
        assert len(fills) == sum(n["actualFixtureFill"] is not None for n in arm["nativeActions"])
        assert all(n["units"] != 0 for n in fills.values())
        h_running = arm["openingHeldUnits"]
        for row in arm["rows"]:
            i = row["line"]
            assert row["rawQuoteSha256"] == h(allq[i-1])
            assert row["authoredAllowanceUnits"] == allowances[i-1]["buyUnits" if buy else "sellUnits"]
            n = row["filledUnits"]
            assert (row["decision"] == "nativeFixtureFill") == (n > 0) == (i in fills)
            h_running += direction*n
            state = row["endingState"]
            assert state["heldUnits"] == h_running
            working = state["workingOrder"]
            assert state["reservedBuyUnits"] == (working["outstanding"] if working and buy else 0)
            if i in fills:
                f = fills[i]["actualFixtureFill"]
                assert n == f["units"] == fills[i]["units"] and n <= row["authoredAllowanceUnits"]
                assert row["fixtureSidePrice"] == f["price"] == Decimal("1.01" if buy else ".99")
                assert row["nativeQuoteResult"] == "ready" and f["id"] == f"allowance-{i}"
                assert fills[i]["action"] == "fill" and fills[i]["outcome"] == "accepted"
        assert h_running == held
        assert arm["rows"][0]["decision"] == "submissionAnchorNoMatch"
        assert arm["rows"][0]["filledUnits"] == 0

    touch = arms["buy-touch"]
    assert byline(touch, 3)["decision"] == "sourceNotStrictlyAfterIntent"
    assert byline(touch, 3)["sourceAtUtc"] == touch["intentAvailableAtUtc"]
    assert (byline(touch, 4)["decision"], byline(touch, 4)["authoredAllowanceUnits"]) == ("knownZeroAllowance", 0)
    assert (byline(touch, 5)["decision"], byline(touch, 5)["authoredAllowanceUnits"]) == ("allowanceUnavailable", None)
    assert byline(touch, 6)["endingState"]["workingOrder"]["outstanding"] == 2
    for line, verdict in [(7,"duplicate"), (8,"sequenceConflict"), (9,"snapshotRequired")]:
        row = byline(touch, line)
        assert row["nativeQuoteResult"] == verdict and row["decision"] == "nativeQuoteNotReady"
        assert row["authoredAllowanceUnits"] == 16 and row["filledUnits"] == 0
        assert row["endingState"]["workingOrder"]["cancelPending"] is True
    assert byline(touch, 10)["receivedAtUtc"] == touch["deadlineAtUtc"]
    assert byline(touch, 10)["endingState"]["workingOrder"] is None and byline(touch, 10)["filledUnits"] == 2
    assert byline(arms["buy-limited-leaves"], 10)["filledUnits"] == 1
    for side in ("buy", "sell"):
        middle, match = arms[f"{side}-between-sides"], arms[f"{side}-touch"]
        for line in (6,10):
            a,b = byline(middle,line),byline(match,line)
            assert a["authoredAllowanceUnits"] == b["authoredAllowanceUnits"] and a["rawQuoteSha256"] == b["rawQuoteSha256"]
            assert a["fixtureSidePrice"] == b["fixtureSidePrice"]
            assert a["decision"] == "limitNotMarketable" and a["filledUnits"] == 0 < b["filledUnits"]
    for side in ("buy","sell"):
        short=arms[f"{side}-one-tick-short"]
        assert short["deadlineAtUtc"].endswith(".4999999Z")
        assert byline(short,10)["receivedAtUtc"].endswith(".5Z")
        assert byline(short,10)["decision"] == "receivedAfterDeadline"
        assert short["terminalDisposition"] == "workingLeavesAfterDeadline"
        assert short["terminal"]["workingOrder"]["outstanding"] == 2 and short["terminal"]["workingOrder"]["cancelPending"]
    confirmed = arms["buy-short-confirm"]
    assert byline(confirmed,13)["endingState"]["reservedBuyUnits"] == 2
    assert byline(confirmed,14)["decision"] == "receivedAfterDeadline"
    assert byline(confirmed,14)["filledUnits"] == 0 and byline(confirmed,14)["endingState"]["reservedBuyUnits"] == 0
    ack = confirmed["nativeActions"][-1]
    assert (ack["action"], ack["outcome"], ack["actualFixtureFill"]) == ("confirmCancel", "accepted", None)
    assert ack["order"]["canceled"] == 2 and ack["order"]["filled"] == 1 and not ack["order"]["cancelPending"]
    long = arms["buy-long-native-check"]
    assert byline(long,10)["receivedAtUtc"] == byline(long,11)["receivedAtUtc"] and byline(long,11)["filledUnits"] == 0
    assert byline(long,12)["receivedAtUtc"].endswith(".5000001Z")
    assert byline(long,13)["decision"] == "nativeQuoteNotReady" and byline(long,13)["nativeQuoteResult"] == "staleQuote"
    assert byline(long,13)["authoredAllowanceUnits"] == 16
    assert byline(long,14)["decision"] == "limitNotMarketable"
    assert long["terminalDisposition"] == "workingLeavesAtEndOfTape" and not long["deadlinePassedByFinalReceipt"]
    assert long["terminal"]["workingOrder"]["cancelPending"] is True
    assert arms["sell-touch"]["terminalDisposition"] == "noHeldOrWorkingUnitsInFixture"


def verify(dll, report_file, d):
    files = [FIX / f"{TAG}-{name}.{ext}" for name,ext in zip(KEYS,EXT,strict=True)]
    raw = [f.read_bytes() for f in files]
    q,a,o,p = raw
    allowance, opening, plan = json.loads(a), json.loads(o), json.loads(p)
    cli_args = ["dotnet", dll, TAG]

    def native_opener(qfile, scenario, *, require_complete=True):
        source = d / "opening-scenario.json"
        source.write_bytes(encode(scenario))
        replay = run(["dotnet", dll, "paper", qfile, "--scenario", source, "--max-quote-age-ms", "250"])
        return ok(replay) if require_complete else replay

    def cli(paths=files,pins=None,zone="UTC"):
        argv = []
        for i,path in enumerate(paths):
            argv.extend((path, pins[i] if pins is not None else h(path.read_bytes())))
        return run(cli_args+argv, zone)

    def write(index,data):
        path=d/f"{index}-{KEYS[index]}.out"
        path.write_bytes(data)
        return path

    legacy = native_opener(files[0], opening["nativeScenario"])
    assert h(legacy) == opening["nativeLedgerSha256"] == NATIVE_OPEN
    tape = [json.loads(line) for line in legacy.splitlines()]
    assert tape[1]["fill"]["units"] == 3 and tape[-1]["position"] == 3 and tape[-1]["workingOrderId"] is None
    report = ok(cli())
    assert h(report) == GOLD and ok(cli(zone="America/New_York")) == report
    evidence(normal(report), q, a)

    def variant(q2, allowances2=None, opening2=None, plan2=None, *, remake_opening=False, a_bytes=None):
        qf = write(0,q2)
        a2 = deepcopy(allowance if allowances2 is None else allowances2)
        o2 = deepcopy(opening if opening2 is None else opening2)
        p2 = deepcopy(plan if plan2 is None else plan2)
        qpin = h(q2)
        for doc in [a2,o2,p2,o2["nativeScenario"]]:
            doc["quoteSha256"] = qpin
        if q2 != q and allowances2 is None:
            for row,bytes_ in zip(a2["rows"],q2.splitlines(),strict=True):
                row["rawQuoteSha256"] = h(bytes_)
        if remake_opening:
            o2["nativeLedgerSha256"] = h(native_opener(qf, o2["nativeScenario"]))
        af,of = write(1,encode(a2) if a_bytes is None else a_bytes),write(2,encode(o2))
        p2["allowancesSha256"],p2["openingSha256"] = h(af.read_bytes()),h(of.read_bytes())
        return [qf, af, of, write(3,encode(p2))]

    # Same authored per-side quantities/price/clock/timing and limit, but the
    # actual native gate sees one Halt. Under the unchanged short deadline
    # that changes total fills while an independently verified opening stays 3.
    qrows = q.splitlines(keepends=True)
    halted = qrows.copy()
    halted[5] = halted[5].replace(b'"marketStatus":"open"',b'"marketStatus":"halted"')
    paused = normal(ok(cli(variant(b"".join(halted),remake_opening=True))))
    short = paused["arms"][1]
    assert short["limitCents"] == 101 and short["totalSimulatedMatchedUnits"] == 0
    assert byline(short,6)["nativeQuoteResult"] == "marketHalted"
    assert byline(short,6)["authoredAllowanceUnits"] == 1 and byline(short,6)["decision"] == "nativeQuoteNotReady"
    assert short["terminal"]["reservedBuyUnits"] == 3 and short["terminal"]["workingOrder"]["cancelPending"]

    just_after = qrows.copy()
    just_after[2] = just_after[2].replace(b'"eventAtUtc":"2026-01-05T14:30:00.100Z"',
                                          b'"eventAtUtc":"2026-01-05T14:30:00.1000001Z"')
    shifted = normal(ok(cli(variant(b"".join(just_after),remake_opening=True))))["arms"][1]
    assert byline(shifted,3)["sourceAtUtc"].endswith(".1000001Z")
    assert byline(shifted,3)["filledUnits"] == 2 and byline(shifted,3)["authoredAllowanceUnits"] == 2
    assert shifted["totalSimulatedMatchedUnits"] == 3 and shifted["terminal"]["reservedBuyUnits"] == 0

    # Bad syntax and roles are tested after refreshing every enclosing digest,
    # not accidentally rejected by unrelated hash mismatches.
    for bad in [b"-0", b"-1", b"17", b"1.0", b"1e0", b"true", b'"1"']:
        encoded = a.replace(b'"buyUnits":16', b'"buyUnits":'+bad,1)
        refuse(cli(variant(q,a_bytes=encoded)))
    for mist in ["swap","omitted","foreign-hash","duplicate","missing-member","extra","last-row"]:
        broken = deepcopy(allowance)
        rows = broken["rows"]
        if mist=="swap": rows[2],rows[3]=rows[3],rows[2]
        elif mist=="omitted": rows.pop(7)
        elif mist=="foreign-hash": rows[1]["rawQuoteSha256"] = "0"*64
        elif mist=="duplicate": rows[3]=dict(rows[2])
        elif mist=="missing-member": del rows[4]["sellUnits"]
        elif mist=="extra": rows[3]["size"] = 1
        elif mist=="last-row": rows[-1]["buyUnits"] = -1
        refuse(cli(variant(q,allowances2=broken)))
    forged = deepcopy(opening)
    forged["nativeLedgerSha256"] = "e"*64
    refuse(cli(variant(q,opening2=forged)))
    for key in ["boundDigest","duplicateArm","lateInvalidArm","short"]:
        bad = deepcopy(plan)
        if key=="boundDigest":
            bad["openingSha256"] = "0"*64
            refuse(cli([*files[:-1],write(3,encode(bad))]))
            continue
        if key=="duplicateArm": bad["arms"][-1]["id"] = NAMES[0].upper()
        elif key=="lateInvalidArm": bad["arms"][-1]["deadlineAtUtc"] = "2026-01-05T14:30:00.65000000Z"
        elif key=="short": bad["arms"][5]["units"] = 4
        refuse(cli(variant(q,plan2=bad)))

    # A native-exact, mathematically identical spelling still violates this
    # matcher's stricter authored whole-cent lexical contract. The matching
    # opening below really completes with the new tape, rather than relying on
    # a precision failure or stale opening/evidence hash to get a rejection.
    changed = qrows.copy()
    changed[-1] = changed[-1].replace(b'"ask":1.01',b'"ask":1.010')
    assert changed[-1] != qrows[-1]
    refuse(cli(variant(b"".join(changed),remake_opening=True)))

    # For the old lossy quote-only tail the strengthened native wire cannot
    # now generate a completed opening at all. Keep the true earlier opening
    # actions and rebind the terminal's raw-tape digest as a hostile old
    # witness. The matcher must refuse even when allowance/plan/opening pins
    # (not any unrelated stale hash) all align with this tail.
    changed[-1] = qrows[-1].replace(b'"ask":1.01',b'"ask":1.01000000000000000000000000001')
    assert changed[-1] != qrows[-1] and max(a["line"] for a in opening["nativeScenario"]["actions"]) < len(qrows)
    changed_wire = b"".join(changed)
    *prefix, terminal = legacy.splitlines(keepends=True)
    orig_complete = json.loads(terminal)
    assert orig_complete["kind"] == "complete" and orig_complete["quoteCount"] == len(qrows)
    expected_prefix = b"".join(prefix)
    old_bytes = expected_prefix + encode(orig_complete | dict(quoteSha256=h(changed_wire)))
    compromised = deepcopy(opening)
    compromised["nativeLedgerSha256"] = h(old_bytes)
    repinned = variant(changed_wire, opening2=compromised)
    reread = native_opener(repinned[0], json.loads(repinned[2].read_bytes())["nativeScenario"], require_complete=False)
    assert reread.returncode == 1 and reread.stdout == expected_prefix
    assert b"nativeQuotePricePrecisionV1: $.ask" in reread.stderr and f"at line {len(qrows)}:".encode() in reread.stderr
    refuse(cli(repinned))
    changed = qrows.copy()
    changed[-1] = changed[-1].replace(b'"instrument":"DEMO"',b'"instrument":"OTHER"')
    refuse(cli(variant(b"".join(changed))))
    changed = qrows.copy()
    changed[-1] = b"{INVALID\n"
    refuse(cli(variant(b"".join(changed))))
    no_lf = q.rstrip(b"\n")
    refuse(cli(variant(no_lf,remake_opening=True)))
    refuse(cli(files,[h(raw[1]),h(raw[0]),h(raw[2]),h(raw[3])]))
    refuse(cli(files, ["not-a-pin",h(a),h(o),h(p)]),2)
    fifo=d/"allowance-fifo"
    os.mkfifo(fifo)
    refuse(cli([files[0],fifo,*files[2:]],[h(r) for r in raw]))
    fifo.unlink()
    fifo.symlink_to(files[1])
    refuse(cli([files[0],fifo,*files[2:]],[h(r) for r in raw]))
    report_file.write_bytes(report)


if __name__ == "__main__":
    assert len(sys.argv) == 3
    with TemporaryDirectory(prefix="paper-match-") as folder:
        verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(folder))
    print("Fixed pinned assumptions, native buy and sell partial fills, deadline/cancel separation, and whole-input refusal.")
