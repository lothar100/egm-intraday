"""Browse one verified synthetic paper strategy history. No engine, network or trading controls."""
import argparse
from decimal import Decimal
from functools import partial
import os
from pathlib import Path
import secrets
import sys

# Opening the browser must not emit a new bytecode cache beside the trusted source.
sys.dont_write_bytecode = True
from paper_evaluation_queue import PART, capture_verified_run, directory, read_at
from strategy_lifecycle import read_current_for_browser
from strategy_batch import ROUTER, hexpin, identity, keys, money, wire
from dot_restart_rehearsal import require, sha, strict_json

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


def add_queue_history(rows, runs, unresolved=None, notices=None):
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
            if notices is not None and outcome["status"] in ("evaluationFailed", "deferredBackpressure"):
                notices.append(dict(receiptOrdinal=index, receiptSha256=pin, cohortOrdinal=ordinal,
                                    cohortId=cohort.identifier, sealSha256=cohort.pin,
                                    outcome=outcome["status"], recordedFailureReason=outcome["reason"]))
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


def comparison_identity(entry):
    attempt = entry["attempt"]
    return dict(attemptId=attempt["attemptId"], versionSha256=attempt["versionSha256"],
                recipe=attempt["proposal"]["recipe"], evaluationId=entry["evaluationId"])


def indexed_sessions(result):
    sessions = result["sessions"]
    indexed = {(s["split"], s["sessionId"]): s for s in sessions}
    require(len(indexed) == len(sessions), "Duplicate comparison session identity")
    return indexed


def paired_splits(child_result, parent_result):
    children = indexed_sessions(child_result)
    parents = indexed_sessions(parent_result)
    require(children.keys() == parents.keys(), "Parent comparison session identities differ")
    require(list(children) == list(parents), "Parent comparison session order differs")
    splits = {split["split"]: [] for split in child_result["splits"]}
    require(list(splits) == [s["split"] for s in parent_result["splits"]] and set(splits) == {"dev", "eval"},
            "Parent comparison splits differ")
    for key, child in children.items():
        parent = parents[key]
        left, right = child["matchedNetMinusNoTrade"], parent["matchedNetMinusNoTrade"]
        difference = None if left is None or right is None else money(Decimal(left) - Decimal(right))
        splits[key[0]].append(dict(sessionId=key[1], childArm=child["selectedArm"], parentArm=parent["selectedArm"],
                                   childRemainingUnits=child["remainingUnits"], parentRemainingUnits=parent["remainingUnits"],
                                   childMatchedNet=left, parentMatchedNet=right, difference=difference))
    summaries = []
    for split, sessions in splits.items():
        paired = [s for s in sessions if s["difference"] is not None]
        def subtotal(field):
            return money(sum(Decimal(s[field]) for s in paired)) if paired else None

        difference = subtotal("difference")
        summaries.append(dict(split=split, sessions=sessions, paired=len(paired), total=len(sessions),
                              pairedChildSubtotal=subtotal("childMatchedNet"), pairedParentSubtotal=subtotal("parentMatchedNet"),
                              pairedSubtotal=difference, completeDifference=difference if len(paired) == len(sessions) else None))
    return summaries


