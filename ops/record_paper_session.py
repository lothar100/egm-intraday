"""Prepare one frozen synthetic paper archive with the locally built Release."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from dot_restart_rehearsal import BUILD, bounded, canonical, strict_json, sync_dir


ROOT = Path(__file__).resolve().parents[1]
QUOTE = ("synthetic-quotes.jsonl", "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e")
SCENARIOS = {
    "flat": ("synthetic-paper-scenario.json", "fb7f73c99eab63d457c423608bc03e60aaf21b4d6ed102607be30f7b05cb2aa5"),
    "open": ("synthetic-paper-recap-open-scenario.json", "a616b27683e65723c114ab0feb7c1f9ab1ddb4fda87cd30b572299a1e371558a"),
}
AGE = "250"
LIMITS = {"paper": 8 * 1024 * 1024, "verify-ledger": 4096, "paper-recap": 512 * 1024}


def require(ok, error):
    if not ok:
        raise ValueError(error)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fixture(spec):
    name, expected = spec
    data = bounded(ROOT / "fixtures" / name, 1024 * 1024)
    require(sha(data) == expected, "Frozen synthetic fixture digest mismatch.")
    return data


def run(dll, mode, quote, scenario, ledger=None):
    args = ["dotnet", dll, mode, quote, "--scenario", scenario, "--max-quote-age-ms", AGE]
    if ledger is not None:
        args[-2:-2] = ["--ledger", ledger]
    # Treat this as a trusted, locally built binary. The timeout and predictable bounded paper outputs
    # are not a sandbox for an arbitrary executable.
    try:
        p = subprocess.run(args, capture_output=True, timeout=10,
                           env=dict(os.environ, TZ="UTC", LANG="C", DOTNET_EnableDiagnostics="0",
                                    DOTNET_CLI_TELEMETRY_OPTOUT="1"))
    except subprocess.TimeoutExpired:
        raise ValueError(f"Finite {mode} command timed out.") from None
    require(p.returncode == 0 and not p.stderr, f"Finite {mode} command failed (exit {p.returncode}).")
    require(0 < len(p.stdout) <= LIMITS[mode] and p.stdout.endswith(b"\n"), f"Unexpected {mode} output boundary.")
    return p.stdout


def write_synced(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def record(case, release, target):
    require(target.name not in ("", ".", ".."), "Choose a new archive directory.")
    target = target.parent.resolve(strict=True) / target.name
    require(not target.is_relative_to(ROOT), "Archive destination must be outside the source checkout.")
    require(not target.exists() and not target.is_symlink(), "Choose a new archive directory.")

    quote, scenario = fixture(QUOTE), fixture(SCENARIOS[case])
    with TemporaryDirectory(prefix="egm-paper-record-") as scratch:
        stage = Path(scratch)
        digests = {}
        for name in BUILD:
            raw = bounded(release / name, 5 * 1024 * 1024)
            (stage / name).write_bytes(raw)
            digests[name] = sha(raw)
        q, s, l = (stage / name for name in ("quotes.jsonl", "scenario.json", "ledger.jsonl"))
        q.write_bytes(quote)
        s.write_bytes(scenario)
        dll = stage / BUILD[0]
        paper = run(dll, "paper", q, s)
        l.write_bytes(paper)
        receipt_raw = run(dll, "verify-ledger", q, s, l)
        receipt = strict_json(receipt_raw)
        require(type(receipt.get("schemaVersion")) is int and receipt ==
                dict(schemaVersion=1, kind="ledgerVerified", ledgerSha256=sha(paper), byteCount=len(paper)),
                "Verification receipt did not match the saved ledger.")
        recap_raw = run(dll, "paper-recap", q, s, l)
        recap = strict_json(recap_raw)
        require(type(recap.get("schemaVersion")) is int and recap["schemaVersion"] == 1 and
                recap["kind"] == "verifiedOfflinePaperRecap" and recap["ledgerSha256"] == sha(paper) and
                recap["ledgerByteCount"] == len(paper) and recap["quoteSha256"] == sha(quote) and
                recap["reproductionScenarioSha256"] == sha(scenario) and recap["maxQuoteAgeMs"] == int(AGE),
                "Recap did not match the verified ledger and inputs.")
        require(bounded(l, LIMITS["paper"]) == paper, "Private ledger bytes changed during verification.")
    artifacts = {"paper-ledger.jsonl": paper, "ledger-verification.json": receipt_raw, "paper-recap.json": recap_raw}
    manifest = canonical(dict(schemaVersion=1, kind="offlineSyntheticPaperArchive", case=case,
                              status="endedNotCurrent", verification="byteExactReplay", maxQuoteAgeMs=int(AGE),
                              quoteSha256=sha(quote), reproductionScenarioSha256=sha(scenario), buildSha256=digests,
                              artifacts={k: dict(byteCount=len(v), sha256=sha(v)) for k, v in artifacts.items()}))
    pin = canonical(dict(kind="archivePrepared", case=case, status="endedNotCurrent",
                         archiveManifestSha256=sha(manifest), recapSha256=sha(recap_raw)))

    # No clobber; the manifest is the last publication. An interrupted run emits no verified handoff pin.
    # Publication on a running filesystem is not a claim of power-loss durability.
    target.mkdir(mode=0o700)
    for name, raw in artifacts.items():
        write_synced(target / name, raw)
    pending = target / ".archive-manifest.pending"
    write_synced(pending, manifest)
    pending.rename(target / "archive-manifest.json")
    sync_dir(target)
    sync_dir(target.parent)
    sys.stdout.buffer.write(pin)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=tuple(SCENARIOS))
    cli.add_argument("release_dir", type=Path, help="Directory holding the trusted local Egm.Replay Release files")
    cli.add_argument("archive_dir", type=Path, help="New private directory outside the checkout")
    args = cli.parse_args()
    os.umask(0o077)
    try:
        record(args.case, args.release_dir, args.archive_dir)
    except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError) as error:
        print(f"Paper archive failed: {error}", file=sys.stderr)
        raise SystemExit(1)
