"""As-of paper amendment vs separately authored booked observations; no authority."""
from argparse import Action, ArgumentParser
from bisect import bisect_right
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import PurePosixPath
import re
import stat
import sys

SOURCE = "6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b"
OPENING = "85009913cf3ba9a2851c59097002ad02d6a0341064c23716149967646b72b636"
CLOCK = "e1117b4ae15d5ff20b94f36f3a47710a1e9e440fd072d42043b153042bb168d2"
REPORTS = {
    "main": ("9cc83212e7709682192e168cefee7ac50a7065209de85978c28bac4559a264bb",
             "c49cd9a96ce9da0bc22d28531e73805872521959bf18d7006d86c8c3a60370cc"),
    "price": ("24d9020945657196c6b11f09db6cd4b587fa2a8083c296cf3a9823b975472adf",
              "3984cef8149d5b8310315ad5636e8ab2bed69ffac74ac8a04a23842ce315c57c"),
}
WORD = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}\Z", re.ASCII)
HEX = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
MONEY = re.compile(r"(-?)(0|[1-9][0-9]{0,7})(?:\.([0-9]{1,2}))?\Z", re.ASCII)
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
DATA_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class Invalid(ValueError):
    pass


def need(condition, msg):
    if not condition:
        raise Invalid(msg)


def digest(raw):
    return sha256(raw).hexdigest()


def token(value, pattern=WORD):
    return type(value) is str and pattern.fullmatch(value) is not None


def integer(value, lo, hi):
    return type(value) is int and lo <= value <= hi


def keys(obj, expected):
    need(type(obj) is dict and obj.keys() == set(expected.split()), "Invalid object fields.")


def stable(raw):
    return (raw.st_dev, raw.st_ino, raw.st_uid, raw.st_mode, raw.st_nlink, raw.st_size,
            raw.st_mtime_ns, raw.st_ctime_ns)


def capture(path, limit):
    """Capture one owner regular input once; no path or links from the data."""
    p = PurePosixPath(path)
    need(p.name and len(path) <= 768 and path.isascii() and ".." not in p.parts and not path.startswith("//") and str(p)==path,
         "Expected an unambiguous input path.")
    if not p.is_absolute():
        p = PurePosixPath(os.getcwd()) / p
    with ExitStack() as stack:
        parent = os.open("/", DIR_FLAGS)
        stack.callback(os.close, parent)
        for part in p.parts[1:-1]:
            parent = os.open(part, DIR_FLAGS, dir_fd=parent)
            stack.callback(os.close, parent)
        named = os.stat(p.name, dir_fd=parent, follow_symlinks=False)
        need(stat.S_ISREG(named.st_mode) and named.st_uid == os.geteuid() and named.st_nlink == 1
             and 0 < named.st_size <= limit, "Input is not a bounded owned regular file.")
        fd = os.open(p.name, DATA_FLAGS, dir_fd=parent)
        stack.callback(os.close, fd)
        stamp = stable(named)
        need(stamp == stable(os.fstat(fd)), "Input changed before capture.")
        out = bytearray()
        while len(out) <= named.st_size:
            raw = os.read(fd, min(8192, named.st_size + 1 - len(out)))
            if not raw:
                break
            out.extend(raw)
        need(len(out) == named.st_size and stamp == stable(os.fstat(fd)) ==
             stable(os.stat(p.name, dir_fd=parent, follow_symlinks=False)), "Input changed during capture.")
        return bytes(out)


def json_object(items):
    obj = dict(items)
    need(len(items) == len(obj), "Duplicate JSON field.")
    return obj


def json_int(value):
    need(len(value) <= 13, "Out-of-bounds JSON integer.")
    return int(value)


def reject_numeric(_):
    raise Invalid("Non-integral fixture field.")


def canonical(value):
    return (json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True) + "\n").encode("ascii")


