"""Browse one verified synthetic paper strategy history. No engine, network or trading controls."""
import argparse
from pathlib import Path
import sys

# Opening the browser must not emit a new bytecode cache beside the trusted source.
sys.dont_write_bytecode = True
from paper_evaluation_queue import capture_verified_run
from strategy_lifecycle import read_current_for_browser
from strategy_batch import wire
from dot_restart_rehearsal import require

SCOPE = "Historical synthetic paper strategy cohort only. Not active or live; no ranking, promotion or trading controls."
LABEL = {
    "rejected": "Rejected",
    "skippedAsSealed": "Admitted; deliberately skipped as sealed",
    "sealedNotEvaluated": "Admitted; not evaluated",
    "historicalFixtureRecorded": "Admitted; synthetic fixture evidence recorded",
}


def optional(value):
    return "Unavailable" if value is None else str(value)


def row_title(entry):
    attempt = entry["attempt"]
    return f'{attempt["ordinal"]}. {attempt["proposal"]["alias"]} | {LABEL[entry["lifecycle"]]}'


def detail(entry):
    attempt = entry["attempt"]
    proposal = attempt["proposal"]
    text = [
        SCOPE, "", row_title(entry), "",
        f'Attempt ID: {attempt["attemptId"]}',
        f'Version SHA-256: {optional(attempt["versionSha256"])}',
        f'Parent version SHA-256: {optional(attempt["parentVersionSha256"])}',
        f'Requested parent alias: {optional(proposal["parentAlias"])}',
        f'Recipe: {proposal["recipe"]}', f'Hypothesis: {proposal["hypothesis"]}',
    ]
    if attempt["rejection"] is not None:
        text.append(f'Rejection: {attempt["rejection"]}')
    if attempt["duplicateOf"] is not None:
        text.append(f'Duplicate of version: {attempt["duplicateOf"]}')
    text += [f'Evaluation ID: {optional(entry["evaluationId"])}', ""]
    if entry["result"] is None:
        text.append("No evaluation result for this attempt.")
        return "\n".join(text)

    text.extend(result_lines(entry["result"]))
    return "\n".join(text)


def result_lines(result):
    text = ["Synthetic matched net difference vs. no trade, after the fixture's costs.",
             "Eval is descriptive, not a blinded holdout. Resolved counts are matched observations, not wins.", ""]
    for split in result["splits"]:
        unresolved = ", ".join(split["unresolvedSessionIds"]) or "None"
        text += [
            f'{split["split"]}: {split["bothResolved"]} of {split["sessions"]} matched sessions resolved',
            f'Complete matched net difference: {optional(split["completeMatchedNet"])}',
            f'Resolved-only subtotal: {split["matchedResolvedOnlySubtotal"]}',
            f'Unresolved sessions: {unresolved}', "",
        ]
    text.append("Session details:")
    for session in result["sessions"]:
        exposure = session["remainingUnits"]
        net = optional(session["matchedNetMinusNoTrade"])
        status = "unresolved" if session["matchedNetMinusNoTrade"] is None else "resolved"
        text.append(f'{session["split"]} / {session["sessionId"]}: {session["selectedArm"]} | '
                    f'{status} | difference {net} | {exposure} units remaining')
    return text


def unresolved_in_cohort(receipt_number, receipt_pin, cohort, cohort_number, ledger, owners):
    for scored in ledger["attempts"]:
        result = scored["result"]
        if result is None:
            continue
        attempt = scored["attempt"]
        version = attempt["versionSha256"]
        current = owners.get(version, [])
        owner_id = current[0] if len(current) == 1 else None
        status = "ambiguous" if current else "unmatched"
        if owner_id is not None:
            status = "unique"
        for position, session in enumerate(result["sessions"], 1):
            if session["matchedNetMinusNoTrade"] is None:
                yield dict(receiptOrdinal=receipt_number, receiptSha256=receipt_pin,
                           cohortOrdinal=cohort_number, cohortId=cohort.identifier, sealSha256=cohort.pin,
                           receiptAttemptOrdinal=attempt["ordinal"], receiptAttemptId=attempt["attemptId"],
                           versionSha256=version, journalAttemptId=owner_id, ownerStatus=status,
                           sessionOrdinal=position, split=session["split"], sessionId=session["sessionId"],
                           remainingUnits=session["remainingUnits"])


def add_queue_history(rows, runs, unresolved=None):
    require(len(runs) <= 4, "Supply at most four queue receipts")
    pins = [pin for _, _, pin in runs]
    require(len(set(pins)) == len(pins), "Repeated queue receipt SHA-256")
    owners = {}
    for row in rows:
        if row["versionSha256"] is not None:
            owners.setdefault(row["versionSha256"], []).append(row["attemptId"])
        row["queueHistory"] = []
    for index, (directory, input_pin, pin) in enumerate(runs, 1):
        receipt, cohorts, ledgers = capture_verified_run(Path(directory), input_pin, pin)
        matches = {version: [] for version in owners}
        for cohort, planned, outcome in zip(cohorts, receipt["plan"]["cohorts"], receipt["outcomes"], strict=True):
            ordinal = planned["ordinal"]
            ledger = ledgers.get(ordinal)
            if unresolved is not None and ledger is not None:
                unresolved.extend(unresolved_in_cohort(index, pin, cohort, ordinal, ledger, owners))
            for attempt in cohort.seal["attempts"]:
                version = attempt["versionSha256"]
                if version not in matches:
                    continue
                attempt_number = attempt["ordinal"]
                scored = ledger["attempts"][attempt_number - 1] if ledger else None
                matches[version].append(dict(
                    cohortOrdinal=ordinal, cohortId=cohort.identifier, sealSha256=cohort.pin,
                    cohortAdmission=planned["admission"], cohortOutcome=outcome["status"],
                    recordedFailureReason=outcome["reason"], attemptOrdinal=attempt_number,
                    attemptId=attempt["attemptId"], disposition=attempt["proposal"]["disposition"],
                    cohortLedgerSha256=outcome["ledgerSha256"],
                    cohortScorerReportSha256=ledger["selectorReportSha256"] if ledger else None,
                    evaluationId=scored["evaluationId"] if scored else None,
                    result=scored["result"] if scored else None))
        for row in rows:
            version = row["versionSha256"]
            occurrences = matches.get(version, [])
            row["queueHistory"].append(dict(
                suppliedOrdinal=index, inputSha256=input_pin, receiptSha256=pin, completion=receipt["completion"],
                matchStatus="noVersion" if version is None else ("matched" if occurrences else "noMatch"),
                occurrences=occurrences))
    for row in rows:
        row["detail"] += "\n\n" + history_detail(row["queueHistory"])


