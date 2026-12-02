"""Scope-limited authored offline verifier. Not an app or cloud-continuity test."""
import csv
import ctypes
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT/"fixtures/synthetic-walk-forward-v1"
ORACLE = ROOT/"tests/synthetic-walk-forward-v1/independent"
PYTHON = "/usr/bin/python3"
WRAPPER = ROOT/"ops/strategy_walk_forward.py"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wire(obj):
    return (json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)+"\n").encode("ascii")


def lines(path):
    with path.open(encoding="ascii",newline="") as stream:
        return list(csv.DictReader(stream,delimiter="\t"))


def put(out, leaf, raw):
    with (out/leaf).open("xb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def number(x):
    return None if x=="-" else int(x)


class OwnedFileOpens:
    """Physical evidence of opens for an exact, stable controlled file roster.

    Watch opens on regular files, not on directories (recursive directory
    inspection can produce unrelated events). IN_OPEN can coalesce; only
    prove observed at least once or no event in this isolated interval.
    """
    MASK=0x20

    def __init__(self, roles):
        libc=ctypes.CDLL(None,use_errno=True)
        libc.inotify_init1.argtypes=(ctypes.c_int,)
        libc.inotify_add_watch.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_uint32)
        self.fd=libc.inotify_init1(os.O_CLOEXEC|os.O_NONBLOCK)
        assert self.fd>=0
        self.bind={}
        try:
            for role in roles:
                p=DATA/role
                a=p.lstat()
                assert p.resolve(strict=True)==p and stat.S_ISREG(a.st_mode) and a.st_nlink==1
                watched=libc.inotify_add_watch(self.fd,os.fsencode(p),self.MASK)
                assert watched>0 and watched not in self.bind
                self.bind[watched]=role
        except BaseException:
            self.close()
            raise

    def events(self):
        out=[]
        for _ in range(8):
            try:
                data=os.read(self.fd,8192)
            except BlockingIOError:
                return out
            assert data and len(data)%16==0
            for pos in range(0,len(data),16):
                wd,mask,cookie,n=struct.unpack_from("iIII",data,pos)
                assert wd in self.bind and mask==self.MASK and cookie==n==0
                out.append(self.bind[wd])
        raise ValueError("unexpected observer event bound")

    def close(self):
        os.close(self.fd)


def witness(argv, out, watched, expected):
    start=time.monotonic_ns()
    watch=OwnedFileOpens(watched)
    try:
        actual=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              cwd=ROOT,close_fds=True,timeout=20,check=False)
        physical=watch.events()
    finally:
        watch.close()
    end=time.monotonic_ns()
    # Persist first, including discrepancy; no pass through a partial test.
    put(out,"stdout",actual.stdout)
    put(out,"stderr",actual.stderr)
    put(out,"obs.json",wire(dict(argv=argv,observedFileOpens=physical,
               expectedFileOpens=sorted(expected),startedMonoNs=start,endedMonoNs=end,
               exit=actual.returncode,outerDualEof=True,stdoutSha256=sha(actual.stdout),stderrSha256=sha(actual.stderr))))
    assert set(physical)==expected,(out.name,physical,expected)
    assert not actual.stderr and actual.stdout.count(b"\n")==1 and len(actual.stdout)<=64<<10
    decoded=json.loads(actual.stdout)
    assert set(r for r in decoded["roleOpenAttempts"] if r.startswith(("native/","observers/")))==expected
    return actual.returncode,decoded


def check_row(visible,expected):
    a=visible["selected"]; bases=visible["baselines"]; vals=[a["resolvedNetCents"],
                  bases["fixedEntry"]["resolvedNetCents"],bases["noTrade"]["resolvedNetCents"]]
    numbers=[number(expected[k]) for k in ("selectedNetCents","fixedNetCents","noTradeNetCents")]
    assert vals==numbers
    assert [vals[0]-x if vals[0] is not None and x is not None else None for x in vals[1:]]==[
        number(expected["selectedMinusFixedCents"]),number(expected["selectedMinusNoTradeCents"])]
    assert (a["attempted"],visible["abstained"],visible["selectedArm"])==(
        expected["attempted"]=="true",expected["abstained"]=="true",expected["chosen"])


