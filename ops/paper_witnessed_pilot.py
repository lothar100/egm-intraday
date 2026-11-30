"""Finite local cross-invocation readiness probe, not a service or uptime test."""
import argparse
import base64
import contextlib
import ctypes
from functools import lru_cache
import os
from pathlib import Path
import secrets
import stat
import struct
import sys
import tempfile
import time

sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parent))
import paper_clocked_pilot as short

N=short.native
NS=short.NS
P="synthetic-cross-invocation-probe-v2"
PROFILES={"diagnostic-8s":2*NS,"sampled-120s":30*NS}
WITNESSED=(2,4)
SLOTS=5
CANDIDATE="candidate.json"
REGISTRATION="independent-registration.json"
FAIL="Cross-invocation synthetic readiness not verified."
need, sha, wire, pin=short.need,short.sha,short.wire,short.pin


def clean_paths(*ps):
    vals=[]
    for path in ps:
        path=N.absolute(path)
        need(path.resolve(strict=True)==path and path.is_dir() and path!=short.ROOT and short.ROOT not in path.parents)
        vals.append(path)
    need(all(x!=y and x not in y.parents and y not in x.parents for i,x in enumerate(vals) for y in vals[i+1:]))
    return vals


@contextlib.contextmanager
def dirs(*ps):
    with contextlib.ExitStack() as s:
        result=[]
        for p in clean_paths(*ps):
            fd=s.enter_context(N.directory(p));short.same(p,fd)
            local=os.fstat(fd)
            need(local.st_uid==os.getuid() and stat.S_IMODE(local.st_mode)==0o700)
            result.append((p,fd))
        need(len({(os.fstat(fd).st_dev,os.fstat(fd).st_ino) for _,fd in result})==len(result))
        yield result


# Linux stable struct statx ABI. Read physical birth identity from the open
# directory, not a later pathname lookup, inode-only fallback, ctime or mnt-id.
STATX_TYPE=0x001
STATX_MODE=0x002
STATX_UID=0x008
STATX_INO=0x100
STATX_BTIME=0x800
REQUIRED_STATS=STATX_TYPE|STATX_MODE|STATX_UID|STATX_INO|STATX_BTIME
STATX_BUFFER_SIZE=256
STATX_AT_EMPTY_PATH=0x1000
STATX_AT_SYMLINK_NOFOLLOW=0x100

@lru_cache(maxsize=1)
def linux_statx():
    need(sys.platform=="linux")
    call=ctypes.CDLL(None,use_errno=True).statx
    call.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_uint,ctypes.c_void_p]
    call.restype=ctypes.c_int
    return call


def statx_call(fd,buffer):
    if linux_statx()(fd,b"",STATX_AT_EMPTY_PATH|STATX_AT_SYMLINK_NOFOLLOW,REQUIRED_STATS,ctypes.byref(buffer)):
        error=ctypes.get_errno()
        raise OSError(error,os.strerror(error))


def physical(directory):
    path,fd=directory
    short.same(path,fd)
    b=ctypes.create_string_buffer(STATX_BUFFER_SIZE)
    statx_call(fd,b)
    u32=lambda offset:struct.unpack_from("=I",b,offset)[0]
    mask=u32(0);mode=struct.unpack_from("=H",b,28)[0]
    inode=struct.unpack_from("=Q",b,32)[0]
    sec,nano=struct.unpack_from("=qI",b,80)
    major,minor=u32(136),u32(140)
    st=os.fstat(fd)
    need(mask&REQUIRED_STATS==REQUIRED_STATS and stat.S_ISDIR(mode) and stat.S_IMODE(mode)==0o700 and
         u32(20)==st.st_uid==os.getuid() and st.st_mode==mode and st.st_ino==inode and inode>0 and
         st.st_dev==os.makedev(major,minor) and sec>0 and 0<=nano<NS)
    short.same(path,fd)
    return dict(path=str(path),deviceMajor=major,deviceMinor=minor,inode=inode,
                birthSeconds=sec,birthNanoseconds=nano,ownerUid=st.st_uid)


