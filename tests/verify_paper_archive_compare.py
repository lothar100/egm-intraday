"""Compare two independently pinned, locally saved simulated sessions."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from verify_whole_paper_archive import (LEDGER, MANIFEST, QUOTES, RECAP, RECEIPT, build_test_archive, check, failed,
                                        good, pack, record, relink_ledger, rewrite_archive, run, sha)

MODE = "--compare-paper-archives"
PLAN = "--native-paper-comparison-plan"
GTK = "--gtk-paper-comparison"
BASELINE_PIN = "--baseline-manifest-sha256"
CANDIDATE_PIN = "--candidate-manifest-sha256"
FLAT = QUOTES.with_name("synthetic-paper-scenario.json")


def verify(engine, client, evidence):
    def diff(left, lp, right, rp, mode=MODE, **env):
        return run(client, mode, left, BASELINE_PIN, lp, right, CANDIDATE_PIN, rp, **env)

    def view(path, pin):
        return good(run(client, "--paper-archive", path, "--manifest-sha256", pin))

    with TemporaryDirectory() as work:
        root = Path(work)
        flat, open_ = root / "flat", root / "open"
        flat_pin, open_pin = (record(c, engine, p)["archiveManifestSha256"] for c, p in
                              (("flat", flat), ("open", open_)))
        saved_flat, saved_open = view(flat, flat_pin), view(open_, open_pin)
        flat_manifest, open_manifest = [(p / MANIFEST).read_bytes() for p in (flat, open_)]
        expected = diff(flat, flat_pin, open_, open_pin)
        comparison = good(expected)
        check(expected.stdout.count(b"\n") == 1 and
              expected.stdout == diff(flat, flat_pin, open_, open_pin, zone="America/New_York",
                                      wayland="invalid-wayland", runtime=root).stdout, "Display/tz changed comparison")
        check(comparison["kind"] == "omarchyArchivedPaperComparison" and comparison["status"] == "endedNotCurrent" and
              comparison["syntheticOnly"] and comparison["readOnly"] and not comparison["controlsAvailable"] and
              not comparison["liveAvailable"] and not comparison["performanceComparisonAvailable"],
              "Saved comparison claimed a live, trading, or performance result")
        shared = comparison["sharedInput"]
        gates = saved_flat["session"]["detail"]["quoteGateCounts"]
        left_anchors, right_anchors = [{r["quoteLine"] for r in v["timeline"]} for v in (saved_flat, saved_open)]
        check(shared == dict(quoteSha256=sha(QUOTES.read_bytes()), maxQuoteAgeMs=250, quoteCount=23,
                             quoteGateCounts=gates, jointlyAnchoredQuoteCount=len(left_anchors & right_anchors),
                             combinedAnchoredQuoteCount=len(left_anchors | right_anchors)), "Wrong shared tape and anchors")
        check(comparison["comparisonBasis"] == "recordedActionIndex" and
              comparison["commonRecordedActionPrefixCount"] == 3 and comparison["firstDifferentRecordedAction"] ==
              dict(actionIndex=4, baseline=saved_flat["timeline"][3], candidate=saved_open["timeline"][3]),
              "First divergence must be the correct action ordinal with both intact rows")
        check(not comparison["sameRecordedScenario"] and comparison["sameRecordedBuildFingerprints"] and
              not comparison["sameVerifiedArtifactBytes"], "Conflated input scenario, build and evidence identity")
        for side, case, pin, path, doc in (("baseline", "flat", flat_pin, flat, saved_flat),
                                            ("candidate", "open", open_pin, open_, saved_open)):
            actual = comparison[side]
            counts = doc["session"]["paper"]
            manifest = json.loads((path / MANIFEST).read_bytes())
            check(actual == dict(manifestSha256=pin, fixtureCase=case,
                                 reproductionScenarioSha256=manifest["reproductionScenarioSha256"],
                                 recordedBuildSha256=manifest["buildSha256"], ledgerSha256=sha((path / LEDGER).read_bytes()),
                                 receiptSha256=sha((path / RECEIPT).read_bytes()), recapSha256=sha((path / RECAP).read_bytes()),
                                 actionCount=counts["actionCount"], fillCount=counts["fillCount"],
                                 rejectedActionCount=len(doc["session"]["detail"]["rejectedActions"]),
                                 bookedSimulatedCash=counts["bookedCash"],
                                 finalRecordedExposure=counts["finalRecordedExposure"]), f"Changed {side} evidence")
        check(comparison["baseline"]["finalRecordedExposure"]["disposition"] == "flatInReplay" and
              comparison["candidate"]["finalRecordedExposure"] == dict(disposition="unresolvedAtReplayEnd", heldUnits=2,
                  workingOrder=dict(orderId="B", side="buy", outstandingUnits=3, cancelPending=True)) and
              comparison["baseline"]["bookedSimulatedCash"]["netCashMovement"] == "0.16" and
              comparison["candidate"]["bookedSimulatedCash"]["netCashMovement"] == "-200.06",
              "Lost pending cancellation, residual position, or distinct booked cash")
        native = diff(flat, flat_pin, open_, open_pin, mode=PLAN)
        plan = good(native)
        check(native.stdout == diff(flat, flat_pin, open_, open_pin, mode=PLAN, zone="America/New_York",
                                    wayland="invalid-wayland", runtime=root).stdout, "Display/tz changed native plan")
        check(plan["kind"] == "omarchyArchivedPaperComparisonWindowPlan" and plan["status"] == "endedNotCurrent" and
              plan["readOnly"] and not plan["controlsAvailable"] and not plan["liveAvailable"] and
              not plan["performanceComparisonAvailable"], "Native comparison claimed live data or ranking")
        windows = {w["role"]: w for w in plan["initialWindows"]}
        check(list(windows) == ["explorer", "paper", "detail", "liveDisabled"] and
              all("not current state" in w["body"] for w in windows.values()), "Missing native roles or replay disclaimer")
        check(plan["baselineManifestSha256"] == flat_pin and plan["candidateManifestSha256"] == open_pin and
              flat_pin in windows["explorer"]["body"] and open_pin in windows["explorer"]["body"] and
              shared["quoteSha256"] in windows["explorer"]["body"], "Native provenance omitted a pin")
        check("0.16" in windows["paper"]["body"] and "-200.06" in windows["paper"]["body"] and
              "cancellation pending" in windows["paper"]["body"] and "not profit or loss" in windows["paper"]["body"],
              "Native comparison lost cash or unresolved exposure")
        check(windows["detail"].get("menuLabel") == "First difference" and
              all("menuLabel" not in w for role, w in windows.items() if role != "detail"),
              "Comparison needs a specific Views menu item without renaming other windows")
        check(windows["detail"]["scrollable"] and "First different recorded action: 4." in windows["detail"]["body"] and
              all(f"Action 4, quote {comparison['firstDifferentRecordedAction'][side]['quoteLine']}:" in
                  windows["detail"]["body"] for side in ("baseline", "candidate")), "Wrong visible divergence")
        failed(diff(flat, flat_pin, open_, flat_pin, mode=PLAN), 1, "Candidate archive:")
        failed(diff(flat, flat_pin, open_, flat_pin, mode=GTK), 1, "Candidate archive:")
        failed(diff(flat, flat_pin, open_, open_pin, mode=GTK), 3, "no GTK initialization was attempted")
        reversed_ = good(diff(open_, open_pin, flat, flat_pin))
        check(reversed_["firstDifferentRecordedAction"]["candidate"] == comparison["firstDifferentRecordedAction"]["baseline"] and
              reversed_["candidate"] == comparison["baseline"], "Sides swapped irreversibly or lost their pins")
        reverse_windows = {w["role"]: w for w in good(diff(open_, open_pin, flat, flat_pin, mode=PLAN))["initialWindows"]}
        baseline_detail, candidate_detail = reverse_windows["detail"]["body"].split("\n\nCandidate:\n")
        check("Baseline:\nAction 4, quote 4:" in baseline_detail and "quoteNotReady" in baseline_detail and
              candidate_detail.startswith("Action 4, quote 7:") and "Simulated fill: buy 1" in candidate_detail,
              "Swapping inputs must swap the labeled native rejection and fill")
        if evidence:
            with (evidence / "paper-archive-comparison.json").open("xb") as f:
                f.write(expected.stdout)

        # Moving the two verified archives must not change evidence or reveal their paths.
        relocated = root / "saved paper sessions"
        relocated.mkdir()
        moved_flat = relocated / "baseline [flat]"
        moved_open = relocated / "candidate [open]"
        shutil.copytree(flat, moved_flat)
        shutil.copytree(open_, moved_open)
        for mode, reference in ((MODE, expected), (PLAN, native)):
            relocated_result = diff(moved_flat, flat_pin, moved_open, open_pin, mode=mode)
            check(relocated_result.returncode == 0 and not relocated_result.stderr and
                  relocated_result.stdout == reference.stdout,
                  "Relocated archive pair changed the report or native plan")

        copied = root / "copy"
        shutil.copytree(flat, copied)
        same = good(diff(flat, flat_pin, copied, flat_pin))
        check(same["sameRecordedScenario"] and same["sameRecordedBuildFingerprints"] and same["sameVerifiedArtifactBytes"] and
              same["commonRecordedActionPrefixCount"] == len(saved_flat["timeline"]) and
              same["firstDifferentRecordedAction"] is None, "Identical archive yielded a difference")

        identical_plan = good(diff(flat, flat_pin, copied, flat_pin, mode=PLAN))
        check("No different recorded action." in identical_plan["initialWindows"][2]["body"],
              "Native comparison invented a divergence")

        # The manifest records the producer fingerprints, but the reader cannot attest the build binaries.
        renamed = json.loads(flat_manifest)
        renamed["buildSha256"]["Egm.Replay.dll"] = "1" * 64
        changed_build = pack(renamed)
        (copied / MANIFEST).write_bytes(changed_build)
        pin = sha(changed_build)
        same_artifacts = good(diff(flat, flat_pin, copied, pin))
        check(not same_artifacts["sameRecordedBuildFingerprints"] and same_artifacts["sameVerifiedArtifactBytes"] and
              same_artifacts["sameRecordedScenario"] and same_artifacts["firstDifferentRecordedAction"] is None,
              "Changed recorded build ID masqueraded as changed execution")

        trial = json.loads(FLAT.read_bytes())
        trial["actions"].pop()
        shortened, shortened_pin = build_test_archive(engine, root, "shorter", trial, flat_manifest)
        prefix = good(diff(shortened, shortened_pin, flat, flat_pin))
        check(prefix["commonRecordedActionPrefixCount"] == 6 and prefix["firstDifferentRecordedAction"] ==
              dict(actionIndex=7, baseline=None, candidate=saved_flat["timeline"][6]), "Missing side fabricated an action")
        check(prefix["baseline"]["finalRecordedExposure"]["heldUnits"] == 3 and
              prefix["baseline"]["finalRecordedExposure"]["workingOrder"]["side"] == "sell",
              "Shorter replay invented a liquidation")
        shorter_plan = good(diff(shortened, shortened_pin, flat, flat_pin, mode=PLAN))
        check("Baseline:\nNo action recorded at this ordinal." in shorter_plan["initialWindows"][2]["body"],
              "Native comparison invented a missing action")
        trial["actions"] = []
        empty, empty_pin = build_test_archive(engine, root, "empty", trial, flat_manifest)
        zero = good(diff(flat, flat_pin, empty, empty_pin))
        check(zero["sharedInput"]["jointlyAnchoredQuoteCount"] == zero["commonRecordedActionPrefixCount"] == 0 and
              zero["firstDifferentRecordedAction"] == dict(actionIndex=1, baseline=saved_flat["timeline"][0], candidate=None),
              "No shared anchors should not be certified as matching all verdicts or all actions")

        other_quotes = root / "other-quotes.jsonl"
        other_quotes.write_bytes(QUOTES.read_bytes().replace(b"\n", b" \n", 1))
        trial["quoteSha256"] = sha(other_quotes.read_bytes())
        other, other_pin = build_test_archive(engine, root, "different-tape", trial, flat_manifest, quotes=other_quotes)
        check(view(other, other_pin)["session"]["detail"]["quoteGateCounts"] == gates, "Test changed more than tape bytes")
        for mode in (MODE, PLAN, GTK):
            failed(diff(flat, flat_pin, other, other_pin, mode=mode), 1, "same quote bytes")

        # Intentionally re-pin simulated contradictions which are each valid on their own. This exercises the pair gate.
        parts = {name: (flat / name).read_bytes() for name in (LEDGER, RECEIPT, RECAP)}
        alternate = root / "alternate"
        alternate.mkdir()
        ledger = [json.loads(line) for line in parts[LEDGER].splitlines()]
        check(ledger[2]["line"] == 4 and ledger[2]["type"] == "requestCancel", "Fixture gate anchor changed")
        ledger[2]["quoteResult"] = "staleQuote"
        raw = b"".join(pack(row) for row in ledger)
        receipt, recap = relink_ledger(raw, parts[RECEIPT], parts[RECAP])
        pin = rewrite_archive(alternate, json.loads(flat_manifest), raw, receipt, recap)
        check(view(alternate, pin)["session"]["detail"]["quoteGateCounts"] == gates, "Test anchor changed gate counts")
        failed(diff(open_, open_pin, alternate, pin), 1, "recorded gate for quote line 4")

        # Equal shared anchors still cannot account for two distinct duplicate verdicts with a count of one.
        ledger[2].update(line=5, quoteResult="duplicate")
        raw = b"".join(pack(row) for row in ledger)
        receipt, recap = relink_ledger(raw, parts[RECEIPT], parts[RECAP])
        pin = rewrite_archive(alternate, json.loads(flat_manifest), raw, receipt, recap)
        check(view(alternate, pin)["timeline"][2]["quoteLine"] == 5, "Test disjoint anchor not accepted singly")
        failed(diff(flat, flat_pin, alternate, pin), 1, "Combined recorded gate anchors")

        recap = json.loads(parts[RECAP])
        gate_counts = deepcopy(recap["quoteGateCounts"])
        for g in gate_counts:
            if g["reason"] == "staleQuote":
                g["count"] -= 1
            elif g["reason"] == "ready":
                g["count"] += 1
        recap["quoteGateCounts"] = gate_counts
        pin = rewrite_archive(alternate, json.loads(flat_manifest), parts[LEDGER], parts[RECEIPT], pack(recap))
        check(view(alternate, pin)["session"]["detail"]["quoteGateCounts"] == gate_counts, "Test histogram not accepted singly")
        failed(diff(open_, open_pin, alternate, pin), 1, "recorded quote-gate counts")

        failed(diff(flat, flat_pin, open_, flat_pin), 1, "Candidate archive:")
        failed(diff(flat, open_pin, open_, open_pin), 1, "Baseline archive:")
        failed(run(client, MODE, flat, BASELINE_PIN, flat_pin, open_), 2, "Usage")
        truncated = root / "truncated"
        shutil.copytree(open_, truncated)
        (truncated / LEDGER).write_bytes((truncated / LEDGER).read_bytes()[:-1])
        failed(diff(flat, flat_pin, truncated, open_pin), 1, "Candidate archive: Archive member digest")
        (truncated / MANIFEST).unlink()
        failed(diff(flat, flat_pin, truncated, open_pin), 1, "archive-manifest.json")
        check((open_ / MANIFEST).read_bytes() == open_manifest and (flat / MANIFEST).read_bytes() == flat_manifest,
              "Viewer changed a recorder-owned archive")

    print("PASS: verified archive pair, shared quote evidence, first action difference, native plan/boundary, no cash/mark ranking")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
