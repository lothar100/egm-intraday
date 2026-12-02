"""Finite offline actual saved peer/process witness, not the official roster."""
import base64
import json
from pathlib import Path
import os
import runpy
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
SYNC = runpy.run_path(str(HERE/"check_paired_saved_read_sync.py"))
LEGACY = SYNC["LEGACY"]
META, HEAD, LOCK = (LEGACY[k] for k in ("METADATA","HEAD","LOCK"))
write, raw, sha, table = (LEGACY[k] for k in ("write","raw","sha","table"))
ROOT = HERE/"paired-paper-pipe"
MANIFEST = "3b19aa1e03c3837a0e9a22eaea071901b6f3bdda6b3cbb7c1a9175076d91d182"
FIXTURE = HERE/"paired_pipe_controlled_child.py"
FIXTURE_SHA = "d3d8df109b5d9104a85460205e46ce6c7cbc5931be5b771c5f7d0f9055951828"
PYTHON = Path("/usr/bin/python3")
PYTHON_SHA = "889c603f0d17cb54060951bcf4c4f9b8c9ebd9e52b392c70209bbb9755d797d9"


def load():
    manifest = (ROOT/"exact-role-pins.tsv").read_bytes()
    assert sha(manifest) == MANIFEST
    entries = {}
    for line in manifest.decode("ascii").splitlines():
        name, n, digest = line.split("\t")
        b = (ROOT/name).read_bytes()
        assert len(b)==int(n) and sha(b)==digest and name not in entries
        entries[name]=b
    assert len(entries)==21 and set(entries)=={p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*")
        if p.is_file()}-{"exact-role-pins.tsv"}
    assert sha(FIXTURE.read_bytes())==FIXTURE_SHA and sha(PYTHON.read_bytes())==PYTHON_SHA
    assert entries["barrier-tokens.bin"]==b"123"
    return entries


def pipe(record, expected_out, expected_err, stopped=False):
    data=base64.b64decode(record["stdout"],validate=True)
    err=base64.b64decode(record["stderr"],validate=True)
    assert data==expected_out and err==expected_err, (record["stdoutBytes"],record["stderrBytes"])
    assert record["stdoutSha256"]==sha(data) and record["stderrSha256"]==sha(err)
    assert record["stdoutBytes"]==len(data) and record["stderrBytes"]==len(err)
    assert all(record[k].startswith("pipe:[") and record[k].endswith("]") for k in ("stdinPipe","stdoutPipe","stderrPipe"))
    assert len({record[k] for k in ("stdinPipe","stdoutPipe","stderrPipe")})==3
    assert record["pid"]>0 and record["startTicks"]>0 and record["waitObserved"] is True
    if stopped:
        assert record["exit"] not in (None,0) and record["ownedStopped"] is True
        assert record["stdoutEof"] is (len(data)<=4104) and record["stderrEof"] is (len(err)<=64)
    else:
        assert record["stdoutEof"] is True and record["stderrEof"] is True and record["ownedStopped"] is False
    return data,err


def read_local(chosen, cut, known, phase="verifiedAsOf", reason=None):
    assert chosen == dict(state=phase,reason=reason,
        pair=SYNC["projection"](json.loads(known[cut]),sha(known[cut])))


