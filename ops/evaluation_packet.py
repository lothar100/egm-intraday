"""Record or verify one fixed synthetic strategy evaluation evidence packet."""
import argparse
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import selectors
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from dot_restart_rehearsal import BUILD, bounded, canonical, child_environment, require, sha, strict_json, sync_dir
from record_paper_session import write_synced


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "evaluation-manifest.json"
INPUT = "evaluation-input.json"
MATCHED = "strategy-matched-report.json"
PROTOCOL_SHA = "e260a8dbbc9d8cd593b1fa7eca54214dd72e7baa1684a300a36f853a1976f634"
FIXTURES = {
    "frozen": "synthetic-strategy-study-v1.json",
    "stress": "synthetic-strategy-exit-stress-v1.json",
}
MODES = {
    "strategy-study.json": ("strategy-study", "syntheticStrategyStudy"),
    "strategy-exit-audit.json": ("strategy-exit-audit", "syntheticStrategyExitAudit"),
    MATCHED: ("strategy-matched-report", "syntheticStrategyMatchedReport"),
}
GOLDEN = {
    "frozen": {
        INPUT: (11499, "ac8206d56a0c1ec25d408e20b68902397b20e35f6243b4499f096aa2ab7a24c3"),
        "strategy-study.json": (14095, "da7565ac97454054cb6534bdafbf0d1529364e5b8b0e20d3a3fb2c4eb068d67e"),
        "strategy-exit-audit.json": (17231, "9305f182d1145ecad60439bf88bd12bc2f6c12c278b598f4ab1daf769ce1ad81"),
        MATCHED: (13685, "b6b9b6215356afaa86a94b852f3d0a4ec774a37801a82cac29e54313e82fc341"),
    },
    "stress": {
        INPUT: (14415, "d00cbf16e7b499b51ee8d7c1ef967b4048a31e8341d895e35acd26c5d76b7311"),
        "strategy-study.json": (20266, "fa00a9ff888bbdc85a6db715958d9c576419ca405df12d55a8a7ff139016c670"),
        "strategy-exit-audit.json": (24976, "48ae5036c13a5cc49da9b46338f6a439d42dfb451c7b08f23567562c1b99ef53"),
        MATCHED: (24509, "f81e42b3eb676c88fc72400736ab0b0e3662a5bfb45cfc37b613d2fff9ab87d8"),
    },
}


def run_report(dll, verb, fixture, limit, *, executable="dotnet", environment=None):
    deadline = time.monotonic() + 10

    def remaining():
        seconds = deadline - time.monotonic()
        require(seconds > 0, f"Finite {verb} timed out")
        return seconds

    with subprocess.Popen([executable, dll, verb, fixture], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=child_environment() if environment is None else environment) as child:
        try:
            output = bytearray()
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                selector.register(child.stderr, selectors.EVENT_READ)
                while selector.get_map():
                    for key, _ in selector.select(remaining()):
                        if key.fileobj is child.stderr:
                            require(not os.read(key.fd, 1), f"Finite {verb} wrote diagnostics")
                            selector.unregister(key.fileobj)
                        else:
                            chunk = os.read(key.fd, min(8192, limit - len(output) + 1))
                            if not chunk:
                                selector.unregister(key.fileobj)
                                continue
                            output.extend(chunk)
                            require(len(output) <= limit, f"Finite {verb} exceeded its output bound")
            exit_code = child.wait(timeout=remaining())
            require(exit_code == 0, f"Finite {verb} failed (exit {exit_code})")
            return bytes(output)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()


def metadata(case):
    return {name: dict(byteCount=size, sha256=digest) for name, (size, digest) in GOLDEN[case].items()}


def packet_manifest(case, source, build):
    return canonical(dict(schemaVersion=1, kind="offlineSyntheticEvaluationPacket", case=case,
                          syntheticOnly=True, rankingsComputed=False, protocol="synthetic-strategy-v1",
                          protocolSha256=PROTOCOL_SHA, declaredSourceCommit=source, recordedBuildSha256=build,
                          artifacts=metadata(case)))


def validate_member(case, name, raw):
    size, digest = GOLDEN[case][name]
    require(len(raw) == size and sha(raw) == digest, f"Artifact does not match the fixed {case} case: {name}")


