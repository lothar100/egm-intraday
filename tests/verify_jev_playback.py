"""Verify the exact managed plan used by the opt-in synthetic Jev GTK role."""
from ctypes import CDLL
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_native_projection import PLAN_SHA, check

SYMBOLS = (
    "gtk_progress_bar_new", "gtk_progress_bar_set_fraction", "gtk_progress_bar_set_text",
    "gtk_progress_bar_set_show_text", "gtk_widget_show", "gtk_widget_hide", "gtk_widget_set_no_show_all",
)

def verify(preview,trace,work):
    env=dict(os.environ,TZ="UTC",LC_ALL="C", XDG_RUNTIME_DIR=str(work))
    for key in ("DISPLAY","WAYLAND_DISPLAY","WAYLAND_SOCKET"):env.pop(key,None)
    def run(*args,environ=env):
        return subprocess.run(["dotnet",preview,*args],env=environ,capture_output=True,timeout=10)
    def good(*args,environ=env):
        out=run(*args,environ=environ)
        check(out.returncode==0 and not out.stderr and out.stdout.count(b"\n")==1,out)
        return json.loads(out.stdout),out.stdout
    native,old=good("--native-plan",trace)
    check(sha256(old).hexdigest()==PLAN_SHA,"Ordinary four-window plan changed")
    legacy=good("--gtk-probe")[0]
    symbols=good("--gtk-jev-probe")[0]
    check(legacy["kind"]=="gtk3SymbolProbe" and symbols["kind"]=="gtk3SyntheticJevSymbolProbe" and
          not legacy["displayInitialized"] and not symbols["displayInitialized"] and
          legacy["libraries"][1:]==symbols["libraries"][1:],symbols)
    gtk=symbols["libraries"][0]
    missing=set(gtk["missingExports"])
    old_missing=set(legacy["libraries"][0]["missingExports"])
    check(symbols["exportsAvailable"]==all(c["loadable"] and not c["missingExports"] for c in symbols["libraries"]) and
          not (old_missing&set(SYMBOLS)) and old_missing<=missing and missing-old_missing<=set(SYMBOLS),symbols)
    try:library=CDLL("libgtk-3.so.0")
    except OSError:
        check(not gtk["loadable"] and set(SYMBOLS)<=missing,"Probe skipped new ABI checks")
    else:
        absent={name for name in SYMBOLS if not hasattr(library,name)}
        check(gtk["loadable"] and (missing&set(SYMBOLS))==absent,"Required native symbols were not checked")

    plan,evidence=good("--native-jev-playback-plan",trace)
    check(plan["kind"]=="omarchySyntheticJevPlaybackPlan" and plan["tickMs"]==800 and
          good("--native-jev-playback-plan",trace,environ=dict(env,TZ="America/New_York"))[1]==evidence,
          "Playback plan changed with timezone")
    updates=plan["updates"]
    wanted_times=[0,799,800,700,5000,5000,5799,5800,6600,7400,8199,8200,10000]
    wanted_seq=[None,None,1,1,2,2,2,3,4,5,5,5,5]
    wanted_status=["waitingForFixture"]*2+["playingFixture"]*9+["historical"]*2
    check([step["elapsedMs"] for step in updates]==wanted_times,"Unexpected shared Step timing probe")
    check([step["reopenedJev"]["jev"]["sequence"] for step in updates]==wanted_seq,"Playback rewound, skipped or caught up")
    check([step["reopenedJev"]["jev"]["status"] for step in updates]==wanted_status,"Last state did not get one whole tick")
    check(plan["initialWindows"]==updates[0]["windows"],"Opening playback must initially have no visible scores")

    for update in updates:
        all_windows=update["windows"]
        jev=all_windows[-1]
        data=jev["jev"]
        check(len(all_windows)==5 and all_windows[:4]==native["initialWindows"] and
              [role["role"] for role in all_windows]==["explorer","paper","detail","liveDisabled","jev"] and
              len({role["title"] for role in all_windows})==5 and update["reopenedJev"]==jev and
              jev["menuLabel"]=="Jev (synthetic)" and jev["width"]>0 and jev["height"]>0,
              "New window replaced a paper role or reopen did not get latest plan")
        check("Synthetic Jev playback" in jev["body"] and "Option weights are not probabilities" in jev["body"] and
              "Nothing executed" in jev["body"] and "do not change paper-engine rules" in jev["body"],"Ambiguous evidence or authority")
        check([row["id"] for row in data["optionWeights"]]==["wait","proposeExit","observe"] and
              [row["id"] for row in data["demoHardRules"]]==["quoteEligibility","sizeCap"],"Rows cannot remain stable")
        if data["sequence"] is not None:
            check(data["recordedAtUtc"]==f"2026-01-05T14:30:0{data['sequence']}.0000000Z" and
                  data["recordedAtUtc"] in jev["body"] and
                  sum(row["percent"] for row in data["optionWeights"])==100,"Missing event context or malformed weights")
        else:
            check(data["recordedAtUtc"] is None and not any(row["percent"] is not None for row in data["optionWeights"]) and
                  "No decision or rule verdict" in jev["body"] and "%" not in jev["body"],"No data invented weights")
        history=data["status"]=="historical"
        check(data["optionHeading"]=="SYNTHETIC OPTION WEIGHTS"+(" (LAST RECORDED)" if history else "") and
              data["ruleHeading"]=="DEMO HARD RULES"+(" (LAST RECORDED)" if history else " (BINARY)"),
              "Option and demo rule groups were conflated")
        for row in data["optionWeights"]+data["demoHardRules"]:
            pct=row["percent"]
            check(row["barVisible"]==(pct is not None) and row["barFraction"]==(None if pct is None else pct/100) and
                  row["barText"]==("" if pct is None else f"{pct}%") and
                  row["text"]==f"{row['label']}: {row['result']}"+(f". {row['reason']}" if row["reason"] else ""),
                  "Native bar visibility, numeric fraction or row label diverged from shared model")
        for row in data["demoHardRules"]:
            check(row["reason"] and {"Pass":100,"Block":0,"Not evaluated":None}[row["result"]]==row["percent"],
                  "Demo binary rules changed into option weights")

    def check_decision(idx,expected):
        w=updates[idx]["reopenedJev"]
        d=w["jev"]
        actual=([row["percent"] for row in d["optionWeights"]],d["topProposalId"],
                [row["percent"] for row in d["demoHardRules"]],d["overallDemoResult"])
        check(actual==expected,(actual,expected))
        return w,d
    check_decision(0,([None,None,None],None,[None,None],"Not evaluated"))
    check_decision(2,([35,50,15],"proposeExit",[100,100],"Passed demo checks"))
    mixed,d=check_decision(4,([20,70,10],"proposeExit",[0,100],"Blocked"))
    check("Top proposal: Propose exit" in mixed["body"] and "Overall demo result: Blocked" in mixed["body"] and
          "after the demo deadline" in d["demoHardRules"][0]["reason"],"Highest weight was substituted or override implied")
    _,d=check_decision(7,([15,20,65],"observe",[100,0],"Blocked"))
    check("inclusive demo deadline" in d["demoHardRules"][0]["reason"] and
          "Recorded example size 3, demo cap 2" in d["demoHardRules"][1]["reason"],"Rule result or reason was not independent")
    tied,_=check_decision(8,([45,45,10],None,[None,None],"Not evaluated"))
    check("tied weights; no fallback" in tied["body"],"Tie implicitly selects a fallback")
    check_decision(9,([70,10,20],"wait",[100,100],"Passed demo checks"))
    historic,_=check_decision(11,([70,10,20],"wait",[100,100],"Passed demo checks"))
    check("no current rule verdict" in historic["body"] and "Recorded demo result:" in historic["body"] and
          "Overall demo result:" not in historic["body"],"EOF misrepresented the recorded rule verdict as current")
    for variant in (env,dict(env,DISPLAY="unused.invalid:0"),dict(env,WAYLAND_DISPLAY="../wayland"),
                    dict(env,WAYLAND_DISPLAY="wayland-test",WAYLAND_SOCKET="42")):
        denied=run("--gtk",trace,"--synthetic-jev",environ=variant)
        check(denied.returncode==3 and not denied.stdout and b"no GTK initialization" in denied.stderr,denied)
    malformed=work/"invalid.json";malformed.write_bytes(b"{")
    fail=run("--native-jev-playback-plan",malformed)
    check(fail.returncode==1 and not fail.stdout,"Invalid paper inputs silently showed synthetic state")
    return evidence

if __name__=="__main__":
    preview,trace=map(lambda p:Path(p).resolve(strict=True),sys.argv[1:3])
    with TemporaryDirectory() as temp: evidence=verify(preview,trace,Path(temp))
    if len(sys.argv)>3:
        with Path(sys.argv[3]).open("xb") as output:output.write(evidence)
    print("PASS: synthetic Jev changing weights, separate binary demo rules, no-data/tie/historical/native symbol guards; SHA-256",sha256(evidence).hexdigest())
