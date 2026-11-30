"""Bounded chronological scoring of one fixed synthetic paper recipe."""
import argparse
import base64
from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from evaluation_packet import FIXTURES, GOLDEN, INPUT, PROTOCOL_SHA
from paper_evaluation_queue import directory
from paper_operational_envelope import capture, fields, integer, read_at
from portable_paper_checkpoint import canonical, pin, sha, strict_json
from strategy_batch import ROUTER_PIN
import strategy_candidate_family as family

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "synthetic-chronological-native-folds-v1"
PANEL = "synthetic-chronological-panel-v1.json"
PANEL_SHA = "92ef826125b628c4a6c09c7e2b361641216944ec8ebb17873aef7bc9cd55f6ae"
CALENDAR = tuple(zip((f"2026-03-0{i}" for i in range(2,8)),
                     ("context", "gap", "evaluation", "evaluation", "evaluation", "future")))
DAY_WINDOWS = (("older-context",), ("excluded-gap",),
               ("flat-prefix","split-execution","attempt-unfilled"), ("halt-held","fall-abstains"),
               (), ("unavailable-future",))
RECIPE = (1, "fixedEntry")
BASELINES = ("fixedEntry", "noTrade")
TICK = 10_000_000
WINDOW = 15 * TICK
DAY = 86400 * TICK
MAX_PANEL = 64 << 10
NAME = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
STAMP = re.compile(r"(\d{4}-\d{2}-\d{2})T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,7}))?Z\Z", re.ASCII)
FOLD_PINS = {
    "2026-03-04": (14496, "012194b91b0035b28d980750765b5df7d027076b04c60a2e45c1767f7dbf82bb",
                   "e1b017a7214678281cb68413bdc7e4aa25d81153b456c459112c2fd031e3619f"),
    "2026-03-05": (11247, "b26fbe3f4746e49231116990ad74e11e38521cf7dff553130816c68edfde38e8",
                   "b67368d5eeb264f1cf3d48ef33a218029bc6ac3acfad05338b6ed630351b4613"),
}
SEAL, INTENT, TERMINAL = "fold-seal.json", "evaluation-reserved.json", "evaluation-terminal.json"
ISSUE = "Chronological synthetic evaluation refused or unavailable."


def need(condition, reason=ISSUE):
    if not condition:
        raise ValueError(reason)


def ticks(s):
    m = STAMP.fullmatch(s) if type(s) is str else None
    need(m is not None)
    day, h, mnt, sec, frac = m.groups()
    h, mnt, sec = int(h), int(mnt), int(sec)
    need(h < 24 and mnt < 60 and sec < 60)
    return date.fromisoformat(day).toordinal() * DAY + (h*3600+mnt*60+sec)*TICK + int((frac or "").ljust(7,"0"))


def exact_json(raw):
    def unique(items):
        out = dict(items)
        need(len(items) == len(out))
        return out
    def disallow(_):
        raise ValueError(ISSUE)
    return json.loads(raw, parse_float=Decimal, object_pairs_hook=unique, parse_constant=disallow)


def quote_numeric(n):
    need(type(n) in (Decimal,int) and abs(n) <= 10000)
    result = Decimal(n)
    need(result * 100 == (result * 100).to_integral_value())
    return format(result.normalize(), "f") if result != 0 else "0"


def native_bytes(value):
    # Capture exact numerical value; never round-trip bid/ask through binary float.
    def emit(v):
        if type(v) is dict:
            return "{" + ",".join(json.dumps(k, ensure_ascii=True) + ":" + emit(v[k]) for k in sorted(v)) + "}"
        if type(v) is list:
            return "[" + ",".join(map(emit,v)) + "]"
        if type(v) is Decimal:
            return quote_numeric(v)
        return json.dumps(v, ensure_ascii=True, allow_nan=False, separators=(",",":"))
    return emit(value).encode("ascii") + b"\n"