def fixture(raw, pin):
    need(token(pin, HEX) and digest(raw) == pin, "Input pin does not match capture.")
    need(0 < len(raw) <= 65536 and raw.isascii() and raw.endswith(b"\n"), "Fixture byte encoding or size.")
    # Only closed simple token strings are accepted; no escaped characters.
    need(b"\\" not in raw, "Escaped fields are unsupported.")
    depth = 0
    quoted = False
    for b in raw:
        if b == 34:
            quoted = not quoted
        elif not quoted:
            if b in (91, 123):
                depth += 1
                need(depth <= 8, "Fixture structure exceeded limits.")
            elif b in (93, 125):
                depth -= 1
                need(depth >= 0, "Fixture structure is invalid.")
    need(not quoted and depth == 0, "Fixture structure is invalid.")
    obj = json.loads(raw, object_pairs_hook=json_object, parse_int=json_int, parse_float=reject_numeric,
                     parse_constant=reject_numeric)
    need(raw == canonical(obj), "Fixture is not canonical LF ASCII JSON.")
    return obj


@dataclass(frozen=True)
class Working:
    id: str
    side: str
    leaves: int


@dataclass(frozen=True)
class Booking:
    capture: str
    cursor: int
    source: int
    received: int
    physical: int
    logical: int
    held_units: int | None
    gross_execution_cents: int | None
    working: tuple[Working, ...] | None


@dataclass(frozen=True)
class Arrival:
    tick: int
    scope: tuple[str, ...]
    booking: Booking


@dataclass(frozen=True)
class Prefix:
    physical: int
    last_applied_physical: int
    logical: int
    effective_net_units: int
    gross_execution_cents: int
    long_only_unresolved: bool
    head: str
    receipt_kind: str


@dataclass(frozen=True)
class Case:
    name: str
    profile: str
    cuts: tuple[int, ...]
    arrivals: tuple[Arrival, ...]


def cents(text):
    m = MONEY.fullmatch(text) if type(text) is str else None
    need(m is not None, "Invalid expected exact native amount.")
    amount = 100 * int(m[2]) + int((m[3] or "").ljust(2, "0"))
    return -amount if m[1] else amount


def native_bits(raw, profile, clock):
    pin, tape = REPORTS[profile]
    need(0 < len(raw) <= 65536 and digest(raw) == pin, "Unrecognized native amendment report.")
    # The only native grammars are the two independently pinned exact reports.
    doc = json.loads(raw, object_pairs_hook=json_object)
    need(doc["kind"] == "syntheticExecutionAdjustmentHistory" and doc["sourceLedgerSha256"] == SOURCE
         and doc["tapeSha256"] == tape and doc["syntheticOnly"] is True and doc["accountStateVerified"] is False
         and doc["orderStateModified"] is False and doc["riskCapacityInferred"] is False and
         len(clock) == len(doc["receipts"]) + 1, "Native hold scope or cut schedule mismatch.")
    original = tuple(doc["originalOrders"])
    historical = tuple(Working(row["orderId"], row["side"], row["outstanding"])
                       for row in original if row["outstanding"] != 0)
    need(not historical, "Unexpected original terminal working inventory.")
    def prefix(physical, applied, logical, derived, head, kind):
        units = derived["effectiveNetUnits"]
        gross = cents(derived["grossNetCashMovement"])
        need(gross == cents(derived["grossSellProceeds"]) - cents(derived["grossBuyCost"])
             and (units < 0) is derived["negativeDerivedUnits"], "Inconsistent pinned native balance.")
        return Prefix(physical, applied, logical, units, gross,
                      units < 0 or any(row["effectiveExceedsOriginalRequest"] for row in derived["orders"]), head, kind)
    frames = [prefix(0, 0, 0, doc["originalDerived"], "F2", "originalNativeTerminal")]
    for historical_row in doc["receipts"]:
        physical = historical_row["physicalReceipt"]
        curr = historical_row["currentRoot"]["head"]["id"]
        kind = historical_row["result"]
        need(physical == len(frames), "Invalid native physical receipt order.")
        last = frames[-1]
        if kind == "identicalRetry":
            need(curr == last.head, "Retry changed the current amendment head.")
            applied, logical = last.last_applied_physical, last.logical
        else:
            need(kind in ("correctionApplied", "bustApplied") and historical_row["receipt"]["sequence"] == last.logical + 1,
                 "Invalid native logical receipt order.")
            applied, logical = physical, last.logical + 1
        frames.append(prefix(physical, applied, logical, historical_row["derived"], curr, kind))
    return tuple(frames), original


SCOPE = ("account", "epoch", "instrument", "run", "openingSha256")


