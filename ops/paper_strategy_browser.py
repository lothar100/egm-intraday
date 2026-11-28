"""Browse one verified synthetic paper strategy history. No engine, network or trading controls."""
import argparse
from pathlib import Path
import sys

# Opening the browser must not emit a new bytecode cache beside the trusted source.
sys.dont_write_bytecode = True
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

    text += ["Synthetic matched net difference vs. no trade, after the fixture's costs.",
             "Eval is descriptive, not a blinded holdout. Resolved counts are matched observations, not wins.", ""]
    for split in entry["result"]["splits"]:
        unresolved = ", ".join(split["unresolvedSessionIds"]) or "None"
        text += [
            f'{split["split"]}: {split["bothResolved"]} of {split["sessions"]} matched sessions resolved',
            f'Complete matched net difference: {optional(split["completeMatchedNet"])}',
            f'Resolved-only subtotal: {split["matchedResolvedOnlySubtotal"]}',
            f'Unresolved sessions: {unresolved}', "",
        ]
    text.append("Session details:")
    for session in entry["result"]["sessions"]:
        exposure = session["remainingUnits"]
        net = optional(session["matchedNetMinusNoTrade"])
        status = "unresolved" if session["matchedNetMinusNoTrade"] is None else "resolved"
        text.append(f'{session["split"]} / {session["sessionId"]}: {session["selectedArm"]} | '
                    f'{status} | difference {net} | {exposure} units remaining')
    return "\n".join(text)


def browser_plan(journal, seal, head, selected):
    verified = read_current_for_browser(journal, seal, head)
    rows = [{
        "attemptId": e["attempt"]["attemptId"], "title": row_title(e),
        "versionSha256": e["attempt"]["versionSha256"], "lifecycle": e["lifecycle"],
        "result": e["result"], "detail": detail(e),
    } for e in verified["attempts"]]
    key = rows[0]["attemptId"] if selected is None else selected
    require(any(r["attemptId"] == key for r in rows), "Expected a full attempt ID in the verified cohort")
    return {
        "schemaVersion": 1, "kind": "syntheticPaperStrategyBrowser", "syntheticOnly": True,
        "active": False, "promotionAllowed": False, "tradingControlsAvailable": False,
        "sealSha256": verified["sealSha256"], "headSha256": verified["headSha256"],
        "attachedLedgerSha256": verified["attachedLedgerSha256"],
        "scorerReportSha256": verified["scorerReportSha256"],
        "selectedAttemptId": key, "scope": SCOPE, "attempts": rows,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("journal", type=Path)
    cli.add_argument("--seal-sha256", required=True)
    cli.add_argument("--current-head-sha256", required=True)
    cli.add_argument("--attempt-id", help="Select a full attempt ID from this exact cohort; default is the first row.")
    cli.add_argument("--gtk", action="store_true", help="Open native windows in a local Linux Wayland session.")
    a = cli.parse_args()
    try:
        plan = browser_plan(a.journal, a.seal_sha256, a.current_head_sha256, a.attempt_id)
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