def check_identity(a):
    need(N.fields(a,"path deviceMajor deviceMinor inode birthSeconds birthNanoseconds ownerUid") and
         type(a["path"]) is str and Path(a["path"]).is_absolute() and str(Path(a["path"]))==a["path"] and
         len(wire(a))<=4096 and a["ownerUid"]==os.getuid() and
         all(N.integer(a[key],0,2**32-1) for key in ("deviceMajor","deviceMinor","ownerUid")) and
         N.integer(a["inode"],1,2**64-1) and N.integer(a["birthSeconds"],1,2**63-1) and
         N.integer(a["birthNanoseconds"],0,NS-1))


def bound(directory,expected):
    need(physical(directory)==expected)


def check_roots(v,r,t):
    bound(r,v["receiptRoot"]);bound(t,v["retentionRoot"])

def read(dir,name,expected=None,cap=short.LIMIT):
    p,fd=dir;short.same(p,fd)
    raw=N.read_at(fd,name,cap)
    short.same(p,fd)
    h=sha(raw);need(expected is None or (pin(expected,64) and expected==h))
    obj=N.strict_json(raw);need(wire(obj)==raw)
    return obj,h


def write(dir,name,obj,authorize=None):
    p,fd=dir
    return short.publish(fd,p,name,wire(obj),authorize)


def slot(i): return f"slot-{i}.json"
def issue_name(i): return f"issue-{i}.json"
def ack_name(i): return f"witness-{i}.json"



def intended(v):
    need(N.fields(v,"kind profile nonce planSha256 clock receiptRoot retentionRoot") and v["kind"]=="intendedProbe" and
         v["profile"] in PROFILES and pin(v["planSha256"],64) and pin(v["nonce"],32))
    check_identity(v["receiptRoot"]);check_identity(v["retentionRoot"])
    need(v["receiptRoot"]!=v["retentionRoot"])
    short.valid(v["clock"],v["clock"])


def intend(profile,planpin,receipts,retention):
    with dirs(receipts,retention) as (r,t):
        short.lock(*r);short.lock(*t)
        v=dict(kind="intendedProbe",profile=profile,nonce=secrets.token_hex(16),planSha256=planpin,clock=short.sample(),
               receiptRoot=physical(r),retentionRoot=physical(t))
        intended(v)
        out=write(r,"intention.json",v,lambda:check_roots(v,r,t))
        check_roots(v,r,t)
        return dict(intentionSha256=out,profile=profile)


def load_intent(receipts,retention,intentpin):
    need(pin(intentpin,64));v,_=read(receipts,"intention.json",intentpin,16384)
    intended(v);check_roots(v,receipts,retention)
    return v


def claim(h,runhash,intentpin):
    return dict(kind="singleUseIntentionClaim",runSha256=runhash,intentionSha256=intentpin,
                receiptRoot=h["receiptRoot"],retentionRoot=h["retentionRoot"],journalRoot=h["journalRoot"])


def header(j,r,t,v,intentpin,x=None):
    h,rhash=read(j,"run.json")
    need(N.fields(h,"kind intentionSha256 nonce profile native receiptRoot retentionRoot journalRoot exchangeRoot") and
         h["kind"]==P and h["intentionSha256"]==intentpin and h["profile"]==v["profile"] and h["nonce"]==v["nonce"] and
         h["receiptRoot"]==v["receiptRoot"] and h["retentionRoot"]==v["retentionRoot"])
    check_roots(v,r,t)
    check_identity(h["journalRoot"]);check_identity(h["exchangeRoot"]);bound(j,h["journalRoot"])
    if x is not None:bound(x,h["exchangeRoot"])
    nh=h["native"];short.header_check(nh,v["planSha256"])
    need(short.valid(v["clock"],nh["clock"])<=60*NS)
    q,claimhash=read(r,"claimed.json",cap=16384)
    need(q==claim(h,rhash,intentpin))
    return h,rhash,claimhash