def read_booking(row, lo, hi):
    keys(row, "arrival observation")
    obs = row["observation"]
    keys(obs, "account epoch instrument run openingSha256 captureId cursor source received physical logical bookedHeld bookedGrossCents working")
    scope = tuple(obs[k] for k in SCOPE)
    need(all(token(x) for x in scope[:-1]) and token(scope[-1], HEX) and token(obs["captureId"])
         and integer(row["arrival"], lo, hi) and integer(obs["source"], 0, hi) and integer(obs["received"], lo, hi)
         and integer(obs["cursor"], 1, 32) and integer(obs["physical"], 0, 5) and integer(obs["logical"], 0, 3),
         "Invalid booking clocks or typed identity.")
    u, g, w = obs["bookedHeld"], obs["bookedGrossCents"], obs["working"]
    need((u is None or integer(u, 0, 1000000)) and (g is None or integer(g, -1000000000, 1000000000)),
         "Invalid booked units or gross execution amount.")
    if w is not None:
        need(type(w) is list and len(w) <= 16, "Invalid closed working roster.")
        rows = []
        for x in w:
            keys(x, "id side leaves")
            need(token(x["id"]) and x["side"] in ("buy", "sell") and integer(x["leaves"], 1, 1000000),
                 "Invalid working-order leaf.")
            rows.append(Working(x["id"], x["side"], x["leaves"]))
        need(rows == sorted(rows, key=lambda x: x.id) and len({x.id for x in rows}) == len(rows),
             "Duplicate or unordered working-order identity.")
        w = tuple(rows)
    return Arrival(row["arrival"], scope, Booking(obs["captureId"],obs["cursor"],obs["source"],obs["received"],
                   obs["physical"],obs["logical"],u,g,w))


def read_cases(doc, limit0, limit1):
    keys(doc, "schemaVersion openingSha256 cases")
    need(integer(doc["schemaVersion"], 1, 1) and doc["openingSha256"] == OPENING and
         type(doc["cases"]) is list and 0 < len(doc["cases"]) <= 16, "Invalid book opening or case count.")
    result = {}
    for row in doc["cases"]:
        keys(row, "id profile rows cuts")
        name, profile = row["id"], row["profile"]
        need(token(name) and name not in result and token(profile) and profile in REPORTS and
             type(row["rows"]) is list and len(row["rows"]) <= 32 and
             type(row["cuts"]) is list and 0 < len(row["cuts"]) <= 32, "Invalid selected case.")
        cuts = row["cuts"]
        need(all(integer(x, limit0, limit1) for x in cuts) and cuts == sorted(set(cuts)),
             "Cases need unique sorted bounded as-of cuts.")
        arrivals = tuple(read_booking(x, limit0, limit1) for x in row["rows"])
        ticks = [x.tick for x in arrivals]
        need(ticks == sorted(set(ticks)), "Booking arrivals must be distinct and ordered.")
        result[name] = Case(name, profile, tuple(cuts), arrivals)
    return result


def difference(row, p):
    return {"bookedMinusEffectiveUnits": row.held_units - p.effective_net_units,
            "bookedMinusEffectiveGrossCents": row.gross_execution_cents - p.gross_execution_cents,
            "unexpectedHistoricalWorkingOrders": tuple(asdict(x) for x in row.working)}


def diff_reasons(diff):
    for field, reason in (("bookedMinusEffectiveUnits", "heldUnitsMismatch"),
                          ("bookedMinusEffectiveGrossCents", "grossExecutionMovementMismatch"),
                          ("unexpectedHistoricalWorkingOrders", "workingRosterMismatch")):
        if diff[field]:
            yield reason


