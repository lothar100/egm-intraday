"""Describe the geometry of observations in one verified private quote recording."""

import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import prepare_quote_recording as prep


PLAN_KIND = "recordedQuoteObservationPlan"
REPORT_KIND = "recordedQuoteObservationReport"
PLAN_LIMIT, REPORT_LIMIT, BIN_LIMIT = 4096, 16384, 128


class Args(argparse.ArgumentParser):
    def error(self, _):
        self.exit(2, "Invalid quote observation command or arguments.\n")


def load_plan(path, expected, packet_sha):
    raw = prep.read_pinned(path, PLAN_LIMIT, expected, "observation plan digest mismatch")
    try:
        plan = prep.strict_declaration(raw)
    except prep.Refusal as error:
        raise prep.Refusal("invalid observation plan JSON") from error
    prep.require(prep.shape(plan, "schemaVersion kind packetSha256 binWidthNs") and
                 type(plan["schemaVersion"]) is int and plan["schemaVersion"] == 1 and
                 plan["kind"] == PLAN_KIND, "unexpected observation plan")
    prep.require(plan["packetSha256"] == packet_sha, "observation plan refers to a different packet")
    return prep.token(plan["binWidthNs"], 1, 86_400 * 10**9, "invalid observation bin width")


def clock_geometry(rows, name, declaration, check):
    present = eligible = advances = ties = decreases = 0
    first = last = minimum = maximum = None
    missing_start, missing_best = None, None
    previous, advance_best = None, None

    def finish_missing(start, stop):
        nonlocal missing_best
        length = stop - start + 1
        if missing_best is None or length > missing_best["rowCount"]:
            missing_best = dict(firstOrdinal=start, lastOrdinal=stop, rowCount=length)

    for row in rows:
        check()
        ordinal, raw = row["physicalOrdinal"], row[name]
        if raw is None:
            if missing_start is None:
                missing_start = ordinal
            # Missing rows break physical adjacency on this axis only.
            previous = None
            continue
        if missing_start is not None:
            finish_missing(missing_start, ordinal - 1)
            missing_start = None

        value = int(raw)
        present += 1
        last = dict(ordinal=ordinal, ns=raw)
        if first is None:
            first = last
        minimum = value if minimum is None else min(value, minimum)
        maximum = value if maximum is None else max(value, maximum)
        if previous is not None:
            delta = value - previous
            eligible += 1
            if delta > 0:
                advances += 1
                # Updating only on strict inequality gives earliest equal maximum.
                if advance_best is None or delta > int(advance_best["deltaNs"]):
                    advance_best = dict(fromOrdinal=ordinal - 1, toOrdinal=ordinal, deltaNs=str(delta))
            elif delta == 0:
                ties += 1
            else:
                decreases += 1
        previous = value

    if missing_start is not None:
        finish_missing(missing_start, len(rows))
    return dict(declaredSlot=declaration, presentRows=present, missingRows=len(rows) - present,
                firstPhysical=first, lastPhysical=last,
                minObservedNs=None if minimum is None else str(minimum),
                maxObservedNs=None if maximum is None else str(maximum),
                longestMissingPhysicalRun=missing_best,
                adjacentPresentPairs=eligible, increasePairs=advances, tiePairs=ties, decreasePairs=decreases,
                largestAdjacentIncrease=advance_best)


