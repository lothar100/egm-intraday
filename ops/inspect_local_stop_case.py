"""Read a saved historical local synthetic Pause/Drain case without a child."""

import sys

# This is a read-only entry point even when launched without Python's -B flag.
sys.dont_write_bytecode = True

import argparse
from pathlib import Path

from local_paper_stop_case import read_case


def describe(view):
    opening = view["opening"]
    status = view["status"]
    lines = [f"Local Stop Case {view['caseId']}: synthetic paper only."]
    if status == "notConcluded":
        lines.append("No recorded conclusion. This does not establish whether a child started or a command was sent.")
    elif status == "outcomeUnknown":
        lines.append(f"Command: {view['choice'].title()} may have been sent. Outcome unknown; do not retry.")
    elif status == "noControlSent":
        lines.append("Command: the original local supervisor recorded no command write and reaped its child.")
    else:
        ending = view["ending"]
        choice = ending["action"]
        final = ending["terminal"]
        clauses = {row["action"]["id"]: row for row in ending["actions"]}
        lines.append(f"Command: recorded synthetic {choice.title()} applied to the previewed local case.")
        if ending["after"]["workingOrder"]["cancelPending"]:
            lines.append("Order: cancellation requested at revision 2, not yet confirmed then; both buy units remained reserved.")
        else:
            lines.append("Order: Pause did not request cancellation of working buy B.")
        fill = clauses["F2"]
        lines.append(f"Execution: the later recorded F2 buy fill left {fill['state']['held']} held and "
                     f"{fill['state']['reservedBuy']} reserved.")
        if clauses["A1"]["action"]["outcome"] == "accepted":
            lines.append("Order: A1 subsequently confirmed cancellation of the remaining buy unit.")
        else:
            lines.append("Order: A1 did not cancel the remaining buy unit because cancellation was not pending.")
        if clauses["F4"]["nativeFill"]:
            lines.append("Execution: the later scripted reducing sell filled.")
        else:
            lines.append("Execution: the reducing order was refused while B remained working; no reducing fill.")
        working = final["workingOrder"]
        ending_order = f"{working['orderId']} remains working; unresolved exposure" if working else "no working order"
        lines.append(f"Historical synthetic revision 10: {final['held']} held, {final['reservedBuy']} reserved buy; {ending_order}.")
    if opening is not None and status != "recordedSyntheticTerminal":
        state = opening["current"]
        lines.append(f"Last observed historical revision 2: {state['held']} held, {state['reservedBuy']} reserved buy. "
                     "Buy B was partial; cancellation was not pending. Current exposure is unknown.")
    elif opening is None:
        lines.append("No saved opening exposure; current exposure is unknown.")
    if view["terminalEnvelopeSha256"] is not None:
        lines.append(f"Terminal envelope SHA-256: {view['terminalEnvelopeSha256']}")
    if "matchedReservationSha256" in view:
        lines.append(f"Reservation bytes match the supplied SHA-256: {view['matchedReservationSha256']}.")
    if view["matchedIndependentPin"]:
        lines.append("Matches supplied independent terminal pin; this does not authenticate the original observer.")
    else:
        lines.append("Local recorded content only; no independent terminal pin was supplied.")
    lines.append("No current account, brokerage flatness, protection, or safe shutdown was established.")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("case", type=Path)
    parser.add_argument("--expected-terminal-sha")
    parser.add_argument("--expected-reservation-sha", help="Verify the independently retained reservation digest.")
    args = parser.parse_args()
    try:
        print(describe(read_case(args.case, args.expected_terminal_sha,
                                 expected_reservation=args.expected_reservation_sha)))
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
        print("Local Stop Case outcome unavailable. No verified saved view; do not retry a possible command.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
