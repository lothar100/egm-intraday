"""Opt-in exercise of the shipping historical exceptions workbench."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT/"ops/paper_exception_review.py"
FIX = ROOT/"fixtures"
GATE = "d816a63842cad8ba454d30bc51d8d7ac0e88331cc3859d3ceb8a0a2dac9acd3a"
QUOTE = "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c"
ISSUE = b"Paper exception evidence unavailable. No historical view was produced.\n"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(obj):
    return json.dumps(obj,separators=(",",":")).encode("ascii")+b"\n"


def inventory(path):
    return {p.relative_to(path): (p.lstat().st_mode,p.lstat().st_mtime_ns,
                                  sha(p.read_bytes()) if p.is_file() else None) for p in path.rglob("*")}


def comparison_checks(invoke, raw_gate, scenario):
    arms = json.loads(raw_gate, parse_float=str)["arms"]
    legacy = hashlib.sha256()
    comparisons = hashlib.sha256()
    selectors = [[]] + [["--action", row["id"]] for row in scenario] + [["--line", str(n)] for n in range(1, 24)]
    for arm in arms:
        name = arm["name"]
        for selector in selectors:
            for form in ([], ["--json"]):
                legacy.update(hashlib.sha256(invoke(name, *selector, *form)).digest())
        if name == "match-early":
            continue
        text = invoke(name, "--compare-match-early")
        raw = invoke(name, "--compare-match-early", "--json")
        for data in (text, raw):
            comparisons.update(hashlib.sha256(data).digest())
        view = json.loads(raw)
        assert view["historicalOnly"] and view["readOnly"] and not view["orderRunIdentityVerified"]
        assert (view["gateReportSha256"], view["quoteReceiptSha256"]) == (GATE, QUOTE)
        assert view["binding"] == "sameDeclaredQuoteTapeAndMarketScopeOnly"
        slots = view["slots"]
        assert [s["id"] for s in slots if s["dispositionDiffers"]] == ["C4", "C7", "A7"]
        assert not any(s["fillDiffers"] for s in slots)
        for role, captured in (("selected", arm), ("reference", arms[0])):
            ctx = view[role]
            assert ctx["name"] == captured["name"] and ctx["observations"] == captured["comparisons"]
            early, late = ctx["observations"]
            assert (early["lastPhysicalQuoteLine"], early["placement"]) == (3, "afterActionsBeforeNextPhysicalQuote")
            assert (late["lastPhysicalQuoteLine"], late["placement"]) == (13, "beforeActionsAtQuote")
            mode = "open" if role == "reference" else "paused"
            assert late["comparison"] == "matched" and late["nativeAfter"]["entryControl"] == mode
            assert ctx["terminalNative"] == dict(captured["terminal"], reservedBuyUnits=0)
            assert ctx["nativeApplyRows"] == (11 if role == "reference" else 8) and ctx["recordedFillRows"] == 3
            for i, (s, planned, actual) in enumerate(zip(slots, scenario, captured["actions"], strict=True), 1):
                assert (s["sealedOrdinal"], s["id"], s["orderId"], s["type"], s["physicalLine"]) == (
                    i, planned["id"], planned["orderId"], planned["type"], planned["line"])
                assert (s["plannedUnits"], s["plannedSide"]) == (planned.get("units"), planned.get("side"))
                assert s[role] == {k: actual[k] for k in ("disposition", "reason", "nativeOrdinal", "unitCap", "fill")}
            assert [s["id"] for s in slots if s[role]["fill"] is not None] == ["F1", "F2", "F4"]
        assert b"Dispatch or fill differed at 3 of 11 sealed slots: C4, C7, A7." in text
        assert b"C4 / Z submit (planned buy 1) | not dispatched (fixtureEntryFrozen), no native Apply, no fill | accepted, Apply 7, no fill" in text
        assert b"C5 / S submit (planned sell 3) | accepted, Apply 7, no fill | accepted, Apply 10, no fill" in text
        assert b"F4 / S fill | accepted, Apply 8, sell fill 3 at 100.09 | accepted, Apply 11, sell fill 3 at 100.09" in text
    # Each digest covers the ordered binary SHA-256 values of whole CLI outputs, including the final LF.
    # Legacy reference: published c26d7d420d8e62a3acf46138b4e6741b9ed880a5, every arm, selector and format.
    assert legacy.hexdigest() == "7079da9a144aa2531f0108f99cbdc5a473991324dd78e58ff3b282a5cabb21ea"
    assert comparisons.hexdigest() == "088bc919a8d66f1631fb64bc3e3ff3337e936faf7eec57bd0660e05fe36df3c0"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate",type=Path)
    parser.add_argument("quote",type=Path)
    parser.add_argument("proof",type=Path)
    args = parser.parse_args()
    gate,quote = args.gate.resolve(strict=True),args.quote.resolve(strict=True)
    out = args.proof.resolve()
    os.umask(0o077)
    assert not out.is_relative_to(ROOT)
    out.mkdir(mode=0o700)
    raw_g,raw_q = gate.read_bytes(),quote.read_bytes()
    assert sha(raw_g)==GATE and sha(raw_q)==QUOTE
    goals = [("match-early",None),("other-id-early","workingOrderSet"),("other-side-early","workingOrderSet"),
             ("other-leaves-early","workingOrderSet"),("other-held-early","heldUnits"),("unknown-early",None)]
    env = dict(PATH=str(out/"empty-PATH"),HOME=str(out),LANG="C",LC_ALL="C")
    def invoke(arm="unknown-early",*selector,gfile=gate,qfile=quote,gpin=GATE,qpin=QUOTE,code=0,entry=CLI,
               flags=("-E",),invalid=False):
        result = subprocess.run([sys.executable,*flags,str(entry),"--gate",str(gfile),"--gate-sha256",gpin,
                      "--quotes",str(qfile),"--quote-sha256",qpin,"--arm",arm,*selector],
                      cwd=out,env=env,capture_output=True,stdin=subprocess.DEVNULL,timeout=4)
        assert result.returncode==code,(result.returncode,result.stdout[:500],result.stderr[:500])
        if code:
            assert not result.stdout and result.stderr==(b"Invalid paper exception review arguments. Use --help.\n" if invalid else ISSUE)
            return b""
        assert not result.stderr and result.stdout
        return result.stdout

    # Independently checked against raw tape, input scenario and account fixture,
    # not against the new parser's constants or by re-rendering its model.
    tape = [json.loads(row) for row in (FIX/"synthetic-quotes.jsonl").read_bytes().splitlines()]
    scenario = json.loads((FIX/"synthetic-account-entry-gate-scenario-v1.json").read_bytes())["actions"]
    observed = json.loads((FIX/"synthetic-account-entry-gate-observations-v1.json").read_bytes())
    assert observed["clockOriginUtc"]=="2026-01-05T14:30:00Z"
    scope_cases = {x["id"]:x for x in observed["observations"]["cases"]}
    assert scope_cases["other-id-early"]["baseline"]["state"]["workingOrders"][0]["id"]=="OTHER"
    for arm,difference in goals:
        normal=arm=="match-early"
        unknown=arm=="unknown-early"
        model=json.loads(invoke(arm,"--json"))
        assert model["historicalOnly"] and model["readOnly"] and not model["orderRunIdentityVerified"]
        rows={r["quote"]["line"]:r for r in model["rows"]}
        events=[e for r in model["rows"] for e in r["events"]]
        pairs=[event for event in events if event["category"]=="accountComparison"]
        early,late=pairs
        assert early["physicalLine"]==3 and early["phase"]=="afterActions" and early["followsActionId"]=="F1"
        assert late["physicalLine"]==13 and late["phase"]=="beforeActions" and late["precedesActionId"]=="C4"
        assert rows[3]["events"][-1] is early and rows[13]["events"][0] is late
        assert early["evidence"]["differences"]==([difference] if difference else [])
        if unknown:
            assert early["evidence"]["streamHighWater"]==12 and early["evidence"]["accountCurrent"] is None
            assert early["nativeBefore"]["heldUnits"]==2 and early["nativeBefore"]["reservedBuyUnits"]==2
        else:
            baseline=scope_cases[arm]["baseline"]
            assert early["evidence"]["accountCurrent"]["workingOrders"]==baseline["state"]["workingOrders"]
            assert early["evidence"]["accountCurrent"]["heldUnits"]==baseline["state"]["heldUnits"]
        assert late["evidence"]["comparison"]=="matched"
        assert late["nativeAfter"]["entryControl"]==("open" if normal else "paused")
        assert model["lastAccountComparison"]["observed"]["heldUnits"]==3
        assert model["lastAccountComparison"]["observed"]["workingOrders"]==[]
        assert model["historicalNativeTerminal"]["heldUnits"]==0 and model["noLaterAccountComparisonInReport"]
        actions={e["actionId"]:e for e in events if e["category"]=="sealedAction"}
        c4=actions["C4"]; c5=actions["C5"]
        assert c4["sealedOrdinal"]==7 and c5["sealedOrdinal"]==10
        assert c4["nativeApplyOrdinal"]==(7 if normal else None)
        assert c5["nativeApplyOrdinal"]==(10 if normal else 7)
        assert c4["simulatedFill"] is None and c4["fixturePlannedUnits"]==scenario[6]["units"]==1
        assert c4["disposition"]==("accepted" if normal else "notDispatched")
        if not normal:
            assert c4["unitCap"] is None and c4["sameSealedSlotInMatchEarly"]["sealedOrdinal"]==7
        assert model["nativeApplyRows"]==(11 if normal else 8) and model["nativeFillRows"]==3
        assert actions["C2"]["nativeAfter"]["reservedBuyUnits"]==2
        assert actions["F2"]["nativeAfter"]["reservedBuyUnits"]==1
        assert actions["A1"]["nativeAfter"]["reservedBuyUnits"]==0
        for action_id,line,side,cents in (("F1",3,"ask","100.03"),("F2",7,"ask","100.05"),("F4",23,"bid","100.09")):
            fill=actions[action_id]["simulatedFill"]
            price=rows[line]["quote"][side]
            assert fill["price"]==price==cents and str(tape[line-1][side])==cents
        for line in (4,8,14,15):
            assert rows[line]["chart"]=="notDrawn" and rows[line]["quote"]["ask"] is None
            assert all(event["simulatedFill"] is None for event in rows[line]["events"])
        text=invoke(arm,"--action","C4")
        assert b"drawable Bid 100.07 / Ask 100.09" in text and b"held 3" in text
        if not normal:
            assert b"not dispatched" in text and b"planned by the sealed fixture, not submitted" in text
            assert b"Later match did not clear" in text
        else:
            assert b"submit accepted" in text and b"not a fill" in text
        if unknown:
            assert b"reason for absence is not recorded" in text and b"high-water 12" in text
        late_positions = invoke(arm,"--line","19")
        assert b"drawable Bid 100.1 / Ask 100.12" in late_positions and b"No captured action or account comparison" in late_positions
    comparison_checks(invoke,raw_g,scenario)
    print("PASS five paired arms, 55 sealed slot comparisons, ten complete new outputs and 420 parent outputs",flush=True)
    (out/"C4-example.txt").write_bytes(invoke("unknown-early","--action","C4"))
    (out/"line-4-example.txt").write_bytes(invoke("other-id-early","--line","4"))
    print("PASS six actual captured arms, exact account/quote/action placements, expected operator drill-down and no fabricated prices or final account",flush=True)

    isolated=out/"fresh helper"
    isolated.mkdir(mode=0o700)
    entry=isolated/CLI.name
    shutil.copyfile(CLI,entry)
    sources=inventory(isolated)
    gate_before,quote_before=os.stat(gate),os.stat(quote)
    invoke("other-id-early","--line","13",entry=entry,flags=())
    assert inventory(isolated)==sources
    assert gate.read_bytes()==raw_g and quote.read_bytes()==raw_q
    assert gate.stat().st_mtime_ns==gate_before.st_mtime_ns and quote.stat().st_mtime_ns==quote_before.st_mtime_ns
    spy=out/"read-only-spy.py"
    spy.write_text(f'''import importlib.util, os, socket, subprocess, sys
spec=importlib.util.spec_from_file_location("review", {str(entry)!r})
mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
count=[]
allowed = {set((gate.name,quote.name))!r}
true_open=os.open
def open_guard(path, flags,*a,**kw):
    assert flags & (os.O_WRONLY|os.O_RDWR|os.O_TRUNC|os.O_CREAT)==0
    if flags & os.O_DIRECTORY:
        return true_open(path,flags,*a,**kw)
    assert path in allowed
    count.append(path)
    return true_open(path,flags,*a,**kw)
def nope(*a,**k):
    raise AssertionError("Forbidden subprocess, network, tty or file output")
os.open=open_guard
os.isatty=os.get_terminal_size=os.fork=os.system=subprocess.Popen=socket.socket=nope
def audit(event,args):
    if event in ("open","os.mkdir","os.rename","os.remove","subprocess.Popen","socket.__new__"):
        if event=="open" and isinstance(args[0],int) and args[1]=="r":
            return
        if event=="open" and args[1] is None:
            return
        nope()
sys.addaudithook(audit)
assert mod.main()==0 and sorted(count)==sorted(allowed)
''')
    invoke("other-held-early","--line","3",entry=spy,flags=("-EB",))
    invoke("unknown-early","--compare-match-early",entry=spy,flags=("-EB",))
    assert inventory(isolated)==sources
    print("PASS direct unflagged fresh-tree inventory and two explicit capture guard, empty PATH, no child/TTY/network",flush=True)

    def damaged(name, change=None, change_quote=None, gbytes=None, qbytes=None):
        broken=out/name
        broken.mkdir(mode=0o700)
        g=broken/"gate"; q=broken/"quote"
        if change:
            doc=json.loads(raw_g); change(doc); gbytes=wire(doc)
        if change_quote:
            doc=json.loads(raw_q); change_quote(doc); qbytes=wire(doc)
        g.write_bytes(raw_g if gbytes is None else gbytes)
        q.write_bytes(raw_q if qbytes is None else qbytes)
        invoke("match-early","--action","C4",gfile=g,qfile=q,gpin=sha(g.read_bytes()),qpin=sha(q.read_bytes()),code=2)

        invoke("other-side-early","--compare-match-early","--json",gfile=g,qfile=q,
               gpin=sha(g.read_bytes()),qpin=sha(q.read_bytes()),code=2)

    for n in range(23):
        damaged(f"quote-line-{n+1}", change_quote=lambda q: q["rows"][n].update(sequence=999))
    for extra in (("--action","C4"), ("--line","13"), ("--compare-match-early",)):
        invoke("unknown-early","--compare-match-early",*extra,code=2,invalid=True)
    invoke("match-early","--compare-match-early",code=2,invalid=True)
    invoke("unknown-early","--compare-match-early",gpin="0"*64,code=2)
    invoke("unknown-early","--compare-match-early",qpin="0"*64,code=2)

    def moved_fill(g):
        for arm in g["arms"]:
            arm["actions"][2]["fill"]["price"]=100.0300001
    damaged("coherent-quote-and-fills",moved_fill,lambda q:q["rows"][2].update(ask=100.0300001))
    damaged("consistent-absent-price",change_quote=lambda q:q["rows"][3].update(bid=100.02))
    damaged("receipt-time-same-base",change_quote=lambda q:q["rows"][18].update(sequence=16))
    damaged("row-swap",change_quote=lambda q:q["rows"].__setitem__(slice(17,19),[q["rows"][18],q["rows"][17]]))
    damaged("wrong-receipt",change_quote=lambda q:q["rows"][22].update(receivedAtUtc="2026-01-05T14:30:01.8+00:00"))
    damaged("role-scope",lambda g:g.update(observationEpoch="other"))
    damaged("same-tape-other-scenario",lambda g:g.update(scenarioSha256="0"*64))
    damaged("arm-swap",lambda g:g["arms"].__setitem__(slice(1,3),[g["arms"][2],g["arms"][1]]))
    def swapped_content(g):
        one,two = g["arms"][1],g["arms"][2]
        one["name"],two["name"] = two["name"],one["name"]
        one["comparisons"][0]["case"] = one["name"]
        two["comparisons"][0]["case"] = two["name"]
        g["arms"][1],g["arms"][2] = two,one
    damaged("arm-content-swapped-and-relabeled",swapped_content)
    damaged("duplicate-arm",lambda g:g["arms"].__setitem__(2,g["arms"][1]))
    damaged("missing-arm",lambda g:g["arms"].pop())
    damaged("unknown-becomes-zero",lambda g:g["arms"][5]["comparisons"][0].update(accountCurrent=dict(
            cursor=12,sourceTick=3001,originalReceivedTick=3005,heldUnits=0,workingOrders=[])))
    damaged("fake-native-cap",lambda g:g["arms"][1]["actions"][6].update(nativeOrdinal=7,unitCap=g["arms"][0]["actions"][6]["unitCap"]))
    damaged("late-ordering",lambda g:g["arms"][1]["comparisons"][1].update(placement="afterActionsBeforeNextPhysicalQuote"))
    damaged("native-integer-alias",lambda g:g["arms"][1]["actions"][0].update(nativeOrdinal=True))
    damaged("cap-bool-alias",lambda g:g["arms"][1]["actions"][0]["unitCap"].update(passed=0))
    damaged("comparison-mismatch",lambda g:g["arms"][1]["comparisons"][0].update(comparison="matched"))
    damaged("pause-cancels",lambda g:g["arms"][1]["comparisons"][0]["nativeAfter"]["workingOrder"].update(cancelPending=True))
    damaged("later-auto-open",lambda g:g["arms"][1]["comparisons"][1]["nativeAfter"].update(entryControl="open"))
    damaged("non-selected-corrupt-terminal",lambda g:g["arms"][5]["terminal"].update(heldUnits=3))
    damaged("invented-final-account",lambda g:g["arms"][5]["comparisons"].append(g["arms"][5]["comparisons"][1]))
    damaged("decimal-exponent",qbytes=raw_q.replace(b'100.03',b'1.0003e2'))
    damaged("decimal-as-string",qbytes=raw_q.replace(b'100.03',b'"100.03"'))
    damaged("duplicate-json",gbytes=raw_g.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1'))
    damaged("partial",gbytes=raw_g[:-8]+b"\n")
    damaged("trailing",qbytes=raw_q+b"{}\n")
    damaged("too-deep",gbytes=b"["*20+b"0"+b"]"*20+b"\n")
    damaged("string-bound",qbytes=raw_q.replace(b'"synthetic"',b'"'+b"x"*300+b'"'))
    damaged("oversized",gbytes=b"x"*((128<<10)+1))
    invoke(gpin="0"*64,code=2)
    issue=out/"symlink"
    issue.symlink_to(gate)
    invoke(gfile=issue,code=2)
    issue=out/"fifo"
    os.mkfifo(issue,0o600)
    invoke(gfile=issue,code=2)
    alias=out/"ancestor-link"
    alias.symlink_to(gate.parent,target_is_directory=True)
    invoke(gfile=alias/gate.name,code=2)
    invoke(gfile=Path("//"+str(gate).lstrip("/")),code=2)
    invoke("\x1b[31mDO_NOT_ECHO",code=2,invalid=True)
    print("PASS independently re-pinned/coherent wrong evidence, complete arm/row integrity, numeric bounds and quiet file refusals",flush=True)


if __name__=="__main__":
    main()
