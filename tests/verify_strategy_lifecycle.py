"""Exercise durable synthetic strategy history through distinct processes and interrupted publication."""
import base64
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
OP=ROOT/"ops/strategy_lifecycle.py"
BATCH=ROOT/"ops/strategy_batch.py"
FIXTURE=ROOT/"fixtures/synthetic-strategy-batch-v1.json"
G,A,L="0000-genesis.json","0001-evidence.json",".writer.lock"
SEAL, LEDGER, REPORT="batch-seal.json","evaluation-ledger.json","selector-report.json"


def check(ok,m):
    if not ok: raise AssertionError(m)


def h(b):
    return sha256(b).hexdigest()


def wire(obj):
    return (json.dumps(obj,sort_keys=True,separators=(",",":"))+"\n").encode()


def verify(dll,evidence):
    with TemporaryDirectory() as name:
        work=Path(name); empty=work/"empty-path";empty.mkdir()
        nodot=dict(os.environ,PATH=str(empty))
        def cli(script,*args,no=True):
            return subprocess.run([sys.executable,script,*args],cwd=work,env=nodot if no else None,
                                  capture_output=True,timeout=20)
        def good(p):
            check(p.returncode==0 and not p.stderr and p.stdout.endswith(b"\n") and p.stdout.count(b"\n")==1,
                  (p.returncode,p.stderr))
            return json.loads(p.stdout)
        def bad(p,message):
            check(p.returncode!=0 and not p.stdout and message in p.stderr,(p.returncode,p.stderr,message))
        def batch(source=FIXTURE,kind="frozen",suffix=""):
            s,e=work/("seal"+suffix),work/("evidence"+suffix)
            sp=good(cli(BATCH,"seal",source,kind,dll.parent,s))["sealSha256"]
            ep=good(cli(BATCH,"evaluate",s,sp,dll.parent,e,no=False))["ledgerSha256"]
            good(cli(BATCH,"verify",e,ep,sp))
            return s,sp,e,ep
        s,sp,e,ep=batch()
        journal=work/"lifecycle"
        def create(j=journal,request="init-one"):
            return good(cli(OP,"init",j,request,s,sp))["headSha256"]
        def att(j,head,request="attach-one",source=e,pin=ep):
            return ("attach",j,request,sp,head,source,pin)
        def inspect(j,head):
            return good(cli(OP,"inspect",j,sp,head))
        unrelated=work/"unrelated"; unrelated.mkdir(mode=0o700)
        (unrelated/"other-content").write_text("retain")
        bad(cli(OP,"init",unrelated,"disallowed-init",s,sp),b"Strategy lifecycle failed")
        check(set(x.name for x in unrelated.iterdir())=={"other-content"},"foreign directory modified")
        head=create()
        check((journal.stat().st_mode & 0o777)==0o700 and
              all((p.stat().st_mode & 0o777)==0o600 for p in journal.iterdir()) and
              set(p.name for p in journal.iterdir())=={G,L},"journal permissions or committed layout")
        gen=(journal/G).read_bytes()
        before=inspect(journal,head)
        check(h(gen)==head and before["headSha256"]==head and len(before["chain"])==1 and
              base64.b64decode(json.loads(gen)["sealBase64"])==(s/SEAL).read_bytes() and
              [r["lifecycle"] for r in before["attempts"]]==
              ["sealedNotEvaluated","rejected","rejected","rejected","sealedNotEvaluated",
               "skippedAsSealed","rejected","rejected","rejected"] and all(r["result"] is None for r in before["attempts"]),
              "invented results or lost genesis rows")
        bad(cli(OP,"init",journal,"another-init",s,sp),b"empty committed")
        bad(cli(OP,*att(journal,head,request="init-one")),b"Request ID conflict")
        bad(cli(OP,*att(journal,"0"*64)),b"Stale expected")
        f=good(cli(OP,*att(journal,head)))
        finish=f["headSha256"]
        check(not f["replayed"] and f["revision"]==1 and h((journal/A).read_bytes())==finish and
              (journal/G).read_bytes()==gen,"wrong revision identity/overwrote history")
        final=inspect(journal,head)
        exact=inspect(journal,finish)
        check(final["headSha256"]==finish==exact["verifiedKnownHeadSha256"] and len(final["chain"])==2 and
              not final["promotionAllowed"] and final["attachedLedgerSha256"]==ep and
              [r["lifecycle"] for r in final["attempts"]]==
              ["historicalFixtureRecorded","rejected","rejected","rejected","historicalFixtureRecorded",
               "skippedAsSealed","rejected","rejected","rejected"],"lifecycle transition or attempted promotion")
        raw_attach=(journal/A).read_bytes()
        ar=json.loads(raw_attach)
        check(set(p.name for p in journal.iterdir())=={G,A,L} and
              base64.b64decode(ar["ledgerBase64"])==(e/LEDGER).read_bytes() and
              base64.b64decode(ar["scorerReportBase64"])==(e/REPORT).read_bytes(),"durable bytes not exact verified capture")
        if evidence:
            with (evidence/"strategy-lifecycle.json").open("xb") as target:target.write(wire(exact))
        old_s,old_e=work/"old-seal",work/"old-evidence"
        s.rename(old_s);e.rename(old_e)
        replay=good(cli(OP,*att(journal,head,source=work/"never-existed")))
        check(replay["replayed"] and replay["headSha256"]==finish and inspect(journal,finish)==exact and
              (journal/A).read_bytes()==raw_attach,"retry after lost source re-executed")
        init_replay=good(cli(OP,"init",journal,"init-one",work/"never-existed",sp))
        check(init_replay["replayed"] and init_replay["headSha256"]==head,"init retry changed stored outcome")
        bad(cli(OP,*att(journal,head,pin="1"*64)),b"Request ID conflict")
        bad(cli(OP,*att(journal,finish)),b"Request ID conflict")
        bad(cli(OP,*att(journal,finish,request="another-attach")),b"one evidence attachment")
        (journal/A).rename(work/"held-attachment")
        bad(cli(OP,"inspect",journal,sp,finish),b"Known journal head missing")
        check(inspect(journal,head)==before,"deleted tail falsely recovered")
        (work/"held-attachment").rename(journal/A)
        c=deepcopy(ar);c["ledgerBase64"]=base64.b64encode(b"forged").decode()
        forged=wire(c); (journal/A).write_bytes(forged)
        bad(cli(OP,"inspect",journal,sp,h(forged)),b"External ledger digest mismatch")
        c["command"]["ledgerSha256"]=h(b"forged"); forged=wire(c); (journal/A).write_bytes(forged)
        bad(cli(OP,"inspect",journal,sp,h(forged)),b"Ledger diverges")
        (journal/A).write_bytes(raw_attach)
        check(inspect(journal,finish)==exact,"forged slot persisted")
        old_s.rename(s);old_e.rename(e)

        # Tampered or incompatible sealed Release lineage cannot be attached, even with all rehashes.
        j=work/"wrong-release-j"; jh=create(j)
        other=work/"fake-release";other.mkdir()
        for filename in ("Egm.Replay.dll","Egm.Snapshot.dll","Egm.Replay.deps.json","Egm.Replay.runtimeconfig.json"):
            shutil.copyfile(dll.parent/filename,other/filename)
        with (other/"Egm.Replay.deps.json").open("ab") as file:file.write(b"\n")
        alt_s=work/"alt-seal";alt_e=work/"alt-evidence"
        asp=good(cli(BATCH,"seal",FIXTURE,"frozen",other,alt_s))["sealSha256"]
        aep=good(cli(BATCH,"evaluate",alt_s,asp,other,alt_e,no=False))["ledgerSha256"]
        check(asp!=sp and (alt_e/REPORT).read_bytes()==(e/REPORT).read_bytes(),"setup alternate release")
        bad(cli(OP,*att(j,jh,source=alt_e,pin=aep)),b"seal digest mismatch")
        check(inspect(j,jh)["attachedLedgerSha256"] is None,"mismatched build added attachment")

        # Exact bytes returned by verification, not a second filesystem read.
        swap = work/"swapping-evidence"; shutil.copytree(e,swap)
        ch=work/"captured-once"; hp=create(ch)
        harness=work/"harness.py"
        harness.write_text("""import os, sys, signal
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import strategy_lifecycle as target
mode=sys.argv[2]
sys.argv=[str(target.__file__),*sys.argv[3:]]
if mode=="swap":
    original=target.batch.capture_and_verify
    def capture(*args):
        observed=original(*args)
        for p in args[0].iterdir(): p.write_bytes(b"changed after read")
        return observed
    target.batch.capture_and_verify=capture
else:
    original=os.link
    def stage(*args,**kwargs):
        if mode=="after": original(*args,**kwargs)
        print("AT-COMMIT",file=sys.stderr,flush=True)
        signal.pause()
    os.link=stage
target.main()
""")
        after=good(cli(harness,OP.parent,"swap",*att(ch,hp,source=swap)))
        check(inspect(ch,after["headSha256"])["attachedLedgerSha256"]==ep and
              base64.b64decode(json.loads((ch/A).read_bytes())["ledgerBase64"])==(e/LEDGER).read_bytes() and
              (swap/LEDGER).read_bytes()!= (e/LEDGER).read_bytes(),"verify-then-reopen race")
        for mode in ("before","after"):
            j=work/f"crash-{mode}"; jh=create(j)
            with subprocess.Popen([sys.executable,harness,OP.parent,mode,*map(str,att(j,jh))],cwd=work,env=nodot,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
                try:
                    ready,_,_=select.select([p.stderr],[],[],15)
                    check(ready and p.stderr.readline()==b"AT-COMMIT\n","did not reach exact fault point")
                finally:
                    p.kill()
                output,err=p.communicate(timeout=5)
                check(p.returncode==-signal.SIGKILL and not output and not err,"test did not lose ACK")
            pending=[x for x in j.iterdir() if x.name.startswith(".pending-")]
            check(len(pending)==1 and (j/A).exists()==(mode=="after"),"wrong crash point")
            check((inspect(j,jh)["attachedLedgerSha256"]==ep)==(mode=="after"),"pending promoted or committed lost")
            rr=good(cli(OP,*att(j,jh)))
            check(rr["replayed"]==(mode=="after") and inspect(j,rr["headSha256"])["attachedLedgerSha256"]==ep,
                  "lost ACK did not recover idempotently")

        for same in (False,True):
            j=work/f"race-{same}"; jh=create(j)
            requests=["join-left","join-left" if same else "join-right"]
            # Hold both under real independent process execution; the stable journal lock serializes commit checks.
            def spawn(r):
                return subprocess.Popen([sys.executable,OP,*map(str,att(j,jh,r))],cwd=work,env=nodot,
                                        stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            with spawn(requests[0]) as a,spawn(requests[1]) as b:
                ar,ae=a.communicate(timeout=15);br,be=b.communicate(timeout=15)
                if same:
                    check(a.returncode==b.returncode==0 and not ae and not be and
                          sorted([json.loads(ar)["replayed"],json.loads(br)["replayed"]])==[False,True],"same-ID writer race")
                else:
                    check(sorted([a.returncode,b.returncode])==[0,1] and
                          b"Stale expected journal head" in (ae+be) and bool(ar)!=bool(br),"different-ID writer race")
            check(inspect(j,jh)["attachedLedgerSha256"]==ep,"race erased committed slot")

        # A synthetic valid ledger with no scoring pass has no scorer report or invented outcomes.
        no_prop=work/"no-scheduled.json"; orig=json.loads(FIXTURE.read_bytes())
        for p in orig["proposals"]:p["disposition"]="skip"
        no_prop.write_bytes(wire(orig))
        ss,ps,ee,pe=batch(no_prop,suffix="-skip")
        j=work/"skipped"
        js=good(cli(OP,"init",j,"skip-init",ss,ps))["headSha256"]
        final=good(cli(OP,"attach",j,"skip-attach",ps,js,ee,pe))["headSha256"]
        r=good(cli(OP,"inspect",j,ps,final))
        check(r["scorerReportSha256"] is None and r["attachedLedgerSha256"]==pe and
              not (ee/REPORT).exists() and set(x["lifecycle"] for x in r["attempts"])=={"rejected","skippedAsSealed"} and
              all(x["result"] is None for x in r["attempts"]),"all-skipped packet invented historical results")
    print("PASS: two immutable verified lifecycle revisions, old-head/rollback checks, real SIGKILL retry and writer races, no rescoring")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]) if len(sys.argv)>2 else None)