class JoinedReview:
    def __init__(self, scope, schedule, frames, source_age, receipt_age):
        self.scope, self.schedule, self.frames = scope, schedule, frames
        self.source_age, self.receipt_age = source_age, receipt_age
        self.by_capture = {}
        self.admitted = set()
        self.accepted = None
        self.conflict = None
        self.unsupported = {}
        self.last_retry = None

    def prefix(self, tick):
        return self.frames[bisect_right(self.schedule, tick) - 1]

    def fresh(self, row, cut):
        if cut - row.source > self.source_age:
            return "sourceObservationStale"
        if cut - row.received > self.receipt_age:
            return "receiptObservationStale"
        return None

    def observe(self, event):
        tick, row = event.tick, event.booking
        def note(reason):
            self.unsupported.setdefault(reason, tick)
        if event.scope != self.scope:
            note("foreignObservationScope")
            return
        prev = self.by_capture.get(row.capture)
        if prev is not None:
            if prev != row:
                note("captureIdentityConflict")
            else:
                self.last_retry = (tick, row.capture, row.capture in self.admitted)
            return
        self.by_capture[row.capture] = row
        if row.received != tick or row.source > row.received:
            note("impossibleOriginalReceiptClock")
            return
        if row.physical >= len(self.schedule) or self.schedule[row.physical] > row.source:
            note("unsupportedAmendmentPhysicalFence")
            return
        if self.frames[row.physical].logical != row.logical:
            note("unsupportedAmendmentLogicalFence")
            return
        if row.held_units is None or row.gross_execution_cents is None or row.working is None:
            note("missingBookedFields")
            return
        older = self.accepted
        if row.cursor != (older.cursor + 1 if older else 1):
            note("accountCursorGapOrRollback")
            return
        if older is not None and (row.source < older.source or row.physical < older.physical):
            note("accountObservationRegressed")
            return
        if self.unsupported:
            # Missing/contradictory evidence is not recoverable from a later row in this profile.
            return
        self.accepted = row
        self.admitted.add(row.capture)
        p = self.prefix(tick)
        if self.conflict is None and not p.long_only_unresolved and self.covered(row,p) and self.fresh(row,tick) is None:
            delta = difference(row,p)
            reasons = tuple(diff_reasons(delta))
            if reasons:
                self.conflict = {"tick":tick,"capture":row.capture,"logical":row.logical,
                                 "physical":row.physical,"firstDifferences":delta,"reasons":reasons}

    @staticmethod
    def covered(row, prefix):
        return row.logical == prefix.logical and row.physical >= prefix.last_applied_physical

    def at(self, tick):
        p = self.prefix(tick)
        book = self.accepted
        comparison = None
        observation = None
        if p.long_only_unresolved:
            status, reason = "unresolvedAmendedLongOnlyBook", "invalidEffectiveLongOnlyEvidence"
        elif self.unsupported:
            status, reason = "unknownObservation", next(iter(self.unsupported))
        elif book is None:
            status, reason = "unknownObservation", "missingCompleteBooking"
        elif (stale := self.fresh(book, tick)):
            status, reason = "unknownObservation", stale
        elif not self.covered(book,p):
            status, reason = "awaitingAmendmentBooking", "notBookedThroughVisibleAmendment"
        else:
            observation = asdict(book)
            comparison = difference(book,p)
            reasons = tuple(diff_reasons(comparison))
            status, reason = (("bookingDiscrepancy", reasons[0]) if reasons else
                              ("consistentSelectedEvidence", "sameScopeFenceAndBook"))
        if self.conflict is not None and not p.long_only_unresolved:
            status = "bookingDiscrepancy"
            reason = ("earlierSameFenceDiscrepancyRetained" if self.conflict["tick"] < tick else
                      self.conflict["reasons"][0])
        retry = self.last_retry
        return {"cut":tick,"status":status,"reason":reason,"effective":asdict(p),
                "comparableBookingAtCut":observation,"comparison":comparison,
                "lastCompleteObservation":asdict(book) if book else None,
                "firstSameFenceDiscrepancy":self.conflict,"unresolvedEvidenceAt":dict(self.unsupported),
                "latestRetryAt":dict(arrival=retry[0],capture=retry[1],firstWasAdmitted=retry[2]) if retry else None}


