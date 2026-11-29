#!/usr/bin/env python3
"""Validate the actual typed headless plan, native GTK widget calls and pinned static lifecycle."""
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

PREVIEW, REPORT, OUT = (Path(arg).resolve() for arg in sys.argv[1:4])
RAW = REPORT.read_bytes()
PIN = "b28aa86ce313e8ec109e66d1a46e6251b7d1d4ef7efa751674c6a61b10c5e881"
GOLDEN = "bd3651341506378a602ecc47027353be8e8e95e1c602f2bc1821a01d89a8ae3c"
REFUSED = b"The exact synthetic ordered-advisory case could not be verified or presented.\n"
NATIVE_SOURCE = Path(__file__).resolve().with_name("fake_ordered_advisory_gtk.c")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def call(mode, path=REPORT, case="equality", env=None):
    return subprocess.run(["dotnet", PREVIEW, mode, path, case], check=False, capture_output=True, timeout=8, env=env)


def good(r):
    assert r.returncode == 0 and not r.stderr and r.stdout, r
    return r.stdout


def bad(r):
    assert (r.returncode, r.stdout, r.stderr) == (1, b"", REFUSED), r


def fake_env(work, name, missing_bars=False):
    d = work/name
    d.mkdir(mode=0o700)
    so = d/"libgtk-3.so.0"
    cc = shutil.which("cc")
    assert cc is not None and sys.platform == "linux", "The native demo ABI check requires Linux and a local C compiler"
    extra = ["-DOMIT_PROGRESS_ABI"] if missing_bars else []
    built = subprocess.run([cc,"-std=c11","-Wall","-Wextra","-Werror","-shared","-fPIC",*extra,NATIVE_SOURCE,"-o",so],
                           check=False, capture_output=True, timeout=20)
    assert built.returncode == 0, built
    for name in ("libgdk-3.so.0","libgobject-2.0.so.0","libglib-2.0.so.0"):
        (d/name).symlink_to(so.name)
    env = dict(os.environ, LD_LIBRARY_PATH=str(d), WAYLAND_DISPLAY="offline-fixture", XDG_RUNTIME_DIR=str(d), LC_ALL="C")
    env.pop("WAYLAND_SOCKET", None)
    return env


def native_bars(text, expected):
    bar_ids = re.findall(r"(?m)^bar:(\d+)$", text)
    assert len(bar_ids) == len(expected) and len(set(bar_ids)) == len(expected), text
    for id, percent in zip(bar_ids, expected, strict=True):
        fraction = Decimal(percent[:-1])/100
        assert f"fraction:{id}:{fraction:.9f}\n" in text
        assert f"text:{id}:{percent}\n" in text
        assert f"show-text:{id}:1\n" in text
    if not expected:
        assert "fraction:" not in text and "show-text:" not in text and "label<Target first>" not in text


def native_pair(raw, advisory_bars, rules_bars, *, replacement=False):
    text = raw.decode()
    assert text.startswith("backend:wayland\ninit\nwindow:1\n"), text
    assert text.endswith("close-rules\nclose-last-advisory\nquit\npaired-main-return:0\n"), text
    assert text.count("present:1\n") == 1 and text.count("quit\n") == 1
    assert text.count("report-replaced\n") == int(replacement)
    assert not any(marker in text for marker in ("MISSING","DID NOT REOPEN","QUIT TOO SOON","REPLACEMENT FAILED",
                                                  "timer-install:","timer-remove:","UNEXPECTED","subscribe","Live"))
    assert text.count("menu:Advisory required\n") == text.count("menu:Rules only\n") == 3
    windows = re.split(r"(?m)^window:\d+\n", text)[1:]
    assert len(windows)==3, text
    for window,title,bars in zip(windows,["Advisory required","Rules only","Advisory required"],
                                  [advisory_bars,rules_bars,advisory_bars],strict=True):
        assert window.count(f"title:EGM | {title} | OFFLINE\n") == 1, window
        assert "RECORDED SYNTHETIC PAPER · NOT LIVE JEV" in window
        assert "NATIVE PAPER UNIT CAP · BINARY VERDICT" in window
        native_bars(window,bars)
    assert "present-existing-advisory\npresent:1\nclose-original-advisory\nreopen-advisory-from-rules\nwindow:" in text


