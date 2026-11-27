"""Open the single committed saved paper-restart record in a headless plan or local GTK viewer."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

from dot_restart_rehearsal import child_environment
from latest_snapshot import TIMEOUT, open_directory
from persisted_epoch_transition import read_record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "gtk"))
    parser.add_argument("private_directory")
    parser.add_argument("preview", type=Path)
    parser.add_argument("run")
    parser.add_argument("old_epoch")
    parser.add_argument("successor_epoch")
    parser.add_argument("old_digest")
    args = parser.parse_args()

    directory = open_directory(args.private_directory)
    try:
        raw = read_record(directory)
    finally:
        os.close(directory)
    # Hand the exact captured bytes once to a trusted build over standard input.
    # The child has neither an archive path nor access to a publisher or engine.
    option = "--native-saved-transition-plan" if args.mode == "plan" else "--gtk-saved-transition"
    result = subprocess.run(
        ["dotnet", str(args.preview), option, args.run, args.old_epoch, args.successor_epoch, args.old_digest],
        input=raw, env=child_environment(), timeout=TIMEOUT if args.mode == "plan" else None,
    )
    return result.returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Saved transition preview failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
