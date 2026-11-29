"""Exercise the actual finite driver and its owned direct-child boundaries."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/"ops"))
import paper_operational_envelope as env

SCRIPT=ROOT/"ops/paper_operational_envelope.py"
GOLD="264fff148570bb4248ebb80b83f9fc0312220532297e073ed84c47b59ad57e19"
SIZE=(8163+119+299+5742+119)
ERROR=b"Finite paper operational envelope refused or could not finalize evidence.\n"


def existing_runtime():
    return Path(shutil.which("dotnet")).resolve(strict=True)


def mark_release(release):
    manifest="".join(f"{env.sha((release/n).read_bytes())}  {n}\n" for n in env.BUILD).encode()
    return env.sha(manifest)


def call(*args,**extra):
    return subprocess.run([sys.executable,"-B",SCRIPT,*args],capture_output=True,timeout=60,**extra)


def json_file(p):
    return json.loads(p.read_bytes())


def info(p):
    return {n.name:env.sha(n.read_bytes()) for n in p.iterdir() if n.is_file()}


def receipt(p):
    return env.sha((p/"receipt.json").read_bytes())


def one_line(run,status,code=0):
    assert run.returncode==code and not run.stderr, (run.returncode,run.stderr,run.stdout)
    result=json.loads(run.stdout)
    assert result["status"]==status and run.stdout.count(b"\n")==1
    return result


def rejected(run):
    assert run.returncode==1 and not run.stdout and run.stderr==ERROR, run


def parameters(host,**update):
    return dict(schemaVersion=1,protocol=env.PROTOCOL,purpose="syntheticTestOnly",trials=2,childWallMs=12_000,
        stdoutBytes=8163,stderrBytes=119,combinedStreamBytes=8282,stagedPayloadBytes=8<<20,
        retainedPayloadBytes=2*SIZE,trustedRuntimeHostSha256=env.sha(host.read_bytes())) | update


@contextmanager
def replacement(name,new):
    save=getattr(env,name)
    setattr(env,name,new)
    try:
        yield
    finally:
        setattr(env,name,save)


def direct_child_cases(work):
    executable=sys.executable
    measured=env.measure_child
    base=dict(childWallMs=1000,stdoutBytes=16,stderrBytes=6,combinedStreamBytes=22)
    called=[]
    wait=env.os.wait4
    injected=False

    def track(pid,flags):
        nonlocal injected
        if not injected:
            injected=True
            raise InterruptedError()
        got=wait(pid,flags)
        if got[0]:
            called.append(got[0])
        return got

    def run(code,**changes):
        previous=len(called)
        result=measured([executable,"-c",code],work,env.ENV,base|changes,lambda:None)
        assert len(called)==previous+1
        try:
            os.waitpid(called[-1],os.WNOHANG)
        except ChildProcessError:
            pass
        else:
            raise AssertionError("Owned child was not reaped")
        assert result.wall_ns>0 and result.supervisor_ns>=result.wall_ns
        assert result.system_us>=0 and result.user_us>=0 and result.rss_kib>0
        return result

    env.os.wait4=track
    try:
        equality=run("import os; os.write(1,b'O'*16); os.write(2,b'E'*6)")
        assert not equality.stop and not equality.sentinel and equality.exit_code==0
        assert equality.stdout==b"O"*16 and equality.stderr==b"E"*6
        for stream,cap,input_,limit in [(1,"stdoutByteLimit","b'O'*65536",16),
                                         (2,"stderrByteLimit","b'E'*65536",6)]:
            over=run(f"import os; os.write({stream},{input_})")
            assert over.stop==cap and over.sentinel
            assert len(over.stdout if stream==1 else over.stderr)==limit
            assert over.exit_code in (0,-signal.SIGKILL)
        over=run("import os; os.write(1,b'O'*16); os.write(2,b'E'*7)",
                 stdoutBytes=32,stderrBytes=32,combinedStreamBytes=22)
        assert over.stop=="combinedByteLimit" and over.sentinel and len(over.stdout)+len(over.stderr)==22
        tie=run("import os,time; os.write(2,b'E'*6); time.sleep(.08); os.write(1,b'O'*17)")
        assert (tie.stop,tie.sentinel,len(tie.stdout),len(tie.stderr))==("stdoutByteLimit",True,16,6)
        for code in ("import os,signal; os.kill(os.getpid(),signal.SIGSTOP)",
                     "import os,signal; os.close(1); os.close(2); os.kill(os.getpid(),signal.SIGSTOP)"):
            stopped=run(code,childWallMs=180)
            assert stopped.stop=="wallDeadline" and not stopped.sentinel and stopped.exit_code==-signal.SIGKILL
            assert stopped.supervisor_ns>=180_000_000
        rc=run("import os; os.close(1); os.close(2); os._exit(17)")
        assert rc.stop is None and rc.exit_code==17 and not rc.stdout and not rc.stderr
    finally:
        env.os.wait4=wait


def host_tests(release,dest,work):
    runtime=existing_runtime()
    release_hash=mark_release(release)
    live=parameters(runtime)

    def plan(name,**update):
        p=work/f"{name}-plan.json";p.write_bytes(env.wire(live|update))
        return p

    def native_run(p,out,host=runtime,build=release,**extra):
        return call("run",p,env.sha(p.read_bytes()),build,release_hash,host,out,**extra)

    def verify(p,out,status):
        verify=one_line(call("verify",out,env.sha(p.read_bytes()),release_hash,receipt(out)),status)
        assert verify==dict(status=status,artifactVerified=True,empiricalValuesRecreated=False)

    p=plan("normal")
    output=work/"native safe result"
    control=one_line(native_run(p,output,env=dict(os.environ,DOTNET_STARTUP_HOOKS="/invalid-hook.dll",
                                                 COREHOST_TRACE="1",LC_ALL="C",TZ="America/New_York")),"completed")
    assert control["receiptSha256"]==receipt(output)
    verify(p,output,"completed")
    sem=(output/"semantic.json").read_bytes()
    assert env.sha(sem)==GOLD
    proof=json_file(output/"semantic.json")
    counts=json_file(output/"measurements.json")
    assert proof["fixture"]==dict(physicalQuoteRows=23,authoredActions=11,receiptSpan100nsTicks=18_000_000)
    assert proof["operationalQualification"]=="notRun" and proof["dayLongRehearsalVerified"] is False
    assert proof["continuousUptimeVerified"] is False and proof["liveLatencyMeasured"] is False
    assert proof["nativeResumeEquivalenceVerified"] and proof["firstStop"] is None
    assert proof["frozenTerminalRiskSha256"]==env.FINAL_RISK
    assert len(proof["verifiedStages"])==len(counts["children"])==6
    assert counts["stagedInputLogicalBytes"]==sum(v["byteCount"] for v in json_file(output/"input-inventory.json").values())
    assert counts["stagedPeakLogicalBytes"]==counts["stagedInputLogicalBytes"]+299
    assert counts["stagedAfterCleanupLogicalBytes"]==0 and counts["retainedChildPayloadLogicalBytes"]==SIZE*2
    for m in counts["children"]:
        stage=m["stage"];t=m["trial"]
        assert m["childWallNs"]>0 and m["supervisorElapsedNs"]>=m["childWallNs"] and m["linuxPeakRssKiB"]>0
        assert m["userCpuMicros"]+m["systemCpuMicros"]>0
        assert m["streamsRetained"] and not m["capProbeByteObserved"]
        for s in ("stdout","stderr"):
            assert (output/f"trial-{t}-{stage}.{s}").stat().st_size==m[s+"ObservedBytes"]
    raw_all=(output/"trial-1-uninterrupted.stdout").read_bytes()
    raw_restore=(output/"trial-1-resumed.stdout").read_bytes()
    assert (len(raw_all),env.sha(raw_all))==(8163,"2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae")
    assert (len(raw_restore),env.sha(raw_restore))==(5742,"8b7e72a3bf7206c03bad8e2ad0fa74424e781afcfeb7b71742672f7dd24c5e5f")
    repeat=work/"second observed pair"
    one_line(native_run(p,repeat),"completed")
    verify(p,repeat,"completed")
    assert (repeat/"semantic.json").read_bytes()==sem
    assert set(info(output))==set(info(repeat))
    # Elapsed fields are intentionally excluded from the deterministic oracle.
    assert b"childWallNs" not in sem and b"PeakRss" not in sem

    before=info(output)
    rejected(native_run(p,output))
    assert info(output)==before
    alias=work/"destination-link";alias.symlink_to(output,target_is_directory=True)
    rejected(native_run(p,alias)); assert info(output)==before
    rejected(call("verify",alias,env.sha(p.read_bytes()),release_hash,receipt(output)))
    rejected(call("verify",output,"0"*64,release_hash,receipt(output)))
    rejected(call("verify",output,env.sha(p.read_bytes()),"0"*64,receipt(output)))
    rejected(call("verify",output,env.sha(p.read_bytes()),release_hash,"0"*64))

    for name,reason,delta,invocations,stage in [
        ("stdout-edge","stdoutByteLimit",dict(stdoutBytes=8162),1,"uninterrupted"),
        ("stderr-edge","stderrByteLimit",dict(stderrBytes=118),1,"uninterrupted"),
        ("combined-edge","combinedByteLimit",dict(combinedStreamBytes=8281,stdoutBytes=9000,stderrBytes=512),1,"uninterrupted"),
        ("wall-edge","wallDeadline",dict(childWallMs=1),1,"uninterrupted"),
        ("stage-edge","stagedPayloadLimit",dict(stagedPayloadBytes=counts["stagedInputLogicalBytes"]+298),2,"resumed"),
        ("stage-before","stagedPayloadLimit",dict(stagedPayloadBytes=counts["stagedInputLogicalBytes"]-1),0,"uninterrupted"),
        ("retain-edge","retainedPayloadLimit",dict(retainedPayloadBytes=SIZE-1),3,"resumed"),
    ]:
        cap=plan(name,**delta); folder=work/name
        result=one_line(native_run(cap,folder),"incomplete",1)
        assert result["receiptSha256"]==receipt(folder)
        verify(cap,folder,"incomplete")
        incomplete=json_file(folder/"semantic.json")
        m=json_file(folder/"measurements.json")
        assert incomplete["firstStop"]==dict(reason=reason,trial=1,stage=stage)
        assert incomplete["nativeResumeEquivalenceVerified"] is False and incomplete["frozenTerminalRiskSha256"] is None
        assert len(m["children"])==invocations
        assert list(folder.glob("trial-2-*.stdout"))==[]
        if reason.endswith("ByteLimit"):
            assert m["children"][-1]["capProbeByteObserved"] and not m["children"][-1]["streamsRetained"]
            assert list(folder.glob("trial-*.stdout"))==[]
            assert m["retainedChildPayloadLogicalBytes"]==0
        if name=="stage-edge":
            assert m["stagedInputLogicalBytes"]==m["stagedPeakLogicalBytes"]==counts["stagedInputLogicalBytes"]
        if name=="retain-edge":
            assert m["retainedChildPayloadLogicalBytes"]==8282+299
        assert not (folder/"PASS").exists() and not (folder/"receipt.pending").exists()

    # Test-only interception at the supervisor boundary, not configurable CLI:
    # real SIGTERM after a direct child demonstrably stopped with pipes closed.
    first=work/"child-ready"; invoked=[]; errors=[]
    old_measure=env.measure_child
    def stopped_child(argv,w,environment,limits,cancelled):
        invoked.append(argv[2])
        return old_measure([sys.executable,"-c",
            "import os,signal,sys; open(sys.argv[1],'w').close(); os.close(1); os.close(2); "
            "os.kill(os.getpid(),signal.SIGSTOP)",str(first)],w,environment,limits,cancelled)

    def interrupt():
        until=time.monotonic()+10
        while not first.exists():
            if time.monotonic()>until:
                errors.append("No test child")
                return
            time.sleep(.005)
        os.kill(os.getpid(),signal.SIGTERM)

    signaled=work/"interrupted"
    with env.observed_signals() as check, replacement("measure_child",stopped_child):
        sender=threading.Thread(target=interrupt)
        sender.start()
        s,sign,r=env.finite_run(runtime,p,env.sha(p.read_bytes()),release,release_hash,signaled,check)
        sender.join(timeout=11)
        assert not sender.is_alive()
    assert not errors and invoked==["snapshot-pipe"] and (s,sign,r)==("incomplete",signal.SIGTERM,receipt(signaled))
    verify(p,signaled,"incomplete")
    state=json_file(signaled/"measurements.json")
    assert len(state["children"])==1 and state["children"][0]["childExitCode"]==-signal.SIGKILL

    for decisive,code in [("nativeChildNonzero","raise SystemExit(17)"),("semanticMismatch","print('not a native frame')")]:
        where=work/decisive
        def substituted(argv,w,environment,limits,cancelled):
            return old_measure([sys.executable,"-c",code],w,environment,limits,cancelled)
        with replacement("measure_child",substituted):
            assert env.finite_run(runtime,p,env.sha(p.read_bytes()),release,release_hash,where,lambda:None)[0]=="incomplete"
        verify(p,where,"incomplete")
        assert json_file(where/"semantic.json")["firstStop"]["reason"]==decisive
        assert list(where.glob("trial-*.stdout"))==[]

    # A finalization fault does not publish a reusable success marker. Keep
    # unrelated existing directory bytes unchanged rather than recovering it.
    unsealed=work/"publication-failed"
    original=env.write_member
    def failed(root,name,body):
        if name=="receipt.pending":
            raise OSError("test-only final receipt failure")
        return original(root,name,body)
    with replacement("write_member",failed):
        try:
            env.finite_run(runtime,p,env.sha(p.read_bytes()),release,release_hash,unsealed,lambda:None)
        except OSError:
            pass
        else:
            raise AssertionError("Failed publication claimed success")
    assert not (unsealed/"receipt.json").exists()
    rejected(call("verify",unsealed,env.sha(p.read_bytes()),release_hash,"0"*64))
    assert info(output)==before

    for attrs in [dict(trials=True),dict(childWallMs=-1),dict(combinedStreamBytes=1<<24),
                  dict(argv=["--unsafe"]),dict(allowNetwork=True),dict(purpose="alwaysOn")]:
        invalid=plan("invalid",**attrs)
        folder=work/"must-not-start"
        rejected(native_run(invalid,folder));assert not folder.exists()
    duplicate=work/"duplicate-profile.json"
    duplicate.write_bytes(p.read_bytes().replace(b'"trials":2',b'"trials":2,"trials":2'))
    rejected(native_run(duplicate,work/"must-not-start"))
    wrong=plan("wrong-host",trustedRuntimeHostSha256="d"*64)
    rejected(native_run(wrong,work/"must-not-start"))
    fq=work/"fifo-plan";os.mkfifo(fq)
    rejected(call("run",fq,"0"*64,release,release_hash,runtime,work/"must-not-start"))
    refused_release=work/"runtime-redirect";refused_release.mkdir()
    for f in env.BUILD:(refused_release/f).symlink_to(release/f)
    rejected(native_run(p,work/"must-not-start",build=refused_release))
    assert not (work/"must-not-start").exists()

    # Coherently rehash completely false transcript or numeric evidence under
    # a new receipt. Independent old plan/Release pins and oracle still win.
    def altered(changes, source=output, profile=p, accepted=None):
        badroot=work/"rehashed-evidence";shutil.copytree(source,badroot)
        marker=badroot/"receipt.json";record=json_file(marker)
        for member,transform in changes.items():
            target=badroot/member
            target.write_bytes(transform(target.read_bytes()))
            record["files"][member]=dict(byteCount=target.stat().st_size,sha256=env.sha(target.read_bytes()))
        marker.write_bytes(env.wire(record))
        if accepted is None:
            rejected(call("verify",badroot,env.sha(profile.read_bytes()),release_hash,receipt(badroot)))
        else:
            verify(profile,badroot,accepted)
        shutil.rmtree(badroot)
    altered({"trial-1-resumed.stdout":lambda b:b.replace(b'"heldUnits":3',b'"heldUnits":4',1)})
    altered({"measurements.json":lambda b:env.wire(dict(json.loads(b),retainedChildPayloadLogicalBytes=1))})
    altered({"semantic.json":lambda b:env.wire(dict(json.loads(b),operationalQualification="verifiedDay"))})

    # Re-pin mutations of actual evidence. A normally reaped child must be
    # strictly below the observed clock gate. A later cleanup sample, and
    # a halted child's post-stop reap, are not bounded by that implication.
    def about_deadline(b, delta):
        doc=json.loads(b)
        deadline=live["childWallMs"]*1_000_000
        doc["children"][0].update(childWallNs=deadline+delta,supervisorElapsedNs=deadline+10_000)
        return env.wire(doc)
    for delta in (-1,0,1):
        altered({"measurements.json":lambda b:about_deadline(b,delta)},
                accepted="completed" if delta==-1 else None)
    stopped_case=work/"stdout-edge"
    stopped_profile=work/"stdout-edge-plan.json"
    altered({"measurements.json":lambda b:about_deadline(b,1)},stopped_case,stopped_profile,accepted="incomplete")

    for later in ([None],[None,counts["children"][1]]):
        altered({"measurements.json":lambda b:env.wire(dict(json.loads(b),children=json.loads(b)["children"]+later))},
                stopped_case,stopped_profile)

    tied_profile=plan("tied-limits",stdoutBytes=8162,stderrBytes=119,combinedStreamBytes=8281)
    tied_case=work/"tied-limits"
    one_line(native_run(tied_profile,tied_case),"incomplete",1)
    verify(tied_profile,tied_case,"incomplete")
    def tied_stream_counts(b, reason):
        doc=json.loads(b)
        doc["children"][0].update(stdoutObservedBytes=8162,stderrObservedBytes=119,supervisorStop=reason)
        return env.wire(doc)
    assert json_file(tied_case/"semantic.json")["firstStop"]["reason"]=="stdoutByteLimit"
    altered({"measurements.json":lambda b:tied_stream_counts(b,"stdoutByteLimit")},
            tied_case,tied_profile,accepted="incomplete")
    altered({"measurements.json":lambda b:tied_stream_counts(b,"combinedByteLimit"),
             "semantic.json":lambda b:env.wire(dict(json.loads(b),firstStop=dict(
                 reason="combinedByteLimit",trial=1,stage="uninterrupted")))},
            tied_case,tied_profile)
    extra=output/"unexpected";extra.write_text("x")
    rejected(call("verify",output,env.sha(p.read_bytes()),release_hash,receipt(output)))
    extra.unlink()

    dest.write_bytes(sem)
    empirical=dest.parent.parent/"local-operational-envelope"
    empirical.mkdir()
    (empirical/"measurements.json").write_bytes((output/"measurements.json").read_bytes())


if __name__=="__main__":
    assert len(sys.argv)==3
    with TemporaryDirectory(prefix="paper-envelope-test-") as d:
        work=Path(d)
        direct_child_cases(work)
        host_tests(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),work)
    print("Bounded native children: exact semantic prefix, wait4 accounting, real deadline/flood/signal and no false completion.")
