"""Create and read one historical local synthetic stop case, never an authority."""

import base64
import binascii
from contextlib import contextmanager
from pathlib import Path
import os
import secrets
import stat

from paper_evaluation_queue import directory
from portable_paper_checkpoint import canonical, pin, sha, strict_json

ROOT = Path(__file__).resolve().parents[1]
FORMAT = "local-synthetic-stop-case-v1"
SIZES = {"reservation": 4 << 10, "opening": 32 << 10, "intent": 4 << 10, "terminal": 40 << 10}
NAMES = {phase: (phase + ".json", "." + phase + ".pending") for phase in SIZES}
ALLOWED = {name for pair in NAMES.values() for name in pair}
# All a reader can identify is committed local evidence from a cooperative writer.
PREFIXES = {("reservation",), ("reservation", "opening"), ("reservation", "opening", "intent")}
BRANCHES = PREFIXES | {(*prefix, "terminal") for prefix in PREFIXES}
CHILD_BYTES = 24 << 10
COMMAND_BYTES = 768
STREAM_OBSERVATION = dict(exitCode=0, stdoutEof=True, stderrEof=True, stderrBytes=0,
                          stderrSha256=sha(b""))

# System.Text.Json field order for the existing native protocol. These are the
# raw protocol orders, not the sorted order used for the separate case envelope.
ORDERS = {
    frozenset(keys.split()): keys.split() for keys in (
        "kind scope nonce decisionMs frame current actions",
        "kind scope nonce action commandSha256 openingSnapshotSha256 disposition after actions terminalFrame terminal riskSha256 syntheticOnly brokerageFlatVerified protectionVerified serviceShutdownSafe",
        "snapshot snapshotSha256",
        "schemaVersion runId epoch revision state",
        "quoteSha256 scenarioSha256 complete heldUnits contingentBuyUnits potentialUnits maxPotentialUnits workingOrderId lastAction",
        "index line id type outcome reason",
        "entryMode held reservedBuy workingOrder",
        "orderId side original filled canceled outstanding lifecycle cancelPending",
        "action nativeFill quoteResult quoteSequence state",
    )
}


def check(valid):
    if not valid:
        raise ValueError("Unverified local Stop Case.")


def exact(obj, names):
    check(type(obj) is dict and set(obj) == set(names.split()))


def order(value):
    if type(value) is dict:
        keys = ORDERS.get(frozenset(value))
        check(keys is not None)
        return {key: order(value[key]) for key in keys}
    if type(value) is list:
        return [order(item) for item in value]
    return value


def native_line(raw, maximum):
    check(type(raw) is bytes and 1 < len(raw) <= maximum and raw.endswith(b"\n") and raw.count(b"\n") == 1)
    return raw[:-1]


def validate_opening(raw):
    from local_paper_stop import preview, wire
    line = native_line(raw, CHILD_BYTES)
    obj = preview(line)
    check(wire(order(obj)) == line)
    return obj


def validate_intent(raw, opening, action):
    from local_paper_stop import request
    line = native_line(raw, COMMAND_BYTES)
    check(type(action) is str and action in ("pause", "drain") and line == request(opening["nonce"], action))
    return line


def validate_terminal(raw, opening, action, sent):
    from local_paper_stop import terminal, wire
    line = native_line(raw, CHILD_BYTES)
    obj = terminal(line, opening, action, sent)
    check(wire(order(obj)) == line)
    return obj


def scope():
    from local_paper_stop import SCOPE
    return SCOPE


def fixture_pins():
    from local_paper_stop import FIXTURES
    return dict(FIXTURES)


def packed(raw):
    return base64.b64encode(raw).decode("ascii")