def parent_comparison(child, earlier, verified):
    attempt = child["attempt"]
    version = attempt["parentVersionSha256"]
    result = dict(child=comparison_identity(child), parent=None, ledgerSha256=verified["attachedLedgerSha256"],
                  scorerReportSha256=verified["scorerReportSha256"], splits=[])
    if attempt["admission"] != "admitted":
        return dict(result, status="rejected", reason=attempt["rejection"])
    if version is None:
        return dict(result, status="root")
    parents = [e for e in earlier if e["attempt"]["admission"] == "admitted" and e["attempt"]["versionSha256"] == version]
    require(hexpin(version) and len(parents) == 1 and parents[0]["attempt"]["ordinal"] < attempt["ordinal"],
            "Expected one earlier admitted parent version")
    parent = parents[0]
    result["parent"] = comparison_identity(parent)
    for role, entry in (("child", child), ("parent", parent)):
        if entry["lifecycle"] == "skippedAsSealed":
            return dict(result, status="skipped", role=role)
    if result["ledgerSha256"] is None:
        return dict(result, status="noAttachment")
    for role, entry in (("child", child), ("parent", parent)):
        if entry["result"] is None:
            return dict(result, status="missingResult", role=role)
        a = entry["attempt"]
        # The verified journal binds its ledger to the attachment. Each evaluation also binds
        # the seal, attempt and version to this exact scorer report.
        require(hexpin(result["scorerReportSha256"]) and entry["evaluationId"] ==
                identity("egm.evaluation.v1", verified["sealSha256"], a["attemptId"], a["versionSha256"],
                         result["scorerReportSha256"]), "Parent comparison evaluation provenance mismatch")
    return dict(result, status="compared", splits=paired_splits(child["result"], parent["result"]))


def comparison_text(comp):
    lines = ["Compare with recorded parent", "Historical synthetic matched net vs. no trade after fixture costs.",
             "Differences are child minus parent. Evaluation is descriptive."]
    for role in ("child", "parent"):
        side = comp[role]
        if side is not None:
            lines.extend([f'{role.title()} recipe: {side["recipe"]}', f'Attempt ID: {side["attemptId"]}',
                          f'Version SHA-256: {optional(side["versionSha256"])}', f'Evaluation ID: {optional(side["evaluationId"])}'])
    status = comp["status"]
    if status == "rejected":
        lines.append(f'Rejected attempt: {comp["reason"]}. No admitted child version.')
    elif status == "root":
        lines.append("Root version. No recorded parent.")
    elif status == "skipped":
        lines.append(f'{comp["role"].title()} deliberately skipped as sealed.')
    elif status == "noAttachment":
        lines.append("No evaluation ledger attached to this journal head.")
    elif status == "missingResult":
        lines.append(f'No recorded {comp["role"]} result in the attached ledger.')
    else:
        lines.extend([f'Shared ledger SHA-256: {comp["ledgerSha256"]}', f'Shared scorer SHA-256: {comp["scorerReportSha256"]}'])
        for split in comp["splits"]:
            lines.extend(["", f'{split["split"]}: {split["paired"]} of {split["total"]} sessions paired',
                          f'Paired child subtotal: {optional(split["pairedChildSubtotal"])} | Paired parent subtotal: {optional(split["pairedParentSubtotal"])}',
                          f'Paired difference subtotal: {optional(split["pairedSubtotal"])} | Complete difference: {optional(split["completeDifference"])}'])
            for s in split["sessions"]:
                lines.append(f'{s["sessionId"]}: child {s["childArm"]} {optional(s["childMatchedNet"])} ({s["childRemainingUnits"]} units remaining)'
                             f' | parent {s["parentArm"]} {optional(s["parentMatchedNet"])} ({s["parentRemainingUnits"]} units remaining)'
                             f' | difference {optional(s["difference"])}')
    return "\n".join(lines)


def signed_amount(value):
    return "Unavailable" if value is None else (f"+{value:.2f}" if value > 0 else f"{value:.2f}")


