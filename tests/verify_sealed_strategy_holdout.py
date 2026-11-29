"""Trace actual local seal, durable claim, one evaluator, and aggregate-only replay."""
from copy import deepcopy
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"fixtures"
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/"ops"))
import sealed_strategy_holdout as phase

APP=ROOT/"ops/sealed_strategy_holdout.py"
FROZEN={r:FIX/f"synthetic-sealed-phase-{r}.json" for r in ("calendar","development","holdout")}
ERROR=b"Synthetic sealed holdout refused or did not finalize.\n"
NATIVE_ERROR=b"Synthetic sealed strategy phase refused: invalid or unavailable fixture evidence.\n"
REPORT_PIN="1d6128043f6ab69558f05e53f114aff48b94a7168a07e954db3bf70e74c3296b"
DRIVER=r"""
import errno,fcntl,os,signal,subprocess,sys
from pathlib import Path
app=Path(sys.argv[1]);sys.argv=sys.argv[1:];sys.path.insert(0,str(app.parent))
from sealed_strategy_holdout import main, LOCK, CLAIM, RESULT
import sealed_strategy_holdout as module
paths={k:Path(os.environ['SPY_'+k]) for k in ('hidden','store','log')}
stop=os.environ.get('SPY_stop',''); fail=os.environ.get('SPY_fail','')
raw_open,raw_stat,raw_sync,raw_link,raw_write,raw_lock,raw_popen=(
    os.open,os.stat,os.fsync,os.link,os.write,fcntl.flock,subprocess.Popen)
slot=None
def mark(msg):
    out=raw_open(paths['log'],os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
    try:raw_write(out,(msg+'\n').encode())
    finally:os.close(out)
    if msg==stop:os.kill(os.getpid(),signal.SIGSTOP)
    if msg==fail:raise OSError(errno.EIO,'test-only injected failure')
def actual(fd):
    try:return Path(os.readlink('/proc/self/fd/'+str(fd)))
    except OSError:return None
def destination(name,fd):
    if not isinstance(name,(str,Path)):return None
    return (actual(fd)/name) if fd is not None else Path(name).absolute()
def opened(name,*a,**kw):
    loc=destination(name,kw.get('dir_fd'))
    if loc==paths['hidden']:mark('hidden-open-attempt')
    if loc==paths['store']/RESULT:mark('result-open-attempt')
    p=raw_open(name,*a,**kw)
    if loc==paths['hidden']:mark('hidden-opened')
    return p
def statted(name,*a,**kw):
    loc=destination(name,kw.get('dir_fd'))
    if loc==paths['hidden']:mark('hidden-stat')
    return raw_stat(name,*a,**kw)
def synced(fd):
    loc=actual(fd)
    how=None
    if loc is not None and loc.parent==paths['store'] and loc.name.startswith('.pending-'):how='pending-file-synced'
    elif loc==paths['store']:how='store-synced-'+(slot or 'before')
    elif loc==paths['store'].parent:how='parent-synced-'+(slot or 'before')
    if fail=='before-'+str(how):mark(fail)
    answer=raw_sync(fd)
    if how:mark(how)
    return answer
def linked(src,dst,*a,**kw):
    global slot
    loc=destination(dst,kw.get('dst_dir_fd'))
    if loc is not None and loc.parent==paths['store']:mark('before-link-'+loc.name)
    result=raw_link(src,dst,*a,**kw)
    if loc is not None and loc.parent==paths['store']:
        slot=loc.name
        mark('linked-'+slot)
    return result
def locked(fd,*a,**kw):
    loc=actual(fd)
    prefix=None
    if loc==paths['store']/LOCK:
        s=os.fstat(fd); prefix=f'lock-{s.st_dev}-{s.st_ino}'
        mark(prefix+'-waiting')
    r=raw_lock(fd,*a,**kw)
    if prefix:mark(prefix+'-acquired')
    return r
def started(argv,*a,**kw):
    if len(argv)>3 and argv[2]=='strategy-sealed-phase':
        role=argv[3]
        mark('launch-'+role)
        assert argv[4]=='input.json' and argv[6]=='calendar.json'
        assert {i.name for i in Path(kw['cwd']).iterdir()}==set(module.BUILD)|{'input.json','calendar.json'}
        assert kw.get('pass_fds',())==() and kw['stdin']==subprocess.DEVNULL
    else:role=None
    p=raw_popen(argv,*a,**kw)
    if role=='holdout' and os.environ.get('SPY_timeout')=='yes':
        os.kill(p.pid,signal.SIGSTOP)
        mark('stopped-native-holdout')
    return p
def written(fd,data):
    if fd==1:mark('about-output')
    return raw_write(fd,data)
os.open,os.stat,os.fsync,os.link,os.write,fcntl.flock,subprocess.Popen=opened,statted,synced,linked,written,locked,started
if os.environ.get('SPY_timeout')=='yes': module.TIME_LIMIT=250
raise SystemExit(main())
"""


