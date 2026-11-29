"""Present one verified synthetic paper cursor in both Explorer and Detail."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from omarchy_demo import ROOT
from omarchy_explorer_history import prepare
from omarchy_paced_stream import Cancelled, cancellation, emit, run_joint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence",type=Path,help="existing trusted offline runner directory")
    parser.add_argument("build_manifest_sha256",help="previously retained already-tested build manifest pin")
    parser.add_argument("--gtk",action="store_true",help="explicitly open a local GTK3/Wayland preview")
    parser.add_argument("--review",action="store_true",help="select recorded Joint cuts manually (without a feed)")
    args = parser.parse_args()
    deny = ("DOTNET_", "COREHOST_", "CORECLR_", "COMPLUS_", "COR_")
    env = dict({k:v for k,v in os.environ.items() if not k.upper().startswith(deny)},
               TZ="UTC",LC_ALL="C",DOTNET_EnableDiagnostics="0",
               DOTNET_CLI_TELEMETRY_OPTOUT="1",DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
    try:
        with cancellation() as check:
            try:
                if not sys.platform.startswith("linux"):
                    raise ValueError("joint preview requires local Linux")
                with tempfile.TemporaryDirectory(prefix="egm-omarchy-joint-") as tmp:
                    work = Path(tmp)
                    build = prepare(args.evidence.resolve(strict=True),args.build_manifest_sha256,work)
                    code,body,diagnostic = run_joint(args.gtk,build,ROOT,work,env,check,review=args.review)
                check()
                emit(sys.stdout.fileno(),body,check)
                try:
                    emit(sys.stderr.fileno(),diagnostic,check)
                except (OSError,ValueError):
                    if code == 0:
                        raise
                check()
                return code
            except (OSError,ValueError,KeyError,IndexError,TypeError,subprocess.TimeoutExpired):
                try:
                    emit(sys.stderr.fileno(),b"Offline joint paper preview could not verify or present the sealed fixture.\n",check)
                except (OSError,ValueError):
                    pass
                check()
                return 1
    except Cancelled as error:
        return error.args[0]


if __name__ == "__main__":
    sys.exit(main())