def registered(h,clock):
    need(short.valid(h["native"]["clock"],clock)<WITNESSED[0]*PROFILES[h["profile"]])


def registration(h,rhash,claimhash,intentpin,clock):
    return dict(kind="independentRunRegistration",runSha256=rhash,claimSha256=claimhash,
                intentionSha256=intentpin,profile=h["profile"],registered=clock)


def register(journal,receipts,retention,intentpin):
    with dirs(journal,receipts,retention) as (j,r,t):
        v=load_intent(r,t,intentpin);h,rhash,claimhash=header(j,r,t,v,intentpin)
        short.lock(*t)
        now=short.sample();registered(h,now)
        def authorize():
            registered(h,short.sample())
            need(header(j,r,t,v,intentpin)==(h,rhash,claimhash))
            registered(h,short.sample())
        proof=registration(h,rhash,claimhash,intentpin,now)
        pinout=write(t,REGISTRATION,proof,authorize)
        # A lost return is not repaired by rereading a create-only record.
        need(header(j,r,t,v,intentpin)==(h,rhash,claimhash))
        registered(h,short.sample())
        return dict(registrationSha256=pinout,registeredRunSha256=rhash,registeredClaimSha256=claimhash)


def load_registration(t,h,rhash,claimhash,intentpin,regpin):
    need(pin(regpin,64));bound(t,h["retentionRoot"])
    g,gpin=read(t,REGISTRATION,regpin,4096)
    need(g==registration(h,rhash,claimhash,intentpin,g["registered"]))
    registered(h,g["registered"]);bound(t,h["retentionRoot"])
    return g,gpin


def challenge(q,h,rhash,prev,i,previous_end,accepted):
    g,gpin=accepted
    need(N.fields(q,"kind nonce profile runSha256 registrationSha256 previousSha256 ordinal clock") and
         q["kind"]=="observerChallenge" and pin(q["nonce"],32) and q["profile"]==h["profile"] and
         q["runSha256"]==rhash and q["registrationSha256"]==gpin and
         q["previousSha256"]==prev and type(q["ordinal"]) is int and q["ordinal"]==i)
    anchor=h["native"]["clock"]
    need(short.valid(previous_end,q["clock"])>0 and short.valid(g["registered"],q["clock"])>0 and
         short.valid(anchor,q["clock"])<i*PROFILES[h["profile"]])


def validate_row(r,h,rhash,prev,i,previous_end,accepted):
    need(N.fields(r,"kind challenge receipt native") and r["kind"]==P)
    s=r["native"]; nh=h["native"]; anchor=nh["clock"]; due=i*PROFILES[h["profile"]]
    need(N.fields(s,"ordinal runSha256 previousSha256 dueNs start end stages observer resources") and
         type(s["ordinal"]) is int and s["ordinal"]==i and s["runSha256"]==rhash and
         s["previousSha256"]==prev and s["dueNs"]==due)
    start=short.valid(anchor,s["start"]); end=short.valid(anchor,s["end"])
    need(short.valid(previous_end,s["start"])>=0 and due<=start<=due+short.PROFILE["latenessNs"] and
         start<=end<=due+short.PROFILE["slotEndNs"] and len(s["stages"])==3)
    full=None; c=s["start"]
    for st,idx in zip(s["stages"],range(3),strict=True):
        short.valid(c,st["start"]);short.valid(st["end"],s["end"])
        result=short.stage_check(st,anchor,due,full,idx)
        if not idx:full=result
        c=st["end"]
    short.usage_check(s["observer"])
    z=s["resources"]
    need(N.fields(z,"stageLogicalBytes journalHeadroomBytes stageHeadroomBytes") and
         z["stageLogicalBytes"]==nh["stagedLogicalBytes"]+N.ORACLES[1][0] and
         all(N.integer(z[k],short.PROFILE["minHeadroomBytes"],2**63-1) for k in ("journalHeadroomBytes","stageHeadroomBytes")))
    if i not in WITNESSED:
        need(r["challenge"] is None and r["receipt"] is None);return None
    q=r["challenge"]; received=r["receipt"]
    need(accepted is not None)
    challenge(q,h,rhash,prev,i,previous_end,accepted)
    need(short.valid(q["clock"],received)>0 and short.valid(anchor,received)<due and
         short.valid(received,s["start"])>=0)
    return sha(wire(q))


