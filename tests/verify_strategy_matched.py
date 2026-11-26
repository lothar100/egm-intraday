"""Project paired evidence from the unchanged frozen evaluations; no strategy selection."""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal as D
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_strategy_exit_audit import FIXTURES, PROTOCOL_SHA, arms, check, digest, good, run

MODE = "strategy-matched-report"
ROOT = Path(__file__).resolve().parents[1]
MATCHED_SHAS = {
    "frozen": "b6b9b6215356afaa86a94b852f3d0a4ec774a37801a82cac29e54313e82fc341",
    "stress": "f81e42b3eb676c88fc72400736ab0b0e3662a5bfb45cfc37b613d2fff9ab87d8",
}
PAIRS = [("fixedEntry", "noTrade"), ("trailingBid", "noTrade"), ("trailingBid", "fixedEntry")]
STAGES = ["intent", "entry", "exit"]
RESOLUTION = {(True, True): "bothResolved", (True, False): "referenceUnresolved",
              (False, True): "candidateUnresolved", (False, False): "bothUnresolved"}


def identity(x):
    return (x["pair"]["candidate"], x["pair"]["reference"])


def comparison(report, session, pair=PAIRS[-1]):
    window = next(x for x in report["sessions"] if x["id"] == session)
    return next(p for p in window["pairs"] if identity(p) == pair)


def compare(report, original, audit):
    old_arms, exit_arms = arms(original), arms(audit)
    cohorts = defaultdict(list)
    for s, old_session in zip(report["sessions"], original["sessions"], strict=True):
        check(all(s[field] == old_session[field] for field in
                  ("id", "split", "startAtUtc", "endAtUtc", "quoteCount", "readyQuoteCount")), "Misaligned session")
        old = old_arms[s["id"]]
        traces = exit_arms[s["id"]]
        for observed, arm in zip(s["arms"], old, strict=True):
            ref, trace = old[arm], traces[arm]
            check(observed["arm"] == arm and observed["state"] == trace["state"], "Misaligned arm")
            for field in ("fillCount", "peakExposureUnits", "remainingUnits", "cashMovement", "feesPaid", "slippagePaid",
                          "realizedNet", "resolvedNet", "observedDrawdown", "lastObservedMark"):
                check(observed[field] == ref[field], (s["id"], arm, field))
            for stage in STAGES:
                check(observed[stage + "QuoteLine"] == (ref[stage]["line"] if ref[stage] else None),
                      "Invented an action")
            actual = observed["unresolvedExitEvidence"]
            if ref["resolvedNet"] is not None:
                check(actual is None, "Exit blockers attached to a flat arm")
                continue
            check(actual is not None and ref["remainingUnits"] > 0 and ref["exit"] is None, "Lost unresolved exit")
            rows = trace["postEntryRows"]
            check(actual["exitTargetAtUtc"] == trace["exitTargetAtUtc"] and
                  actual["exitDeadlineAtUtc"] == trace["exitDeadlineAtUtc"] and actual["postEntryQuoteCount"] == len(rows) and
                  actual["postEntryQuotesInsideTimeWindow"] == sum(
                      r["sourceAfterExitIntent"] and r["arrivedByExitDeadline"] for r in rows), "Lost exit windows")
            by_reason = defaultdict(list)
            for row in rows:
                by_reason[(row["decision"], row["gateVerdict"])].append(row["line"])
            check(actual["blockers"] == [dict(decision=k[0], gateVerdict=k[1], count=len(lines),
                                             firstQuoteLine=lines[0], lastQuoteLine=lines[-1])
                                         for k, lines in by_reason.items()], "Misattributed exit blocker/gate evidence")
        check([identity(x) for x in s["pairs"]] == PAIRS, "Pair orientation/order drift")
        for p in s["pairs"]:
            lhs_name, rhs_name = identity(p)
            lhs, rhs = old[lhs_name], old[rhs_name]
            values = lhs["resolvedNet"], rhs["resolvedNet"]
            both = None not in values
            check(p["resolution"] == RESOLUTION[tuple(x is not None for x in values)] and
                  p["resolvedNetDifference"] == (values[0] - values[1] if both else None), "Unmatched arithmetic")
            diff = []
            for stage in STAGES:
                if lhs[stage] != rhs[stage]:
                    cand, base = tuple(a[stage]["line"] if a[stage] else None for a in (lhs, rhs))
                    line = min(x for x in (cand, base) if x is not None)
                    diff.append(dict(stage=stage, firstQuoteLine=line, candidateQuoteLine=cand, referenceQuoteLine=base))
            first = min(diff, key=lambda x: x["firstQuoteLine"]) if diff else None
            check(p["firstDifferentRecordedEvent"] == first, "First actual event difference")
            cohorts[(s["split"], identity(p))].append((s["id"], both, p["resolvedNetDifference"], bool(first)))
    check([(t["split"], identity(t)) for t in report["splits"]] ==
          [(split, p) for split in ("dev", "eval") for p in PAIRS], "Split coverage or order drift")
    for t in report["splits"]:
        rows = cohorts[(t["split"], identity(t))]
        unresolved = [key for key, done, _, _ in rows if not done]
        check(t["sessionCount"] == len(rows) and t["bothResolvedSessions"] == len(rows) - len(unresolved) and
              t["sessionsWithDifferentRecordedEvents"] == sum(changed for _, _, _, changed in rows) and
              t["unresolvedSessionIds"] == unresolved and t["completeNetDifference"] ==
              (None if unresolved else sum(delta for _, _, delta, _ in rows)), "Unmatched split or hidden partial delta")


