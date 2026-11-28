"""Check synthetic response admissibility through the actual no-provider CLI."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_strategy_exit_audit import check, good, run

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT/"fixtures/synthetic-probability-receipts-v1.json"
MODE = "probability-receipt-rehearsal"
PIN = "1960947e816e2ad8fe3db731d7da72405de44a74eb0c43f4e576c75b27df52fc"


def verify(dll, evidence):
    fixture_raw = FIXTURE.read_bytes(); src = json.loads(fixture_raw)
    proc = run(dll, MODE, FIXTURE); report=good(proc)
    check(sha256(proc.stdout).hexdigest()==PIN and run(dll,MODE,FIXTURE,"America/New_York").stdout==proc.stdout, "frozen bytes")
    check(report["syntheticOnly"] and not report["tradingAuthority"] and not report["calibrationMeasured"] and
          report["snapshotSha256"]==sha256(src["snapshotUtf8"].encode()).hexdigest() and
          report["origin"]=="observer-receipt" and report["horizonTicks"]==20 and report["maxSourceAgeTicks"]==15,
          "wrong fixture identity or implied authority")
    expected = {
        "valid-edge": ("valid",None), "equal-tops": ("valid",None), "late-at": ("valid","lateReceipt"),
        "late-after": ("valid","lateReceipt"), "future-hidden": ("not-observed","notObservedAtAsOf"),
        "missing": ("not-observed","missingAtDeadline"), "before-request": ("valid","receiptBeforeRequest"),
        "stale": ("valid","staleSource"), "uncalibrated": ("valid","incompatibleCalibrationFixture"),
        "bad-input": ("valid","identityMismatch"), "malformed": ("invalid","invalidPayload"),
        "bad-sum": ("invalid","invalidDistribution"), "profile-before": ("valid","incompatibleCalibrationFixture"),
        "profile-start": ("valid",None), "profile-last": ("valid",None), "profile-end": ("valid","incompatibleCalibrationFixture"),
    }
    for outer, r in zip(src["cases"],report["cases"],strict=True):
        check(r["requestId"]==outer["requestId"] and (r["distributionState"],r["abstainReason"])==expected[r["requestId"]],
              (outer["requestId"],r))
        capture=outer["capture"]
        visible=capture is not None and capture["observerReceivedTick"]<=outer["asOfTick"]
        t=capture["observerReceivedTick"] if visible else None
        check(r["observerReceivedTick"]==t and r["observedPayloadSha256"]==
              (sha256(capture["rawPayload"].encode()).hexdigest() if visible else None),"look-ahead or altered capture")
        check(r["latencyTicks"]==(t-outer["requestTick"] if visible and t>=outer["requestTick"] else None)
              and r["sourceAgeTicks"]==(t-outer["sourceAvailableTick"] if visible and t>=outer["sourceAvailableTick"] else None),
              "latency conflated with input age")
        eligible=r["abstainReason"] is None
        check(r["evidenceStatus"]==("eligibleSyntheticEvidence" if eligible else "abstain") and r["evidencePpm"]==
              (json.loads(capture["rawPayload"])["distributionPpm"] if eligible else None),"abstention published ppm")
    if evidence:
        with (evidence/"probability-receipt.json").open("xb") as out: out.write(proc.stdout)

    with TemporaryDirectory() as d:
        work=Path(d); path=work/"case.json"
        def invoke(value):
            path.write_bytes(value if isinstance(value,bytes) else json.dumps(value).encode())
            return run(dll,MODE,path)
        def case_at(i=0):
            b=deepcopy(src); b["cases"]=[b["cases"][i]];return b,b["cases"][0]
        def assert_row(b,reason,state):
            r=good(invoke(b))["cases"][0]
            check(r["abstainReason"]==reason and r["distributionState"]==state and
                  (r["evidencePpm"] is not None)==(reason is None),r)
            return r
        def reject(change):
            b=deepcopy(src)
            if isinstance(change,bytes):b=change
            else:change(b)
            p=invoke(b)
            check(p.returncode==1 and not p.stdout and b"Probability receipt rehearsal failed" in p.stderr,p.stderr)

        b,r=case_at(4)
        a=invoke(b).stdout
        r["capture"]["rawPayload"]=json.dumps(dict(privateUnexpectedFuture="changed"))
        check(good(invoke(b)) and invoke(b).stdout==a,"future content leaked even through whole report hash")
        r["capture"]["observerReceivedTick"]=1_000_000
        check(invoke(b).stdout==a,"future receipt leaked")
        r["capture"]=None
        check(invoke(b).stdout==a,"missing and future diverged at same as-of")
        # Inclusive historical observation is separate from an exclusive decision deadline.
        b,r=case_at()
        r["asOfTick"]=108; assert_row(b,"notObservedAtAsOf","not-observed")
        r["asOfTick"]=109; assert_row(b,None,"valid")
        r["sourceAvailableTick"]=94
        check(assert_row(b,None,"valid")["sourceAgeTicks"]==15,"exact age limit rejected")
        r["sourceAvailableTick"]=93; assert_row(b,"staleSource","valid")
        b,r=case_at();r["capture"]["observerReceivedTick"]=100
        check(assert_row(b,None,"valid")["latencyTicks"]==0,"equal request receipt rejected")
        r["capture"]["observerReceivedTick"]=99;assert_row(b,"receiptBeforeRequest","valid")
        for tick,reason in [(109,None),(110,"lateReceipt"),(111,"lateReceipt")]:
            b,r=case_at();r["capture"]["observerReceivedTick"]=tick;r["asOfTick"]=tick
            assert_row(b,reason,"valid")
        for key,value in [("requestId","previous-run"),("schemaVersion",2),("task","wrong-task"),("basis","wrong-basis"),
                          ("origin","source-time"),("prompt","edited"),("artifact","edited"),("instrument","REAL"),
                          ("side","short"),("horizonTicks",19),("inputSha256","1"*64)]:
            b,r=case_at(); p=json.loads(r["capture"]["rawPayload"]);p[key]=value;r["capture"]["rawPayload"]=json.dumps(p)
            assert_row(b,"identityMismatch","valid")
        # Sender clocks cannot outrank the observer's strict deadline, even with malformed nested fields.
        b,r=case_at();p=json.loads(r["capture"]["rawPayload"]);p["senderClock"]=1;r["capture"]["rawPayload"]=json.dumps(p)
        assert_row(b,"invalidPayload","valid")
        r["capture"]["observerReceivedTick"]=110;r["asOfTick"]=110;assert_row(b,"lateReceipt","valid")

        for x in ["600000.0","6e5","-1",'"600000"', "600001", "599999", "1000001","true","null"]:
            b,r=case_at();r["capture"]["rawPayload"]=r["capture"]["rawPayload"].replace('"targetFirst":600000','"targetFirst":'+x)
            assert_row(b,"invalidDistribution","invalid")
        b,r=case_at();r["capture"]["rawPayload"]=r["capture"]["rawPayload"].replace('"timeout":100000',
                    '"timeout":100000,"timeout":100000')
        assert_row(b,"invalidPayload","invalid")
        # The outer fixture validly captures literal inner Unicode escapes. One broken nested
        # object cannot abort or contaminate another already captured valid response.
        for key in ["targetFirst", "requestId", "distributionPpm"]:
            case_set=deepcopy(src)
            packet=case_set["cases"][0]["capture"]
            packet["rawPayload"]=packet["rawPayload"].replace('"'+key+'"',json.dumps(chr(0xD800)))
            check('\\ud800' in packet["rawPayload"], "missing literal surrogate mutation")
            found=good(invoke(case_set))["cases"]
            check(found[0]["observedPayloadSha256"]==sha256(packet["rawPayload"].encode()).hexdigest()
                  and found[0]["abstainReason"]=="invalidPayload" and found[0]["evidencePpm"] is None
                  and found[0]["distributionState"]=="invalid"
                  and found[1:]==report["cases"][1:], "inner malformed Unicode escaped domain or erased valid neighbor")
        for dup in ["{}", "[]", "{", " "]:
            b,r=case_at();r["capture"]["rawPayload"]=dup;assert_row(b,"invalidPayload","invalid")
        b,r=case_at();r["capture"]["rawPayload"]=r["capture"]["rawPayload"].ljust(4096," ")
        assert_row(b,None,"valid")
        r["capture"]["rawPayload"]+=" ";assert_row(b,"invalidPayload","invalid")
        for s in [lambda b:b.update(snapshotUtf8=b["snapshotUtf8"]+" "),
                  lambda b:b.update(snapshotSha256="2"*64),
                  lambda b:b["cases"][-1].update(sourceAvailableTick=111),
                  lambda b:b["cases"][-1].update(asOfTick=0),
                  lambda b:b["cases"][-1].update(deadlineTick=b["cases"][-1]["requestTick"]),
                  lambda b:b["cases"][-1].update(requestId=b["cases"][0]["requestId"]),
                  lambda b:b["cases"][-1]["capture"].update(observerReceivedTick=-1),
                  lambda b:b["cases"][-1].update(orderId="not-a-broker")]:
            reject(s)
        reject(fixture_raw.replace(b'"schemaVersion": 1',b'"schemaVersion": 1, "schemaVersion": 1',1))
        check(good(invoke(fixture_raw.ljust(131072,b" ")))["cases"]==report["cases"],"exact byte limit")
        reject(fixture_raw.ljust(131073,b" "))
        b,r=case_at()
        b["cases"]=[dict(r,requestId=f"only{i}",capture=None) for i in range(64)]
        check(len(good(invoke(b))["cases"])==64,"exact row bound")
        b["cases"].append(dict(r,requestId="too-many",capture=None))
        reject(lambda x:x.update(cases=b["cases"]))
        p=subprocess.run(["dotnet",dll,MODE],capture_output=True,timeout=10)
        check(p.returncode==2 and not p.stdout and b"Usage: Egm.Replay probability-receipt" in p.stderr,"usage")
        legacy=work/MODE;legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes());args=["--max-quote-age-ms","250"]
        check(subprocess.check_output(["dotnet",dll,MODE,*args],cwd=work,timeout=10)==
              subprocess.check_output(["dotnet",dll,legacy,*args],timeout=10),"legacy replay shadowed")
    print(f"PASS: synthetic typed distribution admission, causal as-of visibility, strict observer deadline; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