def shape(window):
    need(fields(window, "id startAtUtc quotes") and type(window["id"]) is str and
         NAME.fullmatch(window["id"]) is not None and type(window["quotes"]) is list and 1 <= len(window["quotes"]) <= 32)
    start = ticks(window["startAtUtc"])
    previous = -1
    normalized = []
    for q in window["quotes"]:
        need(fields(q, "schemaVersion source instrument sequence kind eventAtUtc receivedAtUtc bid ask marketStatus")
             and integer(q["schemaVersion"],1,1) and q["source"] == "synthetic-strategy" and q["instrument"] == "DEMO"
             and q["kind"] in ("snapshot","update") and integer(q["sequence"],1,1000))
        event, receipt = ticks(q["eventAtUtc"])-start, ticks(q["receivedAtUtc"])-start
        need(0 <= event < WINDOW and previous <= receipt < WINDOW and receipt >= 0)
        previous = receipt
        normalized.append(q | {"eventAtUtc":event,"receivedAtUtc":receipt,"bid":quote_numeric(q["bid"]),
                               "ask":quote_numeric(q["ask"])})
    return start, sha(canonical(normalized))


def historical_fingerprints():
    old = set()
    for case, filename in FIXTURES.items():
        size, expected = GOLDEN[case][INPUT]
        raw = capture(ROOT/"fixtures"/filename, size)
        need(len(raw) == size and sha(raw) == expected, "Historical frozen inputs differ.")
        for w in exact_json(raw)["sessions"]:
            old.add(shape({k:w[k] for k in ("id","startAtUtc","quotes")})[1])
    return old


def roster(raw, old):
    p = exact_json(raw)
    need(fields(p, "schemaVersion profile days") and integer(p["schemaVersion"],1,1)
         and p["profile"] == PROFILE and type(p["days"]) is list and len(p["days"]) == len(CALENDAR))
    names, fps = set(), set(old)
    for i,(d,(day,role)) in enumerate(zip(p["days"], CALENDAR, strict=True)):
        cutoff = day + "T00:00:00.0000000Z"
        need(fields(d,"date role cutoffAtUtc windows") and (d["date"],d["role"],d["cutoffAtUtc"]) == (day,role,cutoff))
        need(type(d["windows"]) is list and len(d["windows"]) == len(DAY_WINDOWS[i]))
        first = ticks(cutoff)
        finish = first
        for w in d["windows"]:
            start, fp = shape(w)
            need(finish <= start and start+WINDOW <= first+DAY and w["id"] not in names and fp not in fps,
                 "Overlapping or copied synthetic quote evidence.")
            names.add(w["id"])
            fps.add(fp)
            finish = start + WINDOW
        need(tuple(w["id"] for w in d["windows"]) == DAY_WINDOWS[i])
    return p["days"]


def load_panel():
    raw = capture(ROOT/"fixtures"/PANEL, MAX_PANEL)
    need(sha(raw) == PANEL_SHA, "Built-in panel bytes differ.")
    return roster(raw, historical_fingerprints())


def material(days, d):
    context = days[0]["windows"][0]
    need(d["role"] == "evaluation" and bool(d["windows"])
         and ticks(context["startAtUtc"])+WINDOW <= ticks(d["cutoffAtUtc"]))
    windows = [context | {"split":"dev"}] + [w | {"split":"eval"} for w in d["windows"]]
    ids = [{k:w[k] for k in ("id","split","startAtUtc")} for w in windows]
    return native_bytes({"schemaVersion":1,"sessions":windows}), ids


def wrapper_pin():
    raw = capture(ROOT/"ops"/"strategy_chronological_folds.py", 128 << 10)
    return sha(canonical([PROFILE, sha(raw), family.wrapper_pin()]))


def plan(raw, expected):
    need(pin(expected,64) and sha(raw)==expected)
    p = strict_json(raw)
    need(fields(p,"schemaVersion profile wrapperSha256 sourceCommit sourceTree releaseSha256 releaseManifestSha256 "
                  "runtimeHostSha256 runtimeInventorySha256")
         and integer(p["schemaVersion"],1,1) and p["profile"] == PROFILE
         and pin(p["sourceCommit"],40) and pin(p["sourceTree"],40)
         and all(pin(p[k],64) for k in ("wrapperSha256","releaseSha256","releaseManifestSha256",
                                       "runtimeHostSha256","runtimeInventorySha256"))
         and p["wrapperSha256"] == wrapper_pin())
    return p


