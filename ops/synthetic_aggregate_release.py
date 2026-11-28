"""Rehearse one durable disclosure of a frozen synthetic aggregate, not a real holdout."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import sys
from uuid import uuid4

from dot_restart_rehearsal import bounded, require, sha, strict_json, sync_dir
from record_paper_session import write_synced
from strategy_batch import wire
from strategy_lifecycle import directory, lock

ENROLLMENT = "0000-enrollment.json"
CONSUMED = "0001-consumed.json"
LOCK = ".writer.lock"  # Shared stable lock helper, not the strategy lifecycle's file inventory.
LIMIT = 8192
ENTRY_LIMIT = 24
PIN = "3867c53d5ff47e081a2a05f7de95f252dfee32d8aefcf87db215129779438a9b"
ID = re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")
HEX = re.compile(r"[a-f0-9]{64}\Z")
PENDING = re.compile(r"\.pending-[a-f0-9]{32}\Z")


class PublicationUncertain(Exception):
    """The immutable name was linked, but its durable acknowledgment could not be established."""


def tag(value):
    return type(value) is str and bool(ID.fullmatch(value))


def fingerprint(value):
    return type(value) is str and bool(HEX.fullmatch(value))


def exact_keys(value, *keys):
    return type(value) is dict and set(value) == set(keys)


def validate_enrollment(raw, expected):
    require(expected == PIN and sha(raw) == expected, "Exact independently retained enrollment pin required")
    obj = strict_json(raw)
    require(exact_keys(obj, "schemaVersion", "kind", "enrollmentId", "context", "contextSha256", "aggregateSha256") and
            type(obj["schemaVersion"]) is int and obj["schemaVersion"] == 1 and
            obj["kind"] == "syntheticReleaseEnrollment" and tag(obj["enrollmentId"]) and
            fingerprint(obj["aggregateSha256"]) and raw == wire(obj), "Invalid canonical enrollment")
    context = obj["context"]
    require(exact_keys(context, "cohort", "chronologyFixtureSha256", "foldId", "selectionPolicy", "resultSchema",
                       "costPolicy") and
            type(context["cohort"]) is list and 1 <= len(context["cohort"]) <= 8 and
            all(tag(x) for x in context["cohort"]) and len(set(context["cohort"])) == len(context["cohort"]) and
            fingerprint(context["chronologyFixtureSha256"]) and tag(context["foldId"]) and
            context["selectionPolicy"] == "fixed-no-selection-v1" and
            context["resultSchema"] == "fixture-slot-counts-v1" and context["costPolicy"] == "non-economic-v1" and
            obj["contextSha256"] == sha(wire(["egm.synthetic-release-context.v1", context])),
            "Invalid preregistered fictional cohort/fold/policy context")
    return obj


def validate_aggregate(raw, enrollment, expected):
    require(fingerprint(expected) and expected == enrollment["aggregateSha256"] and sha(raw) == expected,
            "Captured aggregate did not match its enrolled exact pin")
    obj = strict_json(raw)
    require(exact_keys(obj, "schemaVersion", "kind", "contextSha256", "authoredSlots", "resolvedSlots",
                       "unresolvedSlots") and type(obj["schemaVersion"]) is int and obj["schemaVersion"] == 1 and
            obj["kind"] == "syntheticAggregateFixture" and obj["contextSha256"] == enrollment["contextSha256"] and
            all(type(obj[k]) is int and 0 <= obj[k] <= 32 for k in ("authoredSlots", "resolvedSlots", "unresolvedSlots")) and
            obj["authoredSlots"] == obj["resolvedSlots"] + obj["unresolvedSlots"] and raw == wire(obj),
            "Aggregate must contain only preregistered fixture counts")
    return obj


def receipt(enrollment, request, expected, aggregate):
    return wire(dict(schemaVersion=1, kind="syntheticAggregateReleaseReceipt", consumed=True, syntheticOnly=True,
                     requestId=request, enrollmentSha256=PIN, contextSha256=enrollment["contextSha256"],
                     aggregateSha256=expected, aggregate=aggregate))


def validate_receipt(raw, enrollment):
    obj = strict_json(raw)
    require(exact_keys(obj, "schemaVersion", "kind", "consumed", "syntheticOnly", "requestId", "enrollmentSha256",
                       "contextSha256", "aggregateSha256", "aggregate") and tag(obj["requestId"]),
            "Malformed committed release receipt")
    aggregate = validate_aggregate(wire(obj["aggregate"]), enrollment, obj["aggregateSha256"])
    require(raw == receipt(enrollment, obj["requestId"], obj["aggregateSha256"], aggregate),
            "Changed or noncanonical committed release receipt")
    return obj


def inventory(path):
    present = set()
    with os.scandir(path) as it:
        for i, entry in enumerate(it, 1):
            require(i <= ENTRY_LIMIT, "Synthetic release journal entry limit exceeded")
            if entry.name in (ENROLLMENT, CONSUMED):
                present.add(entry.name)
            elif entry.name != LOCK:
                require(PENDING.fullmatch(entry.name) and entry.is_file(follow_symlinks=False),
                        "Unexpected journal member")
    require(CONSUMED not in present or ENROLLMENT in present, "Consumed slot without an enrollment")
    return present


@contextmanager
def captured_slot(path, name):
    fd = os.open(path / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and st.st_mode & 0o077 == 0,
                "Expected a private user-owned regular committed slot")
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(LIMIT + 1)
        require(0 < len(data) <= LIMIT, "Invalid committed slot byte count")
        yield fd, data
    finally:
        os.close(fd)


def sync_route(path):
    sync_dir(path)
    sync_dir(path.parent)


def publish(path, name, raw):
    require(0 < len(raw) <= LIMIT, "Invalid publication byte count")
    with os.scandir(path) as entries:
        require(sum(1 for _ in entries) <= ENTRY_LIMIT - 2, "No private stage slot available")
    stage = path / (".pending-" + uuid4().hex)
    write_synced(stage, raw)
    os.link(stage, path / name, follow_symlinks=False)
    try:
        sync_route(path)
    except OSError as error:
        raise PublicationUncertain("Name linked; durability unacknowledged. Inspect or retry the original request.") from error
    # Not a publication requirement; pending names never become inputs, even after interruption.
    try:
        stage.unlink()
    except OSError:
        pass


def projection(enrollment, consumed):
    return wire(dict(schemaVersion=1, kind="syntheticCandidateReleaseStatus", syntheticOnly=True,
                     enrollmentId=enrollment["enrollmentId"], enrollment=enrollment["context"],
                     state="consumed" if consumed else "enrolledNotReleased",
                     actualHoldoutVerified=False, actualRoleBoundaryVerified=False))


def enroll(path, source, expected):
    require(expected == PIN, "Exact independently retained enrollment pin required")
    path = directory(path, create=True)
    with lock(path, create=True):
        present = inventory(path)
        require(not present, "Enrollment cannot reset or replace a committed slot")
        raw = bounded(source, LIMIT)
        enrollment = validate_enrollment(raw, expected)
        publish(path, ENROLLMENT, raw)
        return projection(enrollment, False)


def status(path, expected):
    require(expected == PIN, "Exact independently retained enrollment pin required")
    path = directory(path)
    with lock(path, shared=True):
        present = inventory(path)
        require(ENROLLMENT in present, "No committed enrollment")
        with captured_slot(path, ENROLLMENT) as (enrollment_fd, raw):
            enrollment = validate_enrollment(raw, expected)
            os.fsync(enrollment_fd)
        consumed = CONSUMED in present
        if consumed:
            with captured_slot(path, CONSUMED) as (commit_fd, committed):
                validate_receipt(committed, enrollment)
                os.fsync(commit_fd)
        sync_route(path)
        return projection(enrollment, consumed)


def release(path, expected, request, aggregate_path, expected_aggregate):
    require(expected == PIN and tag(request) and fingerprint(expected_aggregate), "Invalid external binding or request ID")
    path = directory(path)
    with lock(path):
        present = inventory(path)
        require(ENROLLMENT in present, "No committed enrollment")
        with captured_slot(path, ENROLLMENT) as (enrollment_fd, raw):
            enrollment = validate_enrollment(raw, expected)
            require(expected_aggregate == enrollment["aggregateSha256"], "Aggregate pin differs from enrollment")
            if CONSUMED in present:
                with captured_slot(path, CONSUMED) as (commit_fd, committed):
                    old = validate_receipt(committed, enrollment)
                    require(old["requestId"] == request and old["aggregateSha256"] == expected_aggregate,
                            "Slot consumed; only the unchanged original request may recover its receipt")
                    os.fsync(enrollment_fd)
                    os.fsync(commit_fd)
                    sync_route(path)
                    return committed  # Exact bytes, without opening or even probing the original aggregate path.
            # An enrollment file visible after a lost local ACK is not enough. Reestablish the
            # prior immutable enrollment on the same verified descriptor, then sync the route,
            # while still holding the exclusive lock and before reading external aggregate bytes.
            os.fsync(enrollment_fd)
            sync_route(path)
        aggregate = validate_aggregate(bounded(aggregate_path, LIMIT), enrollment, expected_aggregate)
        committed = receipt(enrollment, request, expected_aggregate, aggregate)
        publish(path, CONSUMED, committed)
        return committed


def deliver(raw):
    pending = memoryview(raw)
    while pending:
        done = os.write(1, pending)
        if done <= 0:
            raise OSError("No progress delivering output")
        pending = pending[done:]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    for name in ("enroll", "candidate-status", "release"):
        mode = modes.add_parser(name)
        mode.add_argument("journal", type=Path)
        mode.add_argument("expected_enrollment_sha256")
        if name == "enroll":
            mode.add_argument("enrollment", type=Path)
        if name == "release":
            mode.add_argument("request_id")
            mode.add_argument("aggregate", type=Path)
            mode.add_argument("expected_aggregate_sha256")
    a = cli.parse_args()
    os.umask(0o077)
    try:
        if a.mode == "enroll":
            raw = enroll(a.journal, a.enrollment, a.expected_enrollment_sha256)
        elif a.mode == "candidate-status":
            raw = status(a.journal, a.expected_enrollment_sha256)
        else:
            raw = release(a.journal, a.expected_enrollment_sha256, a.request_id,
                          a.aggregate, a.expected_aggregate_sha256)
    except PublicationUncertain as error:
        print(f"Synthetic release publication uncertain: {error}", file=sys.stderr)
        raise SystemExit(1)
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as error:
        print(f"Synthetic release refused before delivery: {error}", file=sys.stderr)
        raise SystemExit(1)
    try:
        deliver(raw)
    except OSError:
        if a.mode == "release":
            print("Synthetic release committed; receipt delivery failed. Retry the exact original request.", file=sys.stderr)
        else:
            print("Synthetic release status delivery failed. Inspect the journal before continuing.", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
