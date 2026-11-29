"""Observe three real synthetic fixture slots on a short Linux clock grid."""
import argparse
import base64
import ctypes
import fcntl
import hashlib
import os
from pathlib import Path
import resource
import secrets
import signal
import stat
import sys
import tempfile
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_operational_envelope as native

NS = 1_000_000_000
PROFILE = dict(cadenceNs=2*NS, slots=3, latenessNs=450_000_000, slotEndNs=1_850_000_000,
               suspensionNs=80_000_000, utcDriftNs=250_000_000, sampleSkewNs=20_000_000,
               minHeadroomBytes=48<<20, maxCheckpointBytes=32<<10, maxStagePayloadBytes=8<<20,
               maxChildCpuMicros=1_200_000, maxChildRssKiB=192<<10, maxObserverRssKiB=128<<10,
               maxObserverCpuMicros=4_000_000, childWallMs=1050, stdoutBytes=8163,
               stderrBytes=119, combinedStreamBytes=8282)
LIMIT = PROFILE["maxCheckpointBytes"]
MODE = "short-synthetic-paper-observer-v1"
FAIL = "Short synthetic observer refused or interrupted; no completion claimed."
ROOT = native.ROOT
need = native.require
wire, sha, pin = native.wire, native.sha, native.pin


def boot_id():
    value = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    need(len(value) == 36 and value.count("-")==4 and pin(value.replace("-",""),32))
    return value


def sample():
    boot = boot_id()
    start = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    b = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
    u = time.clock_gettime_ns(time.CLOCK_REALTIME)
    end = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    need(0 <= end - start <= PROFILE["sampleSkewNs"])
    return dict(bootId=boot, monotonicNs=end, bootNs=b, utcNs=u, sampleSkewNs=end-start)


def valid(a, b):
    fields = "bootId monotonicNs bootNs utcNs sampleSkewNs"
    need(native.fields(a,fields) and native.fields(b,fields) and a["bootId"] == b["bootId"] and
         len(a["bootId"])==36 and a["bootId"].count("-")==4 and pin(a["bootId"].replace("-",""),32))
    for row in (a,b):
        need(all(native.integer(row[k],0,2**63-1) for k in fields.split()[1:]) and row["sampleSkewNs"] <= PROFILE["sampleSkewNs"])
    m = b["monotonicNs"] - a["monotonicNs"]
    boot = b["bootNs"] - a["bootNs"]
    utc = b["utcNs"] - a["utcNs"]
    need(m >= 0 and boot >= 0 and abs(boot-m) <= PROFILE["suspensionNs"] and
         utc >= 0 and abs(utc-boot) <= PROFILE["utcDriftNs"])
    return m


def file_hash(path, cap):
    h = hashlib.sha256()
    fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        a = os.fstat(f.fileno())
        need(stat.S_ISREG(a.st_mode) and 0<a.st_size<=cap)
        remaining = a.st_size
        while remaining:
            part = f.read(min(remaining,1<<20))
            need(part)
            h.update(part); remaining -= len(part)
        b = os.fstat(f.fileno())
        need(not f.read(1) and (a.st_size,a.st_ino,a.st_mtime_ns,a.st_ctime_ns)==(b.st_size,b.st_ino,b.st_mtime_ns,b.st_ctime_ns))
        return a.st_size,h.hexdigest()


def runtime_inventory(host):
    need(host.is_absolute() and host.name=="dotnet")
    base = host.parent
    files = [host]
    for role in ("host/fxr","shared/Microsoft.NETCore.App"):
        parent = base/role
        need(parent.resolve(strict=True)==parent)
        versions = list(parent.iterdir())
        need(len(versions)==1 and versions[0].name.startswith("10.") and versions[0].resolve(strict=True)==versions[0])
        children = sorted(versions[0].iterdir())
        need(1<=len(children)<=256)
        files.extend(children)
    slots={}; total=0
    for f in files:
        n,d=file_hash(f,192<<20); total+=n
        need(total <= 384<<20)
        slots[str(f.relative_to(base))]=dict(bytes=n,sha256=d)
    return sha(wire(slots))


def plan(raw, expected):
    need(sha(raw)==expected)
    v=native.strict_json(raw)
    need(native.fields(v,"schemaVersion profile releaseSha256 runtimeSha256") and
         v["schemaVersion"]==1 and type(v["schemaVersion"]) is int and v["profile"]==MODE and
         pin(v["releaseSha256"],64) and pin(v["runtimeSha256"],64))
    return v


