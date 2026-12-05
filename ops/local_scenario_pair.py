"""Local Windows qualification experiment. No release reader or export entry point."""
import hashlib
import json
import re
import struct

from omarchy_paced_stream import (
    BUILD_SLOTS, CAPSULE_LIMIT, DECODED_LIMIT, FIXTURES, SUITE_FIXTURES,
    JOINT_FIXTURES, build_manifest,
)

PROFILES = {"paced": FIXTURES, "suite": SUITE_FIXTURES, "joint": JOINT_FIXTURES}
MAGIC = b"EGM-local-test-only/1\n"
PHYSICAL = tuple(row for row in BUILD_SLOTS if row[0] != "preview-snapshot")
HEADER_LIMIT = 4096


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def context(commit, tree, run):
    for token, length in ((commit, 40), (tree, 40), (run, 64)):
        if not re.fullmatch(f"[0-9a-f]{{{length}}}", token):
            raise ValueError("invalid source or local run identity")
    return dict(commit=commit, tree=tree, localTestRun=run)


def encode(binding, members):
    header = canonical([binding, [[name, len(raw), digest(raw)] for name, raw in members]])
    if len(header) > HEADER_LIMIT or sum(len(raw) for _, raw in members) > DECODED_LIMIT:
        raise ValueError("local artifact exceeds budget")
    return MAGIC + struct.pack(">I", len(header)) + header + b"".join(raw for _, raw in members)


def decode(data, expected, binding, roster, budget):
    if len(data) > CAPSULE_LIMIT or digest(data) != expected or not data.startswith(MAGIC):
        raise ValueError("wrong local artifact or digest")
    pos = len(MAGIC)
    if len(data) < pos + 4:
        raise ValueError("truncated header")
    size = int.from_bytes(data[pos:pos + 4], "big")
    pos += 4
    if size > HEADER_LIMIT or pos + size > len(data) or len(data) - pos - size > budget:
        raise ValueError("artifact exceeds pair budget")
    header = data[pos:pos + size]
    obj = json.loads(header)
    if canonical(obj) != header or type(obj) is not list or len(obj) != 2 or obj[0] != binding:
        raise ValueError("wrong canonical binding")
    rows = obj[1]
    if type(rows) is not list or len(rows) != len(roster):
        raise ValueError("wrong member count")
    pos += size
    result = {}
    for row, (name, limit, pin) in zip(rows, roster):
        if type(row) is not list or len(row) != 3 or row[0] != name:
            raise ValueError("wrong member order")
        length, claimed = row[1:]
        if type(length) is not int or not 0 < length <= limit or pos + length > len(data):
            raise ValueError("invalid member length")
        raw = data[pos:pos + length]
        if digest(raw) != claimed or (pin and (length != limit or claimed != pin)):
            raise ValueError("member differs from pinned bytes")
        result[name] = raw
        pos += length
    if pos != len(data):
        raise ValueError("trailing bytes")
    return result


def open_pair(runtime, scenario, runtime_pin, scenario_pin, build_pin, source, profile):
    if len(runtime) + len(scenario) > CAPSULE_LIMIT:
        raise ValueError("encoded pair exceeds budget")
    binaries = decode(runtime, runtime_pin, [source, "runtime", build_pin],
                      [(row[0], row[4], None) for row in PHYSICAL], DECODED_LIMIT)
    remaining = DECODED_LIMIT - sum(map(len, binaries.values()))
    binaries["preview-snapshot"] = binaries["replay-snapshot"]
    if digest(build_manifest(binaries)) != build_pin:
        raise ValueError("logical build slots differ")
    fixtures = decode(scenario, scenario_pin, [source, profile, runtime_pin],
                      PROFILES[profile], remaining)
    return binaries, fixtures