def record(case, release, target, source):
    require(re.fullmatch("[a-f0-9]{40}", source), "Supply a declared source commit SHA")
    require(target.name not in ("", ".", ".."), "Choose a new packet directory")
    target = target.parent.resolve(strict=True) / target.name
    require(not target.is_relative_to(ROOT), "Packet destination must be outside the source checkout")
    require(not target.exists() and not target.is_symlink(), "Choose a new packet directory")
    raw = bounded(ROOT / "fixtures" / FIXTURES[case], GOLDEN[case][INPUT][0])
    validate_member(case, INPUT, raw)
    artifacts = {INPUT: raw}
    with TemporaryDirectory(prefix="egm-evaluation-") as scratch:
        stage = Path(scratch)
        build = {}
        for name in BUILD:
            data = bounded(release / name, 5 << 20)
            write_synced(stage / name, data)
            build[name] = sha(data)
        fixture = stage / INPUT
        write_synced(fixture, raw)
        for name, (verb, kind) in MODES.items():
            report = run_report(stage / "Egm.Replay.dll", verb, fixture, GOLDEN[case][name][0])
            validate_member(case, name, report)
            item = strict_json(report)
            require(item["kind"] == kind and item["syntheticOnly"] is True and item["inputSha256"] == sha(raw) and
                    item["protocolSha256"] == PROTOCOL_SHA and item["protocol"] == "synthetic-strategy-v1",
                    "Generated report provenance mismatch")
            artifacts[name] = report
        require(bounded(fixture, GOLDEN[case][INPUT][0]) == raw, "Staged input changed while recording")
    manifest = packet_manifest(case, source, build)
    target.mkdir(mode=0o700)
    for name, data in artifacts.items():
        write_synced(target / name, data)
    pending = target / f".{MANIFEST}.pending"
    write_synced(pending, manifest)
    pending.rename(target / MANIFEST)
    sync_dir(target)
    sync_dir(target.parent)
    return canonical(dict(schemaVersion=1, kind="evaluationPacketPrepared", case=case, syntheticOnly=True,
                          evaluationManifestSha256=sha(manifest), rankingsComputed=False))


def verify(case, target, pin):
    require(re.fullmatch("[a-f0-9]{64}", pin), "Supply the saved external evaluation manifest SHA")
    require(stat.S_ISDIR(target.lstat().st_mode), "Expected a local packet directory")
    manifest = bounded(target / MANIFEST, 8192)
    require(sha(manifest) == pin, "Evaluation manifest digest mismatch")
    obj = strict_json(manifest)
    require(isinstance(obj, dict) and obj.get("case") == case, "Evaluation packet case mismatch")
    source, build = obj.get("declaredSourceCommit"), obj.get("recordedBuildSha256")
    require(isinstance(source, str) and re.fullmatch("[a-f0-9]{40}", source), "Invalid declared source commit")
    require(isinstance(build, dict) and set(build) == set(BUILD) and all(
        isinstance(build[name], str) and re.fullmatch("[a-f0-9]{64}", build[name]) for name in BUILD),
        "Invalid recorded Release fingerprints")
    require(manifest == packet_manifest(case, source, {name: build[name] for name in BUILD}),
            "Manifest does not match the fixed evaluation packet schema or artifact table")
    expected_names = set(GOLDEN[case]) | {MANIFEST}
    with os.scandir(target) as entries:
        for entry in entries:
            require(entry.name in expected_names, "Unexpected file in evaluation packet")
            expected_names.remove(entry.name)
    require(not expected_names, "Missing evaluation packet member")
    retained = {}
    for name, (size, _) in GOLDEN[case].items():
        retained[name] = bounded(target / name, size)
        validate_member(case, name, retained[name])
    require(bounded(target / MANIFEST, 8192) == manifest, "Evaluation manifest changed during verification")
    matched = json.loads(retained[MATCHED], parse_float=Decimal)
    split_coverage = []
    for row in matched["splits"]:
        difference = row["completeNetDifference"]
        split_coverage.append(dict(split=row["split"], pair=row["pair"], sessionCount=row["sessionCount"],
                                   bothResolvedSessions=row["bothResolvedSessions"],
                                   unresolvedSessionIds=row["unresolvedSessionIds"],
                                   completeNetDifferenceDecimal=None if difference is None else format(difference, ".2f")))
    return canonical(dict(schemaVersion=1, kind="evaluationPacketVerified", case=case, syntheticOnly=True,
                          rankingsComputed=False, evaluationManifestSha256=pin, declaredSourceCommit=source,
                          recordedBuildSha256=build, protocolSha256=PROTOCOL_SHA, verifiedArtifacts=metadata(case),
                          pairedReport=MATCHED, splitCoverage=split_coverage))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    start = commands.add_parser("record")
    start.add_argument("case", choices=FIXTURES)
    start.add_argument("release_dir", type=Path)
    start.add_argument("packet_dir", type=Path)
    start.add_argument("declared_source_commit")
    check = commands.add_parser("verify")
    check.add_argument("case", choices=FIXTURES)
    check.add_argument("packet_dir", type=Path)
    check.add_argument("expected_manifest_sha256")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.mode == "record":
            result = record(args.case, args.release_dir, args.packet_dir, args.declared_source_commit)
        else:
            result = verify(args.case, args.packet_dir, args.expected_manifest_sha256)
        sys.stdout.buffer.write(result)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.TimeoutExpired) as error:
        print(f"Evaluation packet failed: {error}", file=sys.stderr)
        raise SystemExit(1)
