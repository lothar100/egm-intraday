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
from omarchy_paper_launcher import EXPLORER_MANIFEST as SYMBOL_MANIFEST, EXPLORER_REPORT as SYMBOL_REPORT, require_transcript
from omarchy_paper_launcher import (HOUR_OWNERS_REPORT, NOTIFICATIONS_LEAF, NOTIFICATIONS_REPORT, PNL_LEAF, PNL_LIMIT, PNL_MANIFEST, PNL_REPORT, STRATEGIES_MANIFEST, STRATEGIES_REPORT,
                                    selected_strategies_build)
import symbol_explorer_favorites as favorites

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
SYMBOL_TAPE="0fee5574cadc7be8ad3d64e7c0d6b35c531332fd9bcefbfd3fb58c1cc14b006f"
SYMBOL_LEAF="reports/symbol-explorer.json"
STRATEGIES_LEAF="reports/strategy-timeline.json"
REPORT="0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0"
LIMIT=512<<10
OWNERS_MANIFEST="paper-hour-owners-build.sha256"
OWNERS_LEAF="reports/paper-hour-owners.jsonl"
OWNERS_LIMIT=128<<10
OWNERS_COMPANION="4798aae6195cc6ff0074ecbecf9a65eafdbc48a19cba084e79ce0152e7dc3fb2"


def stage(evidence,pin,work,*,symbols=False,strategies=False,pnl=False,owners=False):
    if owners:
        raw=read_bounded(evidence/OWNERS_MANIFEST,4096)
        notifications=False
    elif pnl:
        raw=read_bounded(evidence/PNL_MANIFEST,4096)
        notifications=True
    elif strategies:
        raw,notifications=selected_strategies_build(evidence,pin)
    else:
        raw=read_bounded(evidence/(SYMBOL_MANIFEST if symbols else MANIFEST),4096)
        notifications=False
    trace=require_transcript(CHECKOUT,evidence,hour=True,symbols=symbols,strategies=strategies,notifications=notifications,pnl=pnl,owners=owners)
    if not hex_pin(pin) or sha256(raw)!=pin:
        raise ValueError("Expected the independent hour manifest pin from a completed offline build.")
    expected=[(group,name,n) for group,files in FILES.items() for name,n in files.items()]
    if owners: expected.extend([("reports","paper-hour-owners.jsonl",LIMIT+OWNERS_LIMIT),("","suites.log",512<<10)])
    if symbols: expected.extend([("reports","symbol-explorer.json",2048),("","suites.log",512<<10)])
    if strategies or pnl:
        expected.append(("reports","strategy-timeline.json",1<<17))
        if notifications:expected.append(("reports","strategy-notifications.json",2048))
        if pnl:expected.append(("reports","strategy-pnl.jsonl",PNL_LIMIT))
        expected.append(("","suites.log",512<<10))
    seen=set(); appdirs={}
    for row,(group,name,ceiling) in zip(raw.decode("ascii").splitlines(),expected,strict=True):
        digest,sep,relative=row.partition("  ")
        expected_leaf=f"{group}/{name}" if group else name
        if not sep or relative!=expected_leaf or not hex_pin(digest) or relative in seen:
            raise ValueError("Unexpected hour build roster.")
        data=read_bounded(evidence/relative,ceiling)
        if sha256(data)!=digest:
            raise ValueError("Staged app bytes do not match the hour build.")
        if relative in (SYMBOL_LEAF,STRATEGIES_LEAF,NOTIFICATIONS_LEAF,PNL_LEAF,OWNERS_LEAF,"suites.log"):
            referenced={SYMBOL_LEAF:SYMBOL_REPORT,STRATEGIES_LEAF:STRATEGIES_REPORT,NOTIFICATIONS_LEAF:NOTIFICATIONS_REPORT,PNL_LEAF:PNL_REPORT,
                        OWNERS_LEAF:HOUR_OWNERS_REPORT,"suites.log":trace}[relative]
            if digest!=referenced:
                raise ValueError("Expected the exact completed report and offline transcript.")
            seen.add(relative)
            continue
        app=work/("evidence" if group==NATIVE else "view")
        if group not in appdirs:
            app.mkdir();appdirs[group]=app
        (app/name).write_bytes(data);seen.add(relative)
    return appdirs[NATIVE]/"Egm.PaperOrderTelemetryEvidence.dll",appdirs[VIEW]/"Egm.Omarchy.Preview.dll",notifications


