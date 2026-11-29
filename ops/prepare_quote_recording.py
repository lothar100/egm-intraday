"""Prepare or independently verify a private, data-only recorded-quote evidence packet."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

sys.dont_write_bytecode = True
from omarchy_paced_stream import Cancelled, cancellation, emit

ROOT = Path(__file__).resolve().parents[1]
DECL_LIMIT, RAW_LIMIT, PACKET_LIMIT = 8192, 512 * 1024, 2 * 1024 * 1024
ROW_LIMIT, LINE_LIMIT = 1000, 512
I64_LO, I64_HI, U64_HI = -(2**63), 2**63 - 1, 2**64 - 1
CLOCKS = ("sourceEventNs", "providerCaptureNs", "localReceiptNs")
FIELDS = ("source", "nativeSymbol", *CLOCKS, "sequence", "kind", "marketStatus", "bidRaw", "askRaw")
HEADER = ",".join(FIELDS).encode("ascii")
DECL_KIND = "localQuotePreparationDeclaration"
PACKET_KIND = "localQuotePreparationPacket"
PROFILE = "egm-neutral-quote-integer-csv-v1"


class Refusal(Exception):
    """A fixed diagnostic only: never carry paths, raw values or identifiers into stderr."""


class Args(argparse.ArgumentParser):
    def error(self, _):
        self.exit(2, "Invalid quote preparation command or arguments.\n")


def require(test, reason):
    if not test:
        raise Refusal(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pin_form(text):
    return isinstance(text, str) and re.fullmatch(r"[0-9a-f]{64}", text) is not None


def canonical(obj):
    return (json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")


def label(name):
    return isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", name) is not None


def shape(obj, fields):
    return type(obj) is dict and obj.keys() == set(fields.split())


def token(text, min_, max_, reason="invalid integer field"):
    require(isinstance(text, str) and re.fullmatch(r"(?:0|-?[1-9][0-9]{0,19})", text) is not None, reason)
    value = int(text)
    require(min_ <= value <= max_, reason)
    return value


def strict_declaration(data):
    def unique(items):
        row = dict(items)
        require(len(row) == len(items), "duplicate declaration field")
        return row

    try:
        return json.loads(data.decode("ascii"), object_pairs_hook=unique)
    except (ValueError, RecursionError) as error:
        raise Refusal("invalid declaration encoding or JSON") from error


def location(path):
    require(sys.platform.startswith("linux"), "local Linux file handling is required")
    require(path.anchor in ("", "/") and path.name not in ("", ".", "..") and ".." not in path.parts,
            "ambiguous local filename")
    return path if path.is_absolute() else Path.cwd() / path


def checkout_marker(directory, flags):
    try:
        marker = os.stat(".git", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return False
    # Worktrees use a file; never follow an alias. An empty placeholder directory
    # is not a checkout, while a conventional repository has its HEAD marker.
    if not stat.S_ISDIR(marker.st_mode):
        return True
    git = os.open(".git", flags, dir_fd=directory)
    try:
        try:
            os.stat("HEAD", dir_fd=git, follow_symlinks=False)
        except FileNotFoundError:
            return False
        return True
    finally:
        os.close(git)


@contextmanager
def directory_for(path, *, private):
    path = location(path)
    require(not private or not path.is_relative_to(ROOT), "packet location must be private and outside a checkout")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    directory = os.open("/", flags)
    try:
        for step in path.parts[1:-1]:
            next_ = os.open(step, flags, dir_fd=directory)
            os.close(directory)
            directory = next_
            if private and checkout_marker(directory, flags):
                raise Refusal("packet location must be private and outside a checkout")
        if private:
            m = os.fstat(directory)
            require(m.st_uid == os.geteuid() and m.st_mode & 0o077 == 0,
                    "packet location needs an owner-only directory")
        yield directory, path.name
    finally:
        os.close(directory)


def read_pinned(path, limit, expected, reason, *, private=False):
    try:
        with directory_for(path, private=private) as (parent, name):
            # Only our pinned regular inode is opened for I/O, never a FIFO, device,
            # link or a second lookup of the caller's filename.
            anchor = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
            try:
                meta = os.fstat(anchor)
                require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and 0 < meta.st_size <= limit,
                        "expected a single-link bounded regular file")
                require(not private or meta.st_uid == os.geteuid() and meta.st_mode & 0o077 == 0,
                        "packet file must be owner-only")

                def version(m):
                    return m.st_dev, m.st_ino, m.st_nlink, m.st_size, m.st_mtime_ns, m.st_ctime_ns

                fd = os.open(f"/proc/self/fd/{anchor}", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
                try:
                    require(version(os.fstat(fd)) == version(meta), "input changed before capture")
                    with os.fdopen(fd, "rb", closefd=False) as handle:
                        raw = handle.read(limit + 1)
                    require(version(os.fstat(fd)) == version(meta) and len(raw) == meta.st_size,
                            "input changed during capture")
                finally:
                    os.close(fd)
            finally:
                os.close(anchor)
    except OSError as error:
        raise Refusal("could not open the requested regular file without following links") from error
    require(sha(raw) == expected, reason)
    return raw


def declaration(path, expected, expected_raw):
    m = strict_declaration(read_pinned(path, DECL_LIMIT, expected, "declaration digest mismatch"))
    require(shape(m, "schemaVersion kind profile recordingId origin dataSha256 rowCount permissions mapping window units clocks") and
            type(m["schemaVersion"]) is int and m["schemaVersion"] == 1 and m["kind"] == DECL_KIND and
            m["profile"] == PROFILE and label(m["recordingId"]) and
            m["origin"] in ("syntheticFixture", "operatorDeclaredRecording"),
            "unexpected preparation declaration")
    require(pin_form(m["dataSha256"]) and m["dataSha256"] == expected_raw, "data digest does not match the declaration")
    require(type(m["rowCount"]) is int and 1 <= m["rowCount"] <= ROW_LIMIT, "invalid declared row count")
    access = m["permissions"]
    require(shape(access, "read derive retainPrivate retention reference") and
            all(access[k] is True for k in ("read", "derive", "retainPrivate")) and
            access["retention"] == "privateNoRepo" and label(access["reference"]),
            "read, derive and private retention must all be explicitly permitted before data is opened")
    scope = m["mapping"]
    require(shape(scope, "source nativeSymbol symbol venueScope venue clock validFromNs validUntilNs") and
            all(label(scope[k]) for k in ("source", "nativeSymbol", "symbol")) and
            scope["source"] != "null" and scope["nativeSymbol"] != "null" and
            scope["venueScope"] in ("singleVenueTopOfBook", "consolidatedNbbo", "unknown") and
            (label(scope["venue"]) if scope["venueScope"] == "singleVenueTopOfBook" else scope["venue"] is None),
            "invalid declared source, symbol or venue scope")
    window = m["window"]
    require(shape(window, "clock startNs endNs physicalOrder") and window["clock"] in CLOCKS and
            window["physicalOrder"] == "asRecorded" and scope["clock"] == window["clock"],
            "invalid named selection or symbol mapping clock")
    start, end = (token(window[k], 1, I64_HI) for k in ("startNs", "endNs"))
    left, right = (token(scope[k], 1, I64_HI) for k in ("validFromNs", "validUntilNs"))
    require(left <= start < end <= right and end - start <= 86_400 * 10**9,
            "selection must be a finite half-open window within the supplied symbol mapping")
    parts = m["units"]
    require(shape(parts, "timeUnit priceDenominator priceSentinel") and parts["timeUnit"] == "unixNanoseconds",
            "expected explicit recording units")
    token(parts["priceDenominator"], 1, 10**9)
    sentinel = parts["priceSentinel"]
    if sentinel is not None:
        token(sentinel, I64_LO, I64_HI)
    clocks = m["clocks"]
    domain = ("sourceEventUtc", "providerCaptureUtc", "localObservedUtc")
    require(shape(clocks, "sourceEventNs providerCaptureNs localReceiptNs relation") and
            clocks["relation"] in ("unverified", "declaredComparableUtc") and
            all(clocks[key] in (declared, "unknown", "notCaptured") for key, declared in zip(CLOCKS, domain)),
            "invalid independent clock declarations")
    require(clocks["relation"] != "declaredComparableUtc" or
            all(clocks[k] not in ("unknown", "notCaptured") for k in CLOCKS),
            "comparable clock declaration requires all clock roles to be declared")
    return m, start, end


def packet(declaration_file, declaration_sha, data_file, data_sha, check):
    # These are expectations supplied independently of the local contents, not TOFU.
    require(pin_form(declaration_sha) and pin_form(data_sha), "expected both independently retained input SHA-256 pins")
    m, start, end = declaration(declaration_file, declaration_sha, data_sha)
    check()
    raw = read_pinned(data_file, RAW_LIMIT, data_sha, "recording digest mismatch")
    pieces = raw.split(b"\n", ROW_LIMIT + 2)
    require(len(pieces) == m["rowCount"] + 2 and pieces[0] == HEADER and pieces[-1] == b"",
            "expected the exact CSV header, declared count and final LF")
    marks = {key: dict(missing=0, ties=0, decreases=0) for key in (*CLOCKS, "sequence")}
    prior = {key: None for key in marks}
    rows, seen = [], set()
    duplicates = 0
    state_counts = {k: dict(notCaptured=0, declaredSentinel=0, recordedZero=0, recordedNonzero=0)
                    for k in ("bidRaw", "askRaw")}
    scope = m["mapping"]
    sentinel = m["units"]["priceSentinel"]
    window_key = m["window"]["clock"]
    for i, physical in enumerate(pieces[1:-1], 1):
        check()
        require(0 < len(physical) <= LINE_LIMIT, "invalid CSV record byte count")
        try:
            fields = physical.decode("ascii").split(",")
        except UnicodeError as error:
            raise Refusal("expected an ASCII CSV physical record") from error
        require(len(fields) == len(FIELDS), "invalid CSV field count")
        row = dict(zip(FIELDS, (None if x == "null" else x for x in fields), strict=True))
        require(row["source"] == scope["source"] and row["nativeSymbol"] == scope["nativeSymbol"],
                "mixed or unmapped recording identity")
        for key in marks:
            k = row[key]
            if k is None:
                marks[key]["missing"] += 1
                continue
            require(key == "sequence" or m["clocks"][key] != "notCaptured",
                    "recording contradicts an unavailable clock declaration")
            n = token(k, 0 if key == "sequence" else 1, U64_HI if key == "sequence" else I64_HI)
            if prior[key] is not None:
                marks[key]["ties"] += n == prior[key]
                marks[key]["decreases"] += n < prior[key]
            prior[key] = n
            if key == window_key:
                require(start <= n < end, "observed selection-clock value is outside the declared half-open window")
        require(row["kind"] in (None, "snapshot", "update", "unknown") and
                row["marketStatus"] in (None, "open", "halted", "closed", "unknown"),
                "unsupported recorded kind or status")
        statuses = {}
        for side in state_counts:
            item = row[side]
            if item is not None:
                token(item, I64_LO, I64_HI)
            status = ("notCaptured" if item is None else "declaredSentinel" if item == sentinel else
                      "recordedZero" if item == "0" else "recordedNonzero")
            statuses[side] = status
            state_counts[side][status] += 1
        duplicates += physical in seen
        seen.add(physical)
        rows.append(dict(physicalOrdinal=i, physicalRecordSha256=sha(physical), priceStates=statuses, **row))
    missing = marks[window_key]["missing"]
    body = dict(schemaVersion=1, kind=PACKET_KIND, profile=PROFILE, declarationSha256=declaration_sha,
                dataSha256=data_sha, declaration=m, records=rows,
                findings=dict(clockAndSequence=marks, duplicatePhysicalRowsBeyondFirst=duplicates,
                              priceStates=state_counts,
                              selection="withheldMissingSelectionClock" if missing else "allSuppliedRowsWithinDeclaredWindow",
                              missingSelectionClock=missing),
                boundary=dict(preparationOnly=True, coverageVerified=False, rightsVerified=False,
                              clocksVerified=False, nativeCaptureEmitted=False, strategyExecuted=False,
                              providerContacted=False, executionControls=False))
    result = canonical(body)
    require(len(result) <= PACKET_LIMIT, "packet exceeded its byte budget")
    return result, len(rows), missing


def publish(target, raw, check):
    try:
        with directory_for(target, private=True) as (parent, name):
            temp = ".egm-prep-" + secrets.token_hex(16)
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            try:
                with os.fdopen(fd, "wb") as stage:
                    os.fchmod(stage.fileno(), 0o600)
                    stage.write(raw)
                    stage.flush()
                    os.fsync(stage.fileno())
                check()
                try:
                    os.link(temp, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                except FileExistsError as error:
                    raise Refusal("packet destination already exists") from error
                except OSError as error:
                    raise Refusal("packet publication uncertain; the requested name may exist") from error
                try:
                    os.unlink(temp, dir_fd=parent)
                    os.fsync(parent)
                except OSError as error:
                    raise Refusal("packet publication uncertain; the requested name may exist") from error
            finally:
                try:
                    os.unlink(temp, dir_fd=parent)
                except OSError:
                    pass
    except OSError as error:
        raise Refusal("could not stage the private packet") from error


def process(args, check):
    if args.operation == "verify":
        require(pin_form(args.packet_sha256), "expected an independently retained packet SHA-256 pin")
    raw, row_count, missing = packet(args.declaration, args.declaration_sha256, args.data, args.data_sha256, check)
    if args.operation == "prepare":
        publish(args.packet, raw, check)
    else:
        expect = read_pinned(args.packet, PACKET_LIMIT, args.packet_sha256, "packet digest mismatch", private=True)
        require(expect == raw, "packet differs from the pinned original inputs")
    check()
    receipt = canonical(dict(schemaVersion=1, kind="preparedQuotePacket" if args.operation == "prepare" else "verifiedQuotePacket",
                             packetSha256=sha(raw), rowCount=row_count, missingSelectionClock=missing,
                             preparationOnly=True))
    try:
        emit(sys.stdout.fileno(), receipt, check)
    except (ValueError, OSError) as error:
        raise Refusal("receipt could not be delivered; the prepared name may exist") from error
    check()
    return 0


def main():
    parser = Args(prog="prepare_quote_recording", description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    for mode in ("prepare", "verify"):
        action = sub.add_parser(mode)
        action.add_argument("declaration", type=Path)
        action.add_argument("declaration_sha256")
        action.add_argument("data", type=Path)
        action.add_argument("data_sha256")
        action.add_argument("packet", type=Path)
        if mode == "verify":
            action.add_argument("packet_sha256")
    args = parser.parse_args()
    try:
        with cancellation() as check:
            try:
                return process(args, check)
            except Refusal as error:
                diagnostic = f"Quote preparation refused: {error}\n"
            except (OSError, ValueError, TypeError, RecursionError):
                diagnostic = "Quote preparation refused: unexpected local data or I/O failure.\n"
            try:
                emit(sys.stderr.fileno(), diagnostic.encode("ascii"), check)
            except (OSError, ValueError):
                pass
            check()
            return 1
    except Cancelled as error:
        return error.args[0]


if __name__ == "__main__":
    sys.exit(main())
