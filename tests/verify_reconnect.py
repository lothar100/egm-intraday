"""Black-box synthetic reconnect checks; no network or live source is involved."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


FIX = Path(__file__).resolve().parents[1] / "fixtures"
BEFORE = FIX / "synthetic-reconnect-before-v1.json"
AFTER = FIX / "synthetic-reconnect-after-v1.json"
REPORT_SHA = "10503797fcb147b11e709bb7c4d087abe07fe2a75e9b9c13c08d29094f9d0927"
BOUNDARY = "2026-01-05T14:30:01Z"


def expect(condition, detail):
    if not condition:
        raise AssertionError(detail)


def digest(raw):
    return sha256(raw).hexdigest()


def verify(dll, directory):
    first, second = directory/"before", directory/"after"
    base_before, base_after = json.loads(BEFORE.read_bytes()), json.loads(AFTER.read_bytes())

    def encode(payload):
        return payload if isinstance(payload,bytes) else json.dumps(payload).encode()

    def run(before, after, boundary=BOUNDARY, age=250, zone="UTC"):
        first.write_bytes(encode(before))
        second.write_bytes(encode(after))
        return subprocess.run(["dotnet",dll,"reconnect-rehearsal",first,second,"--boundary-at-utc",boundary,
                               "--max-quote-age-ms",str(age)], capture_output=True, env=dict(os.environ,TZ=zone,LANG="C"))

    def good(before, after, **kwargs):
        p=run(before,after,**kwargs)
        expect(p.returncode==0 and not p.stderr and p.stdout.endswith(b"\n") and p.stdout.count(b"\n")==1, p)
        return json.loads(p.stdout)

    def bad(before, after, case, code=1, **kwargs):
        p=run(before,after,**kwargs)
        expect(p.returncode==code and not p.stdout and case.encode().lower() in p.stderr.lower(), (case,p))

    pre, post = BEFORE.read_bytes(), AFTER.read_bytes()
    check = run(pre,post)
    expect(digest(check.stdout)==REPORT_SHA and check.stdout==run(pre,post,zone="America/New_York").stdout,
           "Canonical report or timezone changed")
    r=good(pre,post)
    expect(r["before"]["captureSha256"]==digest(pre) and r["after"]["captureSha256"]==digest(post) and
           r["durationUnit"]=="100nsTicks" and r["before"]["anyReadyObserved"] and
           r["before"]["lastDecision"]=="ready", "Receipt data or provenance")
    out=r["after"]
    expect((out["beforeToAfterReceiptTicks"],out["boundaryToFirstReceiptTicks"],out["boundaryToFirstReadyReceiptTicks"])
           ==(7700000,200000,6000000), "Observed durations")
    expect([row["decision"] for row in out["rows"]]==["preBoundarySourceEvent","snapshotRequired","marketHalted",
           "snapshotRequired","staleQuote","ready","sequenceGap","snapshotRequired"], "Recovery sequence")
    expect(out["firstReadySnapshot"]["line"]==6 and out["firstReadySnapshot"]["sequence"]==5 and
           out["lastDecision"]=="snapshotRequired" and out["readyQuoteCount"]==1 and out["delayedPreBoundaryCount"]==1,
           "First initialization treated as sustained readiness")

    shorter=deepcopy(base_after)
    shorter["quotes"]=shorter["quotes"][:5]
    o=good(pre,shorter)["after"]
    expect(o["disposition"]=="noReadySnapshotObserved" and o["firstReadySnapshot"] is None and
           o["boundaryToFirstReadyReceiptTicks"] is None and o["lastReceiptAtUtc"] and o["readyQuoteCount"]==0,
           "Invented a recovery duration for an incomplete trace")
    shorter["quotes"]=shorter["quotes"][:1]
    shorter["quotes"][0]["eventAtUtc"]=BOUNDARY
    shorter["quotes"][0]["receivedAtUtc"]=BOUNDARY
    o=good(pre,shorter)["after"]
    expect(o["delayedPreBoundaryCount"]==0 and o["rows"][0]["decision"]=="atBoundarySourceEvent" and
           o["firstReadySnapshot"] is None and
           o["boundaryToFirstReceiptTicks"]==0, "Equality or all-excluded trace")

    # Same post-boundary snapshot; one 100 ns tick past the age cap must not recover readiness.
    edge=deepcopy(base_after)
    edge["quotes"]=edge["quotes"][:6]
    edge["quotes"][-1]["receivedAtUtc"]="2026-01-05T14:30:01.8000000Z"
    at_limit=good(pre,edge)["after"]
    expect(at_limit["rows"][-1]["decision"]=="ready" and at_limit["readyQuoteCount"]==1 and
           at_limit["firstReadySnapshot"]["line"]==6 and at_limit["boundaryToFirstReadyReceiptTicks"]==8000000,
           "Snapshot at the age ceiling was not counted as the first recovery")
    edge["quotes"][-1]["receivedAtUtc"]="2026-01-05T14:30:01.8000001Z"
    over=good(pre,edge)["after"]
    expect(over["rows"][-1]["decision"]=="staleQuote" and over["readyQuoteCount"]==0 and
           over["firstReadySnapshot"] is None and over["boundaryToFirstReadyReceiptTicks"] is None,
           "Snapshot one tick too old produced a recovery duration")

    mixed=deepcopy(base_after)
    mixed["quotes"] = [mixed["quotes"][5], deepcopy(mixed["quotes"][0]), deepcopy(mixed["quotes"][6])]
    mixed["quotes"][1]["receivedAtUtc"]="2026-01-05T14:30:01.64Z"
    mixed["quotes"][2]["sequence"]=6
    o=good(pre,mixed)["after"]
    expect([row["decision"] for row in o["rows"]]==["ready","preBoundarySourceEvent","ready"] and
           [row["line"] for row in o["rows"]]==[1,2,3], "Delayed previous-epoch quote poisoned recovered gate")
    mixed["quotes"][1]["eventAtUtc"]=BOUNDARY
    o=good(pre,mixed)["after"]
    expect([row["decision"] for row in o["rows"]]==["ready","atBoundarySourceEvent","ready"] and
           [row["line"] for row in o["rows"]]==[1,2,3] and o["delayedPreBoundaryCount"]==0,
           "Indeterminate exact-boundary event detected as delayed")
    y=deepcopy(base_before)
    y["quotes"][-1]["marketStatus"]="closed"
    o=good(y,post)["before"]
    expect(o["anyReadyObserved"] and o["lastDecision"]=="marketClosed", "Historical readiness presented as current")
    x=deepcopy(base_after)
    x["captureId"]=base_before["captureId"]
    bad(pre,x,"distinct")
    x=deepcopy(base_after)
    x["instrument"]="OTHER"
    for q in x["quotes"]: q["instrument"]="OTHER"
    bad(pre,x,"same source")
    x=deepcopy(base_after)
    x["quotes"][-1]["receivedAtUtc"]=None
    bad(pre,x,"complete")
    x=deepcopy(base_after)
    x["origin"]="operatorDeclaredRecording"
    x["provenance"].update(replayRights="operatorAuthorized",eventClock="sourceUtc",receiptClock="localObservedUtc")
    bad(pre,x,"synthetic")
    x=deepcopy(base_after)
    x["quotes"][-1]["marketStatus"]="unknown, open"
    bad(pre,x,"quote line 8")
    bad(pre,post,"boundary must",boundary="2026-01-05T14:30:00.250Z")
    bad(pre,post,"boundary must",boundary="2026-01-05T14:30:01.0200001Z")
    expect(good(pre,post,boundary="2026-01-05T14:30:01.0000001Z")["after"]["boundaryToFirstReadyReceiptTicks"]
           ==5999999, "Sub-millisecond gap got rounded")
    bad(pre,post,"usage",code=2,boundary="2026-01-05T14:30:01.000000001Z")
    bad(pre,post,"usage",code=2,boundary="2026-01-05T14:30:01")
    bad(pre,post,"usage",code=2,age=0)
    (directory/"reconnect-rehearsal").write_bytes((FIX/"synthetic-quotes.jsonl").read_bytes())
    p=subprocess.run(["dotnet",dll,"reconnect-rehearsal","--max-quote-age-ms","250"],cwd=directory,capture_output=True)
    expect(p.returncode==0 and digest(p.stdout)=="3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755",
           "Legacy filename route")
    print("PASS: fresh epoch, delayed/boundary packets, recovery/gap/unresolved, timing precision and bad inputs")


if __name__=="__main__":
    with TemporaryDirectory() as d:
        verify(Path(sys.argv[1]).resolve(strict=True),Path(d))
