"""Opt-in chronological proof with direct legacy native evaluation and independent arithmetic."""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"ops"))
import strategy_chronological_folds as folds
from paper_clocked_pilot import runtime_inventory


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(value):
    # All checked-in synthetic prices in this test have at most two decimal digits.
    # Fail rather than print an inadvertently rounded test case.
    def ready(x):
        if isinstance(x, Decimal):
            f=float(x)
            assert Decimal(str(f))==x
            return int(f) if f.is_integer() else f
        if isinstance(x,dict):
            return {k:ready(v) for k,v in x.items()}
        if isinstance(x,list):
            return [ready(v) for v in x]
        return x
    return json.dumps(ready(value),sort_keys=True,ensure_ascii=True,separators=(",",":")).encode("ascii")+b"\n"


def read(raw):
    return json.loads(raw,parse_float=Decimal)


def cli(*args,code=0):
    r=subprocess.run([sys.executable,"-EB",ROOT/"ops/strategy_chronological_folds.py",*args],
                     capture_output=True,timeout=50)
    assert r.returncode==code,(args,r.returncode,r.stderr[-800:],r.stdout[:200])
    if code:
        assert not r.stdout
        return None
    assert not r.stderr
    return read(r.stdout)


def deny(f,*args):
    try:
        f(*args)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return
    raise AssertionError("expected refusal")


def shift(v, delta):
    # Fixtures for mutation tests have exact whole seconds; use original UTC formatting.
    t=datetime.strptime(v,"%Y-%m-%dT%H:%M:%S.0000000Z")+timedelta(days=delta)
    return t.strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


def shifted(w, delta, name):
    x=deepcopy(w);x["id"]=name;x["startAtUtc"]=shift(x["startAtUtc"],delta)
    for q in x["quotes"]:
        for k in ("receivedAtUtc","eventAtUtc"):
            q[k]=shift(q[k],delta)
    return x


def cents(v):
    return None if v is None else format(v,".2f")