def frozen(raw, expected):
    p = plan(raw, expected)
    return canonical(dict(kind="sealedChronologicalEvaluation", schemaVersion=1, profile=PROFILE, plan=p,
                          planBase64=base64.b64encode(raw).decode("ascii"), planSha256=expected,
                          panelSha256=PANEL_SHA, calendar=[{"date":d,"role":r,"cutoffAtUtc":d+"T00:00:00.0000000Z",
                                                              "declaredWindowIds":list(ids)}
                          for (d,r),ids in zip(CALENDAR,DAY_WINDOWS,strict=True)], candidate={"thresholdCents":1,"belowThresholdArm":"fixedEntry"},
                          comparatorOrder=list(BASELINES), nativeProtocolSha256=PROTOCOL_SHA,
                          nativeSelectorSha256=ROUTER_PIN, cutoffExclusiveTicks=family.CUTOFF,
                          nativePolicy="separate-child-per-nonempty-evaluation-date-context-not-fitted",
                          nativePins={d:{"reportBytes":n,"inputSha256":i,"reportSha256":h}
                                      for d,(n,i,h) in FOLD_PINS.items()},
                          training=False, blindHoldout=False, promotionAllowed=False, syntheticOnly=True))


def recover(raw, expected):
    need(pin(expected,64) and sha(raw)==expected)
    s = strict_json(raw)
    original = base64.b64decode(s["planBase64"], validate=True)
    need(0 < len(original) <= 4096 and raw==frozen(original,s["planSha256"]))
    return s


def reserve(expected):
    return canonical(dict(kind="evaluationReserved", profile=PROFILE, sealSha256=expected,
                          plannedNativeChildren=len(FOLD_PINS)))


def prefix(window):
    # Route with native readiness, but verify exactly which chronological receipt offsets can reach it.
    start = ticks(window["startAtUtc"])
    return [ticks(q["receivedAtUtc"])-start for q in window["quotes"]
            if ticks(q["receivedAtUtc"])-start < family.CUTOFF]


def checked_native(day, raw, source, expected_roster):
    n, input_sha, report_sha = FOLD_PINS[day]
    need(len(raw)==n and sha(raw)==report_sha and sha(source)==input_sha)
    r = exact_json(raw)
    need(r["kind"]=="syntheticStrategySelectorReport" and r["syntheticOnly"] is True and
         r["schemaVersion"]==1 and r["inputSha256"]==input_sha and r["protocolSha256"]==PROTOCOL_SHA
         and r["policySha256"]==ROUTER_PIN and r["cutoffExclusiveTicks"]==family.CUTOFF
         and r["feePerFill"]==r["slippagePerFill"]==Decimal("0.01") and r["quoteAgeMs"]==250)
    sc = exact_json(source)["sessions"]
    need([{k:w[k] for k in ("id","split","startAtUtc")} for w in sc]==expected_roster and
         [(x["id"],x["split"]) for x in r["sessions"]]==[(x["id"],x["split"]) for x in expected_roster])
    for window,row in zip(sc,r["sessions"],strict=True):
        need([o[0] for o in family.verified_prefix(row)] == prefix(window))
    return r["sessions"][1:]


def metrics(arm):
    return dict(attempted=arm["intent"] is not None,
                attemptedUnfilled=arm["intent"] is not None and arm["fillCount"]==0,
                fills=arm["fillCount"], feesPaid=family.money(arm["feesPaid"]),
                slippagePaid=family.money(arm["slippagePaid"]), held=arm["remainingUnits"],
                cashMovement=family.money(arm["cashMovement"]), resolvedNet=family.money(arm["resolvedNet"]))