def session_cost_lines(session, arm):
    entry, exit_fill = arm["entry"], arm["exit"]
    fills = [leg for leg in (entry, exit_fill) if leg is not None]
    require(len(fills) == session["fills"] and (exit_fill is None or entry is not None), "Inconsistent recorded fills")
    fees = sum(leg["fee"] for leg in fills)
    bought = entry["price"] if entry else 0
    sold = exit_fill["price"] if exit_fill else 0
    slip = (bought - entry["quotedPrice"] if entry else 0) + (exit_fill["quotedPrice"] - sold if exit_fill else 0)
    cash = sold - bought - fees
    held = int(entry is not None) - int(exit_fill is not None)
    closed = None if held else cash
    require((money(fees), money(slip), money(cash), held, money(closed)) ==
            (session["feesPaid"], session["slippagePaid"], session["cashMovement"],
             session["remainingUnits"], session["resolvedNet"]), "Fill legs disagree with verified session costs")
    lines = [f'{session["split"]} / {session["sessionId"]} · {arm["arm"]}']
    for label, side, leg in (("Buy", "ask", entry), ("Sell", "bid", exit_fill)):
        if leg is not None:
            lines.append(f'{label} · quote line {leg["line"]} · {side} {leg["quotedPrice"]:.2f} · '
                         f'modeled fill {leg["price"]:.2f} · fee {leg["fee"]:.2f}')
    if not fills:
        lines.append("No fills recorded.")
    if exit_fill is not None:
        lines.append(f'Quoted bid minus entry ask {signed_amount(exit_fill["quotedPrice"] - entry["quotedPrice"])}'
                     f' · modeled fill difference {signed_amount(sold - bought)}')
    lines.extend([f"Slippage included in fill prices {slip:.2f} · fees paid {fees:.2f}",
                  f"Booked cash movement {signed_amount(cash)} · units remaining {held} · closed result {signed_amount(closed)}"])
    return lines


def explain_costs(entry, verified):
    heading = "Recorded execution costs · synthetic quote units"
    if entry["result"] is None:
        return f'{heading}\n{LABEL[entry["lifecycle"]]}. No recorded cost result.'
    attempt = entry["attempt"]
    recipe = attempt["proposal"]["recipe"]
    report = verified["costScorer"]
    require(report is not None and attempt["admission"] == "admitted" and
            entry["evaluationId"] == identity("egm.evaluation.v1", verified["sealSha256"], attempt["attemptId"],
                                              attempt["versionSha256"], verified["scorerReportSha256"]),
            "Cost explanation evaluation provenance mismatch")
    lines = [heading, f'Attempt {attempt["ordinal"]} · {recipe}', f'Scorer SHA-256: {verified["scorerReportSha256"]}']
    for row, source in zip(entry["result"]["sessions"], report["sessions"], strict=True):
        require((row["split"], row["sessionId"]) == (source["split"], source["id"]), "Cost session identity mismatch")
        if recipe == ROUTER:
            arm = source["outcome"]
        else:
            matches = [control["outcome"] for control in source["controls"] if control["constantArm"] == recipe]
            require(len(matches) == 1, "Expected one recorded cost control for the sealed recipe")
            arm = matches[0]
        expected_arm = source["decision"]["selectedArm"] if recipe == ROUTER else recipe
        require(row["selectedArm"] == arm["arm"] == expected_arm, "Cost explanation arm mismatch")
        lines.append("")
        lines.extend(session_cost_lines(row, arm))
    return "\n".join(lines)


def browser_plan(journal, seal, head, selected, runs=(), review_unresolved=False, compare_parent=False, explain=False,
                 queue_notices=False, *, try_shared=False):
    require(not queue_notices or runs, "--queue-notices requires at least one --queue-run")
    require(not review_unresolved or runs, "Reviewing unresolved sessions requires at least one queue receipt")
    verified = read_current_for_browser(journal, seal, head, include_scorer=explain, try_shared=try_shared)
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
    if compare_parent:
        attempts = verified["attempts"]
        for index, row in enumerate(rows):
            comp = parent_comparison(attempts[index], attempts[:index], verified)
            row["parentComparison"] = comp
            row["detail"] = comparison_text(comp) + "\n\n" + row["detail"]
    if explain:
        for row, entry in zip(rows, verified["attempts"], strict=True):
            row["detail"] = explain_costs(entry, verified) + "\n\n" + row["detail"]
    if review_unresolved:
        plan["unresolvedSessions"] = []
    if queue_notices:
        plan["queueNotices"] = []
    if runs:
        add_queue_history(rows, runs, plan.get("unresolvedSessions"), plan.get("queueNotices"))
    return plan