def review(opening_raw, clock_raw, book_raw, book_pin, report_bytes, selected=None, cut=None):
    opening = fixture(opening_raw, OPENING)
    clock = fixture(clock_raw, CLOCK)
    doc = fixture(book_raw, book_pin)
    scoped = tuple((opening | {"openingSha256":OPENING})[k] for k in SCOPE)
    lo,hi = clock["minimumCut"],clock["maximumCut"]
    cases = read_cases(doc,lo,hi)
    native = {p: native_bits(report_bytes[p],p,clock["visibleTicks"][p]) for p in REPORTS}
    need(selected is None or selected in cases, "Unknown case selection.")
    need(cut is None or (selected is not None and integer(cut,lo,hi)), "A cut needs a case and a bounded tick.")
    output = []
    for name,case in cases.items():
        if selected is not None and name != selected:
            continue
        frames, orig = native[case.profile]
        state = JoinedReview(scoped,clock["visibleTicks"][case.profile],frames,clock["sourceAgeInclusive"],
                             clock["receiptAgeInclusive"])
        rows = []
        idx = 0
        for tick in (case.cuts if cut is None else (cut,)):
            while idx < len(case.arrivals) and case.arrivals[idx].tick <= tick:
                state.observe(case.arrivals[idx])
                idx += 1
            rows.append(state.at(tick))
        output.append({"id":name,"profile":case.profile,"historicalNativeTerminalOrders":orig,"cuts":rows})
    return {"schemaVersion":1,"kind":"syntheticFillAmendmentBookReview","authority":"noneHistoricalFixtureOnly",
            "movementMeasure":"grossExecutionMovementNotCashBalance","scope":dict(zip(SCOPE,scoped,strict=True)),
            "sourceLedgerSha256":SOURCE,"clockSha256":CLOCK,"bookSha256":book_pin,
            "nativeReportSha256":{name:pin[0] for name,pin in REPORTS.items()},"cases":output}


def cut_text(text):
    if re.fullmatch(r"[1-9][0-9]?", text) is None:
        raise ValueError()
    return int(text)


def display(data):
    lines = ["Synthetic paper review only. Gross execution movement is not a cash balance."]
    for case in data["cases"]:
        for frame in case["cuts"]:
            e = frame["effective"]
            lines.append(f'{case["id"]}, cut {frame["cut"]}: {frame["status"]} ({frame["reason"]})')
            lines.append(f'  Effective through amendment {e["logical"]}: {e["effective_net_units"]} net units, {e["gross_execution_cents"]:+d} fictional cents.')
            b = frame["comparableBookingAtCut"]
            if b is not None:
                lines.append(f'  Observed booking at the same fence: {b["held_units"]} units, {b["gross_execution_cents"]:+d} fictional cents.')
                for w in b["working"]:
                    lines.append(f'  Unexpected observed order {w["id"]}: {w["side"]}, {w["leaves"]} remaining.')
            elif (old := frame["lastCompleteObservation"]) is not None:
                lines.append(f'  No comparable booking at this cut. Last complete observation: {old["capture"]} at receipt {old["received"]} (historical).')
            if (conflict := frame["firstSameFenceDiscrepancy"]) is not None:
                d = conflict["firstDifferences"]
                lines.append(f'  First recorded discrepancy at cut {conflict["tick"]}: booked minus effective {d["bookedMinusEffectiveUnits"]:+d} units, {d["bookedMinusEffectiveGrossCents"]:+d} fictional cents.')
    return "\n".join(lines) + "\n"


class Once(Action):
    """Refuse repeated options, including equals syntax, before using inputs."""
    def __call__(self, parser, namespace, values, option_string=None):
        if (seen := getattr(namespace, "_seen_options", None)) is None:
            seen = set()
            setattr(namespace, "_seen_options", seen)
        if self.dest in seen:
            parser.error("Option cannot be repeated: " + self.option_strings[0])
        seen.add(self.dest)
        setattr(namespace, self.dest, True if self.nargs == 0 else values)


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("opening","clock","book","book-pin","main-report","price-report"):
        parser.add_argument("--"+name, required=True, action=Once)
    parser.add_argument("--case", action=Once)
    parser.add_argument("--cut", type=cut_text, action=Once)
    parser.add_argument("--text", action=Once, nargs=0, default=False)
    args = parser.parse_args()
    try:
        data = review(capture(args.opening,8192),capture(args.clock,8192),capture(args.book,65536),args.book_pin,
                      {"main":capture(args.main_report,65536),"price":capture(args.price_report,65536)},args.case,args.cut)
    except (OSError, ValueError):
        print("Refused: the local synthetic evidence or selected review cut could not be verified.", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(display(data).encode("ascii") if args.text else canonical(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