def day_scores(sessions):
    rows, native_nets = [], []
    for r in sessions:
        chosen = family.route(family.verified_prefix(r), *RECIPE)
        arms = {c["constantArm"]:c["outcome"] for c in r["controls"]}
        need(set(arms)=={"trailingBid","fixedEntry","noTrade"} and len(r["controls"])==3
             and arms[chosen]==r["outcome"] and chosen==r["decision"]["selectedArm"])
        native_nets.append((arms[chosen]["resolvedNet"], {k:arms[k]["resolvedNet"] for k in BASELINES}))
        rows.append(dict(id=r["id"],selectedArm=chosen,abstained=chosen=="noTrade",
                         selected=metrics(arms[chosen]), baselines={k:metrics(arms[k]) for k in BASELINES}))
    paired = []
    for k in BASELINES:
        differences = []
        for row,(left,baseline_net) in zip(rows,native_nets,strict=True):
            right = baseline_net[k]
            amount = None if left is None or right is None else Decimal(left)-Decimal(right)
            row.setdefault("matchedNetDifference",{})[k] = family.money(amount)
            differences.append(amount)
        subset = [x for x in differences if x is not None]
        sub = sum(subset,Decimal(0)) if subset else None
        paired.append(dict(baseline=k, windows=len(rows), bothResolved=len(subset),
                    unresolvedWindowIds=[r["id"] for r,v in zip(rows,differences,strict=True) if v is None],
                    selectedHeldWindowIds=[r["id"] for r in rows if r["selected"]["held"]],
                    baselineHeldWindowIds=[r["id"] for r in rows if r["baselines"][k]["held"]],
                    pairedOnlySubtotal=family.money(sub),
                    completeDifference=family.money(sub) if len(subset)==len(rows) else None))
    return dict(windows=rows, comparisons=paired, abstentions=sum(r["abstained"] for r in rows))


def comparison_coverage(rows):
    # Coverage is counts-only; do not add per-date money, returns or holdings into an account.
    dates = [row for row in rows if row["role"] == "evaluation"]
    answer = []
    for n, name in enumerate(BASELINES):
        pairs = [row["comparisons"][n] for row in dates]
        need(all(p["baseline"] == name for p in pairs))
        complete = [d["date"] for d, p in zip(dates, pairs, strict=True) if p["completeDifference"] is not None]
        answer.append(dict(baseline=name, declaredDates=len(dates),
                           nonemptyDates=sum(bool(p["windows"]) for p in pairs),
                           emptyDates=sum(not p["windows"] for p in pairs),
                           completeDates=len(complete), completeDateIds=complete,
                           evaluationWindows=sum(p["windows"] for p in pairs),
                           pairedResolvedWindows=sum(p["bothResolved"] for p in pairs),
                           eitherUnresolvedWindows=sum(len(p["unresolvedWindowIds"]) for p in pairs),
                           selectedHeldWindows=sum(len(p["selectedHeldWindowIds"]) for p in pairs),
                           baselineHeldWindows=sum(len(p["baselineHeldWindowIds"]) for p in pairs),
                           eitherHeldWindows=sum(len(set(p["selectedHeldWindowIds"]) | set(p["baselineHeldWindowIds"]))
                                                 for p in pairs)))
    return answer


def produce(days, expected, reports):
    rows = []
    for d in days:
        name, role, windows = d["date"], d["role"], d["windows"]
        current = dict(date=name, role=role, cutoffAtUtc=d["cutoffAtUtc"],declaredWindowIds=[w["id"] for w in windows])
        if role=="evaluation":
            if windows:
                staged, ids = material(days,d)
                native = checked_native(name,reports[name],staged,ids)
                current.update(status="verified", orderedNativeRoster=ids, inputSha256=sha(staged),
                               reportSha256=sha(reports[name]), **day_scores(native))
            else:
                current.update(status="declaredEmpty", orderedNativeRoster=[], inputSha256=None,
                               reportSha256=None, **day_scores([]))
        else:
            current.update(status={"context":"nativeSentinelNotFitted","gap":"protocolExcluded","future":"notInScoreRange"}[role])
        rows.append(current)
    return canonical(dict(kind="chronologicalSyntheticEvaluation",profile=PROFILE,sealSha256=expected,
                          reservationSha256=sha(reserve(expected)),days=rows, verifiedNativeChildren=len(reports),
                          declaredEvaluationDates=3, nonemptyEvidencedDates=len(reports),
                          evaluatedWindows=sum(len(r.get("windows",[])) for r in rows),
                          comparisonCoverage=comparison_coverage(rows),
                          syntheticOnly=True,training=False,blindHoldout=False,compounded=False,rankingsComputed=False))