def oracle(native, rows, pairings):
    def metrics(a):
        return dict(attempted=a["intent"] is not None,attemptedUnfilled=a["intent"] is not None and not a["fillCount"],
                    fills=a["fillCount"],feesPaid=cents(a["feesPaid"]),slippagePaid=cents(a["slippagePaid"]),
                    held=a["remainingUnits"],cashMovement=cents(a["cashMovement"]),resolvedNet=cents(a["resolvedNet"]))
    for i,(r,n) in enumerate(zip(rows,native,strict=True)):
        obs=n["decision"]["observations"][-2:]
        if len(obs)==2 and obs[0]["ready"] and obs[1]["ready"]:
            diff=obs[1]["bidCents"]-obs[0]["bidCents"]
            arm={-1:"noTrade",0:"fixedEntry",1:"trailingBid"}[(diff>0)-(diff<0)]
        else:
            arm="noTrade"
        a={x["constantArm"]:x["outcome"] for x in n["controls"]}
        assert n["decision"]["selectedArm"]==arm and n["outcome"]==a[arm]
        assert r["id"]==n["id"] and r["selectedArm"]==arm and r["abstained"] is (arm=="noTrade")
        assert r["selected"]==metrics(a[arm])
        assert r["baselines"]=={k:metrics(a[k]) for k in ("fixedEntry","noTrade")}
        for q,k in enumerate(("fixedEntry","noTrade")):
            x,y=a[arm]["resolvedNet"],a[k]["resolvedNet"]
            expected=None if x is None or y is None else x-y
            assert r["matchedNetDifference"][k]==cents(expected)
    for q,k in enumerate(("fixedEntry","noTrade")):
        ds=[Decimal(r["matchedNetDifference"][k]) for r in rows if r["matchedNetDifference"][k] is not None]
        checked=dict(baseline=k,windows=len(rows),bothResolved=len(ds),
                     unresolvedWindowIds=[r["id"] for r in rows if r["matchedNetDifference"][k] is None],
                     selectedHeldWindowIds=[r["id"] for r in rows if r["selected"]["held"]],
                     baselineHeldWindowIds=[r["id"] for r in rows if r["baselines"][k]["held"]],
                     pairedOnlySubtotal=cents(sum(ds)) if ds else None,
                     completeDifference=cents(sum(ds)) if ds and len(ds)==len(rows) else None)
        assert pairings[q]==checked


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("origin",type=Path);p.add_argument("receiver",type=Path)
    p.add_argument("dotnet",type=Path);p.add_argument("out",type=Path)
    a=p.parse_args()
    out,ra,rb,host=a.out.resolve(),a.origin.resolve(strict=True),a.receiver.resolve(strict=True),a.dotnet
    assert out.is_absolute() and not out.is_relative_to(ROOT) and host.is_absolute() and ra!=rb
    out.mkdir(mode=0o700)
    for name in ("release-manifest.json","release.sha256","Egm.Replay.dll","Egm.Snapshot.dll",
                 "Egm.Replay.deps.json","Egm.Replay.runtimeconfig.json"):
        assert (ra/name).read_bytes()==(rb/name).read_bytes()
    manifest=(ra/"release-manifest.json").read_bytes()
    md=read(manifest)
    plan=out/"plan.json";plan.write_bytes(wire(dict(schemaVersion=1,profile="synthetic-chronological-native-folds-v1",
        wrapperSha256=cli("wrapper-pin")["wrapperSha256"],sourceCommit=md["gitCommit"],sourceTree=md["gitTree"],
        releaseSha256=digest((ra/"release.sha256").read_bytes()),releaseManifestSha256=digest(manifest),
        runtimeHostSha256=digest(host.read_bytes()),runtimeInventorySha256=runtime_inventory(host))))
    sealed=out/"seal"
    pin=digest(plan.read_bytes())
    cli("seal",plan,"0"*64,out/"bad",code=2)
    assert not (out/"bad").exists()
    with patch.object(folds,"load_panel",side_effect=AssertionError("seal opened input")):
        assert folds.frozen(plan.read_bytes(),pin)
    seal_sha=cli("seal",plan,pin,sealed)["sealSha256"]
    assert cli("seal",plan,pin,out/"seal copy")["sealSha256"]==seal_sha
    verified=out/"verified"
    terminal=cli("evaluate",sealed,seal_sha,rb,host,verified)["terminalSha256"]
    assert cli("inspect",verified,seal_sha)["status"]=="terminalUnverified"
    with patch.object(folds.family,"child_report",side_effect=AssertionError("inspector launched a child")):
        got=folds.inspect(verified,seal_sha,terminal)
    assert got==cli("inspect",verified,seal_sha,"--terminal-sha",terminal)
    assert [d["role"] for d in got["days"]]==["context","gap","evaluation","evaluation","evaluation","future"]
    assert got["verifiedNativeChildren"]==2 and got["evaluatedWindows"]==5 and got["declaredEvaluationDates"]==3
    assert not got["training"] and not got["blindHoldout"] and not got["compounded"]
    source=read((ROOT/"fixtures/synthetic-chronological-panel-v1.json").read_bytes())
    days=source["days"]
    def staged(day):
        return dict(schemaVersion=1,sessions=[days[0]["windows"][0]|{"split":"dev"}]+
                                             [w|{"split":"eval"} for w in day["windows"]])
    def native(tag,spec,verb="strategy-selector-report",status=0):
        raw=wire(spec); path=out/(tag+".input")
        path.write_bytes(raw)
        r=subprocess.run([host,ra/"Egm.Replay.dll",verb,path],capture_output=True,timeout=15,
                         env={"PATH":"/usr/bin:/bin","LANG":"C","TZ":"UTC"})
        assert r.returncode==status,(tag,r.stderr[:250],r.stdout[:250])
        if status:
            assert not r.stdout
            return None
        assert not r.stderr
        parsed=read(r.stdout)
        assert parsed["inputSha256"]==digest(raw)
        return r.stdout,parsed
    directs=[]
    for day,index in zip(days[2:4],(2,3),strict=True):
        tag=day["date"]; spec=staged(day)
        raw, actual=native(tag,spec)
        normal=got["days"][index]
        assert raw==(verified/(tag+".json")).read_bytes() and digest(raw)==normal["reportSha256"]
        assert normal["orderedNativeRoster"]==[{k:r[k] for k in ("id","startAtUtc","split")} for r in spec["sessions"]]
        assert normal["inputSha256"]==digest(wire(spec))
        assert [r["id"] for r in normal["windows"]]==[w["id"] for w in day["windows"]]
        assert all(r["split"]=="eval" for r in actual["sessions"][1:])
        oracle(actual["sessions"][1:],normal["windows"],normal["comparisons"])
        directs.append(actual)
    empty=got["days"][4]
    assert empty["status"]=="declaredEmpty" and not empty["windows"] and empty["inputSha256"] is None
    assert not (verified/"2026-03-06.json").exists()
    oracle([],empty["windows"],empty["comparisons"])
    win={r["id"]:r for d in got["days"] for r in d.get("windows",[])}
    assert win["flat-prefix"]["selectedArm"]=="fixedEntry" and win["flat-prefix"]["selected"]["resolvedNet"]=="0.09"
    assert win["attempt-unfilled"]["selected"]["attemptedUnfilled"] and not win["attempt-unfilled"]["abstained"]
    assert win["fall-abstains"]["abstained"] and not win["fall-abstains"]["selected"]["attempted"]
    assert got["days"][2]["comparisons"][0]["completeDifference"]=="0.16"
    assert got["days"][3]["comparisons"][0]["pairedOnlySubtotal"]=="-0.06"
    assert got["days"][3]["comparisons"][0]["completeDifference"] is None
    assert got["days"][3]["comparisons"][0]["selectedHeldWindowIds"]==["halt-held"]
    assert got["days"][3]["comparisons"][0]["baselineHeldWindowIds"]==["halt-held"]
    assert got["days"][3]["comparisons"][1]["baselineHeldWindowIds"]==[]
    coverage = got["comparisonCoverage"]
    expected_coverage = dict(declaredDates=3, nonemptyDates=2, emptyDates=1, completeDates=1,
                             completeDateIds=["2026-03-04"], evaluationWindows=5, pairedResolvedWindows=4,
                             eitherUnresolvedWindows=1, selectedHeldWindows=1, eitherHeldWindows=1)
    assert coverage == [expected_coverage | dict(baseline="fixedEntry", baselineHeldWindows=1),
                        expected_coverage | dict(baseline="noTrade", baselineHeldWindows=0)]
    for k,name in enumerate(("fixedEntry","noTrade")):
        rows = [item for day in directs for item in day["sessions"][1:]]
        native_pairs = [(row["outcome"], next(c["outcome"] for c in row["controls"] if c["constantArm"] == name))
                for row in rows]
        complete_windows = sum(left["resolvedNet"] is not None and right["resolvedNet"] is not None
                               for left, right in native_pairs)
        assert coverage[k]["pairedResolvedWindows"]==complete_windows
        assert coverage[k]["eitherUnresolvedWindows"]==len(native_pairs)-complete_windows
        assert coverage[k]["selectedHeldWindows"]==sum(left["remainingUnits"]>0 for left,_ in native_pairs)
        assert coverage[k]["baselineHeldWindows"]==sum(right["remainingUnits"]>0 for _,right in native_pairs)
        assert coverage[k]["eitherHeldWindows"]==sum(left["remainingUnits"]>0 or right["remainingUnits"]>0
                                                      for left,right in native_pairs)
    # Direct native changes: alter context prices, post-cutoff receipt at exactly +2s,
    # and later payoff separately. Context and future cannot feed any candidate choice.
    spec=staged(days[2]); changed=deepcopy(spec)
    changed["sessions"][0]["quotes"][1]["bid"]=Decimal("102.04")
    _,context=native("context-change",changed)
    assert context["sessions"][0]["decision"]!=directs[0]["sessions"][0]["decision"]
    assert context["sessions"][1:]==directs[0]["sessions"][1:]
    suffix=deepcopy(spec)
    suffix["sessions"][1]["quotes"][2]["bid"]=Decimal("101.12")
    suffix["sessions"][1]["quotes"][-1]["bid"]=Decimal("101.27")
    _,changed_outcome=native("cutoff-suffix",suffix)
    left,right=directs[0]["sessions"][1],changed_outcome["sessions"][1]
    assert left["decision"]==right["decision"] and left["outcome"]!=right["outcome"]
    assert [x["receiptOffsetTicks"] for x in right["decision"]["observations"]]==[0,10_000_000]
    broken=deepcopy(spec); broken["sessions"][-1]["quotes"][-1]["receivedAtUtc"]="2026-03-04T14:23:15.0000000Z"
    native("invalid-late",broken,status=1)
    old_fps=folds.historical_fingerprints()
    for edit in (
        lambda z:z["days"].reverse(),
        lambda z:z["days"][3]["windows"].__setitem__(0,shifted(z["days"][2]["windows"][0],1,"copied-new-date")),
        lambda z:z["days"][3]["windows"].__setitem__(0,z["days"][5]["windows"][0]),
        lambda z:z["days"][3]["windows"][0].__setitem__("startAtUtc","2026-03-05T23:59:52.0000000Z"),
        lambda z:z["days"][1].__setitem__("role","evaluation"),
        lambda z:z["days"][4]["windows"].append(z["days"][3]["windows"][0]),
    ):
        mut=deepcopy(source);edit(mut);deny(folds.roster,wire(mut),old_fps)
    old=read((ROOT/"fixtures/synthetic-strategy-study-v1.json").read_bytes())["sessions"][0]
    oldshape={k:old[k] for k in ("id","startAtUtc","quotes")}
    old_fp=folds.shape(oldshape)[1]
    # Date/id changes, retaining exact relative clocks and prices, do not make new evidence.
    def general_shift(w,delta):
        v=deepcopy(w);v["id"]="old-relabel"
        for obj,k in [(v,"startAtUtc")]+[(q,k) for q in v["quotes"] for k in ("receivedAtUtc","eventAtUtc")]:
            dd=obj[k][:10]; rest=obj[k][10:]
            obj[k]=(datetime.fromisoformat(dd)+timedelta(days=delta)).strftime("%Y-%m-%d")+rest
        return v
    original_fixture_relabel=deepcopy(source)
    original_fixture_relabel["days"][0]["windows"]=[general_shift(oldshape,56)]
    assert folds.shape(original_fixture_relabel["days"][0]["windows"][0])[1]==old_fp
    deny(folds.roster,wire(original_fixture_relabel),old_fps)
    corrupt=out/"corrupt";shutil.copytree(verified,corrupt)
    shutil.copyfile(corrupt/"2026-03-04.json",corrupt/"2026-03-05.json")
    rehash=deepcopy(got);rehash["days"][3]["reportSha256"]=digest((corrupt/"2026-03-05.json").read_bytes())
    end=wire(rehash);(corrupt/folds.TERMINAL).write_bytes(end)
    cli("inspect",corrupt,seal_sha,"--terminal-sha",digest(end),code=2)
    fake_counts=out/"wrong aggregate";shutil.copytree(verified,fake_counts)
    rehash=deepcopy(got)
    rehash["comparisonCoverage"][1]["baselineHeldWindows"]=1
    end=wire(rehash);(fake_counts/folds.TERMINAL).write_bytes(end)
    cli("inspect",fake_counts,seal_sha,"--terminal-sha",digest(end),code=2)
    def interrupted(at,loc):
        real=folds.family.child_report
        calls=[]
        def switch(host,stage,size):
            calls.append(size)
            if len(calls)==at:
                if at==2:
                    assert (loc/"2026-03-04.json").exists()
                raise subprocess.TimeoutExpired("test boundary",.01)
            return real(host,stage,size)
        with patch.object(folds.family,"child_report",side_effect=switch):
            try:
                folds.evaluate(sealed,seal_sha,rb,host,loc)
            except subprocess.TimeoutExpired:
                pass
            else:
                raise AssertionError("no injected control failure")
        assert len(calls)==at
        assert cli("inspect",loc,seal_sha)["status"]=="evaluationReservedOutcomeUnknown"
        assert not (loc/folds.TERMINAL).exists()
    interrupted(1,out/"failed first")
    interrupted(2,out/"failed second")
    print("PASS two real per-day native children, genuine no-fill vs abstention, exact Decimal economics (0.16 and held/−0.06), empty no-child day")
    print("PASS independent chronological roles, +2s cutoff and native context isolation, anti-copy and tampered-day refusal, incomplete second proof remains unknown")
    print("PASS counts-only per-baseline aggregate 4/5, complete date count and independently verified differing held baseline counts")


if __name__=="__main__":
    main()
