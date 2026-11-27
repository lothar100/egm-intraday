"""Exercise portable fixed-fixture evidence, not an evaluation of profitability."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify_strategy_exit_audit import FIXTURES, check, digest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import evaluation_packet as packet


def verify(replay, work, evidence):
    tool = ROOT / "ops/evaluation_packet.py"
    source = "1" * 40
    away = work / "outside with spaces"
    away.mkdir()
    env = dict(os.environ, TZ="America/New_York", LANG="C")
    no_dotnet = dict(env, PATH=str(away))
    jobs = {}

    def run(args, **options):
        return subprocess.run(args, capture_output=True, timeout=12, cwd=away, **options)

    def cli(*args, **options):
        return run([sys.executable, tool, *args], **options)

    def good(result):
        check(result.returncode == 0 and not result.stderr and result.stdout.endswith(b"\n") and
              result.stdout.count(b"\n") == 1, result)
        return json.loads(result.stdout)

    def bad(result, marker):
        check(result.returncode == 1 and not result.stdout and marker in result.stderr, result)

    def checked(case, path, pin):
        return cli("verify", case, path, pin, env=no_dotnet)

    for case, fixture in FIXTURES.items():
        path, repeat = away / case, away / (case + "-repeat")
        first = cli("record", case, replay.parent, path, source)
        acknowledgment = good(first)
        manifest = (path / packet.MANIFEST).read_bytes()
        pin = acknowledgment["evaluationManifestSha256"]
        check(pin == digest(manifest) and acknowledgment == dict(schemaVersion=1, kind="evaluationPacketPrepared",
              case=case, syntheticOnly=True, evaluationManifestSha256=pin, rankingsComputed=False), acknowledgment)
        expect = {packet.INPUT: fixture.read_bytes()}
        for name, (mode, _) in packet.MODES.items():
            command = run(["dotnet", replay, mode, fixture])
            good(command)
            expect[name] = command.stdout
        files = {entry.name: entry.read_bytes() for entry in path.iterdir()}
        check(files == dict(expect, **{packet.MANIFEST: manifest}) and
              (path.stat().st_mode & 0o777) == 0o700 and
              all((member.stat().st_mode & 0o777) == 0o600 for member in path.iterdir()), "Not original bytes or modes")
        check(cli("record", case, replay.parent, repeat, source, env=env).stdout == first.stdout and
              {entry.name: entry.read_bytes() for entry in repeat.iterdir()} == files,
              "Same verified build/case varied across target, working path or TZ")
        bad(cli("record", case, replay.parent, path, source), b"Choose a new packet directory")
        check({entry.name: entry.read_bytes() for entry in path.iterdir()} == files, "Repeated record clobbered data")
        verified = checked(case, path, pin)
        result = good(verified)
        check(result["pairedReport"] == packet.MATCHED and result["case"] == case and
              result["verifiedArtifacts"] == {name: dict(byteCount=len(data), sha256=digest(data))
                                                for name, data in expect.items()} and
              result["rankingsComputed"] is False and result["syntheticOnly"] is True and
              "/outside" not in verified.stdout.decode(), result)
        moved = away / f"relocated {case}"
        repeat.rename(moved)
        check(checked(case, moved, pin).stdout == verified.stdout, "Cannot verify relocated packet")
        rows = result["splitCoverage"]
        evaluation = [r for r in rows if r["split"] == "eval"]
        check(len(evaluation) == 3 and all(r["sessionCount"] == (4 if case == "frozen" else 9) and
              r["bothResolvedSessions"] == 3 and r["completeNetDifferenceDecimal"] is None for r in evaluation),
              "Incomplete evaluation windows gained a total")
        if case == "frozen":
            check(all(r["unresolvedSessionIds"] == ["eval-halt"] for r in evaluation) and any(
                  r["split"] == "dev" and r["pair"] == dict(candidate="trailingBid", reference="fixedEntry") and
                  r["bothResolvedSessions"] == r["sessionCount"] == 2 and r["completeNetDifferenceDecimal"] == "0.00"
                  for r in rows), rows)
        else:
            by_case = {s["id"]: s for s in json.loads(expect[packet.MATCHED])["sessions"]}
            def fixed_vs_flat(label):
                return next(p["resolvedNetDifference"] for p in by_case["eval-reopen-" + label]["pairs"]
                            if p["pair"] == dict(candidate="fixedEntry", reference="noTrade"))
            check([fixed_vs_flat(x) for x in ("before", "at", "after")] == [.06, .06, None], "Deadline distinction lost")
        jobs[case] = path, pin, manifest, files
        if evidence:
            with (evidence / f"evaluation-packet-{case}.json").open("xb") as saved:
                saved.write(verified.stdout)

    frozen, pin, manifest, files = jobs["frozen"]
    stress, _, _, stress_files = jobs["stress"]
    bad(checked("stress", frozen, pin), b"case mismatch")
    bad(checked("frozen", frozen, "0" * 64), b"manifest digest mismatch")
    variant = away / "altered"
    shutil.copytree(frozen, variant)
    mf, member = variant / packet.MANIFEST, variant / packet.MATCHED
    mf.write_bytes(b"{not json")
    bad(checked("frozen", variant, pin), b"manifest digest mismatch")
    bad(checked("frozen", variant, digest(mf.read_bytes())), b"Expecting property name")
    mf.write_bytes(manifest)
    original = files[packet.MATCHED]
    for other in (bytes([ord("[")]) + original[1:], stress_files[packet.MATCHED], original + b"\n"):
        member.write_bytes(other)
        bad(checked("frozen", variant, pin),
            b"Invalid byte count" if len(other) > len(original) else b"Artifact does not match")
        edited = json.loads(manifest)
        edited["artifacts"][packet.MATCHED] = dict(byteCount=len(other), sha256=digest(other))
        mf.write_bytes(packet.canonical(edited))
        bad(checked("frozen", variant, digest(mf.read_bytes())), b"fixed evaluation packet schema")
        mf.write_bytes(manifest)
    member.unlink()
    bad(checked("frozen", variant, pin), b"Missing evaluation packet member")
    member.symlink_to(frozen / packet.MATCHED)
    bad(checked("frozen", variant, pin), b"Expected a local regular file")
    member.unlink()
    os.mkfifo(member)
    bad(checked("frozen", variant, pin), b"Expected a local regular file")
    member.unlink()
    member.write_bytes(original)
    extra = variant / "unexpected.txt"
    extra.touch()
    bad(checked("frozen", variant, pin), b"Unexpected file")
    extra.unlink()
    mf.unlink()
    (variant / f".{packet.MANIFEST}.pending").write_bytes(manifest)
    bad(checked("frozen", variant, pin), packet.MANIFEST.encode())

    failed = away / "failed-child"
    shim = away / "child-bin"
    shim.mkdir()
    fake = shim / "dotnet"
    fake.write_text("#!/bin/sh\nexit 71\n")
    fake.chmod(0o700)
    bad(cli("record", "frozen", replay.parent, failed, source, env=dict(env, PATH=str(shim))),
        b"strategy-study failed (exit 71)")
    check(not failed.exists(), "Failed child left a ready destination")

    precommit = away / "failed-before-manifest"
    write = packet.write_synced
    def fail_before_manifest(path, raw):
        if path == precommit / f".{packet.MANIFEST}.pending":
            raise OSError("Controlled failure before manifest publication")
        write(path, raw)
    with patch.object(packet, "write_synced", side_effect=fail_before_manifest):
        try:
            packet.record("frozen", replay.parent, precommit, source)
        except OSError as error:
            check("Controlled failure" in str(error), error)
        else:
            raise AssertionError("Precommit failure returned a pin")
    check((precommit / packet.INPUT).is_file() and not (precommit / packet.MANIFEST).exists() and
          {member.name: member.read_bytes() for member in frozen.iterdir()} == files,
           "Precommit failure published a ready packet or clobbered earlier evidence")
    bad(checked("frozen", precommit, pin), packet.MANIFEST.encode())
    bad(cli("record", "frozen", replay.parent, precommit, source), b"Choose a new packet directory")
    check(stress.is_dir(), "One-case failure disturbed the other packet")
    print("PASS: two fixed evaluation packets, exact legacy artifact parity, null totals, no-.NET verification and fail-closed publication")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(temp),
               Path(sys.argv[2]).resolve(strict=True) if len(sys.argv) > 2 else None)
