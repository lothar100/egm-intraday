"""Check attribution against the frozen study plus paired one-tick synthetic stress cases."""
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = {name: ROOT / "fixtures" / f"synthetic-strategy-{part}-v1.json"
            for name, part in (("frozen", "study"), ("stress", "exit-stress"))}
FROZEN_SHA = "ac8206d56a0c1ec25d408e20b68902397b20e35f6243b4499f096aa2ab7a24c3"
STRESS_SHA = "d00cbf16e7b499b51ee8d7c1ef967b4048a31e8341d895e35acd26c5d76b7311"
PROTOCOL_SHA = "e260a8dbbc9d8cd593b1fa7eca54214dd72e7baa1684a300a36f853a1976f634"
FROZEN_STUDY_SHA = "da7565ac97454054cb6534bdafbf0d1529364e5b8b0e20d3a3fb2c4eb068d67e"
AUDIT_SHAS = {"frozen": "9305f182d1145ecad60439bf88bd12bc2f6c12c278b598f4ab1daf769ce1ad81",
              "stress": "48ae5036c13a5cc49da9b46338f6a439d42dfb451c7b08f23567562c1b99ef53"}
SECOND = 10_000_000


def check(condition, label):
    if not condition:
        raise AssertionError(label)


def digest(raw):
    return sha256(raw).hexdigest()


def ticks(stamp):
    whole, _, fraction = stamp.removesuffix("Z").partition(".")
    span = datetime.fromisoformat(whole) - datetime(1970, 1, 1)
    return (span.days * 86_400 + span.seconds) * SECOND + int(fraction.ljust(7, "0"))


def arms(report):
    return {session["id"]: {arm["arm"]: arm for arm in session["arms"]} for session in report["sessions"]}


def run(dll, command, path, zone="UTC"):
    return subprocess.run(["dotnet", dll, command, path], capture_output=True, timeout=10,
                          env=dict(os.environ, TZ=zone, LANG="C"))


def good(p):
    check(p.returncode == 0 and not p.stderr and p.stdout.endswith(b"\n") and p.stdout.count(b"\n") == 1,
          (p.returncode, p.stderr))
    return json.loads(p.stdout, parse_float=D)


def compare(old, audit, inputs):
    old_arms = arms(old)
    for session, source in zip(audit["sessions"], inputs["sessions"], strict=True):
        check(session["id"] == source["id"] and session["split"] == source["split"], "Changed session/split")
        for observed in session["arms"]:
            reference = old_arms[session["id"]][observed["arm"]]
            for key in ("intent", "entry", "exitTargetAtUtc", "exit", "remainingUnits", "cashMovement", "feesPaid",
                        "slippagePaid", "realizedNet", "resolvedNet", "lastObservedMark"):
                check(observed[key] == reference[key], (session["id"], observed["arm"], key))
            entry, exit, rows = observed["entry"], observed["exit"], observed["postEntryRows"]
            if not entry:
                check(not rows and observed["exitDeadlineAtUtc"] is None and
                      observed["state"] == ("intentUnfilled" if observed["intent"] else "noIntent"),
                      "Invented exit observations for a flat arm")
                continue
            target = ticks(observed["exitTargetAtUtc"])
            deadline = ticks(observed["exitDeadlineAtUtc"])
            check(target - ticks(entry["receivedAtUtc"]) == 4 * SECOND and deadline - target == 3 * SECOND,
                  "Exit timing policy mismatch")
            check(observed["state"] == ("positionClosed" if exit else "unresolvedAtSessionEnd"), "Wrong terminal state")
            until = exit["line"] if exit else len(source["quotes"])
            check([r["line"] for r in rows] == list(range(entry["line"]+1, until+1)), "Lost/extra observed rows")
            check([r["line"] for r in rows if r["marked"]] ==
                  [m["line"] for m in reference["marks"] if m["line"] != entry["line"]], "Mark parity")
            check([r["line"] for r in rows if r["decision"] == "filled"] == ([exit["line"]] if exit else []),
                  "Claimed fill verdict without execution")
            for row in rows:
                wire = source["quotes"][row["line"]-1]
                receipt, event = ticks(wire["receivedAtUtc"]), ticks(wire["eventAtUtc"])
                price_ok = wire["bid"] > D(".01")
                ready = row["gateVerdict"] == "ready"
                check((row["sequence"], ticks(row["receivedAtUtc"]), ticks(row["eventAtUtc"]),
                       row["arrivedByExitDeadline"], row["sourceAfterExitIntent"], row["slippedBidPositive"],
                       row["marked"]) ==
                      (wire["sequence"], receipt, event, receipt <= deadline, event > target, price_ok, ready and price_ok),
                      "Timing, threshold or wire provenance drift")
                decision = ("quoteGateBlocked" if not ready else "nonpositiveSlippedBid" if not price_ok else
                            "receivedAfterDeadline" if receipt > deadline else "sourceNotAfterExitIntent"
                            if event <= target else "filled")
                check(row["decision"] == decision, "Attribution disagrees with decision predicates")
            paid_cash = -(entry["price"] + entry["fee"])
            if exit:
                paid_cash += exit["price"] - exit["fee"]
            check(observed["cashMovement"] == paid_cash and
                  observed["resolvedNet"] == (paid_cash if exit else None) and
                  observed["realizedNet"] == (paid_cash if exit else D(0)), "Marks booked into cash or realized net")