def chain(j,h,rhash,last,accepted):
    prev=rhash; end=h["native"]["clock"];out=[]
    for i in range(last+1):
        a,d=read(j,slot(i))
        q=validate_row(a,h,rhash,prev,i,end,accepted)
        prev=d;end=a["native"]["end"]
        out.append((a,d,q))
    return out



def issue(journal,exchange,receipts,retention,intentpin,regpin,idx):
    with dirs(journal,exchange,receipts,retention) as (j,x,r,t):
        v=load_intent(r,t,intentpin);h,rhash,claimhash=header(j,r,t,v,intentpin,x)
        accepted=load_registration(t,h,rhash,claimhash,intentpin,regpin)
        a,prev,_=chain(j,h,rhash,idx-1,accepted)[-1]
        now=short.sample()
        q=dict(kind="observerChallenge",nonce=secrets.token_hex(16),profile=h["profile"],runSha256=rhash,
               registrationSha256=regpin,previousSha256=prev,ordinal=idx,clock=now)
        challenge(q,h,rhash,prev,idx,a["native"]["end"],accepted)
        due=idx*PROFILES[h["profile"]]
        def ontime():
            need(short.valid(h["native"]["clock"],short.sample())<due and
                 header(j,r,t,v,intentpin,x)==(h,rhash,claimhash) and
                 load_registration(t,h,rhash,claimhash,intentpin,regpin)==accepted and
                 short.valid(h["native"]["clock"],short.sample())<due)
        saved=write(r,issue_name(idx),q,ontime)
        need(write(x,issue_name(idx),q,ontime)==saved)
        ontime()
        return dict(ordinal=idx,issuanceSha256=saved,runSha256=rhash)


def response(h,runhash,i,regpin,issuehash,answer,responded):
    return dict(kind="freshObserverEvidence",profile=h["profile"],runSha256=runhash,ordinal=i,
                registrationSha256=regpin,issuanceSha256=issuehash,slotSha256=answer,observed=responded)


def observed_bound(h,s,m,i):
    need(short.valid(s["native"]["end"],m)>=0 and
         short.valid(h["native"]["clock"],m)<i*PROFILES[h["profile"]]+7*NS)


def ack(journal,receipts,retention,intentpin,regpin,idx,issuepin):
    need(pin(issuepin,64))
    with dirs(journal,receipts,retention) as (j,r,t):
        v=load_intent(r,t,intentpin);h,rhash,claimhash=header(j,r,t,v,intentpin)
        accepted=load_registration(t,h,rhash,claimhash,intentpin,regpin)
        q,_=read(r,issue_name(idx),issuepin,4096)
        answer,sh,qhash=chain(j,h,rhash,idx,accepted)[-1]
        need(qhash==issuepin and answer["challenge"]==q)
        now=short.sample();observed_bound(h,answer,now,idx)
        def ontime():
            need(header(j,r,t,v,intentpin)==(h,rhash,claimhash) and
                 load_registration(t,h,rhash,claimhash,intentpin,regpin)==accepted)
            observed_bound(h,answer,short.sample(),idx)
        pinout=write(r,ack_name(idx),response(h,rhash,idx,regpin,issuepin,sh,now),ontime)
        ontime()
        return dict(ordinal=idx,witnessSha256=pinout,runSha256=rhash)


def final(h,runhash,regpin,slots,end):
    return dict(status="sampledCandidateOnly",profile=h["profile"],runSha256=runhash,registrationSha256=regpin,
                slots=slots,end=end,dayLongQualified=False,continuousEngineVerified=False,hostPersistenceVerified=False,
                independentFinancialTrials=False)