REVIEW_LIMIT = 8192


def review_manifest(target, journal, seal, head, runs):
    def sibling(path):
        path = Path(path).absolute()
        require(path.parent == target.parent.absolute(), "Saved inputs must be siblings of the review file")
        return path.name

    return {
        "schemaVersion": 1, "kind": "syntheticPaperStrategyReview",
        "journal": {"directory": sibling(journal), "sealSha256": seal, "headSha256": head},
        "queueRuns": [{"directory": sibling(path), "manifestSha256": manifest, "receiptSha256": receipt}
                      for path, manifest, receipt in runs],
    }


def review_inputs(parent, manifest):
    keys(manifest, "schemaVersion kind journal queueRuns")
    require(type(manifest["schemaVersion"]) is int and manifest["schemaVersion"] == 1
            and manifest["kind"] == "syntheticPaperStrategyReview", "Unsupported saved review")
    journal = manifest["journal"]
    keys(journal, "directory sealSha256 headSha256")
    require(hexpin(journal["sealSha256"]) and hexpin(journal["headSha256"]), "Invalid saved journal pins")
    require(type(manifest["queueRuns"]) is list and len(manifest["queueRuns"]) <= 4,
            "Expected at most four saved queue runs")
    seen = set()

    def source(name):
        require(type(name) is str and PART.fullmatch(name), "Invalid saved sibling name")
        path = parent / name
        with directory(path) as fd:
            st = os.fstat(fd)
        inode = (st.st_dev, st.st_ino)
        require(inode not in seen, "Saved sources must be distinct directories")
        seen.add(inode)
        return path

    path = source(journal["directory"])
    runs = []
    for row in manifest["queueRuns"]:
        keys(row, "directory manifestSha256 receiptSha256")
        require(hexpin(row["manifestSha256"]) and hexpin(row["receiptSha256"]), "Invalid saved queue pins")
        runs.append((source(row["directory"]), row["manifestSha256"], row["receiptSha256"]))
    return path, journal["sealSha256"], journal["headSha256"], runs


def publish_review(parent_fd, name, data):
    # Hard-link the complete synced file with create-only semantics, even for racing saves.
    temp = ".paper-review-" + secrets.token_hex(16)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent_fd)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd, follow_symlinks=False)
    finally:
        os.unlink(temp, dir_fd=parent_fd)


def save_review(target, journal, seal, head, runs):
    require(PART.fullmatch(target.name), "Invalid review filename")
    with directory(target.parent) as fd:
        manifest = review_manifest(target, journal, seal, head, runs)
        path, seal, head, runs = review_inputs(target.parent, manifest)
        browser_plan(path, seal, head, None, runs)
        data = wire(manifest)
        publish_review(fd, target.name, data)
    return sha(data)


def open_review(target, pin):
    require(PART.fullmatch(target.name), "Invalid review filename")
    require(hexpin(pin), "Invalid review SHA-256")
    with directory(target.parent) as fd:
        raw = read_at(fd, target.name, REVIEW_LIMIT)
    require(sha(raw) == pin, "Review SHA-256 mismatch")
    return review_inputs(target.parent, strict_json(raw))


def switch_saved_review(parent, options, name, pin):
    require(PART.fullmatch(name), "Invalid sibling filename")
    journal, seal, head, runs = open_review(parent / name, pin)
    return browser_plan(journal, seal, head, None, runs, try_shared=True,
                        review_unresolved=bool(runs) and options["review_unresolved"],
                        queue_notices=bool(runs) and options["queue_notices"],
                        compare_parent=options["compare_parent"], explain=options["explain"])