def sha(data):
    return phase.sha(data)


def wire(data):
    return phase.wire(data)


def decoded(path):
    return json.loads(path.read_bytes())


def normal(p,expected=0):
    assert p.returncode==expected,(p.returncode,p.stdout[:180],p.stderr)
    if expected:
        assert not p.stdout
    else:
        assert not p.stderr and p.stdout.endswith(b"\n")
    return p.stdout


def shell(args,expected=0):
    return normal(subprocess.run(args,capture_output=True,timeout=20),expected)


def result_pairs(report):
    return [(row["baseline"],row["matchedResolvedSessions"],row["unresolvedSessions"],
             row["matchedNetDifference"],row["completeNetDifference"]) for row in report["comparisons"]]


def old_oracle(document,role):
    sessions=[s for s in document["sessions"] if s["split"]==("dev" if role=="development" else "eval")]
    r=[]
    for baseline in ("fixedEntry","noTrade"):
        all_values=[]
        for s in sessions:
            m={a["arm"]:a["resolvedNet"] for a in s["arms"]}
            if m["trailingBid"] is not None and m[baseline] is not None:
                all_values.append(m["trailingBid"]-m[baseline])
        matched=len(all_values)
        value=f"{sum(all_values):.2f}" if matched else None
        r.append((baseline,matched,len(sessions)-matched,value,value if matched==len(sessions) else None))
    return r


