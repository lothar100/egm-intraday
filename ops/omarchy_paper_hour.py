"""Run the one-hour local synthetic Paper view, never a live service."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from omarchy_paced_stream import (Cancelled, cancellation, emit, hex_pin, owned_child,
                                  read_bounded, sha256)
from omarchy_paper_launcher import require_transcript

CHECKOUT=Path(__file__).resolve().parents[1]
NATIVE="build/bin/Egm.PaperOrderTelemetryEvidence/release"
VIEW="preview-build/bin/Egm.Omarchy.Preview/release"
FILES={
    NATIVE: {"Egm.PaperOrderTelemetryEvidence.dll":256<<10, "Egm.PaperOrderTelemetryEvidence.deps.json":16<<10,
             "Egm.PaperOrderTelemetryEvidence.runtimeconfig.json":16<<10,"Egm.Replay.dll":2<<20,"Egm.Snapshot.dll":256<<10},
    VIEW: {"Egm.Omarchy.Preview.dll":1<<20,"Egm.Omarchy.Preview.deps.json":16<<10,
           "Egm.Omarchy.Preview.runtimeconfig.json":16<<10,"Egm.Snapshot.dll":256<<10},
}
MANIFEST="paper-hour-build.sha256"
REPORT="0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0"
LIMIT=512<<10


def stage(evidence,pin,work):
    require_transcript(CHECKOUT,evidence,hour=True)
    raw=read_bounded(evidence/MANIFEST,4096)
    if not hex_pin(pin) or sha256(raw)!=pin:
        raise ValueError("Expected the independent hour manifest pin from a completed offline build.")
    expected=[(group,name,n) for group,files in FILES.items() for name,n in files.items()]
    seen=set(); appdirs={}
    for row,(group,name,ceiling) in zip(raw.decode("ascii").splitlines(),expected,strict=True):
        digest,sep,relative=row.partition("  ")
        if not sep or relative!=f"{group}/{name}" or not hex_pin(digest) or relative in seen:
            raise ValueError("Unexpected hour build roster.")
        app=work/("evidence" if group==NATIVE else "view")
        if group not in appdirs:
            app.mkdir();appdirs[group]=app
        data=read_bounded(evidence/relative,ceiling)
        if sha256(data)!=digest:
            raise ValueError("Staged app bytes do not match the hour build.")
        (app/name).write_bytes(data);seen.add(relative)
    return appdirs[NATIVE]/"Egm.PaperOrderTelemetryEvidence.dll",appdirs[VIEW]/"Egm.Omarchy.Preview.dll"


def launch(evidence,pin,gtk):
    scrub=("DOTNET_","COREHOST_","CORECLR_","COMPLUS_","COR_")
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(scrub)}
    env.update(TZ="UTC",LC_ALL="C",DOTNET_EnableDiagnostics="0",DOTNET_CLI_TELEMETRY_OPTOUT="1")
    try:
        with cancellation() as check, tempfile.TemporaryDirectory(prefix="egm-hour-") as dir:
            work=Path(dir)
            native,preview=stage(evidence.resolve(strict=True),pin,work)
            with owned_child(["dotnet",native,"capture-synthetic-paper-hour"],work,env,check,LIMIT) as capture:
                capture.wait_until(capture.done,time.monotonic()+15)
                data=bytes(capture.output)
                if capture.child.returncode!=0 or capture.errors or sha256(data)!=REPORT:
                    raise ValueError("The native paper hour did not match through physical EOF.")
            artifact=work/"sealed-hour.json";artifact.write_bytes(data)
            mode="--gtk-paper-hour" if gtk else "--native-paper-hour-summary"
            with owned_child(["dotnet",preview,mode,artifact],work,env,check,8192) as view:
                view.wait_until(view.done,None if gtk else time.monotonic()+10)
                code=view.child.returncode
                if gtk and (view.output or (code==0 and view.errors)):
                    raise ValueError("Unrecognized output from the hour presenter.")
                emit(sys.stdout.fileno(),bytes(view.output),check)
                emit(sys.stderr.fileno(),bytes(view.errors),check)
                return code if code>=0 else 128-code
    except Cancelled as e: return e.args[0]
    except (OSError,ValueError,IndexError,KeyError):
        print("The synthetic paper hour could not verify or display the exact offline build.",file=sys.stderr)
        return 1


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("evidence",type=Path)
    p.add_argument("hour_build_sha256")
    p.add_argument("--gtk",action="store_true",help="start the four-window synthetic session; otherwise validate only")
    a=p.parse_args()
    return launch(a.evidence,a.hour_build_sha256,a.gtk)


if __name__=="__main__":
    sys.exit(main())