def unpacked(token, maximum):
    check(type(token) is str and 0 < len(token) <= 4 * ((maximum + 2) // 3))
    try:
        raw = base64.b64decode(token, validate=True)
    except binascii.Error as error:
        raise ValueError("Invalid Stop Case bytes.") from error
    check(len(raw) <= maximum and packed(raw) == token)
    return raw


def position(path):
    if not path.is_absolute():
        path = Path.cwd() / path
    # POSIX reserves the interpretation of two leading slashes. On this
    # host the descriptor walk sees the same root for "/" and "//", but
    # pathlib treats their anchors as different during containment checks.
    check(path.anchor == "/" and ".." not in path.parts and bool(path.name)
          and not path.is_relative_to(ROOT))
    return path


def identity(item):
    return (item.st_dev, item.st_ino, item.st_uid, item.st_gid, item.st_mode, item.st_nlink,
            item.st_size, item.st_mtime_ns, item.st_ctime_ns)


def local_mode(item, mode, is_directory=False):
    return (item.st_uid == os.geteuid() and stat.S_IMODE(item.st_mode) == mode and
            (stat.S_ISDIR(item.st_mode) if is_directory else stat.S_ISREG(item.st_mode)))


def private_parent(fd):
    item = os.fstat(fd)
    check(stat.S_ISDIR(item.st_mode) and item.st_uid == os.geteuid() and not (item.st_mode & 0o022))


def member_stat(fd, name):
    return os.stat(name, dir_fd=fd, follow_symlinks=False)


def private_case(fd, parent, name):
    item = os.fstat(fd)
    check(local_mode(item, 0o700, True) and identity(item) == identity(member_stat(parent, name)))
    return identity(item)


def publish(fd, phase, raw):
    """Commit a synced, no-clobber member; failure never rewrites or repairs it."""
    name, pending = NAMES[phase]
    check(0 < len(raw) <= SIZES[phase])
    staged = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    with os.fdopen(staged, "wb") as stream:
        check(stream.write(raw) == len(raw))
        stream.flush()
        os.fsync(stream.fileno())
    os.link(pending, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    os.unlink(pending, dir_fd=fd)
    os.fsync(fd)


def new_envelope(phase, case_id, previous, body):
    return canonical(dict(schemaVersion=1, format=FORMAT, scope=scope(), phase=phase, caseId=case_id,
                          previousEnvelopeSha256=previous, body=body))


class StopCase:
    def __init__(self, fd, parent, name):
        self.fd, self.parent, self.name = fd, parent, name
        self.id = secrets.token_hex(16)
        self.previous = None
        self.failed = False
        self.phases = ()
        self.observed_opening = None
        self.selected = None
        self.sent = None

    def append(self, phase, body):
        check(not self.failed)
        self.failed = True
        phases = (*self.phases, phase)
        check(phases in BRANCHES)
        private_case(self.fd, self.parent, self.name)
        raw = new_envelope(phase, self.id, self.previous, body)
        publish(self.fd, phase, raw)
        self.previous = sha(raw)
        self.phases = phases
        self.failed = False
        return self.previous

    def opening(self, raw):
        self.observed_opening = validate_opening(raw)
        return self.append("opening", dict(nativeLine=packed(raw), nativeLineSha256=sha(raw)))

    def intent(self, action, raw):
        line = validate_intent(raw, self.observed_opening, action)
        saved = self.append("intent", dict(action=action, ipcLine=packed(raw), ipcLineSha256=sha(raw),
                                            nativeCommandSha256=sha(line), writeAttempted="notEstablished"))
        self.selected, self.sent = action, line
        return saved

    def no_send(self):
        return self.append("terminal", dict(outcome="noControlSent", commandWriteAttempted=False,
                                            ownedChildReaped=True))

    def terminal(self, raw):
        check(self.phases == ("reservation", "opening", "intent"))
        validate_terminal(raw, self.observed_opening, self.selected, self.sent)
        return self.append("terminal", dict(outcome="recordedSyntheticTerminal", nativeLine=packed(raw),
                                            nativeLineSha256=sha(raw), observer=STREAM_OBSERVATION))


@contextmanager
def reserve(target, build_pin, host_pin, runtime_pin):
    check(all(pin(value, 64) for value in (build_pin, host_pin, runtime_pin)))
    target = position(target)
    with directory(target.parent) as parent:
        private_parent(parent)
        os.mkdir(target.name, 0o700, dir_fd=parent)
        fd = os.open(target.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            private_case(fd, parent, target.name)
            os.fsync(parent)
            obj = StopCase(fd, parent, target.name)
            obj.append("reservation", dict(syntheticOnly=True, launchObserved=False, fixturePins=fixture_pins(),
                                            buildInventorySha256=build_pin, runtimeHostSha256=host_pin,
                                            runtimeInventorySha256=runtime_pin))
            yield obj
        finally:
            os.close(fd)


def inventory(fd):
    names = {}
    with os.scandir(fd) as listing:
        for item in listing:
            check(item.name in ALLOWED and item.name not in names)
            names[item.name] = identity(item.stat(follow_symlinks=False))
    return names


def selected_members(fd, names):
    phases = tuple(phase for phase, (name, _) in NAMES.items() if name in names)
    check(phases in BRANCHES)
    pending_phases = [phase for phase, (_, pending) in NAMES.items() if pending in names]
    check(len(pending_phases) <= 1)
    for phase, (name, pending) in NAMES.items():
        committed = name in names
        waiting = pending in names
        if waiting:
            st = member_stat(fd, pending)
            check(identity(st) == names[pending] and local_mode(st, 0o600) and 0 <= st.st_size <= SIZES[phase])
            if committed:
                # A process can stop between link and unlink. Only the exact
                # published inode may have two local names; do not promote a pending file.
                check(phase == phases[-1] and st.st_nlink == 2 and names[name] == names[pending])
            else:
                check(st.st_nlink == 1 and (*phases, phase) in BRANCHES)
        if committed:
            st = member_stat(fd, name)
            check(identity(st) == names[name] and local_mode(st, 0o600) and 0 < st.st_size <= SIZES[phase] and
                  st.st_nlink == (2 if waiting else 1))
    return phases


def capture(fd, phase, expected):
    name = NAMES[phase][0]
    source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(source, "rb") as stream:
        before = os.fstat(stream.fileno())
        check(local_mode(before, 0o600) and identity(before) == expected)
        raw = stream.read(SIZES[phase] + 1)
        check(len(raw) == before.st_size and identity(os.fstat(stream.fileno())) == expected)
    return raw


def decode_members(raw_rows, expected_terminal):
    from local_paper_stop import typed_equal
    case_id = previous = opening = sent = action = ending = result = None
    phases = tuple(raw_rows)
    for phase, raw in raw_rows.items():
        obj = strict_json(raw)
        exact(obj, "schemaVersion format scope phase caseId previousEnvelopeSha256 body")
        check(canonical(obj) == raw and type(obj["schemaVersion"]) is int and obj["schemaVersion"] == 1 and
              obj["format"] == FORMAT and obj["scope"] == scope() and obj["phase"] == phase and
              obj["previousEnvelopeSha256"] == previous and pin(obj["caseId"], 32))
        if case_id is None:
            case_id = obj["caseId"]
        check(obj["caseId"] == case_id)
        body = obj["body"]
        previous = sha(raw)
        if phase == "reservation":
            exact(body, "syntheticOnly launchObserved fixturePins buildInventorySha256 runtimeHostSha256 runtimeInventorySha256")
            check(body["syntheticOnly"] is True and body["launchObserved"] is False and
                  typed_equal(body["fixturePins"], fixture_pins()) and
                  all(pin(body[key], 64) for key in ("buildInventorySha256", "runtimeHostSha256", "runtimeInventorySha256")))
        elif phase == "opening":
            exact(body, "nativeLine nativeLineSha256")
            line = unpacked(body["nativeLine"], CHILD_BYTES)
            check(body["nativeLineSha256"] == sha(line))
            opening = validate_opening(line)
        elif phase == "intent":
            exact(body, "action ipcLine ipcLineSha256 nativeCommandSha256 writeAttempted")
            line = unpacked(body["ipcLine"], COMMAND_BYTES)
            action = body["action"]
            sent = validate_intent(line, opening, action)
            check(body["ipcLineSha256"] == sha(line) and body["nativeCommandSha256"] == sha(sent) and
                  body["writeAttempted"] == "notEstablished")
        else:
            check(type(body) is dict)
            result = body.get("outcome")
            if result == "noControlSent":
                check(typed_equal(body, dict(outcome=result, commandWriteAttempted=False, ownedChildReaped=True)))
            elif result == "recordedSyntheticTerminal":
                exact(body, "outcome nativeLine nativeLineSha256 observer")
                check(phases == ("reservation", "opening", "intent", "terminal") and
                      typed_equal(body["observer"], STREAM_OBSERVATION))
                line = unpacked(body["nativeLine"], CHILD_BYTES)
                check(body["nativeLineSha256"] == sha(line))
                ending = validate_terminal(line, opening, action, sent)
            else:
                check(False)
    final_sha = previous if result is not None else None
    if expected_terminal is not None:
        check(pin(expected_terminal, 64) and expected_terminal == final_sha)
    return dict(caseId=case_id, status=result or ("outcomeUnknown" if sent is not None else "notConcluded"),
                opening=opening, choice=action, ending=ending,
                terminalEnvelopeSha256=final_sha, matchedIndependentPin=expected_terminal is not None)


def read_case(target, expected_terminal=None, *, expected_reservation=None):
    target = position(target)
    with directory(target.parent) as parent:
        private_parent(parent)
        fd = os.open(target.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            anchor = private_case(fd, parent, target.name)
            names = inventory(fd)
            phases = selected_members(fd, names)
            rows = {phase: capture(fd, phase, names[NAMES[phase][0]]) for phase in phases}
            view = decode_members(rows, expected_terminal)
            check(inventory(fd) == names and private_case(fd, parent, target.name) == anchor)
            if expected_reservation is not None:
                check(pin(expected_reservation, 64) and sha(rows["reservation"]) == expected_reservation)
                view["matchedReservationSha256"] = expected_reservation
            return view
        finally:
            os.close(fd)