def launch(evidence,pin,gtk,*,symbols=False,strategies=False,pnl=False,owners=False):
    if gtk and owners:
        print("The Hour owner evidence path is headless only.",file=sys.stderr)
        return 2
    scrub=("DOTNET_","COREHOST_","CORECLR_","COMPLUS_","COR_")
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(scrub)}
    env.update(TZ="UTC",LC_ALL="C",DOTNET_EnableDiagnostics="0",DOTNET_CLI_TELEMETRY_OPTOUT="1")
    try:
        with cancellation() as check, tempfile.TemporaryDirectory(prefix="egm-hour-") as dir:
            work=Path(dir)
            native,preview,notifications=stage(evidence.resolve(strict=True),pin,work,symbols=symbols,strategies=strategies,pnl=pnl,owners=owners)
            def acquire(command,digest,limit,path):
                with owned_child(["dotnet",native,command],work,env,check,limit) as capture:
                    capture.wait_until(capture.done,time.monotonic()+15)
                    data=bytes(capture.output)
                    if capture.child.returncode!=0 or capture.errors or sha256(data)!=digest:
                        raise ValueError("The sealed native evidence did not match through physical EOF.")
                path.write_bytes(data)
                return path
            extra=[]
            saved=False
            if owners:
                bag=acquire("capture-synthetic-paper-hour-owners",HOUR_OWNERS_REPORT,LIMIT+OWNERS_LIMIT,work/"owned-hour.jsonl")
                hour,proof=bag.read_bytes().splitlines(keepends=True)
                if not (0<len(hour)<=LIMIT and 0<len(proof)<=OWNERS_LIMIT and
                        sha256(hour)==REPORT and sha256(proof)==OWNERS_COMPANION):
                    raise ValueError("Unmatched same-invocation Hour ownership evidence.")
                artifact=work/"sealed-hour.json";artifact.write_bytes(hour)
                owner_file=work/"hour-owners.json";owner_file.write_bytes(proof)
                extra.append(owner_file)
                mode="--native-paper-hour-owners-summary"
            elif pnl:
                capture=acquire("capture-synthetic-strategy-economics",PNL_REPORT,PNL_LIMIT,work/"sealed-pnl.jsonl")
                timeline,accounting=capture.read_bytes().splitlines(keepends=True)
                if sha256(timeline)!=STRATEGIES_REPORT or not accounting.endswith(b"\n"):
                    raise ValueError("Unmatched same-invocation Strategies P&L records.")
                artifact=work/"sealed-strategies.json";artifact.write_bytes(timeline)
                proof=work/"sealed-pnl.json";proof.write_bytes(accounting)
                extra.append(proof)
                mode="--gtk-strategies-timeline-with-economics" if gtk else "--native-strategies-economics"
            elif strategies:
                artifact=acquire("capture-synthetic-strategy-timeline",STRATEGIES_REPORT,1<<17,work/"sealed-strategies.json")
                if notifications:
                    mode="--gtk-strategies-timeline-with-notifications" if gtk else "--native-strategies-notifications-summary"
                else:
                    mode="--gtk-strategies-timeline" if gtk else "--native-strategies-timeline-plan"
                    if not gtk:extra.append("0")
            else:
                artifact=acquire("capture-synthetic-paper-hour",REPORT,LIMIT,work/"sealed-hour.json")
                mode="--gtk-paper-hour" if gtk else "--native-paper-hour-summary"
            if symbols and not (strategies or pnl or owners):
                mode="--gtk-paper-hour-explorer" if gtk else "--native-paper-hour-explorer-summary"
                extra.append(acquire("capture-synthetic-symbol-explorer",SYMBOL_TAPE,1<<20,work/"sealed-explorer.json"))
                if gtk:
                    keys,saved=favorites.capture()
                    preference=work/"favorite-prelude.json"
                    preference.write_bytes(favorites.payload(keys,saved))
                    extra.append(preference)
            with owned_child(["dotnet",preview,mode,artifact,*extra],work,env,check,8192) as view:
                view.wait_until(view.done,None if gtk else time.monotonic()+10)
                code=view.child.returncode
                if gtk and symbols and code==0:
                    if view.errors: raise ValueError("Unexpected output from the Explorer presenter.")
                    changes=favorites.receipt(bytes(view.output))
                    if not saved and changes: raise ValueError("Unexpected persistent Explorer edits.")
                    if saved and changes:
                        try: favorites.save(changes)
                        except (OSError,ValueError,TypeError):
                            print("Explorer closed; favorites could not be saved to your private app settings.",file=sys.stderr)
                    return 0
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
    profile=p.add_mutually_exclusive_group()
    profile.add_argument("--symbols",action="store_true",help="use separately pinned fictional stock and crypto charts")
    profile.add_argument("--strategies",action="store_true",help="use separately pinned short Strategies rehearsal")
    profile.add_argument("--strategies-pnl",action="store_true",help="use separately pinned synthetic Strategies profit and loss")
    profile.add_argument("--hour-owners-proof",action="store_true",help="validate separately pinned Hour strategy ownership; headless only")
    a=p.parse_args()
    return launch(a.evidence,a.hour_build_sha256,a.gtk,symbols=a.symbols,strategies=a.strategies,pnl=a.strategies_pnl,owners=a.hour_owners_proof)


if __name__=="__main__":
    sys.exit(main())