def run(plan_file,planpin,release,host,journal,exchange,receipts,retention,intentpin,stopped):
    raw=N.capture(plan_file,4096);pv=short.plan(raw,planpin)
    need(short.runtime_inventory(host)==pv["runtimeSha256"])
    blobs,_=N.payloads(release,pv["releaseSha256"]); size=sum(map(len,blobs.values()))
    need(size+N.ORACLES[1][0]<=short.PROFILE["maxStagePayloadBytes"])
    with dirs(journal,exchange,receipts,retention) as (j,x,r,t), tempfile.TemporaryDirectory(prefix="egm-witness-native-") as scratch:
        short.lock(*j)
        v=load_intent(r,t,intentpin);need(v["planSha256"]==planpin and not os.listdir(t[1]))
        journal_id=physical(j);exchange_id=physical(x)
        stage=Path(scratch)
        for name,b in blobs.items(): (stage/name).write_bytes(b)
        anchor=short.sample()
        nh=dict(protocol=short.MODE,plan=base64.b64encode(raw).decode("ascii"),planSha256=planpin,
                runtimeSha256=pv["runtimeSha256"],releaseSha256=pv["releaseSha256"],clock=anchor,
                owner=os.getpid(),profile=short.PROFILE,stagedLogicalBytes=size)
        h=dict(kind=P,intentionSha256=intentpin,nonce=v["nonce"],profile=v["profile"],native=nh,
               receiptRoot=v["receiptRoot"],retentionRoot=v["retentionRoot"],journalRoot=journal_id,exchangeRoot=exchange_id)
        need(short.valid(v["clock"],anchor)<=60*NS)
        runsha=sha(wire(h));prev=runsha;latest=anchor;committed=[];accepted=None
        def sample():
            check_roots(v,r,t);bound(j,journal_id);bound(x,exchange_id)
            need(not stopped());m=short.sample()
            return m,short.valid(anchor,m)
        claimhash=write(r,"claimed.json",claim(h,runsha,intentpin),sample)
        need(write(j,"run.json",h,sample)==runsha)
        with N.directory(stage) as sf:
            for i in range(SLOTS):
                due=i*PROFILES[h["profile"]];q=received=None
                while True:
                    now,elapsed=sample()
                    if elapsed>=due:break
                    if i in WITNESSED and q is None:
                        try:
                            q,_=read(x,issue_name(i),cap=4096)
                        except FileNotFoundError:
                            pass
                        if q is not None:
                            received,at=sample()
                            registration_read=load_registration(t,h,runsha,claimhash,intentpin,q["registrationSha256"])
                            need(accepted is None or registration_read==accepted)
                            accepted=registration_read
                            challenge(q,h,runsha,prev,i,latest,accepted)
                            need(at<due and short.valid(q["clock"],received)>0)
                    time.sleep(min((due-elapsed)/NS,.025))
                need(elapsed<=due+short.PROFILE["latenessNs"] and (i not in WITNESSED or q is not None) and
                     short.capacity(sf)>=short.PROFILE["minHeadroomBytes"])
                cp=stage/N.MEMBERS[-1][1];cp.unlink(missing_ok=True)
                stages=short.measure(stage,host,stopped,cp,anchor,due)
                res=dict(stageLogicalBytes=size+cp.stat().st_size,journalHeadroomBytes=short.capacity(j[1]),
                         stageHeadroomBytes=short.capacity(sf))
                s=dict(ordinal=i,runSha256=runsha,previousSha256=prev,dueNs=due,start=now,end=short.sample(),
                       stages=stages,observer=short.usage(),resources=res)
                row=dict(kind=P,challenge=q,receipt=received,native=s)
                validate_row(row,h,runsha,prev,i,latest,accepted)
                prev=write(j,slot(i),row,sample);committed.append(prev);latest=s["end"]
                need(sample()[1]<=due+short.PROFILE["slotEndNs"])
            end,_=sample()
            need(short.runtime_inventory(host)==pv["runtimeSha256"])
            need(accepted is not None)
            def authorize():
                need(header(j,r,t,v,intentpin,x)==(h,runsha,claimhash) and
                     load_registration(t,h,runsha,claimhash,intentpin,accepted[1])==accepted and
                     short.valid(end,sample()[0])<=short.PROFILE["slotEndNs"])
            body=final(h,runsha,accepted[1],committed,end)
            tip=write(j,CANDIDATE,body,authorize);sample()
            return dict(body,completionSha256=tip)