def reconcile_test(resp, case, tables, totals):
    expected=[x for x in tables if x["profile"]==case]
    assert len(resp["windows"])==len(expected)
    for visible, row in zip(resp["windows"],expected,strict=True):
        assert visible["windowId"]==row["window"]
        check_row(visible,row)
    for expected in (r for r in totals if r["profile"]==case):
        ex=resp["comparisons"][expected["baseline"]]
        ids=lambda x:[] if x=="-" else x.split(",")
        # Exact null remains distinct from genuine resolved zero.
        assert ex==dict(windows=int(expected["windows"]),matched=int(expected["pairs"]),
                        matchedOnlyCents=number(expected["pairedOnlyCents"]),completeCents=number(expected["completeCents"]),
                        selectedHeld=ids(expected["selectedHeldIds"]),baselineHeld=ids(expected["baselineHeldIds"]))


def physical_argv(ap,ah,phase,key,plan,pins=()):
    return [PYTHON,"-I","-B",str(WRAPPER),phase,str(ap),ah,key,plan,*pins]


def run():
    assert sys.flags.isolated and sys.dont_write_bytecode and len(sys.argv)==4
    ap,ah,out=Path(sys.argv[1]),sys.argv[2],Path(sys.argv[3])
    assert ap.is_absolute() and out.is_absolute() and out.resolve(strict=True)==out and not any(out.iterdir())
    config=ap.read_bytes();assert sha(config)==ah
    auth=json.loads(config); work=Path(auth["work"])
    assert work.resolve(strict=True)==work and all(not any((work/phase).iterdir()) for phase in ("fit","test"))
    order=lines(DATA/"phase-cases.tsv"); expect=lines(ORACLE/"fold-comparisons.tsv"); totals=lines(ORACLE/"cohort-net.tsv")
    assert len(order)==22
    # The actual main path advances fit1 -> test1 -> fit2 -> test2.
    # All other profiles are distinct disposable controls, never feedback.
    primary=(("fit","fit-a"),("test","e1"),("fit","fit-b"),("test","e2"))
    ordering={(r["scope"],r["case"]):r for r in order}
    order=[ordering[k] for k in primary]+[r for r in order if (r["scope"],r["case"]) not in primary]
    all_payloads=tuple(f.relative_to(DATA).as_posix() for family in ("native","observers")
                       for f in sorted((DATA/family).iterdir()))
    assert len(all_payloads)==26
    plans={}
    for phase in ("fit","test"):
        for f in (DATA/(phase+"-plans")).iterdir():
            b=f.read_bytes(); plans[(phase,f.stem)]=(sha(b),json.loads(b))
    assert len(plans)==22
    fit_seals={}
    results={}
    native_children=0
    phy_feedback=None
    withheld={"observationAtOrAfterCutoff","observationUnavailable","labelSupportInEmbargo","malformedRequiredInput",
              "roleRosterConflicts","developmentEvidenceAlias"}
    for r in order:
        phase,key= r["scope"],r["case"]
        pin, plan=plans[phase,key]
        exp=set()
        if phase=="fit":
            if plan["observationReceipts"] is not None and key!="fit-b-e1-feedback":
                exp.add(plan["observationReceipts"]["role"])
            if plan["nativeInput"] is not None and r["result"] not in (withheld-{"malformedRequiredInput"}):
                exp.add(plan["nativeInput"]["role"])
            pins=()
        else:
            if plan["nativeInput"] is not None and r["result"]!="roleRosterConflicts":
                exp.add(plan["nativeInput"]["role"])
            prior=Path(plan["expectedFitPlan"]["role"]).stem
            pins=fit_seals[prior]
        d=out/key;d.mkdir(mode=0o700)
        rc,resp=witness(physical_argv(ap,ah,phase,key,pin,pins),d,all_payloads,exp)
        assert resp["syntheticOnly"] is True and resp["marketPerformanceClaim"] is False
        invoked=bool(int(r["nativeChildren"]))
        assert resp["nativeInvocationAttempted"] is invoked and resp["nativeWaitObserved"] is invoked
        native_children+=int(invoked)
        negative=r["result"] in withheld
        choice=r["fitSeal"]
        fit_result=(phase=="fit" and choice!="-")
        assert rc==(1 if negative else 0)
        assert resp["status"]==("fitted" if fit_result else r["result"])
        saved=work/phase/key
        if invoked:
            t=(saved/"native-terminal.json").read_bytes()
            physical=json.loads(t)
            assert physical["physicalBothEof"] is True and physical["stop"] is None and physical["exit"]==0
            assert physical["stderrBytes"]==0
            assert all(physical[name+"Sha256"]==sha((saved/("native."+name)).read_bytes()) for name in ("stdout","stderr"))
        if phase=="fit":
            if fit_result:
                fields=r["result"].split(";"); dec=resp["fitDecision"]
                assert dec==dict(trainingWindowCount=int(fields[2].split("/")[1]),totalsCents={"p1":int(fields[0]),"p2":int(fields[1])},
                                 selectedPolicy=choice,exactTie=len(fields)==4)
                fits=(resp["fitSealSha256"],resp["nativeTerminalSha256"]);fit_seals[key]=fits
                assert [sha((saved/n).read_bytes()) for n in ("fit-seal.json","native-terminal.json")]==list(fits)
            else:
                assert "fitDecision" not in resp and not (saved/"fit-seal.json").exists()
            if key=="fit-b-e1-feedback":
                phy_feedback=resp
                assert resp["roleOpenAttempts"]==["fit-plans/fit-b-e1-feedback.json","calendar/canonical.json"]
                assert not saved.exists()
        elif not negative:
            assert resp["selectedPolicy"]==choice
            reconcile_test(resp,key,expect,totals)
            durable=(saved/"test-result.json").read_bytes()
            assert resp["testResultSha256"]==sha(durable)
            results[key]=resp
        else:
            assert not (saved/"test-result.json").exists()
    assert native_children==11 and len(fit_seals)==6 and len(results)==5 and phy_feedback is not None
    for key in ("e1-exit-at-deadline","e1-exit-one-tick-after"):
        assert [(i["windowId"],i["observationSha256"],i["selectedArm"]) for i in results["e1"]["windows"]]==[
          (i["windowId"],i["observationSha256"],i["selectedArm"]) for i in results[key]["windows"]]
    # Additional pre-open/retry controls: neither a supplied wrong fit digest
    # nor a repeated already spent exact paid phase is another evaluation.
    extra=(("mismatched-fit","e1",("0"*64,fit_seals["fit-a"][1]),"independentFitPinMismatch"),
           ("missing-fit-pin","e2",("-",fit_seals["fit-b"][1]),"independentFitProofRequired"),
           ("wrong-fold-witness","e2",fit_seals["fit-a"],"independentFitPinMismatch"),
           ("spent-test","e1",fit_seals["fit-a"],"unavailableOrSpent"))
    for key,test_case,pins,expected in extra:
        p,_=plans["test",test_case]
        d=out/key;d.mkdir(mode=0o700)
        rc,resp=witness(physical_argv(ap,ah,"test",test_case,p,pins),d,all_payloads,set())
        assert rc==1 and resp["status"]==expected
        assert resp["nativeInvocationAttempted"] is False and resp["nativeWaitObserved"] is False
    put(out,"summary.json",wire(dict(fitCases=14,testCases=8,physicalNativeChildren=11,fitSeals=6,
              testResults=5,additionalNoOpenCases=4,f2E1FeedbackPreOpenRefused=True,actualMarketEvidence=False)))
    sys.stdout.buffer.write((out/"summary.json").read_bytes())


if __name__=="__main__":
    run()