def window_grid(rows, window, width, check):
    start, end, name = int(window["startNs"]), int(window["endNs"]), window["clock"]
    count, remainder = divmod(end - start, width)
    prep.require(remainder == 0 and 1 <= count <= BIN_LIMIT, "window does not divide into 1 to 128 whole bins")
    bins = [0] * count
    unassigned = 0
    for row in rows:
        check()
        if row[name] is None:
            unassigned += 1
        else:
            # Verified against the original half-open selection in preparation.
            bins[(int(row[name]) - start) // width] += 1

    runs = []
    low = 0
    while low < count:
        check()
        if bins[low] > 0:
            low += 1
            continue
        high = low + 1
        while high < count and bins[high] == 0:
            high += 1
        where = ("wholeWindow" if low == 0 and high == count else "leading" if low == 0 else
                 "trailing" if high == count else "interior")
        runs.append(dict(position=where, firstBin=low, endBinExclusive=high))
        low = high

    return dict(clock=name, startNs=window["startNs"], endNs=window["endNs"], binWidthNs=str(width),
                totalBins=count, observedRowsByBin=bins, binsWithObservedRows=sum(n > 0 for n in bins),
                assignedRows=len(rows) - unassigned, missingSelectionClockRows=unassigned, emptyObservedRuns=runs)


def observation_report(source, width, plan_sha, packet_sha, check):
    m, rows = source["declaration"], source["records"]
    clock_order = prep.CLOCKS
    joint = {format(i, "03b"): 0 for i in range(8)}
    for row in rows:
        check()
        key = "".join("1" if row[name] is not None else "0" for name in clock_order)
        joint[key] += 1

    return prep.canonical(dict(
        schemaVersion=1, kind=REPORT_KIND,
        inputs=dict(declarationSha256=source["declarationSha256"], dataSha256=source["dataSha256"],
                    packetSha256=packet_sha, observationPlanSha256=plan_sha),
        recording=dict(recordingId=m["recordingId"], declaredOrigin=m["origin"],
                       declaredMapping=m["mapping"], declaredClockRelation=m["clocks"]["relation"],
                       physicalOrder=m["window"]["physicalOrder"], rowCount=len(rows)),
        selectedWindow=window_grid(rows, m["window"], width, check),
        clocks={name: clock_geometry(rows, name, m["clocks"][name], check) for name in clock_order},
        jointClockPresence=dict(clockOrder=list(clock_order), rowsByPresentMask=joint),
        boundary=dict(observationGeometryOnly=True, coverageEstablished=False, rightsAuthenticated=False,
                      clocksVerified=False, availabilityVerified=False, nativeCaptureEmitted=False,
                      providerContacted=False, strategyExecuted=False, executionControls=False)))


def process(args, check):
    pins = (args.declaration_sha256, args.data_sha256, args.packet_sha256, args.plan_sha256)
    if args.operation == "verify":
        pins += (args.report_sha256,)
    prep.require(all(map(prep.pin_form, pins)), "expected independently retained SHA-256 pins for all inputs")
    width = load_plan(args.plan, args.plan_sha256, args.packet_sha256)
    check()
    # Reconstruct from originals once, reusing the declaration-before-data gate.
    # Never trust fields parsed from a received packet solely because its own pin matches.
    original, _, _ = prep.packet(args.declaration, args.declaration_sha256, args.data, args.data_sha256, check)
    captured = prep.read_pinned(args.packet, prep.PACKET_LIMIT, args.packet_sha256,
                               "prepared packet digest mismatch", private=True)
    prep.require(captured == original, "prepared packet differs from the pinned original inputs")
    check()
    result = observation_report(json.loads(original), width, args.plan_sha256, args.packet_sha256, check)
    prep.require(len(result) <= REPORT_LIMIT, "observation report exceeded its byte budget")
    if args.operation == "inspect":
        prep.publish(args.report, result, check)
    else:
        got = prep.read_pinned(args.report, REPORT_LIMIT, args.report_sha256,
                               "observation report digest mismatch", private=True)
        prep.require(got == result, "observation report differs from the pinned original inputs and plan")
    check()
    receipt = prep.canonical(dict(schemaVersion=1, reportSha256=prep.sha(result), observationGeometryOnly=True,
                                  kind="inspectedQuoteRecording" if args.operation == "inspect" else
                                  "verifiedQuoteRecordingObservationReport"))
    try:
        prep.emit(sys.stdout.fileno(), receipt, check)
    except (OSError, ValueError) as error:
        raise prep.Refusal("receipt delivery failed; the requested report name may already exist") from error
    check()
    return 0


def main():
    parser = Args(prog="inspect_quote_recording", description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    for operation in ("inspect", "verify"):
        mode = commands.add_parser(operation)
        for role in ("declaration", "data", "packet", "plan"):
            mode.add_argument(role, type=Path)
            mode.add_argument(role + "_sha256")
        mode.add_argument("report", type=Path)
        if operation == "verify":
            mode.add_argument("report_sha256")
    args = parser.parse_args()
    try:
        with prep.cancellation() as check:
            try:
                return process(args, check)
            except prep.Refusal as error:
                diagnostic = f"Quote observation refused: {error}\n"
            except (OSError, ValueError, TypeError, RecursionError):
                diagnostic = "Quote observation refused: unexpected local data or I/O failure.\n"
            try:
                prep.emit(sys.stderr.fileno(), diagnostic.encode("ascii"), check)
            except (OSError, ValueError):
                pass
            check()
            return 1
    except prep.Cancelled as error:
        return error.args[0]


if __name__ == "__main__":
    sys.exit(main())
