"""Separate synthetic development from one local aggregate-only evaluation."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import fcntl
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

sys.dont_write_bytecode = True
from paper_operational_envelope import (BUILD, BUILD_LIMIT, ENV, ROOT, capture, directory, fields, integer,
    measure_child, observed_signals, pin, read_at, release_pin, runtime_host, sha, strict_json, wire)

PROTOCOL = "synthetic-sealed-strategy-phases-v1"
NATIVE_PROTOCOL = "e260a8dbbc9d8cd593b1fa7eca54214dd72e7baa1684a300a36f853a1976f634"
SCOPE = "publicSyntheticFixtureOnly"
METRIC = "matched-net-difference-after-existing-costs"
GENESIS, CLAIM, RESULT, LOCK = "0000-seal.json", "0001-started.json", "0002-aggregate.json", ".sealed-phase.lock"
STUDY_CAP, CALENDAR_CAP, PROFILE_CAP, AGG_CAP = 256 << 10, 16 << 10, 4 << 10, 4 << 10
SLOTS = {GENESIS: 48 << 10, CLAIM: 2048, RESULT: 8192}
ID = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
REQUEST = re.compile(r"[a-z][a-z0-9_-]{0,39}\Z")
PENDING = re.compile(r"\.pending-[a-f0-9]{32}\Z")
TIME = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,7}))?Z\Z")
MONEY = re.compile(r"-?(?:0|[1-9][0-9]{0,8})\.[0-9]{2}\Z")
TIME_LIMIT = 20_000
FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def require(value):
    if not value:
        raise ValueError("Synthetic sealed holdout refused.")


def ticks(value):
    m = TIME.fullmatch(value) if type(value) is str else None
    require(m is not None)
    clock = datetime(*map(int,m.groups()[:6]))
    return ((clock.toordinal()-1)*86_400 + clock.hour*3600 + clock.minute*60 + clock.second)*10_000_000 + int(
        (m.group(7) or "").ljust(7,"0"))


def calendar_from(value):
    require(fields(value,"schemaVersion protocol cutoffAtUtc development holdout") and
            integer(value["schemaVersion"],1,1) and value["protocol"]==PROTOCOL)
    cutoff = ticks(value["cutoffAtUtc"])
    ids = set()
    max_ticks=ticks("9999-12-31T23:59:59.9999999Z")
    for role in ("development","holdout"):
        rows=value[role]
        require(type(rows) is list and 1<=len(rows)<=8)
        previous_end=0
        for row in rows:
            require(fields(row,"id startAtUtc") and type(row["id"]) is str and ID.fullmatch(row["id"]) and
                    row["id"].lower() not in ids)
            ids.add(row["id"].lower())
            start=ticks(row["startAtUtc"])
            end=start+150_000_000
            require(start>=previous_end and end<=max_ticks and
                    (end<=cutoff if role=="development" else start>=cutoff))
            previous_end=end
    return value


def profile_from(value):
    require(fields(value,"schemaVersion protocol scope candidateRecipe rulesBaseline noTradeBaseline metric "
                        "nativeProtocolSha256 developmentSha256 holdoutSha256 calendarSha256 releaseSha256 runtimeHostSha256") and
            integer(value["schemaVersion"],1,1) and value["protocol"]==PROTOCOL and value["scope"]==SCOPE and
            value["candidateRecipe"]=="trailingBid" and value["rulesBaseline"]=="fixedEntry" and
            value["noTradeBaseline"]=="noTrade" and value["metric"]==METRIC and value["nativeProtocolSha256"]==NATIVE_PROTOCOL)
    require(all(pin(value[k],64) for k in ("developmentSha256","holdoutSha256","calendarSha256","releaseSha256","runtimeHostSha256")))
    require(len({value[k] for k in ("developmentSha256","holdoutSha256","calendarSha256")})==3)
    return value


def checked_aggregate(raw, role, profile, calendar):
    obj=strict_json(raw)
    require(fields(obj,"schemaVersion kind protocol role studySha256 calendarSha256 nativeProtocolSha256 candidateRecipe "
                       "metric sessionCount candidateResolvedSessions comparisons feePerFillCents slippagePerFillCents "
                       "maxQuoteAgeMs syntheticOnly blindedHoldout rankingsComputed promotionAllowed") and
            integer(obj["schemaVersion"],1,1) and obj["kind"]=="syntheticStrategyPhaseAggregate" and
            obj["protocol"]==PROTOCOL and obj["role"]==role and obj["studySha256"]==profile[role+"Sha256"] and
            obj["calendarSha256"]==profile["calendarSha256"] and obj["nativeProtocolSha256"]==NATIVE_PROTOCOL and
            obj["candidateRecipe"]=="trailingBid" and obj["metric"]==METRIC and
            integer(obj["feePerFillCents"],1,1) and integer(obj["slippagePerFillCents"],1,1) and
            integer(obj["maxQuoteAgeMs"],250,250) and obj["syntheticOnly"] is True and
            all(obj[k] is False for k in ("blindedHoldout","rankingsComputed","promotionAllowed")))
    n=len(calendar[role])
    resolved=obj["candidateResolvedSessions"]
    require(integer(obj["sessionCount"],n,n) and integer(resolved,0,n) and
            type(obj["comparisons"]) is list and len(obj["comparisons"])==2)
    for row,baseline in zip(obj["comparisons"],("fixedEntry","noTrade"),strict=True):
        require(fields(row,"baseline matchedResolvedSessions unresolvedSessions matchedNetDifference completeNetDifference") and
                row["baseline"]==baseline and integer(row["matchedResolvedSessions"],0,resolved))
        matched=row["matchedResolvedSessions"]
        subtotal=row["matchedNetDifference"]
        require(integer(row["unresolvedSessions"],n-matched,n-matched) and
                (baseline!="noTrade" or matched==resolved) and
                (subtotal is None if matched==0 else type(subtotal) is str and MONEY.fullmatch(subtotal) and subtotal!="-0.00") and
                row["completeNetDifference"]==(subtotal if matched==n else None))
    require(wire(obj)==raw)
    return obj


def with_pin(path, saved, ceiling):
    require(pin(saved,64))
    raw=capture(path,ceiling)
    require(sha(raw)==saved)
    return raw


def release_files(folder, expected):
    with directory(folder) as parent:
        blobs={n:read_at(parent,n,BUILD_LIMIT) for n in BUILD}
    require(release_pin({n:dict(sha256=sha(raw)) for n,raw in blobs.items()})==expected)
    return blobs


def native(role, study, calendar, release, host, profile, stopped):
    with TemporaryDirectory(prefix="synthetic-sealed-phase-") as temp:
        stage=Path(temp)
        files=release | {"input.json":study,"calendar.json":calendar}
        for n,raw in files.items():
            with (stage/n).open("xb") as out:
                out.write(raw)
        argv=[str(host),str(stage/"Egm.Replay.dll"),"strategy-sealed-phase",role,
              "input.json",profile[role+"Sha256"],"calendar.json",profile["calendarSha256"]]
        got=measure_child(argv,stage,ENV,dict(childWallMs=TIME_LIMIT,stdoutBytes=AGG_CAP,
                                             stderrBytes=1024,combinedStreamBytes=AGG_CAP+1024),stopped)
        require(got.stop is None and got.exit_code==0 and not got.stderr and 0<len(got.stdout)<=AGG_CAP)
        runtime_host(host,profile["runtimeHostSha256"])
        return got.stdout


def verify_inode(parent, fd):
    file=os.fstat(fd)
    named=os.stat(LOCK,dir_fd=parent,follow_symlinks=False)
    require(stat.S_ISREG(file.st_mode) and stat.S_IMODE(file.st_mode)==0o600 and file.st_nlink==1 and
            file.st_uid==os.geteuid() and (file.st_dev,file.st_ino)==(named.st_dev,named.st_ino))


@contextmanager
def journal(path, *, create=False, shared=False):
    path=path if path.is_absolute() else Path.cwd()/path
    require(".." not in path.parts and path!=ROOT and ROOT not in path.parents and path.name not in ("",".",".."))
    with directory(path.parent) as parent:
        if create:
            os.mkdir(path.name,0o700,dir_fd=parent)
        fd=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY|os.O_CLOEXEC,dir_fd=parent)
        try:
            here=os.fstat(fd)
            require(stat.S_IMODE(here.st_mode)==0o700 and here.st_uid==os.geteuid())
            if create:
                made=os.open(LOCK,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
                try:
                    os.fsync(made)
                finally:
                    os.close(made)
                os.fsync(fd)
                os.fsync(parent)
            lock=os.open(LOCK,FLAGS,dir_fd=fd)
            try:
                verify_inode(fd,lock)
                fcntl.flock(lock,fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
                verify_inode(fd,lock)
                yield fd,parent,lock
            finally:
                os.close(lock)
        finally:
            os.close(fd)


def inventory(fd):
    found=set()
    with os.scandir(fd) as entries:
        for i,e in enumerate(entries,1):
            require(i<=16)
            if e.name in SLOTS:found.add(e.name)
            elif e.name!=LOCK:require(PENDING.fullmatch(e.name) and e.is_file(follow_symlinks=False))
    require((CLAIM not in found or GENESIS in found) and (RESULT not in found or CLAIM in found))
    return found


def publish(fd, parent, lock, name, raw):
    require(0<len(raw)<=SLOTS[name])
    inventory(fd)
    verify_inode(fd,lock)
    pending=".pending-"+uuid4().hex
    entry=os.open(pending,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
    try:
        with os.fdopen(entry,"wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.link(pending,name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
        os.unlink(pending,dir_fd=fd)
        os.fsync(fd)
        os.fsync(parent)
    finally:
        try:
            os.unlink(pending,dir_fd=fd)
        except FileNotFoundError:
            pass


@contextmanager
def slot(fd,name):
    descriptor=os.open(name,FLAGS,dir_fd=fd)
    try:
        s=os.fstat(descriptor)
        require(stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode)==0o600 and
                s.st_uid==os.geteuid() and s.st_nlink==1 and 0<s.st_size<=SLOTS[name])
        with os.fdopen(descriptor,"rb",closefd=False) as f:
            raw=f.read(SLOTS[name]+1)
        end=os.fstat(descriptor)
        require(len(raw)==s.st_size and (s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_nlink)==
                (end.st_size,end.st_mtime_ns,end.st_ctime_ns,end.st_nlink))
        yield descriptor,raw
    finally:
        os.close(descriptor)


def genesis(profile_raw,calendar_raw,development_output):
    return wire(dict(schemaVersion=1,kind="syntheticStrategyPhaseSeal",protocol=PROTOCOL,syntheticOnly=True,
        exactProfile=profile_raw.decode("ascii"),profileSha256=sha(profile_raw),
        exactNonpriceCalendar=calendar_raw.decode("ascii"),calendarSha256=sha(calendar_raw),
        developmentAggregate=development_output.decode("ascii"),developmentAggregateSha256=sha(development_output)))


def decoded_genesis(raw,expected):
    require(pin(expected,64) and sha(raw)==expected)
    g=strict_json(raw)
    profile=g["exactProfile"].encode("ascii")
    calendar=g["exactNonpriceCalendar"].encode("ascii")
    development=g["developmentAggregate"].encode("ascii")
    require(0<len(profile)<=PROFILE_CAP and 0<len(calendar)<=CALENDAR_CAP and 0<len(development)<=AGG_CAP and
            genesis(profile,calendar,development)==raw)
    p=profile_from(strict_json(profile))
    c=calendar_from(strict_json(calendar))
    require(p["calendarSha256"]==sha(calendar))
    checked_aggregate(development,"development",p,c)
    return p,c,calendar


def claim_bytes(expected,request,holdout_pin):
    require(pin(expected,64) and pin(holdout_pin,64) and type(request) is str and REQUEST.fullmatch(request))
    return wire(dict(schemaVersion=1,kind="syntheticStrategyPhaseStarted",protocol=PROTOCOL,
        sealSha256=expected,requestId=request,holdoutSha256=holdout_pin,spent=True))


def checked_claim(raw,expected,profile):
    c=strict_json(raw)
    require(raw==claim_bytes(expected,c["requestId"],profile["holdoutSha256"]))
    return c["requestId"]


def result_bytes(c,expected,aggregate):
    return wire(dict(schemaVersion=1,kind="syntheticStrategyHoldoutAggregateReceipt",protocol=PROTOCOL,
        syntheticOnly=True,spent=True,sealSha256=expected,claimSha256=sha(c),aggregateSha256=sha(wire(aggregate)),
        aggregate=aggregate))


def checked_result(raw,c,expected,profile,cal):
    result=strict_json(raw)
    aggregate=checked_aggregate(wire(result["aggregate"]),"holdout",profile,cal)
    require(result_bytes(c,expected,aggregate)==raw)


def seal(path,profile_file,profile_sha,calendar_file,calendar_sha,dev_file,dev_sha,release,release_sha,host,stopped):
    prof_raw=with_pin(profile_file,profile_sha,PROFILE_CAP)
    p=profile_from(strict_json(prof_raw))
    require(p["calendarSha256"]==calendar_sha and p["developmentSha256"]==dev_sha and p["releaseSha256"]==release_sha)
    cal_raw=with_pin(calendar_file,calendar_sha,CALENDAR_CAP)
    c=calendar_from(strict_json(cal_raw))
    dev_raw=with_pin(dev_file,dev_sha,STUDY_CAP)
    runtime_host(host,p["runtimeHostSha256"])
    binaries=release_files(release,release_sha)
    require(stopped() is None)
    with journal(path,create=True) as (fd,parent,lock):
        require(not inventory(fd) and stopped() is None)
        development=native("development",dev_raw,cal_raw,binaries,host,p,stopped)
        checked_aggregate(development,"development",p,c)
        raw=genesis(prof_raw,cal_raw,development)
        require(stopped() is None)
        publish(fd,parent,lock,GENESIS,raw)
    return candidate_projection(sha(raw),False)


def candidate_projection(pin_value,spent):
    return wire(dict(schemaVersion=1,kind="syntheticStrategyCandidatePhaseStatus",syntheticOnly=True,
        sealSha256=pin_value,phase="spent" if spent else "sealed",blindedHoldout=False,promotionAllowed=False))


def status(path,expected):
    with journal(path,shared=True) as (fd,_,_):
        present=inventory(fd)
        require(GENESIS in present)
        with slot(fd,GENESIS) as (_,raw):
            p,_,_=decoded_genesis(raw,expected)
        if CLAIM in present:
            with slot(fd,CLAIM) as (_,claim):
                checked_claim(claim,expected,p)
        # No result slot is opened from the candidate-facing projection.
        return candidate_projection(expected,CLAIM in present)


def evaluate(path,expected,request,heldout,heldout_sha,release,host,stopped):
    claim=claim_bytes(expected,request,heldout_sha)
    with journal(path) as (fd,parent,lock):
        present=inventory(fd)
        require(GENESIS in present)
        with slot(fd,GENESIS) as (stored,raw):
            p,c,cal=decoded_genesis(raw,expected)
            require(heldout_sha==p["holdoutSha256"])
            if CLAIM in present:
                with slot(fd,CLAIM) as (claimed,old):
                    require(checked_claim(old,expected,p)==request and old==claim and RESULT in present)
                    with slot(fd,RESULT) as (committed,answer):
                        checked_result(answer,claim,expected,p,c)
                        os.fsync(stored); os.fsync(claimed); os.fsync(committed)
                        os.fsync(fd); os.fsync(parent)
                        return answer  # No source, Release or runtime path probes here.
            require(stopped() is None)
            runtime_host(host,p["runtimeHostSha256"])
            binaries=release_files(release,p["releaseSha256"])
            os.fsync(stored); os.fsync(fd); os.fsync(parent)
        require(stopped() is None)
        publish(fd,parent,lock,CLAIM,claim)
        require(stopped() is None)
        # The first and only content or path inspection of the hidden side.
        held_raw=with_pin(heldout,heldout_sha,STUDY_CAP)
        aggregate=native("holdout",held_raw,cal,binaries,host,p,stopped)
        checked=checked_aggregate(aggregate,"holdout",p,c)
        answer=result_bytes(claim,expected,checked)
        require(stopped() is None)
        publish(fd,parent,lock,RESULT,answer)
        return answer


def deliver(raw):
    # No acknowledgment precedes a verified immutable slot. Broken stdout
    # does not undo an already committed result or authorize another look.
    sink=sys.stdout.fileno()
    while raw:
        put=os.write(sink,raw)
        if put<=0:
            raise OSError("short result delivery")
        raw=raw[put:]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="mode",required=True)
    s=sub.add_parser("seal")
    s.add_argument("journal",type=Path)
    for role in ("profile","calendar","development","release"):
        s.add_argument(role,type=Path)
        s.add_argument(role+"_sha")
    s.add_argument("runtime",type=Path)
    check=sub.add_parser("candidate-status")
    check.add_argument("journal",type=Path)
    check.add_argument("seal_sha")
    e=sub.add_parser("evaluate")
    e.add_argument("journal",type=Path)
    e.add_argument("seal_sha")
    e.add_argument("request")
    e.add_argument("holdout",type=Path)
    e.add_argument("holdout_sha")
    e.add_argument("release",type=Path)
    e.add_argument("runtime",type=Path)
    a=p.parse_args()
    os.umask(0o077)
    try:
        require(sys.platform.startswith("linux"))
        with observed_signals() as stopped:
            if a.mode=="seal":
                raw=seal(a.journal,a.profile,a.profile_sha,a.calendar,a.calendar_sha,a.development,a.development_sha,
                         a.release,a.release_sha,a.runtime,stopped)
            elif a.mode=="evaluate":
                raw=evaluate(a.journal,a.seal_sha,a.request,a.holdout,a.holdout_sha,a.release,a.runtime,stopped)
            else:
                raw=status(a.journal,a.seal_sha)
            require(stopped() is None)
            deliver(raw)
            return 0
    except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError,RecursionError):
        print("Synthetic sealed holdout refused or did not finalize.",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