def same(path, fd):
    a=os.fstat(fd); b=path.stat(follow_symlinks=False)
    need(stat.S_ISDIR(b.st_mode) and (a.st_dev,a.st_ino)==(b.st_dev,b.st_ino)
         and path.resolve(strict=True)==path)


def capacity(fd):
    s=os.fstatvfs(fd)
    return s.f_bavail*s.f_frsize


def usage():
    u=resource.getrusage(resource.RUSAGE_SELF)
    return dict(userCpuMicros=round(u.ru_utime*1_000_000),systemCpuMicros=round(u.ru_stime*1_000_000),linuxPeakRssKiB=u.ru_maxrss)


def usage_check(row):
    need(native.fields(row,"userCpuMicros systemCpuMicros linuxPeakRssKiB") and
         native.integer(row["linuxPeakRssKiB"],1,PROFILE["maxObserverRssKiB"]) and
         all(native.integer(row[k],0,PROFILE["maxObserverCpuMicros"]) for k in ("userCpuMicros","systemCpuMicros")) and
         row["userCpuMicros"]+row["systemCpuMicros"]<=PROFILE["maxObserverCpuMicros"])


def publish(fd,path,name,raw,authorize=None):
    same(path,fd); need(0<len(raw)<=LIMIT and capacity(fd)>=PROFILE["minHeadroomBytes"])
    temp=".pending-"+secrets.token_hex(12)
    with os.fdopen(os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd),"wb") as f:
        f.write(raw);f.flush();os.fsync(f.fileno())
    try:
        same(path,fd)
        if authorize is not None:
            authorize() # Completion authorization, after bytes have reached pending-file fsync.
        os.link(temp,name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
    finally:
        os.unlink(temp,dir_fd=fd)
    os.fsync(fd);same(path,fd)
    return sha(raw)


def child_guard(parent):
    # This signal is needed only if the short, single-threaded observer itself is killed.
    set_ctl=ctypes.CDLL(None,use_errno=True).prctl
    def before():
        if set_ctl(1,signal.SIGKILL,0,0,0)!=0 or os.getppid()!=parent:
            os._exit(123)
    return before


def artifact(name,fd):
    return native.read_at(fd,name,LIMIT)


def record(row,name,fd,path,authorize=None):
    return publish(fd,path,name,wire(row),authorize)


def lock(path,fd):
    same(path,fd)
    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    need(not os.listdir(fd),"Pilot directory has already been used.")


def measure(stage,host,stopped,stages,anchor,due):
    full=None; kept=[]
    for i,label in enumerate(native.STAGES):
        begin=sample(); need(not stopped() and valid(anchor,begin)>=due)
        need(begin["monotonicNs"]-anchor["monotonicNs"]<=due+PROFILE["slotEndNs"])
        r=native.measure_child(native.child_argv(host,stage,i),stage,native.ENV,PROFILE,stopped,
                               before_exec=child_guard(os.getpid()))
        end=sample()
        need(not r.stop and not r.exit_code and not r.sentinel and not stopped() and valid(begin,end)>=r.wall_ns and
             valid(anchor,end)<=due+PROFILE["slotEndNs"])
        proof=native.stage_proof(i,r.stdout,r.stderr,full)
        if i==0:full=proof
        if i==1:stages.write_bytes(r.stdout)
        row=dict(stage=label,start=begin,end=end,stdout=base64.b64encode(r.stdout).decode("ascii"),
                 stderr=base64.b64encode(r.stderr).decode("ascii"),childWallNs=r.wall_ns,
                 measurementNs=r.supervisor_ns,userCpuMicros=r.user_us,systemCpuMicros=r.system_us,
                 childPeakRssKiB=r.rss_kib,stdoutBytes=len(r.stdout),stderrBytes=len(r.stderr))
        stage_check(row,anchor,due,full if i else None,i)
        kept.append(row)
    return kept


def stage_check(s,anchor,due,prior,i):
    need(native.fields(s,"stage start end stdout stderr childWallNs measurementNs userCpuMicros systemCpuMicros childPeakRssKiB stdoutBytes stderrBytes"))
    at=valid(anchor,s["start"]); end=valid(anchor,s["end"]); elapsed=valid(s["start"],s["end"])
    need(s["stage"]==native.STAGES[i] and due<=at<=end<=due+PROFILE["slotEndNs"] and
         native.integer(s["childWallNs"],1,PROFILE["childWallMs"]*1_000_000) and
         native.integer(s["measurementNs"],s["childWallNs"],elapsed) and
         native.integer(s["childPeakRssKiB"],1,PROFILE["maxChildRssKiB"]) and
         all(native.integer(s[k],0,PROFILE["maxChildCpuMicros"]) for k in ("userCpuMicros","systemCpuMicros")) and
         s["userCpuMicros"]+s["systemCpuMicros"]<=PROFILE["maxChildCpuMicros"])
    out=base64.b64decode(s["stdout"],validate=True);err=base64.b64decode(s["stderr"],validate=True)
    need(s["stdoutBytes"]==len(out) and s["stderrBytes"]==len(err) and len(out)<=PROFILE["stdoutBytes"] and
         len(err)<=PROFILE["stderrBytes"] and len(out)+len(err)<=PROFILE["combinedStreamBytes"])
    return native.stage_proof(i,out,err,prior)


def check_slot(r,seq,run,prev,h):
    need(native.fields(r,"ordinal runSha256 previousSha256 dueNs start end stages observer resources") and
         type(r["ordinal"]) is int and r["ordinal"]==seq and r["runSha256"]==run and r["previousSha256"]==prev)
    anchor,current=h["clock"],r["start"]
    due=seq*PROFILE["cadenceNs"]; start=valid(anchor,current);end=valid(anchor,r["end"])
    need(r["dueNs"]==due and due<=start<=due+PROFILE["latenessNs"] and start<=end<=due+PROFILE["slotEndNs"])
    need(len(r["stages"])==3)
    full=None
    for i,s in enumerate(r["stages"]):
        need(valid(current,s["start"])>=0 and valid(s["end"],r["end"])>=0)
        proof=stage_check(s,anchor,due,full,i)
        if not i:full=proof
        current=s["end"]
    usage_check(r["observer"])
    res=r["resources"]
    need(native.fields(res,"stageLogicalBytes journalHeadroomBytes stageHeadroomBytes") and
         res["stageLogicalBytes"]==h["stagedLogicalBytes"]+native.ORACLES[1][0] and
         all(native.integer(res[k],PROFILE["minHeadroomBytes"],2**63-1) for k in ("journalHeadroomBytes","stageHeadroomBytes")))


def header_check(h,expected):
    need(native.fields(h,"protocol plan planSha256 runtimeSha256 releaseSha256 clock owner profile stagedLogicalBytes") and
         h["protocol"]==MODE and h["profile"]==PROFILE and native.integer(h["stagedLogicalBytes"],1,PROFILE["maxStagePayloadBytes"]-native.ORACLES[1][0]))
    v=plan(base64.b64decode(h["plan"],validate=True),expected)
    need(h["planSha256"]==expected and h["runtimeSha256"]==v["runtimeSha256"] and h["releaseSha256"]==v["releaseSha256"] and
         native.integer(h["owner"],1,2**31-1))
    valid(h["clock"],h["clock"])


def slot_name(i):
    return f"slot-{i}.json"


def run(p,expected,release,host,path,stopped):
    raw=native.capture(p,4096); v=plan(raw,expected)
    need(runtime_inventory(host)==v["runtimeSha256"])
    blobs,_=native.payloads(release,v["releaseSha256"])
    stage_bytes=sum(map(len,blobs.values()))
    need(stage_bytes+native.ORACLES[1][0] <= PROFILE["maxStagePayloadBytes"])
    path=native.absolute(path)
    need(path!=ROOT and ROOT not in path.parents)
    with native.directory(path) as d, tempfile.TemporaryDirectory(prefix="egm-short-pilot-") as scratch:
        stage=Path(scratch); lock(path,d)
        for name,data in blobs.items(): (stage/name).write_bytes(data)
        with native.directory(stage) as sf:
            anchor=sample()
            h=dict(protocol=MODE,plan=base64.b64encode(raw).decode("ascii"),planSha256=expected,
                   runtimeSha256=v["runtimeSha256"],releaseSha256=v["releaseSha256"],clock=anchor,
                   owner=os.getpid(),profile=PROFILE,stagedLogicalBytes=stage_bytes)
            runsha=record(h,"run.json",d,path); prev=runsha; sl=[]
            for n in range(PROFILE["slots"]):
                due=n*PROFILE["cadenceNs"]
                while True:
                    need(not stopped());same(path,d)
                    a=sample();elapsed=valid(anchor,a)
                    if elapsed>=due:break
                    time.sleep(min((due-elapsed)/NS,.05))
                need(elapsed<=due+PROFILE["latenessNs"] and capacity(sf)>=PROFILE["minHeadroomBytes"])
                cp=stage/native.MEMBERS[-1][1];cp.unlink(missing_ok=True)
                stages=measure(stage,host,stopped,cp,anchor,due)
                res=dict(stageLogicalBytes=stage_bytes+cp.stat().st_size,journalHeadroomBytes=capacity(d),stageHeadroomBytes=capacity(sf))
                row=dict(ordinal=n,runSha256=runsha,previousSha256=prev,dueNs=due,start=a,end=sample(),stages=stages,
                         observer=usage(),resources=res)
                check_slot(row,n,runsha,prev,h);need(not stopped())
                prev=record(row,slot_name(n),d,path);sl.append(prev)
                need(not stopped() and valid(anchor,sample())<=due+PROFILE["slotEndNs"])
            end=sample(); last=valid(anchor,end)
            need(not stopped() and 4*NS<=last<=4*NS+PROFILE["slotEndNs"] and runtime_inventory(host)==v["runtimeSha256"])
            # Reinventory after the terminal slot before committing success; time spent hashing is not coverage.
            audit=sample()
            need(not stopped() and valid(end,audit)<=PROFILE["slotEndNs"]); result=final(runsha,sl,end)
            def authorize():
                need(valid(end,sample())<=PROFILE["slotEndNs"])
                need(not stopped()) # Observe pending INT/TERM at the explicit authorization frontier.
            hsh=record(result,"completed.json",d,path,authorize)
            # A later stop can leave a finalized file but never issue a success receipt here.
            need(not stopped())
            return dict(result,completionSha256=hsh)


def final(runsha,sl,end):
    return dict(status="shortPilotOnly",protocol=MODE,runSha256=runsha,slots=sl,end=end,
                dayLongQualified=False,continuousEngineVerified=False,independentFinancialTrials=False,
                realMarketTimingMeasured=False)


def inspect(path,expected,tip,ordinal):
    with native.directory(path) as d:
        same(path,d); hraw=artifact("run.json",d); h=native.strict_json(hraw); header_check(h,expected)
        runsha=sha(hraw);prev=runsha;sl=[]
        count=PROFILE["slots"] if ordinal is None else ordinal+1
        for i in range(count):
            raw=artifact(slot_name(i),d); row=native.strict_json(raw);check_slot(row,i,runsha,prev,h)
            prev=sha(raw);sl.append(prev)
        if ordinal is not None:
            need(prev==tip);same(path,d)
            return dict(status="verifiedHistoricalPrefix",runSha256=runsha,slots=sl,completionAsserted=False)
        raw=artifact("completed.json",d);value=native.strict_json(raw)
        need(sha(raw)==tip and value==final(runsha,sl,value["end"]) and
             4*NS<=valid(h["clock"],value["end"])<=4*NS+PROFILE["slotEndNs"] and valid(row["end"],value["end"])>=0)
        need(set(os.listdir(d))=={"run.json","completed.json",*(slot_name(i) for i in range(count))});same(path,d)
        return dict(value,completionSha256=tip)


def main():
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("runtime-inventory").add_argument("host",type=Path)
    start=sub.add_parser("run");start.add_argument("plan",type=Path);start.add_argument("plan_pin")
    start.add_argument("release",type=Path);start.add_argument("host",type=Path);start.add_argument("output",type=Path)
    for mode in ("verify","inspect-prefix"):
        x=sub.add_parser(mode);x.add_argument("output",type=Path);x.add_argument("plan_pin");x.add_argument("tip_pin")
        if mode=="inspect-prefix":x.add_argument("ordinal",type=int,choices=range(PROFILE["slots"]))
    a=p.parse_args()
    try:
        if a.cmd=="runtime-inventory": r=dict(runtimeSha256=runtime_inventory(a.host))
        elif a.cmd=="run":
            with native.observed_signals() as stop:r=run(a.plan,a.plan_pin,a.release,a.host,a.output,stop)
        else:r=inspect(native.absolute(a.output),a.plan_pin,a.tip_pin,getattr(a,"ordinal",None))
        sys.stdout.buffer.write(wire(r))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, IndexError):
        print(FAIL,file=sys.stderr);return 1
    return 0


if __name__=="__main__":
    sys.exit(main())