def verify(dll, evidence):
    reports = {}
    for name, manifest in FIXTURES.items():
        p = run(dll, MODE, manifest)
        report = good(p)
        check(digest(p.stdout) == MATCHED_SHAS[name] and
              p.stdout == run(dll, MODE, manifest, "America/New_York").stdout, "Matched fixture bytes changed")
        check(report["kind"] == "syntheticStrategyMatchedReport" and report["schemaVersion"] == 1 and
              report["syntheticOnly"] and not report["rankingsComputed"] and
              report["inputSha256"] == digest(manifest.read_bytes()) and report["protocolSha256"] == PROTOCOL_SHA and
              report["differenceBasis"] == "candidateMinusReferenceOnlyWhenBothResolved", "Matched report provenance")
        compare(report, good(run(dll, "strategy-study", manifest)), good(run(dll, "strategy-exit-audit", manifest)))
        if evidence:
            with (evidence / f"strategy-matched-{name}.json").open("xb") as f:
                f.write(p.stdout)
        print(f"{name} matched report SHA-256 {digest(p.stdout)}")
        reports[name] = report

    report = reports["frozen"]
    check([s["id"] for s in report["sessions"] if comparison(report, s["id"])["firstDifferentRecordedEvent"]] ==
          ["eval-chop"], "Only chop differs between the trading arms")
    chop = comparison(report, "eval-chop")
    check(chop["firstDifferentRecordedEvent"] == dict(stage="intent", firstQuoteLine=3, candidateQuoteLine=None,
                                                      referenceQuoteLine=3) and
          chop["resolvedNetDifference"] == D(".08"), "Chop chronology or delta")
    halt = comparison(report, "eval-halt")
    check(halt["resolution"] == "bothUnresolved" and halt["resolvedNetDifference"] is None and
          halt["firstDifferentRecordedEvent"] is None, "Same unresolved paths are not a zero net difference")
    check(comparison(report, "eval-halt", PAIRS[0])["resolution"] == "candidateUnresolved" and
          comparison(report, "eval-halt", PAIRS[0])["resolvedNetDifference"] is None, "Open versus flat filled in a delta")
    check(comparison(report, "eval-expiry")["resolvedNetDifference"] == 0 and
          {a["state"] for a in arms(report)["eval-expiry"].values()} == {"noIntent", "intentUnfilled"},
          "An unfilled attempt was misclassified as remaining exposure")
    eval_pair = next(t for t in report["splits"] if (t["split"], identity(t)) == ("eval", PAIRS[-1]))
    check(eval_pair["bothResolvedSessions"] == 3 and eval_pair["sessionCount"] == 4 and
          eval_pair["unresolvedSessionIds"] == ["eval-halt"] and eval_pair["completeNetDifference"] is None,
          "A resolved-only subtotal became the comparison")
    for arm in ("fixedEntry", "trailingBid"):
        h = arms(report)["eval-halt"][arm]
        check(h["cashMovement"] == D("-100.10") and h["lastObservedMark"]["netLiquidationPnl"] == D(".06") and
              h["remainingUnits"] == 1, "Mark became booked cash or removed remaining exposure")
        check(h["unresolvedExitEvidence"]["blockers"] == [
            dict(decision="quoteGateBlocked", gateVerdict="marketHalted", count=2, firstQuoteLine=5, lastQuoteLine=6),
            dict(decision="receivedAfterDeadline", gateVerdict="ready", count=1, firstQuoteLine=7, lastQuoteLine=7)
        ], "Frozen halt reasons drifted")
    stress = reports["stress"]
    check([comparison(stress, "eval-reopen-" + w, PAIRS[0])["resolvedNetDifference"]
           for w in ("before", "at", "after")] == [D(".06"), D(".06"), None], "Lost exact stress deadline")
    silent = arms(stress)["eval-no-post-entry"]["fixedEntry"]["unresolvedExitEvidence"]
    check(silent["postEntryQuoteCount"] == 0 and silent["blockers"] == [], "Silence treated as gate rejection")

    with TemporaryDirectory() as temp:
        work = Path(temp)
        path = work / "regression.json"
        fixture = json.loads(FIXTURES["frozen"].read_bytes())
        def variant(change, session_id="eval-chop"):
            synthetic = deepcopy(fixture)
            quotes = next(s["quotes"] for s in synthetic["sessions"] if s["id"] == session_id)
            change(quotes)
            path.write_text(json.dumps(synthetic))
            new = good(run(dll, MODE, path))
            compare(new, good(run(dll, "strategy-study", path)), good(run(dll, "strategy-exit-audit", path)))
            return new

        def halt_after_entry(quotes):
            for q in quotes[4:]:
                q["marketStatus"] = "halted"

        asymmetric = variant(halt_after_entry)
        one = comparison(asymmetric, "eval-chop")
        check(one["resolution"] == "referenceUnresolved" and one["resolvedNetDifference"] is None and
              one["firstDifferentRecordedEvent"] == chop["firstDifferentRecordedEvent"],
              "One-sided unresolved reference leaked a difference or changed the preceding event")
        check(asymmetric["inputSha256"] != report["inputSha256"] and
              asymmetric["protocolSha256"] == report["protocolSha256"], "Changed fixture lost source identity")
        check([s for s in asymmetric["sessions"] if s["id"] != "eval-chop"] ==
              [s for s in report["sessions"] if s["id"] != "eval-chop"] and
              [s for s in asymmetric["splits"] if s["split"] == "dev"] ==
              [s for s in report["splits"] if s["split"] == "dev"],
              "An eval-only halt changed unrelated sessions or dev aggregates")
        delayed = variant(lambda quotes: quotes[4].update(bid=100.05, ask=100.07))
        delta = comparison(delayed, "eval-chop")
        check(delta["firstDifferentRecordedEvent"] == dict(stage="intent", firstQuoteLine=3, candidateQuoteLine=5,
                                                           referenceQuoteLine=3) and delta["resolution"] == "bothResolved",
              "Different arrivals both filled but earliest intent was lost")
        later_edit = variant(lambda quotes: quotes[-1].update(bid=120.02, ask=120.04))
        check(comparison(later_edit, "eval-chop") == chop and
              arms(later_edit)["eval-chop"] == arms(report)["eval-chop"],
              "A quote after both relevant horizons changed earlier results")

        # Reopen at the reviewed inclusive deadline. Both arms now exit,
        # so the previously withheld aggregate must include all eval windows.
        resolved = variant(lambda quotes: quotes[-1].update(
            eventAtUtc="2026-01-05T14:31:10.000Z", receivedAtUtc="2026-01-05T14:31:10.000Z"),
            session_id="eval-halt")
        resolved_halt = arms(resolved)["eval-halt"]
        check(all(resolved_halt[arm]["remainingUnits"] == 0 and
                  resolved_halt[arm]["exitQuoteLine"] == 7 and
                  resolved_halt[arm]["resolvedNet"] == D(".06")
                  for arm in ("fixedEntry", "trailingBid")), "Timely reopening did not resolve both arms")
        complete_pair = next(t for t in resolved["splits"] if (t["split"], identity(t)) == ("eval", PAIRS[-1]))
        check(complete_pair["sessionCount"] == complete_pair["bothResolvedSessions"] == 4 and
              complete_pair["unresolvedSessionIds"] == [] and
              complete_pair["completeNetDifference"] == D(".08"),
              "Complete eval cohort did not expose the exact all-window difference")

        fixture["sessions"][-1]["quotes"][-1]["source"] = "not-synthetic"
        path.write_text(json.dumps(fixture))
        result = run(dll, MODE, path)
        check(result.returncode == 1 and not result.stdout and
              b"Session eval-expiry, quote line 7" in result.stderr and b"one source and instrument" in result.stderr,
              "Invalid last quote published partial evidence")
        legacy = work / MODE
        legacy.write_bytes((ROOT / "fixtures/synthetic-quotes.jsonl").read_bytes())
        command = ["dotnet", dll]
        flags = ["--max-quote-age-ms", "250"]
        for argv in ([MODE], [MODE, *flags]):
            result = subprocess.run(command + argv, cwd=work, capture_output=True, timeout=10)
            check(result.returncode == 2 and not result.stdout and f"Usage: Egm.Replay {MODE}".encode() in result.stderr,
                  "Invalid matched invocation fell through to another operation")
        result = subprocess.run(command + ["./" + MODE, *flags], cwd=work, capture_output=True, timeout=10)
        check(result.returncode == 0 and not result.stderr and digest(result.stdout) ==
              "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755", "Explicit legacy replay failed")
    print("PASS: same-session strategy pairs, matching denominators, unresolved reasons, no inferred rankings")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