def controlled(exe, metadata, roles, output, known, cwd, deadline):
    label="controlled"
    argv=list(map(str,(*exe,"exercise-paired-owned-closure",metadata,FIXTURE,roles)))
    before,started=time.monotonic(),time.monotonic_ns()
    child=subprocess.Popen(argv,cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        ident=Path(f"/proc/{child.pid}/stat").read_text()
        ticks=int(ident[ident.rindex(")")+2:].split()[19])
        result,err=child.communicate(timeout=max(0.01,min(40,deadline-before)))
    finally:
        if child.poll() is None:
            child.kill(); child.wait(timeout=3)
    for suffix,data in [("stdout",result),("stderr",err),("status",f"{child.returncode}\n".encode()),
            ("owner.json",raw(dict(pid=child.pid,ticks=ticks,argv=argv,startMonoNs=started,endMonoNs=time.monotonic_ns(),
            wait=child.returncode,stdoutEOF=True,stderrEOF=True)))]:
        write(output/f"{label}.{suffix}",data)
    assert child.returncode==0 and not err and len(result)<=180000 and result.endswith(b"\n") and result.count(b"\n")==1
    return json.loads(result)


def inspect_cases(report,literal,known):
    assert report["kind"]=="pairedSavedPipeOwnedCases"
    phases=table(literal["physical-phases.tsv"])
    for actual,row in zip(report["phases"],phases,strict=True):
        assert actual["phase"]==row["phase"] and actual["stdoutBytes"]==int(row["physStdoutBytes"]) and actual["stderrBytes"]==0
        for observed,expected in (("stdoutEof","physStdoutEOF"),("stderrEof","physStderrEOF"),
            ("alive","ownedChildAlive"),("wait","waitObserved"),("byteAdmissions","clientByteAdmission"),
            ("typed","typed"),("consume","consume")):
            assert int(actual[observed])==int(row[expected]),(row,actual)
        assert actual["exit"] == (None if row["exit"]=="-" else int(row["exit"]))
        if row["view"]=="Empty":
            assert actual["value"]==dict(state="empty",reason=None,pair=None)
        else:
            read_local(actual["value"],5,known)
    pids,links=set(),set()
    cs=table(literal["controlled-cases.tsv"])
    for actual,row in zip(report["results"],cs,strict=True):
        assert actual["test"]==row["case"] and actual["outcome"]==row["outcome"] and actual["whole"]==row["wholePair"],(row,actual)
        assert actual["samePair"] is (row["wholePair"]!="C5VerifiedAsOf")
        assert (actual["bytes"],actual["typed"],actual["consume"])==tuple(map(int,(row["byteAdmissionDelta"],row["typedDecodeDelta"],row["consumeDelta"])))
        observed=actual["child"]
        assert observed["argv"]==[str(PYTHON),"-I","-B",str(FIXTURE),row["case"],str(ROOT)]
        e=b"" if row["stderr"]=="-" else literal["wire/"+row["stderr"]]
        assert (observed["pid"],observed["startTicks"]) not in pids
        assert observed["stdoutPipe"] not in links and observed["stderrPipe"] not in links
        pids.add((observed["pid"],observed["startTicks"])); links.update([observed["stdoutPipe"],observed["stderrPipe"]])
        s=row["actualExpectedExit"]=="owned-stop"
        pipe(observed,literal["wire/"+row["stdout"]],e,s)
        if not s: assert observed["exit"]==int(row["actualExpectedExit"])
        if row["wholePair"]=="SameHistoricalC5":
            reason="invalidImage" if row["outcome"] in ("InvalidImage","OutputLimitRevoked") and row["case"] in (
                "bad-image","stdout-cap-exact") else "unavailable"
            read_local(actual["value"],5,known,"historical",reason)
        else:
            read_local(actual["value"],5,known)
    for seen,row in zip(report["revoked"],table(literal["ticket-revocation.tsv"]),strict=True):
        assert seen["stage"]==row["stage"] and seen["owns"] is (row["ownedCheck"]=="true")
        assert seen["holdsReplaced"] is (row["currentTicket"]=="S")
        assert seen["sameLocal"] is True and seen["bytes"]==seen["typed"]==seen["consume"]==0
        read_local(seen["value"],5,known)


def main():
    host,dll,out=map(lambda x:Path(x).resolve(),sys.argv[1:])
    t0=time.monotonic()
    assert host.name=="dotnet" and dll.name=="PaperPortfolioAuthority.dll"
    os.umask(0o077)
    out.mkdir(mode=0o700); work=out/"work"; output=out/"observed"; work.mkdir();output.mkdir()
    corpus,literal=LEGACY["load"](),load()
    known={n:literal[f"wire/full-c{n}.bin"][8:] for n in (4,5)}
    bodies={k:json.loads(v) for k,v in known.items()}
    make=LEGACY["make"]; meta=make(work,"metadata",corpus,META)
    old_names=("A-old-quotes.jsonl","B-old-quotes.jsonl","A-old-actions.json","B-old-actions.json")
    fresh_names=tuple(x.replace("-old-","-fresh-") for x in old_names)
    old=make(work,"old-ingress",corpus,old_names); fresh=make(work,"fresh-ingress",corpus,fresh_names)
    store=make(work,"portfolio-basket",corpus)
    cmd=(host,dll); run=LEGACY["command"]; fact=LEGACY["facts"]; phase=LEGACY["expected_phase"]
    stages={r["phase"]:r for r in table(corpus["expected/owned-phases.tsv"])}
    edges=table(corpus["expected/native-actions.tsv"])
    seed=run(cmd,"native-seed",output,("seed-portfolio",meta,old,store),work,0)
    phase(seed,"seedC4",stages,created=2); fact(seed,1,bodies[4]); LEGACY["expected_native"](edges[:7],seed)
    capture=LEGACY["capture_state"]; states={4:capture(store,known[4])}
    write(output/"actual-c4.json",(store/HEAD).read_bytes())
    for f in old_names: (old/f).unlink()
    old.rmdir()
    assert not old.exists()
    ids=set(); pipes=set()
    for row in table(literal["real-read-oracle.tsv"]):
        n, label=int(row["cut"]),row["lifetime"]
        if label=="A5fresh":
            assert len(ids)==4 and not old.exists()
            new=run(cmd,"native-advance",output,("continue-portfolio",meta,fresh,store,sha(known[4])),work,0)
            phase(new,"coldStepC5",stages,created=2); fact(new,2,bodies[5]);LEGACY["expected_native"](edges[7:],new)
            assert new["hydrated"]==seed["snapshot"]["books"]
            states[5]=capture(store,known[5]);write(output/"actual-c5.json",(store/HEAD).read_bytes())
            assert states[4][1]==states[5][1] and states[4][0][:2]!=states[5][0][:2]
        expected_opens=[*(f"metadata/{k}" for k in META)]*2+[f"portfolio-basket/{k}" for k in (LOCK,HEAD)]
        a=run(cmd,label,output,("client-paired-saved-once",meta,store),work,0,watched=work,expected_opens=expected_opens)
        assert a["kind"]=="pairedSavedPipeClient" and a["outcome"]==f"FullC{n}"
        assert a["initial"]==dict(state="empty",reason=None,pair=None)
        assert (a["bytes"],a["typed"],a["consume"])==tuple(map(int,(row["clientByteAdmissions"],row["clientTyped"],row["consumes"])))
        read_local(a["value"],n,known)
        values=a["value"]["pair"]
        for member in ("A","B"):
            view=values[member.lower()]
            assert (view["position"],view["reservedBuy"],view["workingOrder"],view["cancellation"])==(
                int(row[member+"held"]),int(row[member+"reserve"]),
                None if row[member+"working"]=="-" else row[member+"working"],row[member+"cancel"])
        c=a["child"]
        pipe(c,literal["wire/"+row["frame"]],b"")
        assert c["exit"]==0 and c["argv"]==list(map(str,(*cmd,"emit-paired-saved-once",meta,store)))
        host_owner=json.loads((output/f"{label}.owner.json").read_bytes())
        for tup in ((host_owner["pid"],host_owner["startTicks"]),(c["pid"],c["startTicks"])):
            assert tup not in ids;ids.add(tup)
        assert c["pid"]!=host_owner["pid"] and c["startTicks"]>=host_owner["startTicks"]
        for socketless in ("stdoutPipe","stderrPipe"):
            assert c[socketless] not in pipes;pipes.add(c[socketless])
        assert capture(store,known[n]) == states[n]
    assert len(ids)==8 and len(pipes)==8
    checks=controlled(cmd,meta,ROOT,output,known,work,t0+60)
    inspect_cases(checks,literal,known)
    assert capture(store,known[5])==states[5] and time.monotonic()-t0<60
    result=dict(realClients=4,actualReadHelpers=4,wholeCaptures=4,freshC5=2,controlledProcesses=17,
                stagedPhases=4,revocationRows=6,controlledAdmissions=3,controlledTyped=1,controlledConsumes=13)
    write(output/"summary.json",raw(result))
    print(raw(result).decode().rstrip())


if __name__=="__main__":
    main()
