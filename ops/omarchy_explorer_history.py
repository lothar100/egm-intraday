"""Open the guarded, cut-bounded synthetic bid/ask Explorer demo."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from omarchy_demo import ROOT, stage_tested_build
from omarchy_paced_stream import (BUILD_SLOTS, Cancelled, build_manifest, cancellation, emit,
                                 hex_pin, read_bounded, run_explorer, sha256)


def prepare(evidence, expected, work):
    if not hex_pin(expected) or sha256(read_bounded(evidence / "demo-build.sha256", 4096)) != expected:
        raise ValueError("the independent, already tested build manifest did not match")
    build = stage_tested_build(evidence, work)
    # Compare the actual private copies, not just the earlier manifest read.
    contents = {key: read_bounded(work / app / name, limit)
                for key, _, app, name, limit in BUILD_SLOTS}
    if sha256(build_manifest(contents)) != expected:
        raise ValueError("private build copies differ from the independently retained manifest")
    return build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="previously tested offline runner directory in this trusted checkout workflow")
    parser.add_argument("build_manifest_sha256", help="independently retained, already-tested build manifest SHA-256")
    parser.add_argument("--gtk", action="store_true", help="explicitly start the local Wayland/GTK native demo")
    args = parser.parse_args()
    managed = ("DOTNET_", "COREHOST_", "CORECLR_", "COMPLUS_", "COR_")
    inherited = {k: v for k,v in os.environ.items() if not k.upper().startswith(managed)}
    env = dict(inherited, TZ="UTC", LC_ALL="C", DOTNET_EnableDiagnostics="0",
               DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
    try:
        with cancellation() as check:
            try:
                with tempfile.TemporaryDirectory(prefix="egm-omarchy-explorer-") as tmp:
                    work = Path(tmp)
                    build = prepare(args.evidence.resolve(strict=True), args.build_manifest_sha256, work)
                    status, body, diagnostic = run_explorer(args.gtk, build, ROOT, work, env, check)
                check()
                emit(sys.stdout.fileno(), body, check)
                try:
                    emit(sys.stderr.fileno(), diagnostic, check)
                except (OSError, ValueError):
                    if status == 0:
                        raise
                check()
                return status
            except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired) as error:
                try:
                    emit(sys.stderr.fileno(), f"Offline Explorer history refused: {error}\n".encode("utf-8", errors="replace"), check)
                except (OSError, ValueError):
                    pass
                check()
                return 1
    except Cancelled as error:
        return error.args[0]


if __name__ == "__main__":
    sys.exit(main())