def verify(journal,receipts,retention,intentpin,regpin,completionpin,pins):
    need(pin(completionpin,64) and all(pin(x,64) for x in pins))
    with dirs(journal,receipts,retention) as (j,r,t):
        v=load_intent(r,t,intentpin);h,rhash,claimhash=header(j,r,t,v,intentpin)
        accepted=load_registration(t,h,rhash,claimhash,intentpin,regpin)
        a=chain(j,h,rhash,SLOTS-1,accepted);c,_=read(j,CANDIDATE,completionpin)
        need(c==final(h,rhash,regpin,[x[1] for x in a],c["end"]) and
             short.valid(a[-1][0]["native"]["end"],c["end"])>=0 and
             4*PROFILES[h["profile"]]<=short.valid(h["native"]["clock"],c["end"])<=4*PROFILES[h["profile"]]+short.PROFILE["slotEndNs"])
        need(set(os.listdir(j[1]))=={"run.json",CANDIDATE,*(slot(i) for i in range(SLOTS))})
        observations=[]
        for i,(issued,observed) in zip(WITNESSED,(pins[:2],pins[2:]),strict=True):
            q,_=read(r,issue_name(i),issued,4096);acknowledged,_=read(r,ack_name(i),observed,4096)
            row,slotsha,qsha=a[i]
            need(qsha==issued and q==row["challenge"] and
                 acknowledged==response(h,rhash,i,regpin,issued,slotsha,acknowledged["observed"]))
            observed_bound(h,row,acknowledged["observed"],i)
            observations.append(acknowledged["observed"])
        gap=short.valid(observations[0],observations[1])
        need(header(j,r,t,v,intentpin)==(h,rhash,claimhash) and
             load_registration(t,h,rhash,claimhash,intentpin,regpin)==accepted)
        return dict(c,status="verifiedSparseObservation",completionSha256=completionpin,
                    crossInvocationCuts=list(WITNESSED),witnessedGapNs=gap,
                    evidenceNote="Observed two bound cuts; the intervals between them were not directly witnessed.")


def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest="cmd",required=True)
    def build(name,parts):
        a=s.add_parser(name)
        for param in parts.split():
            if param=="profile":a.add_argument(param,choices=PROFILES)
            elif param=="idx":a.add_argument(param,type=int,choices=WITNESSED)
            elif param=="pins":a.add_argument(param,nargs=4)
            else:a.add_argument(param,type=Path if not param.endswith("pin") else str)
    build("intend","profile planpin receipts retention")
    build("run","plan_file planpin release host journal exchange receipts retention intentpin")
    build("register","journal receipts retention intentpin")
    build("issue","journal exchange receipts retention intentpin regpin idx")
    build("ack","journal receipts retention intentpin regpin idx issuepin")
    build("verify","journal receipts retention intentpin regpin completionpin pins")
    a=vars(p.parse_args());cmd=a.pop("cmd")
    try:
        if cmd=="run":
            with N.observed_signals() as stop: res=run(**a,stopped=stop)
        else:
            res={"intend":intend,"register":register,"issue":issue,"ack":ack,"verify":verify}[cmd](**a)
        sys.stdout.buffer.write(wire(res));return 0
    except (OSError,ValueError,KeyError,IndexError,TypeError,AttributeError,OverflowError):
        print(FAIL,file=sys.stderr);return 1


if __name__=="__main__":
    sys.exit(main())