def main(work):
    assert len(RAW)==95903 and sha(RAW)==PIN
    source=json.loads(RAW)
    projections={}
    broad=("--native-ordered-advisory-plan","--gtk-ordered-advisory")
    for row in source["cases"]:
        id=row["id"]
        out=good(call(broad[0],case=id))
        plan=json.loads(out)
        projections[id]=plan
        assert plan["kind"]=="omarchyOrderedAdvisoryComparisonPlan" and plan["reportSha256"]==PIN
        assert plan["caseId"]==id and plan["syntheticOnly"]
        assert all(plan[k] is False for k in ("controlsAvailable","modelCalled","realCalibrationChecked"))
        assert [w["role"] for w in plan["initialWindows"]]==["advisoryRequired","rulesOnly"]
        ctx=row["advisoryRequired"]["context"]
        assert plan["inputSha256"]==row["advisoryRequired"]["inputSha256"]==row["rulesOnly"]["inputSha256"]
        assert plan["candidateId"]==ctx["candidate"]["id"] and plan["candidateOrderId"]==ctx["candidate"]["orderId"]
        assert plan["requestedUnits"]==ctx["candidate"]["units"]
        q=plan["quote"]
        assert q["rawSha256"]==ctx["quote"]["rawSha256"] and q["line"]==ctx["quote"]["line"]
        assert q["receiptTick"]==ctx["quote"]["receiptTick"] and q["eventTick"]==ctx["quote"]["sourceTick"]
        assert q["sourceAgeAtApplicationTicks"]==ctx["applicationTick"]-ctx["quote"]["sourceTick"]
        for index, key in enumerate(("advisoryRequired","rulesOnly")):
            old, arm = row[key], plan[key]
            assert arm["nativeCap"]["percent"]==old["nativeCapPercent"]
            assert arm["candidateCalledNative"]==(old["candidate"] is not None)
            assert not arm["candidateFilled"]
            assert arm["beforeCandidate"]["heldUnits"]==old["beforeCandidate"]["held"]
            state=old["candidate"]["after"] if old["candidate"] else old["beforeCandidate"]
            assert arm["afterCandidate"]["heldUnits"]==state["held"]
            assert arm["afterCandidate"]["reservedBuyUnits"]==state["reservedBuy"]
            assert (arm["afterCandidate"]["workingId"],arm["afterCandidate"]["workingLeaves"])==(
                (state["workingOrder"]["orderId"],state["workingOrder"]["outstanding"]) if state["workingOrder"] else (None,None))
            assert arm["terminal"]["heldUnits"]==old["terminal"]["held"]
            window=plan["initialWindows"][index]
            assert window["recordedNativeRule"]==arm["nativeCap"] and "NOT LIVE JEV" in window["body"]
            if arm["forecast"] is not None:
                assert key=="advisoryRequired" and old["applicationDataVeto"] is None
                assert old["compatibleAtApplication"] is True and old["receipt"]["evidencePpm"]
                assert [d["probabilityPpm"] for d in arm["forecast"]["rows"]]==list(old["receipt"]["evidencePpm"].values())
                assert window["recordedForecast"]==arm["forecast"]
            else:
                assert "recordedForecast" not in window
                text=json.dumps(arm)
                assert all(needle not in text for needle in ('"evidencePpm"', '"targetFirst"', '"probabilityPpm"'))
    equal=projections["equality"]
    assert equal["advisoryRequired"]["utility"]["value"]=="1"
    assert equal["advisoryRequired"]["native"]["status"]=="workingPaperBuy"
    assert equal["advisoryRequired"]["afterCandidate"]["heldUnits"]==0
    assert equal["advisoryRequired"]["afterCandidate"]["reservedBuyUnits"]==4
    assert equal["advisoryRequired"]["nativeCap"]["percent"]==100
    assert projections["late-exact"]["advisoryRequired"]["receipt"]["status"]=="abstained"
    assert projections["late-exact"]["advisoryRequired"]["nativeCap"]["percent"] is None
    assert projections["late-exact"]["rulesOnly"]["afterCandidate"]["reservedBuyUnits"]==4
    assert projections["low"]["advisoryRequired"]["utility"]["value"]=="0.75"
    assert projections["below-ppm"]["advisoryRequired"]["utility"]["value"]=="0.999993"
    assert projections["too-large"]["advisoryRequired"]["native"]["status"]=="rejected"
    assert projections["too-large"]["advisoryRequired"]["nativeCap"]["percent"]==0
    assert projections["working"]["advisoryRequired"]["native"]["status"]=="rejected"
    assert projections["working"]["advisoryRequired"]["afterCandidate"]["workingId"]=="B"
    assert projections["working"]["advisoryRequired"]["afterCandidate"]["reservedBuyUnits"]==2
    assert projections["working"]["advisoryRequired"]["nativeCap"]["percent"] is None
    for key in ("age-over","drift-cancel","drift-rejected","application-profile-expired"):
        arm=projections[key]["advisoryRequired"]
        assert arm["receipt"]["status"]=="validReceiptNotUsableAtApplication"
        assert arm["application"]["status"]=="blocked"
        assert arm["forecast"] is None and arm["utility"] is None and not arm["candidateCalledNative"]
    assert projections["age-over"]["quote"]["sourceAgeAtApplicationTicks"]==2_500_001
    assert projections["age-over"]["rulesOnly"]["application"]["status"]=="blocked"
    assert projections["application-profile-expired"]["rulesOnly"]["afterCandidate"]["reservedBuyUnits"]==4
    for key in ("advisoryRequired","rulesOnly"):
        arm=projections["exit-no-forecast"][key]
        assert arm["afterCandidate"]["heldUnits"]==2 and arm["terminal"]["heldUnits"]==0
        assert [(step["type"],step["actionId"],step["fillSide"],step["filledUnits"],step["fillPrice"])
                for step in arm["laterManagement"]]==[
                    ("submit","reduce-sell",None,None,None),
                    ("fill","reduce-fill","sell",2,106)]
    assert projections["halted"]["advisoryRequired"]["receipt"]["status"]=="notEvaluated"
    assert all(p["rulesOnly"]["receipt"]["status"]=="bypassed" for p in projections.values())
    eq_raw=good(call(broad[0]))
    assert sha(eq_raw)==GOLDEN
    assert eq_raw==good(call(broad[0],env=os.environ|{"TZ":"America/New_York"}))

    env=fake_env(work,"paired abi")
    other_abi=fake_env(work,"missing progress abi",True)
    expected={
        "late-exact":([],["100%"]),
        "low":(["50%","25%","25%"],["100%"]),
        "below-ppm":(["44.9999%","5%","50.0001%"],["100%"]),
        "equality":(["45%","5%","50%","100%"],["100%"]),
        "too-large":(["60%","20%","20%","0%"],["0%"]),
        "working":(["60%","20%","20%"],[]),
        "age-over":([],[]),
        "drift-cancel":([],[]),
        "application-profile-expired":([],["100%"]),
        "exit-no-forecast":([],["0%"]),
        "halted":([],[]),
    }
    for id, pair in expected.items():
        native_pair(good(call(broad[1],case=id,env=env)),*pair)
    missing=call(broad[1],case="equality",env=other_abi)
    assert (missing.returncode,missing.stdout)==(3,b"") and b"no display initialized" in missing.stderr
    native_pair(good(call(broad[1],case="halted",env=other_abi)),[],[])
    nogtk=dict(os.environ)
    nogtk.pop("WAYLAND_DISPLAY",None)
    no_display=call(broad[1],env=nogtk)
    assert (no_display.returncode,no_display.stdout)==(3,b"") and b"no GTK initialization" in no_display.stderr

    moved=work/"report for reopen"
    moved.write_bytes(RAW)
    replacement=work/"separately supplied replacement"
    replacement.write_bytes(b"must not reread the path")
    moved_env=dict(env, EGM_ORDERED_REPLACE_DESTINATION=str(moved),EGM_ORDERED_REPLACE_SOURCE=str(replacement))
    trace=good(call(broad[1],moved,case="equality",env=moved_env))
    native_pair(trace,*expected["equality"],replacement=True)
    assert moved.read_bytes()==b"must not reread the path" and not replacement.exists()

    same_size=work/"same-size alteration outside selection"
    i=RAW.rindex(b"nativeQuoteNotReadyAtRequest")
    payload=RAW[:i]+b"x"+RAW[i+1:]
    assert len(payload)==len(RAW)
    same_size.write_bytes(payload)
    oversize=work/"overflow"
    oversize.write_bytes(RAW+b"x")
    trunc=work/"truncation"
    trunc.write_bytes(RAW[:-1])
    fifo=work/"cannot read a fifo"
    os.mkfifo(fifo)
    link=work/"cannot follow a final link"
    link.symlink_to(REPORT)
    for p in (same_size,oversize,trunc,fifo,link,moved):
        for mode in broad:
            bad(call(mode,p,env=env))
    bad(call(broad[1],case="Equality",env=env))
    bad(call(broad[1],case="no-such-exact-case",env=env))
    historical=REPORT.parent/"synthetic-same-run-paper.json"
    bad(call(broad[1],historical,env=env))
    old=subprocess.run(["dotnet",PREVIEW,"--native-same-run-paper-plan",historical,"within-cap"],
                       check=False,capture_output=True,timeout=8)
    old_detail=json.loads(good(old))["initialWindows"][0]
    assert old_detail["recordedForecast"]["abstainReason"]=="lateReceipt" and old_detail["recordedNativeRule"]["percent"]==100
    for mode in broad:
        for args in ([],[REPORT],[REPORT,"equality","unexpected"]):
            r=subprocess.run(["dotnet",PREVIEW,mode,*args], check=False,capture_output=True,timeout=8,env=env)
            assert r.returncode==2 and not r.stdout and r.stderr.startswith(b"Usage:")

    OUT.write_bytes(eq_raw)
    print("PASS: trusted paired static advisory projection, real 0/100 native bars vs no widget, no stale vectors, immutable menu/reopen")


with tempfile.TemporaryDirectory(prefix="ordered-advisory-native-view-") as temp:
    main(Path(temp))