QUEUE_LABEL = {
    "completed": "completed", "completedWithFailures": "completed with reported failures",
    "admitted": "admitted", "evaluated": "evaluated", "evaluationFailed": "evaluation failure reported",
    "duplicateSeal": "duplicate cohort seal", "noEvaluationScheduled": "no evaluation scheduled",
    "exceedsVersionCapacity": "exceeded version capacity", "overlappingAdmittedVersion": "overlapping admitted version",
    "deferredBackpressure": "deferred by queue capacity",
}


def history_detail(history):
    lines = ["Historical evaluation receipts (in supplied order)"]
    for run in history:
        lines.extend(["", f'Receipt {run["suppliedOrdinal"]} · {run["receiptSha256"]}',
                      f'Manifest SHA-256: {run["inputSha256"]}', f'Queue completion: {QUEUE_LABEL[run["completion"]]}'])
        if run["matchStatus"] == "noVersion":
            lines.append("This journal attempt has no admitted version.")
        elif run["matchStatus"] == "noMatch":
            lines.append("No occurrence of this version in this receipt.")
        for hit in run["occurrences"]:
            lines.extend([f'Cohort {hit["cohortOrdinal"]} ({hit["cohortId"]}), attempt {hit["attemptOrdinal"]}',
                          f'Seal SHA-256: {hit["sealSha256"]}', f'Attempt ID: {hit["attemptId"]}',
                          f'Cohort admission: {QUEUE_LABEL[hit["cohortAdmission"]]} | Outcome: {QUEUE_LABEL[hit["cohortOutcome"]]}',
                          f'Sealed disposition: {hit["disposition"]}'])
            if hit["recordedFailureReason"]:
                lines.append(f'Failure reported by this queue receipt: {hit["recordedFailureReason"]}.')
            if hit["result"] is None:
                lines.append("No evaluation result for this occurrence.")
            else:
                lines.extend([f'Evaluation ID: {hit["evaluationId"]}', f'Ledger SHA-256: {hit["cohortLedgerSha256"]}',
                              f'Scorer report SHA-256: {hit["cohortScorerReportSha256"]}'])
                lines.extend(result_lines(hit["result"]))
    return "\n".join(lines)


def browser_plan(journal, seal, head, selected, runs=(), review_unresolved=False):
    require(not review_unresolved or runs, "Reviewing unresolved sessions requires at least one queue receipt")
    verified = read_current_for_browser(journal, seal, head)
    rows = [{
        "attemptId": e["attempt"]["attemptId"], "title": row_title(e),
        "versionSha256": e["attempt"]["versionSha256"], "lifecycle": e["lifecycle"],
        "result": e["result"], "detail": detail(e),
    } for e in verified["attempts"]]
    key = rows[0]["attemptId"] if selected is None else selected
    require(any(r["attemptId"] == key for r in rows), "Expected a full attempt ID in the verified cohort")
    plan = {
        "schemaVersion": 1, "kind": "syntheticPaperStrategyBrowser", "syntheticOnly": True,
        "active": False, "promotionAllowed": False, "tradingControlsAvailable": False,
        "sealSha256": verified["sealSha256"], "headSha256": verified["headSha256"],
        "attachedLedgerSha256": verified["attachedLedgerSha256"],
        "scorerReportSha256": verified["scorerReportSha256"],
        "selectedAttemptId": key, "scope": SCOPE, "attempts": rows,
    }
    if review_unresolved:
        plan["unresolvedSessions"] = []
    if runs:
        add_queue_history(rows, runs, plan.get("unresolvedSessions"))
    return plan


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("journal", type=Path)
    cli.add_argument("--seal-sha256", required=True)
    cli.add_argument("--current-head-sha256", required=True)
    cli.add_argument("--attempt-id", help="Select a full attempt ID from this exact cohort; default is the first row.")
    cli.add_argument("--queue-run", action="append", nargs=3, metavar=("DIR", "MANIFEST_SHA256", "RECEIPT_SHA256"),
                     help="Add a pinned historical queue receipt to Detail, up to four in supplied order.")
    cli.add_argument("--unresolved-sessions", action="store_true",
                     help="Review unresolved scored sessions from the supplied queue receipts in physical order.")
    cli.add_argument("--gtk", action="store_true", help="Open native windows in a local Linux Wayland session.")
    a = cli.parse_args()
    try:
        plan = browser_plan(a.journal, a.seal_sha256, a.current_head_sha256, a.attempt_id, a.queue_run, a.unresolved_sessions)
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as error:
        print(f"Paper strategy browser could not open the journal: {error}", file=sys.stderr)
        return 1
    if a.gtk:
        from paper_strategy_gtk import display
        return display(plan)
    sys.stdout.buffer.write(wire(plan))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
