"""Inspect a bounded local historical CSV handoff, never market or strategy execution."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys


CSV_LIMIT = 2 << 20
MANIFEST_LIMIT = 8192
ROW_LIMIT = 20_000
NS_I64 = (1 << 63) - 1
FIELDS = ("ts_event", "ts_recv", "publisher_id", "instrument_id", "sequence", "action", "side", "flags",
          "depth", "bid_px_00", "ask_px_00", "bid_sz_00", "ask_sz_00")
MANIFEST_KEYS = {"schemaVersion", "layout", "origin", "source", "dataset", "venue", "nativeSymbol",
                 "publisherId", "instrumentId", "scope", "eventClock", "captureClock", "selectionClock",
                 "startNs", "endNs", "sampling", "rowOrder", "rights", "rightsReference", "retention",
                 "csvSha256", "undefinedPriceRaw"}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def bounded(path, limit, label):
    require(stat.S_ISREG(path.lstat().st_mode), f"Expected a regular local {label} file.")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), f"Expected a regular local {label} file.")
        raw = stream.read(limit + 1)
    require(0 < len(raw) <= limit, f"Invalid {label} byte count.")
    return raw


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def strict_object(raw):
    def pairs(values):
        obj = dict(values)
        require(len(obj) == len(values), "Duplicate manifest field.")
        return obj
    return json.loads(raw, object_pairs_hook=pairs)


def int_token(token, low, high, name):
    require(isinstance(token, str) and re.fullmatch(r"(?:0|-?[1-9][0-9]{0,19})", token) is not None,
            f"Expected invariant integer: {name}.")
    value = int(token)
    require(low <= value <= high, f"Integer out of range: {name}.")
    return value


def label(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,64}", value) is not None


def load_manifest(path):
    raw = bounded(path, MANIFEST_LIMIT, "manifest")
    m = strict_object(raw)
    require(isinstance(m, dict) and m.keys() == MANIFEST_KEYS and type(m["schemaVersion"]) is int and
            m["schemaVersion"] == 1 and m["layout"] == "egm-mbp1-level0-int-v1", "Invalid manifest schema.")
    require(all(label(m[k]) for k in ("source", "dataset", "venue", "nativeSymbol", "rightsReference")),
            "Invalid source/symbol/rights evidence label.")
    require(m["origin"] in ("syntheticStandIn", "userSuppliedHistorical"), "Unrecognized evidence origin.")
    synthetic = m["origin"] == "syntheticStandIn"
    require(synthetic and m["rights"] == "syntheticFixture" and m["retention"] == "fixtureOnly" or
            not synthetic and m["rights"] == "authorizedOfflineProcessing" and m["retention"] == "privateNoRepo",
            "CSV not opened: missing compatible offline rights or private retention declaration.")
    require(m["scope"] == "singleVenueTopOfBook" and m["eventClock"] == "sourceEventUtc" and
            m["captureClock"] == m["selectionClock"] == "providerCaptureUtc",
            "Expected a single-venue provider-capture window, not NBBO or local receipt.")
    require(m["sampling"] in ("allExportedRows", "sampled", "unknown") and m["rowOrder"] == "asExported",
            "Expected original export order and explicit sampling.")
    require(isinstance(m["csvSha256"], str) and re.fullmatch(r"[0-9a-f]{64}", m["csvSha256"]),
            "Expected a lowercase raw CSV SHA-256.")
    publisher = int_token(m["publisherId"], 1, (1 << 16) - 1, "publisherId")
    instrument = int_token(m["instrumentId"], 1, (1 << 32) - 1, "instrumentId")
    start = int_token(m["startNs"], 1, NS_I64, "startNs")
    end = int_token(m["endNs"], 1, NS_I64, "endNs")
    require(0 < end - start <= 60_000_000_000, "Expected a positive window no longer than 60 seconds.")
    undefined = int_token(m["undefinedPriceRaw"], -(1 << 63), NS_I64, "undefinedPriceRaw")
    return m, sha(raw), (publisher, instrument, start, end, undefined)


def inspect(manifest_path, csv_path):
    m, manifest_sha, (publisher, instrument, start, end, undefined) = load_manifest(manifest_path)
    raw = bounded(csv_path, CSV_LIMIT, "CSV")
    require(sha(raw) == m["csvSha256"], "CSV byte digest differs from manifest.")
    reader = csv.reader(io.StringIO(raw.decode("ascii"), newline=""), strict=True)
    require(tuple(next(reader, ())) == FIELDS, "Unexpected CSV header; apply the documented local profile.")
    counts = dict.fromkeys(("rows", "eventOff100NsGrid", "captureOff100NsGrid", "priceOffEightDecimalGrid",
                            "eventLaterThanCapture", "captureDecreases", "captureTies", "sequenceDecreases",
                            "sequenceRepeats", "sequenceNonunitIncreases", "identicalProfileRows", "undefinedSides",
                            "nonpositiveSides", "zeroSizeSides", "lockedRows", "crossedRows"), 0)
    previous_recv = previous_seq = first_recv = None
    seen = set()
    for ordinal, row in enumerate(reader, 1):
        require(ordinal <= ROW_LIMIT, "CSV row limit exceeded.")
        try:
            require(len(row) == len(FIELDS), "Invalid field count.")
            event_s, recv_s, pub_s, inst_s, seq_s, action, side, flags, depth, bid_s, ask_s, bs_s, as_s = row
            event = int_token(event_s, 1, NS_I64, "ts_event")
            recv = int_token(recv_s, 1, NS_I64, "ts_recv")
            require(start <= recv < end, "Capture timestamp outside the half-open declared window.")
            require(int_token(pub_s, 1, (1 << 16) - 1, "publisher_id") == publisher and
                    int_token(inst_s, 1, (1 << 32) - 1, "instrument_id") == instrument,
                    "Mixed or unexpected publisher/instrument.")
            seq = int_token(seq_s, 0, (1 << 32) - 1, "sequence")
            require(re.fullmatch(r"[A-Z]", action) and re.fullmatch(r"[A-Z]", side), "Invalid raw action or side code.")
            int_token(flags, 0, 255, "flags")
            int_token(depth, 0, 255, "depth")
            bid = int_token(bid_s, -(1 << 63), NS_I64, "bid_px_00")
            ask = int_token(ask_s, -(1 << 63), NS_I64, "ask_px_00")
            bs = int_token(bs_s, 0, (1 << 32) - 1, "bid_sz_00")
            az = int_token(as_s, 0, (1 << 32) - 1, "ask_sz_00")
        except ValueError as e:
            raise ValueError(f"CSV record {ordinal}: {e}") from None
        key = tuple(row)
        counts["rows"] += 1
        counts["identicalProfileRows"] += key in seen
        seen.add(key)
        counts["eventOff100NsGrid"] += event % 100 != 0
        counts["captureOff100NsGrid"] += recv % 100 != 0
        counts["eventLaterThanCapture"] += event > recv
        counts["captureDecreases"] += previous_recv is not None and recv < previous_recv
        counts["captureTies"] += previous_recv is not None and recv == previous_recv
        counts["sequenceDecreases"] += previous_seq is not None and seq < previous_seq
        counts["sequenceRepeats"] += previous_seq is not None and seq == previous_seq
        counts["sequenceNonunitIncreases"] += previous_seq is not None and seq > previous_seq + 1
        counts["priceOffEightDecimalGrid"] += any(px != undefined and px % 10 != 0 for px in (bid, ask))
        counts["undefinedSides"] += (bid == undefined) + (ask == undefined)
        counts["nonpositiveSides"] += (bid != undefined and bid <= 0) + (ask != undefined and ask <= 0)
        counts["zeroSizeSides"] += (bs == 0) + (az == 0)
        if bid != undefined and ask != undefined and bid > 0 and ask > 0 and bs > 0 and az > 0:
            counts["lockedRows"] += bid == ask
            counts["crossedRows"] += bid > ask
        first_recv = recv if first_recv is None else first_recv
        previous_recv, previous_seq = recv, seq

    require(counts["rows"] != 0, "CSV has no quote rows; do not replace the selected window after inspection.")
    notes = ["providerCaptureClockNotLocal", "noVerifiedSnapshotStatusOrSequenceContinuity"]
    if any(counts[k] for k in ("eventOff100NsGrid", "captureOff100NsGrid", "priceOffEightDecimalGrid")):
        notes.append("legacyPrecisionLoss")
    if counts["captureDecreases"]:
        notes.append("captureOrderNotMonotonic")
    if m["sampling"] != "allExportedRows":
        notes.append("samplingIncompleteOrUnknown")
    return dict(schemaVersion=1, kind="historicalHandoffDiagnostics", manifestSha256=manifest_sha,
                origin=m["origin"], source=m["source"], dataset=m["dataset"], venue=m["venue"],
                nativeSymbol=m["nativeSymbol"], scope=m["scope"], csvSha256=m["csvSha256"],
                eventClock=m["eventClock"], captureClock=m["captureClock"], clockCompatibility="unverified",
                localReceiptAvailable=False, replayEligible=False, strategyResults=None,
                selectionClock=m["selectionClock"], startNs=m["startNs"], endNs=m["endNs"],
                sampling=m["sampling"], rowOrder=m["rowOrder"], coverageVerified=False,
                recordedFirstCaptureNs=str(first_recv), recordedLastCaptureNs=str(previous_recv),
                eligibilityNotes=notes, counts=counts)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("manifest", type=Path)
    ap.add_argument("csv", type=Path)
    args = ap.parse_args()
    try:
        result = inspect(args.manifest, args.csv)
    except (OSError, ValueError, UnicodeError, csv.Error) as error:
        print(f"Historical handoff not inspected: {error}", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
