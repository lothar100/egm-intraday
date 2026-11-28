"""Drive the barrier labeler and fixed teaching Brier score through their public CLIs."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_barrier_labels import cmd, PLAN, STUDY, MODE as LABEL, PIN as LABEL_PIN
from verify_strategy_exit_audit import check, good

ROOT=Path(__file__).resolve().parents[1]
FORECAST=ROOT/"fixtures/synthetic-barrier-forecasts-v1.json"
MODE="synthetic-brier-score"
PIN="c6bb334fb15fb55339196ab471e62493f53e50f347962b91ae7e3009847969a6"
CLASSES=["TARGET_FIRST","STOP_FIRST","TIMEOUT"]
KEYS=["targetFirst","stopFirst","timeout"]
REF=[250_000,250_000,500_000]
S=1_000_000


def oracle(rows, forecasts, labels):
    case={r["id"]:r for r in forecasts["forecastRows"]}
    label={r["id"]:r for r in labels["labels"]}
    check([r["id"] for r in rows["sessions"]]==[r["id"] for r in labels["labels"]],"case omission/order")
    def score(f,tag):
        onehot=[int(tag==x)*S for x in CLASSES]
        return sum((p-v)**2 for p,v in zip(f,onehot,strict=True))
    for r in rows["sessions"]:
        l=label[r["id"]]
        f=case[r["id"]]["distributionPpm"]
        tag=l["label"]
        scored=f is not None and tag is not None
        coverage=("scored" if scored else "resolvedAbstained" if tag is not None else
                  "unresolvedEligible" if f is not None else "unresolvedAbstained")
        check(r["label"]==tag and r["labelReason"]==l["reason"] and r["forecastPpm"]==f and
              r["split"]==l["split"] and r["observerResponseOffsetTicks"]==l["observerResponseOffsetTicks"]
              and r["coverage"]==coverage and r["forecastBrierNumerator"]==
              (score([f[k] for k in KEYS],tag) if scored else None)
              and r["referenceBrierNumerator"]==(score(REF,tag) if scored else None), "nonmatched score or invented label")
    for h in [rows["overall"],*rows["splits"]]:
        total=[r for r in rows["sessions"] if h["split"] in ("all",r["split"])]
        scored=[r for r in total if r["coverage"]=="scored"]
        check(h["sessionCount"]==len(total) and all(h[k]==sum(r["coverage"]==k for r in total)
              for k in ("scored","resolvedAbstained","unresolvedEligible","unresolvedAbstained")),"coverage tally")
        den=len(scored)*S*S
        check(h["matchedDenominator"]==den and h["forecastMean"]==
              (dict(numerator=sum(r["forecastBrierNumerator"] for r in scored),denominator=den) if den else None) and
              h["referenceMean"]==(dict(numerator=sum(r["referenceBrierNumerator"] for r in scored),denominator=den) if den else None),
              "wrong matched denominator or averaging factor")
        check([r["count"] for r in h["resolvedClassCounts"]]==[sum(x["label"]==k for x in total) for k in CLASSES]
              and [r["count"] for r in h["scoredClassCounts"]]==[sum(x["label"]==k for x in scored) for k in CLASSES],
              "invented class counts")


def verify(dll, evidence):
    input_raw=FORECAST.read_bytes(); original=json.loads(input_raw)
    generated=cmd(dll,[LABEL,STUDY,PLAN]); labels=good(generated)
    check(sha256(generated.stdout).hexdigest()==LABEL_PIN,"not the actual barrier report")
    with TemporaryDirectory() as name:
        work=Path(name); f=work/"forecast.json"; l=work/"label.json";l.write_bytes(generated.stdout)
        p=cmd(dll,[MODE,FORECAST,l]); report=good(p)
        check(sha256(p.stdout).hexdigest()==PIN and cmd(dll,[MODE,FORECAST,l],"America/New_York").stdout==p.stdout,
              "frozen reference or time-zone stability")
        check(report["syntheticOnly"] and not report["rankingsComputed"] and not report["calibrationMeasured"] and
              not report["modelExecuted"] and report["barrierReportSha256"]==LABEL_PIN and
              report["forecastSha256"]==sha256(input_raw).hexdigest() and
              [report["referencePpm"][k] for k in KEYS]==REF and report["scalePerScoredSession"]==S*S, "wrong method or claims")
        oracle(report,original,labels)
        h=report["overall"]
        check([h[k] for k in ("scored","resolvedAbstained","unresolvedEligible","unresolvedAbstained")]==[6,1,8,1]
              and [x["count"] for x in h["scoredClassCounts"]]==[3,1,2] and
              h["forecastMean"]==dict(numerator=3_880_000_000_000,denominator=6_000_000_000_000) and
              h["referenceMean"]==dict(numerator=4_250_000_000_000,denominator=6_000_000_000_000), "frozen independent oracle")
        if evidence:
            with (evidence/"synthetic-brier.json").open("xb") as out:out.write(p.stdout)

        def run(value):
            f.write_bytes(value if isinstance(value,bytes) else json.dumps(value).encode())
            return cmd(dll,[MODE,f,l])
        def bad(m,marker=b""):
            p=run(m)
            check(p.returncode==1 and not p.stdout and b"Synthetic Brier score failed" in p.stderr and marker in p.stderr,p.stderr)
        def mutate(change):
            b=deepcopy(original);change(b);return b
        edited=deepcopy(labels);edited["labels"][0]["label"]="STOP_FIRST"
        raw=json.dumps(edited).encode();l.write_bytes(raw)
        bad(original,b"differs from the exact")
        bad(mutate(lambda b:b.update(barrierReportSha256=sha256(raw).hexdigest())),b"evidence pins")
        l.write_bytes(generated.stdout)
        for edit in [lambda b:b["forecastRows"].pop(),
                     lambda b:b["forecastRows"][-1].update(id=b["forecastRows"][0]["id"]),
                     lambda b:b["forecastRows"][-1].update(id="foreign"),
                     lambda b:b["forecastRows"][-1].update(observerResponseOffsetTicks=20_000_001),
                     lambda b:b["forecastRows"][-1].update(observerResponseOffsetTicks=19_999_999),
                     lambda b:b["forecastRows"][-1].pop("distributionPpm"),
                     lambda b:b["forecastRows"][0]["distributionPpm"].update(targetFirst=500_001),
                     lambda b:b["forecastRows"][0]["distributionPpm"].update(targetFirst=-1),
                     lambda b:b["forecastRows"][0]["distributionPpm"].update(targetFirst=1_000_001),
                     lambda b:b["forecastRows"][0]["distributionPpm"].update(targetFirst="500000"),
                     lambda b:b["forecastRows"][0]["distributionPpm"].update(targetFirst=500000.0),
                     lambda b:b["forecastRows"][0]["distributionPpm"].update(extra=0),
                     lambda b:b.update(studySha256="0"*64),
                     lambda b:b.update(planSha256="0"*64),
                     lambda b:b.update(barrierProtocol="obsolete"),
                     lambda b:b.update(referencePpm=dict(targetFirst=500_000,stopFirst=300_000,timeout=200_000))]:
            bad(mutate(edit))
        bad(input_raw.replace(b'"targetFirst": 500000',b'"targetFirst": 500000,"targetFirst": 500000',1))
        bad(input_raw.replace(b'"targetFirst": 500000',b'"targetFirst": 5e5',1))
        bad(input_raw.replace(b'"targetFirst": 500000',b'"targetFirst": -0',1))
        check(good(run(input_raw.ljust(32768,b" ")))["overall"]==h,"exact input bin bound")
        bad(input_raw.ljust(32769,b" "))
        b=mutate(lambda b:[r.update(distributionPpm=None) for r in b["forecastRows"]])
        empty=good(run(b));oracle(empty,b,labels)
        check(empty["overall"]["matchedDenominator"]==0 and empty["overall"]["forecastMean"] is None and
              empty["overall"]["referenceMean"] is None and empty["overall"]["resolvedAbstained"]==7 and
              empty["overall"]["unresolvedAbstained"]==9,"empty subset became zero-skill evidence")
        b=mutate(lambda b:b["forecastRows"][0].update(distributionPpm=dict(targetFirst=S,stopFirst=0,timeout=0)))
        perfect=good(run(b));oracle(perfect,b,labels);check(perfect["sessions"][0]["forecastBrierNumerator"]==0,"exact zero")
        b=mutate(lambda b:b["forecastRows"][0].update(distributionPpm=dict(targetFirst=0,stopFirst=S,timeout=0)))
        wrong=good(run(b));oracle(wrong,b,labels);check(wrong["sessions"][0]["forecastBrierNumerator"]==2*S*S,"exact two")
        b=mutate(lambda b:b["forecastRows"].reverse());rev=good(run(b));oracle(rev,b,labels)
        check(rev["sessions"]==report["sessions"],"joined by position instead of identity")
        p=cmd(dll,[MODE]); check(p.returncode==2 and not p.stdout and b"Usage: Egm.Replay synthetic-brier-score" in p.stderr,"usage")
        legacy=work/MODE;legacy.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes());args=["--max-quote-age-ms","250"]
        p=cmd(dll,[MODE,*args],cwd=work);q=cmd(dll,[legacy,*args])
        check(p.returncode==q.returncode==0 and p.stdout==q.stdout and b'"line":1' in p.stdout,"legacy replay")
    print(f"PASS: matched synthetic Brier numerators, complete coverage, strict label identity; SHA-256 {PIN}")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
