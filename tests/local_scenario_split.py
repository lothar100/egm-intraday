"""Run one local headless scenario, or all in order. Produces no release receipt."""
import argparse
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import json

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import local_scenario_pair as pair
import omarchy_paced_stream as reference

COMMIT = "1bd4c5069a5ce481b24c8d81d69dc6d69d4dfc73"
TREE = "c47812bdec18466708471af351e51debc3511985"


def read(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("input exceeded its cap")
    return raw


def capture(graph, evidence_pin, source):
    evidence = read(graph / "graph-evidence.json", 16384)
    if pair.digest(evidence) != evidence_pin:
        raise ValueError("unrecognized graph evidence")
    record = json.loads(evidence)
    members = {}
    for slot, _, app, name, cap in reference.BUILD_SLOTS:
        raw = read(graph / "release-artifacts/bin" / app / "release" / name, cap)
        if record["slots"][app + "/" + name] != [len(raw), pair.digest(raw)]:
            raise ValueError("graph output differs from evidence")
        members[slot] = raw
    if record["snapshotCompiles"] != 1 or members["preview-snapshot"] != members["replay-snapshot"]:
        raise ValueError("Snapshot graph mismatch")
    build = pair.digest(reference.build_manifest(members))
    runtime = pair.encode([source, "runtime", build], [(r[0], members[r[0]]) for r in pair.PHYSICAL])
    return runtime, build


def scenario(source, profile, runtime_pin):
    entries = []
    for name, size, pin in pair.PROFILES[profile]:
        data = read(ROOT / "fixtures" / name, size)
        if len(data) != size or pair.digest(data) != pin:
            raise ValueError("wrong source fixture")
        entries.append((name, data))
    return pair.encode([source, profile, runtime_pin], entries)


def run_native(work, app, args, expected, diagnostic=b""):
    host = shutil.which("dotnet")
    result = subprocess.run([host, work / (app + ".dll"), *args], cwd=work, timeout=25,
                            capture_output=True, stdin=subprocess.DEVNULL,
                            env={**os.environ, "DOTNET_GENERATE_ASPNET_CERTIFICATE": "false"})
    if result.returncode or result.stderr.replace(b"\r\n", b"\n") != diagnostic:
        raise ValueError(f"{args[0]} exited {result.returncode}: {result.stderr[:200]!r}")
    if expected and (len(result.stdout), pair.digest(result.stdout)) != expected:
        raise ValueError(f"{args[0]} output mismatch: {len(result.stdout)} {pair.digest(result.stdout)}")
    return result.stdout


def exercise(work, profile, bins, fixtures):
    for slot, _, _, name, _ in pair.PHYSICAL:
        (work / name).write_bytes(bins[slot])
    for name, raw in fixtures.items():
        (work / name).write_bytes(raw)
    names = list(fixtures)
    replay = "Egm.Replay"
    preview = "Egm.Omarchy.Preview"
    age = ["--max-quote-age-ms", "250"]
    if profile != "joint":
        report = run_native(work, replay, ["synthetic-same-run-paper", *names[:4], "recorded"],
                            (reference.REPORT_LENGTH, reference.REPORT_SHA))
        (work / "report").write_bytes(report)
        run_native(work, preview, ["--native-same-run-paper-playback-plan", "report"],
                   (4891, "f603b5b6add5336327eefdb4761fcd920df659f5fe656d8e0fd93fcb37685332"))
    if profile == "suite":
        wire = run_native(work, replay, ["snapshot-pipe", names[0], "--scenario", names[4],
                          "--policy", names[5], *age],
                          (8163, "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae"),
                          reference.EXPLORER_PIPE_DIAGNOSTIC)
        reference.unpack_explorer(wire)
    if profile == "joint":
        wire = run_native(work, replay, ["snapshot-pipe", names[0], "--scenario", names[1],
                          "--policy", names[2], *age], reference.JOINT_WIRE, reference.JOINT_PIPE_DIAGNOSTIC)
        quotes = run_native(work, replay, ["recorded-quote-receipt", names[0], *age],
                            (2903, "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c"))
        clock = run_native(work, replay, ["recorded-quote-clock", names[0], *age],
                           (3348, "6f8b8c27ae81f288c491907b571e6e332631931f2ef53c7f1feb8cd2d3302e28"))
        report = run_native(work, replay, ["synthetic-joint-same-run-paper", *names], reference.JOINT_REPORT)
        paths = ["frames", "quotes", "clock", "report"]
        for name, raw in zip(paths, [wire, quotes, clock, report]):
            (work / name).write_bytes(raw)
        plan = run_native(work, preview, ["--native-joint-review-plan", *paths], None)
        frames = []
        for revision in range(5):
            length = int.from_bytes(wire[:4], "big")
            if not 0 < length <= 2048 or len(wire) < 4 + length:
                raise ValueError("invalid Joint frame length")
            raw, wire = wire[:4 + length], wire[4 + length:]
            frame = json.loads(raw[4:])
            if frame["snapshot"]["revision"] != revision:
                raise ValueError("invalid Joint revision")
            frames.append((raw, frame))
        if wire:
            raise ValueError("unexpected Joint tail")
        reference.verify_joint_review(plan, frames)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=[*pair.PROFILES, "combined"])
    parser.add_argument("graph", type=Path)
    parser.add_argument("evidence_sha256")
    parser.add_argument("--damage-joint", action="store_true")
    args = parser.parse_args()
    source = pair.context(COMMIT, TREE, secrets.token_hex(32))
    runtime, build = capture(args.graph, args.evidence_sha256, source)
    rp = pair.digest(runtime)
    for profile in (pair.PROFILES if args.profile == "combined" else [args.profile]):
        packet = scenario(source, profile, rp)
        sp = pair.digest(packet)
        if args.damage_joint and profile == "joint":
            packet = packet[:-1]
        bins, fixtures = pair.open_pair(runtime, packet, rp, sp, build, source, profile)
        with tempfile.TemporaryDirectory() as tmp:
            exercise(Path(tmp), profile, bins, fixtures)
        print(f"LOCAL TEST ONLY {profile}: runtime={len(runtime)} scenario={len(packet)}", flush=True)
    if args.profile == "combined":
        print("LOCAL TEST ONLY combined headless checks passed")


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(str(error))
