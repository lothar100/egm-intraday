"""Prepare and open the fixed local read-only Omarchy demo from an existing offline build."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REPLAY = "Egm.Replay"
PREVIEW = "Egm.Omarchy.Preview"
BUILD_ROOTS = {
    REPLAY: f"build/bin/{REPLAY}/release",
    PREVIEW: f"preview-build/bin/{PREVIEW}/release",
}
BUILD_FILES = {
    f"{prefix}/{name}": (app, name)
    for app, prefix in BUILD_ROOTS.items()
    for name in (f"{app}.dll", f"{app}.deps.json", f"{app}.runtimeconfig.json", "Egm.Snapshot.dll")
}
PIPE_DIAGNOSTIC = (b"Snapshot pipe completed at revision 12; risk SHA-256 "
                   b"86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025.\n")
FIX = "fixtures/"
MAIN = ("synthetic-risk-scenario.json", "synthetic-risk-policy.json")
OTHER = ("synthetic-paper-unit-cap-competing-scenario.json", "synthetic-paper-unit-cap-competing-policy.json")


def paper_args(mode, sources):
    scenario, policy = sources
    return [mode, f"{FIX}synthetic-quotes.jsonl", "--scenario", f"{FIX}{scenario}",
            "--policy", f"{FIX}{policy}", "--max-quote-age-ms", "250"]


# These are independent acceptance pins, not hashes derived from what the launcher is handed.
ARTIFACTS = (
    ("paper.frames", "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae",
     paper_args("snapshot-pipe", MAIN), PIPE_DIAGNOSTIC),
    ("main-cap.json", "709bfe7a98649c0f1a170513a99685ed5a33c9bd703d99e1904306695e5dc2fb",
     paper_args("paper-unit-cap-receipt", MAIN), b""),
    ("competing-cap.json", "936a2700ec1a290bbbc25804fae2bba863e973b5197948c72955ca28dcf83ec8",
     paper_args("paper-unit-cap-receipt", OTHER), b""),
    ("forecast.json", "1960947e816e2ad8fe3db731d7da72405de44a74eb0c43f4e576c75b27df52fc",
     ["probability-receipt-rehearsal", f"{FIX}synthetic-probability-receipts-v1.json"], b""),
)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_file(path, limit):
    # Evidence is an existing, trusted local runner result. Never follow a final symlink,
    # wait on a FIFO, reopen a captured file, or copy an unbounded file into the demo.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError(f"Expected a regular demo evidence file: {path.name}")
        raw = source.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise ValueError(f"Invalid demo evidence file length: {path.name}")
    return raw


def stage_tested_build(evidence, work):
    manifest = read_file(evidence / "demo-build.sha256", 4096)
    entries = {}
    for row in manifest.decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9./-]+)", row)
        if not match or match[2] not in BUILD_FILES or match[2] in entries:
            raise ValueError("Unexpected entry in the offline demo build identity.")
        entries[match[2]] = match[1]
    if set(entries) != set(BUILD_FILES):
        raise ValueError("The offline demo build identity is incomplete.")
    for app in BUILD_ROOTS:
        (work / app).mkdir()
    for relative, (app, name) in BUILD_FILES.items():
        raw = read_file(evidence / relative, 8 * 1024 * 1024)
        if sha(raw) != entries[relative]:
            raise ValueError(f"Offline demo build identity mismatch: {relative}")
        (work / app / name).write_bytes(raw)
    return {app: work / app / f"{app}.dll" for app in BUILD_ROOTS}


def stage_fixture_artifacts(replay, work, env):
    paths = []
    for name, expected, args, diagnostic in ARTIFACTS:
        # These are finite authored producers, not a provider, listener, or engine host.
        result = subprocess.run(["dotnet", str(replay), *args], cwd=ROOT, env=env, start_new_session=True,
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=15, check=False)
        if result.returncode != 0 or result.stderr != diagnostic or sha(result.stdout) != expected:
            raise ValueError(f"Fixed synthetic demo artifact did not verify: {name}")
        path = work / name
        path.write_bytes(result.stdout)
        paths.append(path)
    return paths


class Terminated(Exception):
    pass


def on_term(*_):
    raise Terminated()


def paced(args, env):
    # Keep the original demo path and its imports unchanged. The opt-in runs read-only
    # from the checkout, including importing this local helper without creating a cache.
    sys.dont_write_bytecode = True
    from omarchy_paced_stream import Cancelled, cancellation, emit, run

    try:
        with cancellation() as check:
            try:
                with tempfile.TemporaryDirectory(prefix="egm-omarchy-paced-") as temp:
                    work = Path(temp).resolve()
                    build = stage_tested_build(args.evidence.resolve(strict=True), work)
                    code, output, diagnostics = run(args.gtk, build, ROOT, work, env, read_file, sha, check)
                # All owned children, pipes and temporary files have gone before public output.
                check()
                emit(sys.stdout.fileno(), output, check)
                try:
                    emit(sys.stderr.fileno(), diagnostics, check)
                except (OSError, ValueError):
                    if code == 0:
                        raise
                check()
                return code
            except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
                try:
                    message = f"Offline Omarchy paced stream refused: {error}\n".encode("utf-8", errors="replace")
                    emit(sys.stderr.fileno(), message, check)
                except (OSError, ValueError):
                    pass  # The failing receiver may also have closed its diagnostic stream.
                check()
                return 1
    except Cancelled as error:
        return error.args[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="print the read-only plan (default)")
    mode.add_argument("--gtk", action="store_true", help="explicitly launch the local Wayland preview")
    parser.add_argument("--withheld", action="store_true", help="show the fixed late receipt example without forecast bars")
    parser.add_argument("--paced-stream", action="store_true", help="show the verified same-run native advisory stream")
    parser.add_argument("evidence", type=Path, help="existing directory produced by tests/run_offline.sh")
    args = parser.parse_args()
    env = dict(os.environ, TZ="UTC", LC_ALL="C", DOTNET_EnableDiagnostics="0",
               DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
    if args.paced_stream:
        if args.withheld:
            parser.error("--withheld is not available with --paced-stream")
        return paced(args, env)
    signal.signal(signal.SIGTERM, on_term)
    try:
        # subprocess.run reaps each owned child even on exceptions; no shell or process-wide kill.
        with tempfile.TemporaryDirectory(prefix="egm-omarchy-demo-") as temp:
            work = Path(temp).resolve()
            build = stage_tested_build(args.evidence.resolve(strict=True), work)
            paths = stage_fixture_artifacts(build[REPLAY], work, env)
            flag = "--gtk-synthetic-demo" if args.gtk else "--native-synthetic-demo-plan"
            case = "late-at" if args.withheld else "equal-tops"
            result = subprocess.run(["dotnet", str(build[PREVIEW]), flag, *map(str, paths), case],
                                    cwd=ROOT, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                                    timeout=None if args.gtk else 15, check=False)
            return result.returncode if result.returncode >= 0 else 128 - result.returncode
    except KeyboardInterrupt:
        return 130
    except Terminated:
        return 143
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Offline Omarchy demo refused: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