def main():
    cli = argparse.ArgumentParser(description=__doc__, epilog=(
        "For example, add --save-review review.json to a verified direct invocation. Later, use "
        "--open-review review.json --review-sha256 PIN. Keep the digest separately. The file records "
        "input names and pins. Each source is checked on reopen, and the journal can advance after capture."
    ))
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument("--save-review", type=Path, metavar="FILE",
                       help="Verify direct sibling inputs, create FILE once, and print its SHA-256 to retain separately.")
    modes.add_argument("--open-review", type=Path, metavar="FILE",
                       help="Reopen with --review-sha256 PIN and verify all sibling inputs again before display.")
    cli.add_argument("--review-sha256", metavar="PIN", help="Independently retained SHA-256 of FILE for --open-review.")
    cli.add_argument("journal", type=Path, nargs="?")
    cli.add_argument("--seal-sha256")
    # Preserve the previously unambiguous direct-mode abbreviation after adding --save-review.
    cli.add_argument("--s", dest="seal_sha256", help=argparse.SUPPRESS)
    cli.add_argument("--current-head-sha256")
    cli.add_argument("--attempt-id", help="Select a full attempt ID from this exact cohort; default is the first row.")
    cli.add_argument("--queue-run", action="append", nargs=3, metavar=("DIR", "MANIFEST_SHA256", "RECEIPT_SHA256"),
                     help="Add a pinned historical queue receipt to Detail, up to four in supplied order.")
    cli.add_argument("--queue-notices", action="store_true",
                     help="Review reported failures and capacity deferrals in the supplied historical receipts.")
    cli.add_argument("--unresolved-sessions", action="store_true",
                     help="Review unresolved scored sessions from the supplied queue receipts in physical order.")
    cli.add_argument("--compare-parent", action="store_true",
                     help="Compare each admitted child with its recorded parent in this journal's attached ledger.")
    cli.add_argument("--explain-costs", action="store_true",
                     help="Show the attached scorer's quoted prices, modeled fills, fees and booked result in Detail.")
    cli.add_argument("--gtk", action="store_true", help="Open native windows in a local Linux Wayland session.")
    cli.add_argument("--appearance", choices=["dark"], help="Request the GTK dark preference for these windows.")
    a = cli.parse_args()
    if a.appearance and not a.gtk:
        cli.error("--appearance requires --gtk")
    if a.open_review:
        if a.review_sha256 is None or any(x is not None for x in
                                          (a.journal, a.seal_sha256, a.current_head_sha256, a.queue_run)):
            cli.error("--open-review requires --review-sha256 and excludes direct evidence arguments")
    elif a.review_sha256 is not None or None in (a.journal, a.seal_sha256, a.current_head_sha256):
        cli.error("direct input requires journal, --seal-sha256 and --current-head-sha256; --review-sha256 requires --open-review")
    if a.save_review and (a.gtk or a.attempt_id is not None or a.unresolved_sessions or
                          a.compare_parent or a.explain_costs or a.queue_notices):
        cli.error("--save-review accepts evidence arguments only")
    options = dict(review_unresolved=a.unresolved_sessions, queue_notices=a.queue_notices,
                   compare_parent=a.compare_parent, explain=a.explain_costs)
    journal, seal, head, runs = a.journal, a.seal_sha256, a.current_head_sha256, a.queue_run or []
    try:
        if a.save_review:
            print(save_review(a.save_review, journal, seal, head, runs))
            return 0
        if a.open_review:
            journal, seal, head, runs = open_review(a.open_review, a.review_sha256)
        plan = browser_plan(journal, seal, head, a.attempt_id, runs, **options)
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as error:
        print(f"Paper strategy browser could not open the journal: {error}", file=sys.stderr)
        return 1
    if a.gtk:
        from paper_strategy_gtk import display
        switch = partial(switch_saved_review, a.open_review.parent, options) if a.open_review else None
        return display(plan, dark=a.appearance == "dark", switch=switch)
    sys.stdout.buffer.write(wire(plan))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