def stored_seal(path, expected):
    with directory(path) as fd:
        family.safe_dir(path,fd)
        need(set(os.listdir(fd))=={SEAL})
        raw = read_at(fd,SEAL,16<<10)
    return raw, recover(raw,expected)


def evaluate(seal_path, expected, release, host, result_path):
    raw,s = stored_seal(seal_path,expected)
    days=load_panel()
    build=family.release_inputs(release,s["plan"])
    family.ready_runtime(host,s["plan"])
    reports={}
    with family.new_bundle(result_path) as fd:
        family.stored(result_path,fd,SEAL,raw)
        family.stored(result_path,fd,INTENT,reserve(expected))
        for d in days:
            if d["role"]!="evaluation" or not d["windows"]:
                continue
            name=d["date"]
            staged, ids=material(days,d)
            size, input_sha, _=FOLD_PINS[name]
            need(sha(staged)==input_sha)
            with TemporaryDirectory(prefix=".egm-fold-") as tmp:
                stage=Path(tmp)
                for k,v in build.items():
                    (stage/k).write_bytes(v)
                (stage/INPUT).write_bytes(staged)
                report=family.child_report(host,stage,size)
            family.ready_runtime(host,s["plan"])
            checked_native(name,report,staged,ids)
            family.stored(result_path,fd,name+".json",report)
            reports[name]=report
        terminal=produce(days,expected,reports)
        need(len(terminal) <= 128 << 10)
        family.stored(result_path,fd,TERMINAL,terminal)
    return dict(kind="chronologicalEvidenceStored",sealSha256=expected,terminalSha256=sha(terminal))


def inspect(path, expected, terminal_pin):
    with directory(path) as fd:
        family.safe_dir(path,fd)
        recover(read_at(fd,SEAL,16<<10),expected)
        names=set(os.listdir(fd))
        allowed={SEAL,INTENT,TERMINAL}|{d+".json" for d in FOLD_PINS}
        need(all(x in allowed or x.startswith(".new-") for x in names))
        if INTENT in names:
            need(read_at(fd,INTENT,1024)==reserve(expected))
        if terminal_pin is None:
            need(INTENT in names or names.intersection(allowed)=={SEAL})
            status="terminalUnverified" if TERMINAL in names else "evaluationReservedOutcomeUnknown" if INTENT in names else "sealedNoReservationObserved"
            return dict(kind="chronologicalEvidenceStatus",status=status,physicalStartVerified=False,completionVerified=False)
        need(names==allowed and pin(terminal_pin,64))
        end=read_at(fd,TERMINAL,128<<10)
        need(sha(end)==terminal_pin)
        reports={d:read_at(fd,d+".json",spec[0]) for d,spec in FOLD_PINS.items()}
        need(end==produce(load_panel(),expected,reports))
        return strict_json(end)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="mode",required=True)
    sub.add_parser("wrapper-pin")
    a=sub.add_parser("seal"); a.add_argument("plan",type=Path);a.add_argument("plan_pin");a.add_argument("output",type=Path)
    e=sub.add_parser("evaluate");e.add_argument("seal",type=Path);e.add_argument("seal_pin")
    e.add_argument("release",type=Path);e.add_argument("dotnet",type=Path);e.add_argument("output",type=Path)
    i=sub.add_parser("inspect");i.add_argument("bundle",type=Path);i.add_argument("seal_pin");i.add_argument("--terminal-sha")
    x=p.parse_args();os.umask(0o077)
    try:
        if x.mode=="wrapper-pin":
            value=dict(wrapperSha256=wrapper_pin())
        elif x.mode=="evaluate":
            value=evaluate(x.seal,x.seal_pin,x.release,x.dotnet,x.output)
        elif x.mode=="inspect":
            value=inspect(x.bundle,x.seal_pin,x.terminal_sha)
        else:
            raw=frozen(capture(x.plan,4096),x.plan_pin)
            with family.new_bundle(x.output) as fd:
                family.stored(x.output,fd,SEAL,raw)
            value=dict(kind="chronologicalEvidenceSealed",sealSha256=sha(raw))
        sys.stdout.buffer.write(canonical(value))
        return 0
    except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,RecursionError,subprocess.TimeoutExpired):
        print(ISSUE,file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
