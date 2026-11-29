"""Check shared admission on real local starts and separately verified paper effects."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"
TAG = "synthetic-shared-budget"
DOMAIN = "egm-synthetic-shared-budget-v1"
OPEN = "522607d68b6c4f7d608ce1854e39973dc84e722a79f6c251db52b37b2983cca3"
GOLD = "a5341002e45a0ca9c9f756d8277c65904b80d125c7daa68bca5d33b5515815dd"
EXTS = ["quotes.jsonl","opening.json","tape.json","plan.json"]
OP = ("ordinaryFixture","reconcileWorkingSell")
DENIED = b"Synthetic shared budget refused: invalid or unavailable fixture evidence.\n"


def h(data):
    return hashlib.sha256(data).hexdigest()


def wire(ob):
    return json.dumps(ob, separators=(",",":"), ensure_ascii=True).encode()


def run(args, tz="UTC"):
    return subprocess.run(args,capture_output=True,timeout=40,env=dict(os.environ,TZ=tz,LC_ALL="C"))


def ok(result):
    assert result.returncode == 0 and not result.stderr, (result.returncode,result.stderr)
    return result.stdout


def bad(result, code=1):
    assert result.returncode == code and not result.stdout, (result.returncode,result.stderr)
    assert result.stderr == DENIED if code == 1 else result.stderr.startswith(b"Usage:"), result.stderr


def spy_build(d):
    build = d / "build"
    nuget = d / "NuGet.Config"
    nuget.write_text("<configuration><packageSources><clear /></packageSources>"
                     "<auditSources><clear /></auditSources></configuration>")
    project=ROOT / "tests/hosts/SharedBudgetSpy/SharedBudgetSpy.csproj"
    ok(run(["dotnet","restore",project,"--configfile",nuget,"--artifacts-path",build,"-p:NuGetAudit=false"]))
    ok(run(["dotnet","build",project,"-c","Release","--no-restore","--artifacts-path",build,
            "--warnaserror","-p:UseSharedCompilation=false"]))
    return build / "bin/SharedBudgetSpy/release/SharedBudgetSpy.dll"


def row(arm, role, identity, last=False):
    matches = [r for r in arm["rows"] if (r["role"],r["identity"]) == (role,identity)]
    return matches[-1 if last else 0]


def footprint(state):
    return (state["heldUnits"],state["workingSell"]["outstanding"] if state["workingSell"] else 0)


def oracle(doc, fixture):
    assert doc["syntheticOnly"] and doc["providerCalls"] == 0 and doc["sharedStarts"] == 3
    for key in ("liveVenueQuotaVerified","brokerFlatVerified","protectionVerified","tradingAuthority"):
        assert doc[key] is False
    probe = doc["arms"]
    assert [a["protectedReserve"] for a in probe] == [0,1]
    expect=[
        ["O1","O2","O3","P3","O4","O5","P4","P5","P6"],
        ["O1","O2","P1","P3","O4","O5","P4","P5","P6"],
    ]
    for a,ids in zip(probe,expect,strict=True):
        reserve=a["protectedReserve"]
        assert a["startedCallbacks"] == len(ids)
        assert [r["identity"] for r in a["rows"] if r["startedCallback"]] == ids
        assert a["unansweredProtectedRequests"] == ["P5","P6"]
        assert a["unresolvedProtectedRequests"] == ["P3","P4","P5","P6"]
        counts=(0,0)
        for i,(r, authored) in enumerate(zip(a["rows"],fixture["rows"],strict=True),1):
            tick = r["observerTick"]
            lo,hi=r["windowStartTick"],r["windowEndExclusiveTick"]
            assert tick == authored["observerTick"] and r["physicalOrdinal"] == i
            assert lo <= tick < hi and hi-lo == 1_000_000
            if i==1 or a["rows"][i-2]["windowStartTick"]!=lo:counts=(0,0)
            assert r["before"] == dict(totalStarts=counts[0],ordinaryStarts=counts[1])
            b=r["startedCallback"]
            ordinary = (authored["request"] or {}).get("operation") == OP[0]
            counts=(counts[0]+int(b),counts[1]+int(b and ordinary))
            assert r["after"] == dict(totalStarts=counts[0],ordinaryStarts=counts[1])
            assert counts[0]<=3 and counts[1]<=3-reserve
            if r["nativeFixtureFill"] is None:
                assert r["beforePaper"] == r["afterPaper"]
        assert row(a,"request","P2")["disposition"] == "sharedBudgetExhausted"
        assert footprint(row(a,"request","P2")["beforePaper"]) == (3,2)  # eligible working sell before reply
        assert row(a,"request","P3")["windowStartTick"] == row(a,"request","P3")["observerTick"] == 2_000_000
        assert row(a,"request","O5")["startedCallback"]  # protected-first, then two ordinary, not one
        assert row(a,"request","O6")["disposition"] == "sharedBudgetExhausted"
        assert row(a,"request","P1",last=True)["disposition"] == "duplicateOperation"
        assert row(a,"request","P3",last=True)["disposition"] == "duplicateOperation"
        assert row(a,"request","P3",last=True)["before"] == dict(totalStarts=0,ordinaryStarts=0)
        assert row(a,"request","P6")["startedCallback"] and row(a,"request","P7")["disposition"] == "sharedBudgetExhausted"
        assert row(a,"reply","P3")["disposition"] == "fixtureLookupError"
        assert row(a,"reply","P4")["disposition"] == "fixtureNoExecutionObserved"
    assert row(probe[1],"request","O3")["disposition"] == "ordinaryShareExhausted"
    no,yes = [row(a,"reply","P1") for a in probe]
    assert no["requestSha256"] == yes["requestSha256"] == fixture["rows"][5]["reply"]["requestSha256"]
    assert no["disposition"] == "noStartedFixtureLookup" and no["nativeFixtureFill"] is None
    assert yes["disposition"] == "acceptedNativeFixtureExecution" and not yes["startedCallback"]
    assert yes["nativeFixtureFill"] == dict(id="fixture-exec-E1",orderId="working-sell",side="sell",units=1,price=100.01)
    assert footprint(yes["beforePaper"]) == (3,2) and footprint(yes["afterPaper"]) == (2,1)
    assert [footprint(a["terminalPaper"]) for a in probe] == [(3,2),(2,1)]
    return [f"actual-start:{i}:{id_}:{OP[0 if id_.startswith('O') else 1]}"
            for i,ids in enumerate(expect) for id_ in ids]


def verify(dll, dest, d):
    paths = [FIX/f"{TAG}-{ext}" for ext in EXTS]
    raw = [f.read_bytes() for f in paths]
    quotes, ob0, tape0, p0 = raw[0], *[json.loads(r) for r in raw[1:]]

    def native(qpath,scenario):
        p=d/"opening-scenario.json"
        p.write_bytes(wire(scenario)+b"\n")
        return ok(run(["dotnet",dll,"paper",qpath,"--scenario",p,"--max-quote-age-ms","250"]))

    def call(files=paths,pins=None,zone="UTC"):
        argv=[]
        for i,p in enumerate(files):
            argv.extend((p,h(p.read_bytes()) if pins is None else pins[i]))
        return run(["dotnet",dll,TAG,*argv],zone)

    def proof(request,ledger):
        return h(wire(dict(domain=DOMAIN+"/request",openingNativeLedgerSha256=ledger,request=request)))

    assert h(native(paths[0],ob0["nativeScenario"])) == OPEN == ob0["nativeLedgerSha256"]
    report=ok(call())
    assert h(report)==GOLD and ok(call(zone="America/New_York"))==report
    markers=oracle(json.loads(report), tape0)
    spy=spy_build(d)

    def observe(files):
        return run(["dotnet",spy,dll,*files])

    observed=observe(paths)
    assert observed.returncode==0 and observed.stdout==report and observed.stderr.decode().splitlines()==markers

    def variant(tape=None, quote=quotes, opening=None, plan=None, *, fresh_ledger=False, repair_replies=False):
        files = [d / ext for ext in EXTS]
        qf,of,tf,pf=files
        qf.write_bytes(quote)
        o=deepcopy(ob0 if opening is None else opening)
        t=deepcopy(tape0 if tape is None else tape)
        p=deepcopy(p0 if plan is None else plan)
        o["quoteSha256"]=o["nativeScenario"]["quoteSha256"]=t["quoteSha256"]=p["quoteSha256"]=h(quote)
        if fresh_ledger:o["nativeLedgerSha256"]=h(native(qf,o["nativeScenario"]))
        of.write_bytes(wire(o)+b"\n")
        p["openingSha256"]=t["openingSha256"]=h(of.read_bytes())
        if repair_replies:
            first={}
            for r in t["rows"]:
                if r["request"]:
                    first.setdefault(r["request"]["id"],r["request"])
                if r["reply"]:
                    reply=r["reply"]
                    reply["requestSha256"]=proof(first[reply["requestId"]],o["nativeLedgerSha256"])
                    if e:=reply["execution"]:
                        e["rawQuoteSha256"]=h(quote.splitlines()[e["quoteLine"]-1])
        tf.write_bytes(wire(t)+b"\n")
        p["tapeSha256"]=h(tf.read_bytes())
        pf.write_bytes(wire(p)+b"\n")
        return files

    for name,expected in [
        ("wrong-request","unboundFixtureReply"),("wrong-order","unboundExecutionEvidence"),
        ("wrong-row-pin","unboundExecutionEvidence"),("overfill","executionQuantityExceedsKnownLeaves"),
        ("late","outsideLookupWindow"),("noop","fixtureNoExecutionObserved"),("error","fixtureLookupError"),
        ("nonready","nativeQuoteNotReady"),("missing",None),
    ]:
        t=deepcopy(tape0)
        q=quotes
        r=t["rows"][5]["reply"]
        if name=="wrong-request":r["requestSha256"]="d"*64
        if name=="wrong-order":r["execution"]["orderId"]="other-order"
        if name=="wrong-row-pin":r["execution"]["rawQuoteSha256"]="d"*64
        if name=="overfill":r["execution"]["units"]=3
        if name=="late":
            for x in t["rows"]:
                if x["request"] and x["request"]["id"]=="P1":x["request"]["deadlineTick"] = 1_799_999
        if name in ("noop","error"):
            r["execution"]=None
            r["kind"]="error" if name=="error" else "noExecutionObserved"
        if name=="missing":t["rows"].pop(5)
        if name=="nonready":
            lines=q.splitlines(keepends=True)
            lines[3]=lines[3].replace(b'"marketStatus":"open"',b'"marketStatus":"halted"')
            q=b"".join(lines)
        alt=variant(t,q,fresh_ledger=name=="nonready",repair_replies=name in ("late","nonready"))
        arm=json.loads(ok(call(alt)))["arms"][1]
        attempted=row(arm,"request","P1")
        assert attempted["startedCallback"] and attempted["after"]["totalStarts"]==3
        assert row(arm,"request","P2")["disposition"]=="sharedBudgetExhausted"
        assert footprint(arm["terminalPaper"]) == (3,2)
        assert "P1" in arm["unresolvedProtectedRequests"]
        if expected is None:
            assert "P1" in arm["unansweredProtectedRequests"]
        else:
            tracked=row(arm,"reply","P1")
            assert tracked["disposition"]==expected and tracked["nativeFixtureFill"] is None
            assert tracked["before"]==tracked["after"]
        assert row(arm,"request","P1",last=True)["disposition"]=="duplicateOperation"

    def execution(id_,line,qty=1):
        return dict(id=id_,orderId="working-sell",units=qty,quoteLine=line,rawQuoteSha256=h(quotes.splitlines()[line-1]))

    # An independently authored inbound observation is not an outbound call,
    # even while the same window has exhausted all three protected starts.
    t=deepcopy(tape0)
    t["rows"].append(dict(observerTick=3_300_000,kind="inbound",request=None,reply=None,inbound=execution("N1",5)))
    inbound=json.loads(ok(call(variant(t))))["arms"]
    for a,after in zip(inbound,[(2,1),(1,0)],strict=True):
        r=row(a,"inbound","N1")
        assert r["before"]==r["after"]==dict(totalStarts=3,ordinaryStarts=0) and not r["startedCallback"]
        assert r["disposition"]=="acceptedNativeFixtureExecution" and footprint(a["terminalPaper"])==after

    # Two real protected starts, same timely execution in two separately
    # bound replies. There is still one working leaf after the first, so
    # quantity or terminal-state checks cannot explain the second refusal.
    t=deepcopy(tape0)
    t["rows"][5]["reply"].update(kind="error",execution=None)
    e=execution("SAME",5)
    t["rows"][-1]["reply"].update(kind="execution",execution=e)
    for id_,ex in [("P5",e),("P6",execution("LATER",5))]:
        t["rows"].append(dict(observerTick=3_300_000,kind="reply",request=None,inbound=None,
                              reply=dict(requestId=id_,requestSha256="d"*64,kind="execution",execution=ex)))
    for a in json.loads(ok(call(variant(t,repair_replies=True))))["arms"]:
        assert row(a,"request","P4")["startedCallback"] and row(a,"request","P5")["startedCallback"]
        assert row(a,"reply","P4")["disposition"]=="acceptedNativeFixtureExecution"
        dup = row(a,"reply","P5")
        assert dup["disposition"]=="duplicateExecutionEvidence" and dup["nativeFixtureFill"] is None
        assert footprint(dup["beforePaper"])==footprint(dup["afterPaper"])==(2,1)
        assert row(a,"reply","P6")["disposition"]=="nativeStateChangedSinceLookup"

    # A fill observed for Early cannot be re-aged for a different, later
    # request. Each request must first pass its own source/receipt window,
    # even when the actual execution is already known to the native book.
    def freshness(late_tick, include_early):
        t=deepcopy(tape0)
        t["rows"]=[]
        for id_,tick in [("Early",1_100_000),("Late",late_tick)]:
            t["rows"].append(dict(observerTick=tick,kind="request",reply=None,inbound=None,
                request=dict(id=id_,operation=OP[1],originalTick=tick,targetOrderId="working-sell",deadlineTick=1_900_000)))
        for id_ in (["Early","Late"] if include_early else ["Late"]):
            t["rows"].append(dict(observerTick=1_800_000,kind="reply",request=None,inbound=None,
                reply=dict(requestId=id_,requestSha256="d"*64,kind="execution",execution=execution("E1",4))))
        paths=variant(t,repair_replies=True)
        data=ok(call(paths))
        check=observe(paths)
        assert check.returncode==0 and check.stdout==data
        assert check.stderr.decode().splitlines()==[
            f"actual-start:{reserve}:{id_}:{OP[1]}" for reserve in (0,1) for id_ in ("Early","Late")]
        return json.loads(data)["arms"]

    for t,expected in [(1_700_000,"executionSourceNotStrictlyAfterPriorEvent"),
                       (1_600_000,"executionSourceNotStrictlyAfterPriorEvent"),
                       (1_599_999,"duplicateExecutionEvidence")]:
        for a in freshness(t,True):
            assert row(a,"reply","Early")["disposition"]=="acceptedNativeFixtureExecution"
            later=row(a,"reply","Late")
            assert later["disposition"]==expected and later["nativeFixtureFill"] is None
            assert a["unresolvedProtectedRequests"]==([] if t==1_599_999 else ["Late"])
            assert footprint(a["terminalPaper"])==(2,1)
    for a in freshness(1_700_000,False):
        assert row(a,"reply","Late")["disposition"]=="executionSourceNotStrictlyAfterPriorEvent"
        assert a["unresolvedProtectedRequests"]==["Early","Late"]
        assert footprint(a["terminalPaper"])==(3,2)

    # Final structural fault, coherent pins, no early calls in either branch.
    t=deepcopy(tape0)
    changed=deepcopy(t["rows"][3]["request"])
    changed["deadlineTick"]=3_500_000
    t["rows"].append(dict(observerTick=3_400_000,kind="request",request=changed,reply=None,inbound=None))
    corrupt=variant(t)
    bad(call(corrupt))
    checked=observe(corrupt)
    assert checked.returncode==1 and checked.stderr==b"fixture-refused\n" and not checked.stdout

    # Independently reproduce an otherwise valid native opening whose buy
    # fill already owns the exact future native action ID. Coherently rebind
    # the whole fixture, including all authored reply/request digests. Appending
    # the native collision to either evidence route must now refuse pre-start.
    opened=deepcopy(ob0)
    opened["nativeScenario"]["actions"][1]["id"]="fixture-exec-Tail"
    baseline=variant(opening=opened,fresh_ledger=True,repair_replies=True)
    l=json.loads(ok(call(baseline)))
    assert l["openingNativeLedgerSha256"] != OPEN
    assert [footprint(a["terminalPaper"]) for a in l["arms"]]==[(3,2),(2,1)]
    actual=observe(baseline)
    assert actual.returncode==0 and actual.stderr.decode().splitlines()==markers

    def no_start(files):
        bad(call(files))
        p=observe(files)
        assert p.returncode==1 and p.stderr==b"fixture-refused\n" and not p.stdout

    for candidate in ("Tail","TaIl"):
        for route in ("inbound","reply"):
            t=deepcopy(tape0)
            if route=="inbound":
                t["rows"].append(dict(observerTick=3_500_000,kind="inbound",request=None,reply=None,
                                      inbound=execution(candidate,6)))
            else:
                t["rows"].append(dict(observerTick=3_300_000,kind="reply",request=None,inbound=None,
                    reply=dict(requestId="P5",requestSha256="d"*64,kind="execution",execution=execution(candidate,5))))
            no_start(variant(t,opening=opened,fresh_ledger=True,repair_replies=True))
    for raw_id in ("opening-fill","working-sell","Fixture-Exec-New"):
        t=deepcopy(tape0)
        t["rows"].append(dict(observerTick=3_500_000,kind="inbound",request=None,reply=None,
                              inbound=execution(raw_id,6)))
        no_start(variant(t))

    t=deepcopy(tape0);t["rows"][-1]["reply"]["execution"]=execution("BAD",5)
    bad(call(variant(t)))
    t=deepcopy(tape0);t["rows"][-1]["observerTick"]=1
    bad(call(variant(t)))
    p=deepcopy(p0);p["protectedReserves"]=[0,4]
    bad(call(variant(plan=p)))
    p=deepcopy(p0);p["protectedReserves"]=[0,0]
    bad(call(variant(plan=p)))
    o=deepcopy(ob0);o["nativeLedgerSha256"]="f"*64
    bad(call(variant(opening=o)))
    bad(call(paths,[h(raw[1]),h(raw[0]),h(raw[2]),h(raw[3])]))
    bad(call(paths,["BAD",h(raw[1]),h(raw[2]),h(raw[3])]),2)
    fifo=d/"tape-fifo";os.mkfifo(fifo)
    bad(call([*paths[:2],fifo,paths[3]],[h(r) for r in raw]))
    fifo.unlink();fifo.symlink_to(paths[2])
    bad(call([*paths[:2],fifo,paths[3]],[h(r) for r in raw]))
    dest.write_bytes(report)


if __name__=="__main__":
    assert len(sys.argv)==3
    with TemporaryDirectory(prefix="shared-budget-") as folder:
        verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(folder))
    print("Pinned shared quotas, actual fixture starts, retained inbound path, and one native execution per evidence ID.")
