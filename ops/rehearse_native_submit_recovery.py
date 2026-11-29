#!/usr/bin/env python3
"""One closed Linux rehearsal: lose a client ACK, query the surviving native paper fixture."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
QUOTES, SCENARIO, POLICY = (
    ROOT/"fixtures"/name for name in ("synthetic-quotes.jsonl","synthetic-risk-scenario.json","synthetic-risk-policy.json"))
RUN = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747"
EPOCH = "incremental-fixture-epoch"
R1 = "c185ad53325f0b566ccb0c7ac9cf41fd92abf5b93d1c40e19a497099eeb5ff72"
R2 = "eb0419f4a3d5db416a3f4b14d070937fc3be47ea54d103479af75f8b23aef317"
CHECKPOINT = "0aa70a4132470287dc9d810fc48a505af77abf372d002028136317c067cec138"
QUOTE = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"
SCENARIO_SHA = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee"
TIMEOUT, LIMIT = 8, 4096
CANCEL = None


class Refused(Exception):
    pass


def require(value):
    if not value:
        raise Refused("unexpected closed-fixture evidence")


def canonical(value):
    return json.dumps(value,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def hex_id(value):
    return isinstance(value,str) and len(value)==32 and all(x in "0123456789abcdef" for x in value)


def sealed_intent(instance):
    require(hex_id(instance))
    return dict(schemaVersion=1,kind="preparedSyntheticSubmit",accountScope="PAPER-DEMO",instrument="DEMO",
                authorityInstance=instance,runId=RUN,epoch=EPOCH,predecessorRevision=1,predecessorSha256=R1,
                checkpointSha256=CHECKPOINT,attemptId="attempt-C1",correlationId="correlation-B",
                commandId="C1",orderId="B",side="buy",units=4)


def packet(operation,intent,nonce=None):
    return dict(operation=operation,prepared=intent,attemptSha256=sha(canonical(intent)),lookupNonce=nonce)


def work_order():
    return dict(orderId="B",side="buy",original=4,filled=0,canceled=0,outstanding=4,lifecycle="open",cancelPending=False)


def expected_frame(which):
    accepted=which==2
    state=dict(quoteSha256=QUOTE,scenarioSha256=SCENARIO_SHA,complete=False,heldUnits=0,contingentBuyUnits=4 if accepted else 0,
               potentialUnits=4 if accepted else 0,maxPotentialUnits=4,workingOrderId="B" if accepted else None,
               lastAction=dict(index=which,line=2,id="C1" if accepted else "C0",type="submit",
                               outcome="accepted" if accepted else "rejected",reason=None if accepted else "potentialUnitCap"))
    body=dict(schemaVersion=1,runId=RUN,epoch=EPOCH,revision=which,state=state)
    digest=R2 if accepted else R1
    require(sha(canonical(body))==digest)
    return dict(snapshot=body,snapshotSha256=digest)


def stable_json(raw):
    doc=json.loads(raw)
    require(type(doc) is dict and raw==canonical(doc))
    return doc


def cancellation():
    if CANCEL is not None:
        raise Refused("interrupted")


class Lines:
    def __init__(self, stream):
        self.fd=stream.fileno()
        self.pending=b""

    def row(self, allow_eof=False, deadline=None):
        end=time.monotonic()+TIMEOUT if deadline is None else deadline
        while b"\n" not in self.pending:
            cancellation()
            require(len(self.pending)<LIMIT)
            delay=end-time.monotonic()
            require(delay>0)
            if not select.select([self.fd],[],[],min(delay,.05))[0]:
                continue
            data=os.read(self.fd,LIMIT-len(self.pending))
            if not data:
                require(allow_eof and not self.pending)
                return None
            self.pending+=data
        value,self.pending=self.pending.split(b"\n",1)
        return stable_json(value)

    def at_physical_eof(self,deadline):
        # EOF on this dedicated one-response pipe is part of the proof. A
        # subsequent byte need not be a complete JSON row to invalidate it.
        if self.pending:
            return False
        while True:
            cancellation()
            delay=deadline-time.monotonic()
            require(delay>0)
            if select.select([self.fd],[],[],min(delay,.05))[0]:
                require(time.monotonic()<deadline)
                return os.read(self.fd,1)==b""


def send(to,row):
    raw=canonical(row)+b"\n"
    require(len(raw)<LIMIT and to.write(raw)==len(raw))
    to.flush()


@contextmanager
def start(argv):
    cancellation()
    p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
    try:
        cancellation()
        yield p,Lines(p.stdout)
    finally:
        if p.poll() is None:
            p.kill()
        p.wait(timeout=TIMEOUT)
        for f in (p.stdin,p.stdout,p.stderr):
            f.close()


def verify_done(p,lines,expected=0):
    require(lines.row(allow_eof=True) is None and p.wait(timeout=TIMEOUT)==expected and not p.stderr.read(LIMIT))


def capture_checkpoint(replay,path):
    with start(["dotnet",replay,"engine-checkpoint",QUOTES,"--scenario",SCENARIO,"--policy",POLICY,
                "--after-actions","1","--max-quote-age-ms","250"]) as (p,lines):
        p.stdin.close()
        raw=canonical(lines.row())+b"\n"
        require(sha(raw)==CHECKPOINT)
        verify_done(p,lines)
    put_private(path,raw)


@contextmanager
def private_directory(path):
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
    dfd=os.open(path,flags)
    try:
        info=os.fstat(dfd)
        require(info.st_uid==os.getuid() and stat.S_IMODE(info.st_mode)==0o700)
        yield dfd
    finally:
        os.close(dfd)


def put_private(path,raw):
    flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC
    with private_directory(path.parent) as dfd:
        with os.fdopen(os.open(path.name,flags,0o600,dir_fd=dfd),"wb",buffering=0) as fd:
            os.fchmod(fd.fileno(),0o600)
            require(fd.write(raw)==len(raw))
            os.fsync(fd.fileno())
        os.fsync(dfd)


def file_identity(s):
    return (s.st_dev,s.st_ino,s.st_mode,s.st_nlink,s.st_uid,s.st_size,s.st_mtime_ns,s.st_ctime_ns)


def get_attempt(path,expected):
    flags=os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC
    with private_directory(path.parent) as dfd:
        with os.fdopen(os.open(path.name,flags,dir_fd=dfd),"rb") as file:
            info=os.fstat(file.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1
                    and 1<=info.st_size<LIMIT)
            raw=file.read(LIMIT)
            require(len(raw)==info.st_size and file_identity(os.fstat(file.fileno()))==file_identity(info) and sha(raw)==expected)
    intent=stable_json(raw)
    require(raw==canonical(sealed_intent(intent.get("authorityInstance"))))
    return intent


def original_client(path,instance):
    intent=sealed_intent(instance)
    put_private(path,canonical(intent))
    # This is the actual request over the owned client pipe. The result/ACK
    # pipe is deliberately held without writing by the supervising relay.
    send(sys.stdout.buffer,packet("dispatch",intent))
    ack=Lines(sys.stdin.buffer).row(allow_eof=True)
    if ack is not None:
        send(sys.stdout.buffer,dict(kind="unexpectedOriginalAcknowledgment"))
        return 1
    return 1


def client_recover(path,expected):
    # This process has only its private read-only stdin/stdout relay, not a
    # handle to the dispatch pipe. Its only request can be one lookup.
    intent=get_attempt(path,expected)
    nonce=secrets.token_hex(16)
    send(sys.stdout.buffer,packet("lookup",intent,nonce))
    deadline=time.monotonic()+TIMEOUT
    try:
        replies=Lines(sys.stdin.buffer)
        response=replies.row(allow_eof=True,deadline=deadline)
        wanted=dict(kind="freshSyntheticWorkingLookup",authorityInstance=intent["authorityInstance"],
                    lookupNonce=nonce,attemptSha256=expected,confirmedRevision=2,nativeFrame=expected_frame(2),
                    workingOrder=work_order(),dispatchNativeCalls=1)
        found=type(response) is dict and canonical(response)==canonical(wanted) and replies.at_physical_eof(deadline)
    except (Refused,ValueError,UnicodeError,TypeError,KeyError):
        found=False
    send(sys.stdout.buffer,dict(kind="clientRecoveryOutcome",state="matchedSyntheticWorkingOrder" if found else "unknown",
                               heldUnits=0 if found else None,workingBuyLeaves=4 if found else None,
                               entryFrozen=True,retryAllowed=False))
    return 0


def boot(dll,checkpoint):
    return ["dotnet",dll,"authority",QUOTES,SCENARIO,POLICY,checkpoint]


def ready(server):
    r=server.row()
    expected=dict(kind="authorityReady",authorityInstance=r.get("authorityInstance"),before=expected_frame(1),
                  historicalNativeSteps=1,dispatchNativeCalls=0)
    require(hex_id(r.get("authorityInstance")) and r==expected)
    return r["authorityInstance"]


def barrier(server,intent):
    r=server.row()
    require(r==dict(kind="authorityAcceptanceBarrier",authorityInstance=intent["authorityInstance"],
                   attemptSha256=sha(canonical(intent)),nativeFrame=expected_frame(2),workingOrder=work_order(),
                   dispatchNativeCalls=1))
    return r


def send_lookup_only(server,query,intent):
    # The fresh client transport does not forward generic commands. Syntax,
    # role and session are checked separately by the authority again.
    require(query==packet("lookup",intent,query.get("lookupNonce")) and hex_id(query.get("lookupNonce")))
    send(server.stdin,query)


def close_authority(p,reader,instance,lookups):
    p.stdin.close()
    require(reader.row()==dict(kind="authorityReadOnlyEnd",authorityInstance=instance,nativeFrame=expected_frame(2),
                               workingOrder=work_order(),dispatchNativeCalls=1,lookupReads=lookups))
    verify_done(p,reader)


def run_closed(replay,dll,work):
    checkpoint=work/"exact-native-r1"
    capture_checkpoint(replay,checkpoint)
    client_directory=work/"private client attempt only"
    client_directory.mkdir(mode=0o700)
    os.chmod(client_directory,0o700)
    path=client_directory/"prepared"
    results=[]
    with start(boot(dll,checkpoint)) as (endpoint,observe_endpoint):
        instance=ready(observe_endpoint)
        intent=sealed_intent(instance)
        expected=sha(canonical(intent))  # from the independent retained exact intent, not read from the file
        with start([sys.executable,"-I",__file__,"--original-client",path,instance]) as (client,observe_client):
            submitted=observe_client.row()
            require(submitted==packet("dispatch",intent) and get_attempt(path,expected)==intent)
            send(endpoint.stdin,submitted)
            native_barrier=barrier(observe_endpoint,intent)
            require(client.poll() is None and endpoint.poll() is None)
            # We deliberately did not forward the private authority barrier to
            # the original client's distinct ACK pipe. While still waiting, kill/reap only it.
            client.kill()
            verify_done(client,observe_client,-signal.SIGKILL)
            require(endpoint.poll() is None and path.read_bytes()==canonical(intent) and list(client_directory.iterdir())==[path])

        # A separate actual native authority accepts the same B/C1 fixture in
        # its OWN instance. Its otherwise byte-identical r2 is not this association.
        with start(boot(dll,checkpoint)) as (other,observe_other):
            foreign=ready(observe_other)
            require(foreign!=instance)
            wrong_intent=sealed_intent(foreign)
            send(other.stdin,packet("dispatch",wrong_intent))
            other_barrier=barrier(observe_other,wrong_intent)
            require(other_barrier["nativeFrame"]==native_barrier["nativeFrame"] and
                    other_barrier["workingOrder"]==native_barrier["workingOrder"])
            seen_nonces=set()

            def recover(label,provider=endpoint,source=observe_endpoint,alter=None,deliver=True,known=False,prior=None):
                with start([sys.executable,"-I",__file__,"--recovery-client",path,expected]) as (finder,observe_finder):
                    query=observe_finder.row()
                    nonce=query["lookupNonce"]
                    require(nonce not in seen_nonces)
                    seen_nonces.add(nonce)
                    if provider is not None:
                        send_lookup_only(provider,query,intent)
                        actual=source.row()
                        if provider is endpoint:
                            require(actual["lookupNonce"]==nonce and actual["attemptSha256"]==expected)
                            require(actual["nativeFrame"]==expected_frame(2) and actual["workingOrder"]==work_order())
                        else:
                            require(actual==dict(kind="lookupUnknown",dispatchNativeCalls=1))
                    else:
                        actual=None
                    result=prior if prior is not None else alter(actual) if alter is not None else actual
                    if deliver and result is not None:
                        send(finder.stdin,result)
                    finder.stdin.close()
                    observed=observe_finder.row()
                    require(observed==dict(kind="clientRecoveryOutcome",state="matchedSyntheticWorkingOrder" if known else "unknown",
                                          heldUnits=0 if known else None,workingBuyLeaves=4 if known else None,
                                          entryFrozen=True,retryAllowed=False))
                    verify_done(finder,observe_finder)
                    results.append(dict(case=label,**observed))
                    return actual

            newest=recover("exactFreshLookupAfterRealAckLoss",known=True)
            recover("newLookupSameOriginalAttempt",known=True)
            recover("otherAuthoritySameCorrectNativeFrame",provider=other,source=observe_other)
            # Stale observation is delivered on a fresh lookup. A prior ACK or
            # an accepted frame alone is never a lookup response.
            recover("staleLookupNonce",prior=newest)
            recover("privateAcceptanceBarrierIsNotLookup",prior=native_barrier)
            recover("wrongAttempt",alter=lambda x:x|dict(attemptSha256="a"*64))
            recover("priorNativeCut",alter=lambda x:x|dict(confirmedRevision=1,nativeFrame=expected_frame(1)))
            recover("wrongScopedWorkingQuantity",alter=lambda x:x|dict(workingOrder=x["workingOrder"]|dict(outstanding=3)))
            recover("missingOrIncompleteWorkingReceipt",alter=lambda x:x|dict(workingOrder=None))
            recover("ambiguousMultiplePossibleWorkingOrders",
                    alter=lambda x:x|dict(workingOrder=[x["workingOrder"],x["workingOrder"]|dict(orderId="other")]))
            recover("finiteCompleteNoMatch",alter=lambda _:dict(kind="lookupUnknown",dispatchNativeCalls=1))
            recover("responsePipeEOF",deliver=False)
            # Even feeding hostile or exact original dispatch-shaped bytes at
            # the authority's post-acceptance input cannot advance or reserve again.
            for bad in (submitted,packet("submit",intent),packet("lookup",intent|dict(epoch="wrong-epoch"),secrets.token_hex(16))):
                send(endpoint.stdin,bad)
                require(observe_endpoint.row()==dict(kind="lookupUnknown",dispatchNativeCalls=1))
            close_authority(other,observe_other,foreign,0)

        # Losing the separate surviving endpoint now also cannot be treated as a non-submit fact.
        # Valid current-state checks above read one live owned endpoint with one actual Advance.
        close_authority(endpoint,observe_endpoint,instance,11)
        recover("authorityNoLongerAvailable",provider=None,source=None,deliver=False)

    return dict(schemaVersion=1,kind="syntheticLostPaperSubmitAcknowledgment",syntheticOnly=True,
                nativeScope="PAPER-DEMO/DEMO",preparedPersistedBeforeOriginalDispatch=True,
                historicalPrefixDigest=R1,survivingNativeDigest=R2,clientKilledBeforeAck=True,
                authorityAliveForFreshRecovery=True,firstDispatchNativeCalls=1,nativeFillOccurred=False,
                postAcceptAdvanceOccurred=False,sameFrameOtherAuthorityNotCorrelated=True,
                unresolvedEntryFrozen=True,retryAllowed=False,externalEffects=False,
                durableEndpointObserved=False,brokerAccountVerified=False,results=results)


def bounded_public_output(stream,raw):
    fd=stream.fileno()
    flags=fcntl.fcntl(fd,fcntl.F_GETFL)
    fcntl.fcntl(fd,fcntl.F_SETFL,flags|os.O_NONBLOCK)
    try:
        deadline=time.monotonic()+TIMEOUT
        pending=memoryview(raw)
        while pending:
            cancellation()
            remain=deadline-time.monotonic()
            require(remain>0)
            if not select.select([], [fd], [], min(.05,remain))[1]:
                continue
            try:
                count=os.write(fd,pending)
            except BlockingIOError:
                continue
            require(count>0)
            pending=pending[count:]
        cancellation()
    finally:
        fcntl.fcntl(fd,fcntl.F_SETFL,flags)


def main():
    def cancel(sig,_):
        global CANCEL
        if CANCEL is None:
            CANCEL=sig
    signal.signal(signal.SIGINT,cancel)
    signal.signal(signal.SIGTERM,cancel)
    try:
        if len(sys.argv)==4 and sys.argv[1]=="--original-client":
            return original_client(Path(sys.argv[2]),sys.argv[3])
        if len(sys.argv)==4 and sys.argv[1]=="--recovery-client":
            return client_recover(Path(sys.argv[2]),sys.argv[3])
        if len(sys.argv)!=3 or not sys.platform.startswith("linux"):
            raise Refused("expected the two trusted local Release DLLs on Linux")
        replay,dll=(Path(x).resolve(strict=True) for x in sys.argv[1:])
        require(replay.name=="Egm.Replay.dll" and dll.name=="Egm.PaperSubmitRecoveryEvidence.dll" and
                replay.parent!=dll.parent and 0<replay.stat().st_size<2_097_152 and
                replay.stat().st_size==(dll.parent/replay.name).stat().st_size and
                replay.read_bytes()==(dll.parent/replay.name).read_bytes())
        with TemporaryDirectory(prefix="paper-submit-client-loss-") as directory:
            report=run_closed(replay,dll,Path(directory))
        cancellation()
        bounded_public_output(sys.stdout.buffer,canonical(report)+b"\n")
        return 0
    except (Refused,OSError,ValueError,UnicodeError,TypeError,KeyError,subprocess.TimeoutExpired):
        if CANCEL is not None:
            return 128+CANCEL
        try:
            bounded_public_output(sys.stderr.buffer,b"Synthetic lost submit rehearsal refused; no recovery or external effect asserted.\n")
        except (Refused,OSError):
            pass
        return 128+CANCEL if CANCEL is not None else 1


if __name__=="__main__":
    sys.exit(main())