def run(release, dest, work):
    host=Path(shutil.which("dotnet")).resolve(strict=True)
    dll=release/"Egm.Replay.dll"
    release_pin=phase.release_pin({n:dict(sha256=sha((release/n).read_bytes())) for n in phase.BUILD})
    driver=work/"trace.py";driver.write_text(DRIVER)
    processes=[]
    serial=0

    def bundle(name,*,cal=None,dev=None,holdout=None,pchange=None):
        paths={r:work/f"{name}-{r}.json" for r in (*FROZEN,"profile")}
        for role,override in (("calendar",cal),("development",dev),("holdout",holdout)):
            data=FROZEN[role].read_bytes() if override is None else override if isinstance(override,bytes) else wire(override)
            paths[role].write_bytes(data)
        profile=dict(schemaVersion=1,protocol=phase.PROTOCOL,scope=phase.SCOPE,
            candidateRecipe="trailingBid",rulesBaseline="fixedEntry",noTradeBaseline="noTrade",metric=phase.METRIC,
            nativeProtocolSha256=phase.NATIVE_PROTOCOL,releaseSha256=release_pin,runtimeHostSha256=sha(host.read_bytes()),
            **{role+"Sha256":sha(paths[role].read_bytes()) for role in FROZEN})
        paths["profile"].write_bytes(wire(profile | (pchange or {})))
        return paths,{r:sha(p.read_bytes()) for r,p in paths.items()}

    def spawn(args,journal,source,*,stop="",fail="",timeout=False):
        nonlocal serial
        serial+=1
        log=work/f"trace-{serial}"
        p=subprocess.Popen([sys.executable,"-B",driver,APP,*(str(a) for a in args)],
            cwd=work,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=dict(os.environ,SPY_hidden=str(source),
            SPY_store=str(journal),SPY_log=str(log),SPY_stop=stop,SPY_fail=fail,SPY_timeout="yes" if timeout else ""))
        processes.append(p)
        return p,log

    def trace(log):
        return log.read_text().splitlines() if log.exists() else []

    def finish(p,log,expected=0):
        out,err=p.communicate(timeout=15)
        tr=trace(log)
        assert p.returncode==expected,(p.returncode,err,out[:300],tr)
        if expected==0:
            assert not err and out.count(b"\n")==1
        else:
            assert not out and (err==ERROR if expected==1 else not err)
        return out,tr

    def waiting(p,log,marker):
        limit=time.monotonic()+12
        while marker not in trace(log):
            assert p.poll() is None and time.monotonic()<limit,(marker,p.poll(),trace(log))
            time.sleep(.007)

    def no_hidden(events):
        assert not any(x.startswith("hidden-") or x=="launch-holdout" for x in events),events

    def token(events,suffix):
        return next(e for e in events if e.startswith("lock-") and e.endswith(suffix)).rsplit("-",1)[0]

    def seq(events,*names):
        indices=[events.index(n) for n in names]
        assert indices==sorted(indices) and len(set(indices))==len(indices),events

    def seal_args(store,files,pins):
        return ["seal",store,files["profile"],pins["profile"],files["calendar"],pins["calendar"],
                files["development"],pins["development"],release,release_pin,host]

    def seal(store,files,pins,expected=0):
        data,t=finish(*spawn(seal_args(store,files,pins),store,files["holdout"]),expected)
        no_hidden(t)
        if expected:
            return t
        assert t.count("launch-development")==1
        known=sha((store/phase.GENESIS).read_bytes())
        assert json.loads(data)==json.loads(phase.candidate_projection(known,False))
        return known,t

    def request(store,known,src,known_bytes,req="first-evaluation",binaries=release,runtime=host):
        return ["evaluate",store,known,req,src,known_bytes,binaries,runtime]

    def candidate_status(store,g,hidden,spent):
        out,lines=finish(*spawn(["candidate-status",store,g],store,hidden))
        assert out==phase.candidate_projection(g,spent)
        assert "result-open-attempt" not in lines
        no_hidden(lines)
        return out

    def ensure_spent(store,g,pin,placeholder,req="first-evaluation"):
        for ident in (req,"changed-request"):
            out,steps=finish(*spawn(request(store,g,placeholder,pin,ident),store,placeholder),1)
            assert not out
            no_hidden(steps)
        candidate_status(store,g,placeholder,True)

    def old(dev,ho):
        manifest=work/"old-combined-oracle.json"
        manifest.write_bytes(wire(dict(schemaVersion=1,sessions=decoded(dev)["sessions"]+decoded(ho)["sessions"])))
        return json.loads(shell([host,dll,"strategy-study",manifest]),parse_float=Decimal)

    def native(role,study,cal,expected=0):
        p=subprocess.run([host,dll,"strategy-sealed-phase",role,study,sha(study.read_bytes()),cal,sha(cal.read_bytes())],
                         capture_output=True,timeout=10)
        raw=normal(p,expected)
        if expected:
            assert p.stderr==NATIVE_ERROR
        return raw

    try:
        files,pins=bundle("base")
        old_report=old(files["development"],files["holdout"])
        dev_raw=native("development",files["development"],files["calendar"])
        hold_raw=native("holdout",files["holdout"],files["calendar"])
        assert sha(hold_raw)==REPORT_PIN
        for role,raw in [("development",dev_raw),("holdout",hold_raw)]:
            obj=json.loads(raw)
            assert result_pairs(obj)==old_oracle(old_report,role)
            assert obj["syntheticOnly"] and not (obj["rankingsComputed"] or obj["blindedHoldout"] or obj["promotionAllowed"])
            assert not any(s["id"].encode() in raw for s in old_report["sessions"])
        assert result_pairs(json.loads(hold_raw))==[("fixedEntry",3,1,"0.08",None),("noTrade",3,1,"-0.02",None)]

        race=work/"raced-store"
        g,seal_trace=seal(race,files,pins)
        p,events=spawn(request(race,g,files["holdout"],pins["holdout"]),race,files["holdout"],
                       stop="parent-synced-"+phase.CLAIM)
        waiting(p,events,"parent-synced-"+phase.CLAIM)
        no_hidden(trace(events))
        assert (race/phase.CLAIM).exists() and not (race/phase.RESULT).exists()
        token_=token(trace(events),"-acquired")
        missing=work/"nonexistent-holdout"
        q,qtrace=spawn(request(race,g,missing,pins["holdout"],binaries=work/"no-release",runtime=work/"no-host"),race,missing)
        waiting(q,qtrace,token_+"-waiting")
        assert token_+"-acquired" not in trace(qtrace)
        no_hidden(trace(qtrace))
        os.kill(p.pid,signal.SIGCONT)
        result,t=finish(p,events)
        replay,rtrace=finish(q,qtrace)
        assert result==replay and token_+"-acquired" in rtrace and token_==token(seal_trace,"-acquired")
        no_hidden(rtrace)
        assert t.count("hidden-open-attempt")==t.count("hidden-opened")==t.count("launch-holdout")==1
        seq(t,"pending-file-synced","linked-"+phase.CLAIM,"store-synced-"+phase.CLAIM,
            "parent-synced-"+phase.CLAIM,"hidden-open-attempt","hidden-opened","launch-holdout",
            "linked-"+phase.RESULT,"store-synced-"+phase.RESULT,"parent-synced-"+phase.RESULT,"about-output")
        assert json.loads(result)["aggregate"]==json.loads(hold_raw)
        assert result==(race/phase.RESULT).read_bytes()
        assert sha(wire(json.loads(result)["aggregate"]))==json.loads(result)["aggregateSha256"]
        candidate_status(race,g,files["holdout"],True)
        rejected,_=finish(*spawn(request(race,g,missing,"d"*64),race,missing),1)
        assert not rejected
        bad,trace_bad=finish(*spawn(request(race,g,missing,pins["holdout"],"changed-request"),race,missing),1)
        assert not bad
        no_hidden(trace_bad)
        assert not any(n in result for n in (b"eval-halt",b"eval-follow",b"quotes",b"first-evaluation",str(work).encode()))

        # Both actual boundaries: first kill after the durable claim but
        # before any hidden-file access; second kills before stdout after
        # result publication and later uses no path to any original source.
        for before_output in (False,True):
            f,h=bundle("ack" if before_output else "consumed")
            store=work/("lost-ack" if before_output else "after-claim")
            head,_=seal(store,f,h)
            edge="about-output" if before_output else "parent-synced-"+phase.CLAIM
            a,at=spawn(request(store,head,f["holdout"],h["holdout"]),store,f["holdout"],stop=edge)
            waiting(a,at,edge)
            os.kill(a.pid,signal.SIGKILL)
            _,observed=finish(a,at,-signal.SIGKILL)
            candidate_status(store,head,f["holdout"],True)
            assert (store/phase.CLAIM).exists()
            if before_output:
                assert observed.count("launch-holdout")==1 and (store/phase.RESULT).exists()
                for r in ("development","holdout","calendar"):f[r].unlink()
                raw,redo=finish(*spawn(request(store,head,f["holdout"],h["holdout"],binaries=work/"absent-release",
                                              runtime=work/"absent-host"),store,f["holdout"]))
                assert raw==(store/phase.RESULT).read_bytes()
                no_hidden(redo)
            else:
                no_hidden(observed)
                assert not (store/phase.RESULT).exists()
                ensure_spent(store,head,h["holdout"],missing)

        # Before-claim expected-pin refusals never probe the hidden path;
        # after-claim file-, evaluator- or publication-failure is sticky.
        for fault in ("wrong-bytes","native-parse","timeout","publish","claim-sync"):
            f,h=bundle(fault,holdout=b'{"unavailable":true}\n' if fault=="native-parse" else None)
            store=work/("fault-"+fault);head,_=seal(store,f,h)
            _,denied=finish(*spawn(request(store,head,f["holdout"],"0"*64),store,f["holdout"]),1)
            no_hidden(denied)
            assert not (store/phase.CLAIM).exists()
            if fault=="wrong-bytes":f["holdout"].write_bytes(b'{}\n')
            opt={"fail":"before-link-"+phase.RESULT} if fault=="publish" else (
                {"fail":"before-parent-synced-"+phase.CLAIM} if fault=="claim-sync" else
                {"timeout":True} if fault=="timeout" else {})
            _,ftrace=finish(*spawn(request(store,head,f["holdout"],h["holdout"]),store,f["holdout"],**opt),1)
            assert (store/phase.CLAIM).exists() and not (store/phase.RESULT).exists()
            if fault=="claim-sync":
                no_hidden(ftrace)
            else:
                assert ftrace.count("hidden-opened")==1 and ftrace.count("launch-holdout")== (0 if fault=="wrong-bytes" else 1)
            ensure_spent(store,head,h["holdout"],missing)

        # The same development projection is invariant to heldout prices.
        hidden_variant=decoded(files["holdout"])
        hidden_variant["sessions"][0]["quotes"][-2]["bid"]=100.09
        f,h=bundle("altered-native",holdout=hidden_variant)
        alt_store=work/"alternate";alt,_=seal(alt_store,f,h)
        a=decoded(alt_store/phase.GENESIS)
        b=decoded(race/phase.GENESIS)
        assert alt!=g and a["developmentAggregate"]==b["developmentAggregate"]
        alt_reply,alt_trace=finish(*spawn(request(alt_store,alt,f["holdout"],h["holdout"]),alt_store,f["holdout"]))
        alt_aggregate=json.loads(alt_reply)["aggregate"]
        assert result_pairs(alt_aggregate)==old_oracle(old(f["development"],f["holdout"]),"holdout")
        assert result_pairs(alt_aggregate)!=result_pairs(json.loads(hold_raw))
        assert alt_trace.count("launch-holdout")==1

        # Distinct zero matched versus zero net difference; exact chronology cut.
        unknown_cal=decoded(files["calendar"])
        unknown=decoded(files["holdout"])
        unknown["sessions"]=[unknown["sessions"][2]]
        unknown_cal["holdout"]=[unknown_cal["holdout"][2]]
        f,_=bundle("all-unmatched",cal=unknown_cal,holdout=unknown)
        held=json.loads(native("holdout",f["holdout"],f["calendar"]))
        assert result_pairs(held)==[("fixedEntry",0,1,None,None),("noTrade",0,1,None,None)]
        for time_mark in ("2026-01-05T14:30:29.9999999Z","2026-01-05T14:30:30.0000001Z"):
            modified=decoded(files["calendar"]);modified["cutoffAtUtc"]=time_mark
            f,h=bundle("wrong-cutoff",cal=modified)
            native("development",f["development"],f["calendar"],1)
            native("holdout",f["holdout"],f["calendar"],1)
            no_hidden(seal(work/"wrong-cutoff",f,h,1))

        near=decoded(files["holdout"]);c=decoded(files["calendar"])
        # Isolate the first heldout window so moving it a tick does not
        # overlap the next existing contiguous 15-second fixture window.
        near["sessions"]=near["sessions"][:1]
        c["holdout"]=c["holdout"][:1]
        near["sessions"][0]["startAtUtc"]=near["sessions"][0]["startAtUtc"].replace(".000Z",".0000001Z")
        c["holdout"][0]["startAtUtc"]=near["sessions"][0]["startAtUtc"]
        q0=near["sessions"][0]["quotes"][0]
        for key in ("eventAtUtc","receivedAtUtc"):q0[key]=q0[key].replace(".000Z",".0000001Z")
        f,h=bundle("valid-plus-one",cal=c,holdout=near)
        assert json.loads(native("holdout",f["holdout"],f["calendar"]))["sessionCount"]==1
        native("holdout",files["development"],files["calendar"],1)
        native("development",files["holdout"],files["calendar"],1)

        # An aggregate cannot be re-sealed with a leaked by-row shape or with
        # a different digest/claim, even when rehashed around the mutation.
        c=decoded(race/phase.RESULT)
        corrupt=deepcopy(c);corrupt["aggregate"]["quoteLine"]=7
        corrupt["aggregateSha256"]=sha(wire(corrupt["aggregate"]))
        (race/phase.RESULT).write_bytes(wire(corrupt))
        ensure_spent(race,g,pins["holdout"],missing)
        (race/phase.RESULT).write_bytes(wire(c))
        # Published seed/claim/result names never admit reinitialization.
        no_hidden(seal(race,files,pins,1))
        assert decoded(race/phase.RESULT)==c
        dest.write_bytes(hold_raw)
    finally:
        for p in processes:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=10)


if __name__=="__main__":
    assert len(sys.argv)==3
    with TemporaryDirectory(prefix="sealed-strategy-proof-") as tmp:
        run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),Path(tmp))
    print("Sealed dev only, actual one-use native holdout, no-opening losers, sticky failures, aggregate-only evidence.")