def verify(dll, evidence):
    results = {}
    for name, manifest in FIXTURES.items():
        raw = manifest.read_bytes()
        manifest_sha = FROZEN_SHA if name == "frozen" else STRESS_SHA
        check(digest(raw) == manifest_sha, "Prespecified input changed")
        old = run(dll, "strategy-study", manifest)
        if name == "frozen":
            check(digest(old.stdout) == FROZEN_STUDY_SHA, "Frozen study output changed")
        new = run(dll, "strategy-exit-audit", manifest)
        check(digest(new.stdout) == AUDIT_SHAS[name] and
              new.stdout == run(dll, "strategy-exit-audit", manifest, "America/New_York").stdout,
              "Deterministic attribution changed")
        audit = good(new)
        check(audit["kind"] == "syntheticStrategyExitAudit" and audit["schemaVersion"] == 1 and
              audit["syntheticOnly"] and audit["protocolSha256"] == PROTOCOL_SHA and audit["inputSha256"] == manifest_sha,
              "Exit report provenance")
        compare(good(old), audit, json.loads(raw, parse_float=D))
        results[name] = arms(audit)
        if evidence:
            with (evidence / f"strategy-exit-{name}.json").open("xb") as f:
                f.write(new.stdout)
        print(f"{name} exit audit SHA-256 {digest(new.stdout)}")

    for arm in ("fixedEntry", "trailingBid"):
        frozen = results["frozen"]["eval-halt"][arm]
        check([(r["line"], r["gateVerdict"], r["decision"], r["marked"]) for r in frozen["postEntryRows"]] ==
              [(5, "marketHalted", "quoteGateBlocked", False), (6, "marketHalted", "quoteGateBlocked", False),
               (7, "ready", "receivedAfterDeadline", True)], "Frozen halt attribution")
        check(frozen["cashMovement"] == D("-100.10") and frozen["remainingUnits"] == 1 and
              frozen["lastObservedMark"]["netLiquidationPnl"] == D(".06"), "Frozen exposure/mark mismatch")

        stress = results["stress"]
        for label, tick_offset in (("before", -1), ("at", 0), ("after", 1)):
            a = stress["eval-reopen-" + label][arm]
            rows = a["postEntryRows"]
            check(len(rows) == 3 and all(r["gateVerdict"] == "marketHalted" for r in rows[:2]),
                  "Missing halt records")
            reopen = rows[-1]
            deadline = ticks(a["exitDeadlineAtUtc"])
            check(ticks(reopen["receivedAtUtc"]) - deadline == tick_offset and ticks(reopen["eventAtUtc"]) - deadline == -100_000
                  and reopen["gateVerdict"] == "ready" and reopen["sourceAfterExitIntent"] and reopen["marked"] and
                  a["lastObservedMark"]["netLiquidationPnl"] == D(".06"), "Paused/open paired chronology or mark")
            check((a["remainingUnits"], a["cashMovement"], a["resolvedNet"], reopen["decision"]) ==
                  ((0, D(".06"), D(".06"), "filled") if tick_offset <= 0 else
                   (1, D("-100.10"), None, "receivedAfterDeadline")), "100ns boundary fabricated or dropped a fill")
        earlier = stress["eval-preintent-source"][arm]
        later = stress["eval-after-intent-tick"][arm]
        check([(row["decision"], row["sourceAfterExitIntent"]) for row in earlier["postEntryRows"]] ==
              [("sourceNotAfterExitIntent", False)] and len(later["postEntryRows"]) == 1 and
              later["postEntryRows"][0]["decision"] == "filled" and later["exit"]["line"] == 5 and
              ticks(later["exit"]["eventAtUtc"]) == ticks(later["exitTargetAtUtc"]) + 1,
              "Strict source boundary or trace continued after exit")
        check([r["gateVerdict"] for r in stress["eval-gap-stale"][arm]["postEntryRows"]] ==
              ["sequenceGap", "staleQuote", "snapshotRequired", "ready"] and
              stress["eval-gap-stale"][arm]["remainingUnits"] == 1, "Gaps/stale snapshot invented an exit")
        check(stress["eval-no-post-entry"][arm]["postEntryRows"] == [] and
              stress["eval-no-post-entry"][arm]["remainingUnits"] == 1, "Silence misclassified as resolved")
        check(stress["eval-entry-no-mark"][arm]["lastObservedMark"] is None and
              stress["eval-entry-no-mark"][arm]["remainingUnits"] == 1, "Invented a mark from an unusable entry-side bid")
        row, = stress["eval-nonpositive-sell"][arm]["postEntryRows"]
        check(row["decision"] == "nonpositiveSlippedBid" and row["gateVerdict"] == "ready" and not row["marked"],
              "A gate-ready zero slipped bid supplied a sale")
        check(all(s["noTrade"]["postEntryRows"] == [] and s["noTrade"]["remainingUnits"] == 0 for s in stress.values()),
              "Diagnostics changed no-trade")

    with TemporaryDirectory() as temp:
        malformed = Path(temp) / "bad.json"
        raw = FIXTURES["stress"].read_bytes()
        malformed.write_bytes(raw.replace(b".0000000Z", b".00000001Z", 1))
        p = run(dll, "strategy-exit-audit", malformed)
        check(p.returncode == 1 and not p.stdout and b"precision exceeds" in p.stderr, "Invalid precision partially published")
        malformed.write_bytes(raw.replace(b'"source":"synthetic-strategy"', b'"source":"live"', 1))
        p = run(dll, "strategy-exit-audit", malformed)
        check(p.returncode == 1 and not p.stdout and b"Only synthetic-strategy" in p.stderr, "Accepted non-synthetic data")
        (Path(temp) / "strategy-exit-audit").write_bytes((ROOT / "fixtures/synthetic-quotes.jsonl").read_bytes())
        command = ["dotnet", dll]
        flags = ["--max-quote-age-ms", "250"]
        for args in (["strategy-exit-audit"], ["strategy-exit-audit", *flags]):
            p = subprocess.run(command + args, cwd=temp, capture_output=True, timeout=10)
            check(p.returncode == 2 and not p.stdout and b"Usage: Egm.Replay strategy-exit-audit" in p.stderr,
                  "Invalid audit invocation fell through to legacy replay")
        p = subprocess.run(command + ["./strategy-exit-audit", *flags], cwd=temp, capture_output=True, timeout=10)
        check(p.returncode == 0 and not p.stderr and digest(p.stdout) ==
              "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755", "Explicit legacy file replay failed")
    print("PASS: exit attribution and 100 ns boundary stress without new fills or broken legacy evidence")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
