"""Isolated offline actual paired-book native save/restore proof. Not a default suite."""
import csv
import hashlib
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
REF = HERE / "paired-paper-portfolio"
WATCH = runpy.run_path(str(HERE / "check_synthetic_paper_recovery_status.py"))
MANIFEST = "bbcb281bc8ba1b65c7bfeea184c04d657e4fd8a6c7252d79a06195b5b2799e5f"
C4 = "57943eb9ccddbaffa12d7d38343f9316548f20a193b16a23223c35cb71f24620"
C5 = "c0a2c202ded4c197717668fc1b2a7298831d156c0999620765efaa74cee309a2"
HEAD = "fenced-paper-head.json"
LOCK = ".fenced-paper.lock"
METADATA = ("enrollment.json", "portfolio-contract.json", "paired-cohort.jsonl")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def raw(obj):
    return (json.dumps(obj, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def table(b):
    return list(csv.DictReader(b.decode().splitlines(), delimiter="\t"))


def load():
    manifest = (REF / "exact-role-pins.tsv").read_bytes()
    assert sha(manifest) == MANIFEST
    entries = {}
    for pin, size, name in csv.reader(manifest.decode().splitlines(), delimiter="\t"):
        b = (REF / name).read_bytes()
        assert len(b) == int(size) and sha(b) == pin and name not in entries
        entries[name] = b
    assert len(entries) == 35 and set(entries) == {x.relative_to(REF).as_posix() for x in REF.rglob("*")
        if x.is_file()} - {"exact-role-pins.tsv"}
    assert (len(entries["expected/canonical-portfolio-c4.json"]), sha(entries["expected/canonical-portfolio-c4.json"])) == (3485, C4)
    assert (len(entries["expected/canonical-portfolio-c5.json"]), sha(entries["expected/canonical-portfolio-c5.json"])) == (3771, C5)
    assert json.loads(entries["expected/canonical-portfolio-c5.json"])["predecessorSha256"] == C4
    return entries


def write(p, data):
    with p.open("xb") as f:
        assert f.write(data) == len(data)


def make(root, name, corpus, selected=()):
    p = root / name
    p.mkdir(mode=0o700)
    for f in selected:
        write(p / f, corpus["inputs/" + f])
    return p


def capture_state(path, expected):
    assert sorted(x.name for x in path.iterdir()) == [LOCK, HEAD]
    h, lock = (path / HEAD).lstat(), (path / LOCK).lstat()
    for st in (h, lock):
        assert stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600 and st.st_nlink == 1
    assert 0 < h.st_size <= 4096 and (path / HEAD).read_bytes() == expected
    assert lock.st_size == 0 and (path / LOCK).read_bytes() == b""
    return (h.st_dev, h.st_ino, h.st_mtime_ns, h.st_ctime_ns), (lock.st_dev, lock.st_ino)


def command(exe, label, output, argv, cwd, status, watched=None, expected_opens=None):
    watch = None
    if watched is not None:
        before = WATCH["inventory"](watched)
        write(output / f"{label}.input-before.json", raw(before))
        watch = WATCH["WatchReads"](watched, before)
    started = time.monotonic_ns()
    call = [*map(str, exe),*map(str, argv)]
    c = subprocess.Popen(call, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        proc = Path(f"/proc/{c.pid}/stat").read_text()
        start_ticks = int(proc[proc.rindex(")") + 2:].split()[19])
        actual, error = c.communicate(timeout=10)
        assert len(actual) < 16000 and not error and actual.count(b"\n") == 1 and actual.endswith(b"\n"), (label, actual, error)
    finally:
        if c.poll() is None:
            c.kill()
            c.wait(timeout=3)
        events = watch.finish() if watch is not None else None
        c.stdout.close(); c.stderr.close()
    for suffix, b in (("stdout", actual), ("stderr", error), ("status", f"{c.returncode}\n".encode()),
        ("owner.json", raw(dict(pid=c.pid,startTicks=start_ticks,startMonoNs=started,endMonoNs=time.monotonic_ns(),
         exit=c.returncode,stdoutEOF=True,stderrEOF=True,argv=call)))):
        write(output/f"{label}.{suffix}",b)
    assert c.returncode == status,(label,c.returncode,actual,error)
    if watch is not None:
        write(output/f"{label}.io.json",raw(events))
        after = WATCH["inventory"](watched)
        write(output/f"{label}.input-after.json", raw(after))
        assert before==after,(label,events)
        assert not any(mask & WATCH["WatchReads"].CHANGE for _,mask in events),(label,events)
        opens=[path for path, flags in events if flags & WATCH["WatchReads"].OPEN]
        assert opens==expected_opens,(label,opens,expected_opens)
    return json.loads(actual)


def expected_phase(result, phase, ph, *, created):
    fields = ph[phase]; stats = result["stats"]
    for actual,expected in [("restoredOwners","booksHydrated"),("ownedQuotes","ownedQuotes"),("historicalApply","historicalApply"),
            ("nativeApply","actualNewApply"),("pauseEdges","actualNativePause"),("commits","commitCAS")]:
        assert stats[actual] == int(fields[expected]), (phase, actual, stats)
    assert stats["createdOwners"]==created,(phase,stats)
    dest=result.get("snapshot",result)
    assert dest["sharedAdmission"]==fields["sharedAdmission"]=="unavailable"
    assert dest["availableCashCents"] is None and not dest["operatingAuthority"]


def facts(result, generation, body):
    r=result["snapshot"]
    assert r["sharedAdmission"]=="unavailable" and r["availableCashCents"] is None and r["operatingAuthority"] is False
    assert r["generation"]==generation and r["cut"]==body["cohort"][0]
    assert r["observedReceiverUtc"]==body["cohort"][1] and r["predecessorSha256"]==body["predecessorSha256"]
    assert r["bytes"] == len(raw(body)) and r["headSha256"] == sha(raw(body))
    for view, (key, digest, q) in zip(r["books"],body["books"],strict=True):
        assert sha(raw(q))==digest
        assert (view["key"],view["instrument"],view["owner"],view["entryControl"])==(key,q["instrument"],q["bookOwner"],"paused")
        assert (view["position"],view["reservedBuy"],view["workingOrder"],view["cancelPending"],view["order"])==(
            q["position"],q["workingBuyReserved"],q["workingOrder"],q["orders"][0][7],q["orders"][0])
        assert view["fills"] == q["fills"] and view["frontier"] == q["frontier"]
        assert view["acceptedAndRejectedIdentities"] == [[a[0],a[2],a[6],a[7]] for a in q["actions"]]
        assert view["cancellation"] == ("pending" if q["orders"][0][7] else "confirmed" if q["orders"][0][4] else "none")
    assert r["books"][0]["order"][0]==r["books"][1]["order"][0]=="W1"
    assert r["books"][0]["fills"][0][1]==r["books"][1]["fills"][0][1]=="F1"


def expected_native(seq, report):
    defs={"scope":("key", str),"phase":("phase",str),"line":("line",int), "nativeIndex":("nativeIndex",int),
          "id":("id",str),"order":("order",str),"outcome":("outcome",str),"reason":("reason",str),
          "held":("held",int),"reserved":("reserved",int),"working":("working",str),
          "cancelPending":("cancelPending",lambda x:x=="true"),"fillUnits":("fillUnits",int),
          "fillMinor":("fillMinor",int),"quoteResult":("quoteResult",str)}
    for target,actual in zip(seq,report["native"],strict=True):
        estimate = {label: f(target[k]) if target[k]!="-" else None for k,(label,f) in defs.items()}
        assert estimate==actual,(estimate,actual)


def main():
    host, dll, out = (Path(a).resolve() for a in sys.argv[1:])
    assert host.name=="dotnet" and dll.name=="PaperPortfolioAuthority.dll" and out.is_absolute()
    exe=(host,dll)
    os.umask(0o077)
    out.mkdir(mode=0o700)
    work, evidence = out/"work",out/"observed"
    work.mkdir();evidence.mkdir()
    fixtures=load()
    meta=make(work,"metadata",fixtures,METADATA)
    old_name=[f for f in ("A-old-quotes.jsonl","B-old-quotes.jsonl","A-old-actions.json","B-old-actions.json")]
    new_name=[f.replace("-old-","-fresh-") for f in old_name]
    old=make(work,"old-ingress",fixtures,old_name)
    new=make(work,"fresh-ingress",fixtures,new_name)
    store=make(work,"portfolio-basket",fixtures)
    expected=[fixtures[f"expected/canonical-portfolio-c{n}.json"] for n in (4,5)]
    bodies=[json.loads(x) for x in expected]
    phases={r["phase"]:r for r in table(fixtures["expected/owned-phases.tsv"])}
    edges=table(fixtures["expected/native-actions.tsv"])
    assert len(edges)==8

    seeded=command(exe,"seed-c4",evidence,("seed-portfolio",meta,old,store),work,0)
    assert seeded["kind"]=="pairedPaperPortfolioSeed"
    expected_phase(seeded,"seedC4",phases,created=2)
    expected_native(edges[:7],seeded)
    facts(seeded,1,bodies[0])
    before=capture_state(store,expected[0])
    write(evidence/"actual-c4.json",(store/HEAD).read_bytes())
    meta_open=["metadata/"+f for f in METADATA]
    store_open=["portfolio-basket/"+f for f in (LOCK,HEAD)]
    read4=command(exe,"read-c4",evidence,("inspect-portfolio",meta,store,C4,"none"),work,0,work,meta_open+store_open)
    expected_phase(read4,"readC4",phases,created=0)
    facts(read4,1,bodies[0])
    assert read4["stats"]["validatedPairs"] == read4["stats"]["matchedOuter"] == 1

    # Remove only our closed original staging files. The new native worker
    # does not receive those roles or the author's expected images.
    assert sorted(f.name for f in old.iterdir())==sorted(old_name)
    for f in old_name:
        (old/f).unlink()
    old.rmdir()
    assert not old.exists() and sorted(f.name for f in new.iterdir())==sorted(new_name)
    advanced=command(exe,"cold-c5",evidence,("continue-portfolio",meta,new,store,C4),work,0)
    assert advanced["kind"]=="pairedPaperPortfolioContinued" and advanced["observedFresh"]==["ready","ready"]
    expected_phase(advanced,"coldStepC5",phases,created=2)
    assert advanced["stats"]["validatedPairs"] == advanced["stats"]["matchedOuter"] == 1
    assert advanced["hydrated"] == read4["snapshot"]["books"]
    expected_native(edges[7:],advanced)
    facts(advanced,2,bodies[1])
    after=capture_state(store,expected[1])
    assert before[1]==after[1] and before[0][:2]!=after[0][:2]
    write(evidence/"actual-c5.json",(store/HEAD).read_bytes())
    read5=command(exe,"read-c5",evidence,("inspect-portfolio",meta,store,C5,C4),work,0,work,meta_open+store_open)
    expected_phase(read5,"readC5",phases,created=0)
    facts(read5,2,bodies[1])

    refused=command(exe,"stale-prior",evidence,("continue-portfolio",meta,new,store,C4),work,1,work,meta_open+store_open)
    expected_phase(refused,"staleParentSelector",phases,created=0)
    assert refused["stage"]=="expectedHead" and refused["stats"]["matchedOuter"]==0 and refused["books"] is None
    assert capture_state(store,expected[1])==after

    probe=make(work,"probe",fixtures)
    # Direct actual product standalone decoder sees each independently good
    # scoped member in its authentic original cohort, not availability by tag.
    owned={}
    for cut,body in zip((4,5),bodies,strict=True):
        for key,digest,part in body["books"]:
            b=fixtures[f"expected/independent-book-{key}-c{cut}.json"]
            assert b==raw(part) and sha(b)==digest
            path=probe/f"verified-{key}-c{cut}.json"
            write(path,b)
            val=command(exe,f"independent-{key}-c{cut}",evidence,
                        ("probe-independent-book",meta,path,digest,key,cut),work,0,
                        work,meta_open+["probe/"+path.name])
            assert val["kind"]=="pairedStandaloneBookVerified" and val["book"]["key"]==key
            assert val["book"]["position"]==part["position"] and val["book"]["frontier"]==part["frontier"]
            assert val["stats"]["matchedOuter"]==1 and val["stats"]["createdOwners"]==0
            owned[key,cut]=[key,digest,part]

    # A valid model reaches the actual cold constructor seam twice. The
    # mixed probes below use the same admission route but must not reach it.
    valid=probe/"valid-current-model.json"
    write(valid,expected[1])
    ok=command(exe,"valid-model-constructs",evidence,("probe-paired-preflight",meta,valid,C5,C4),
               work,0,work,meta_open+["probe/"+valid.name])
    assert ok["stats"]["createdOwners"]==ok["stats"]["restoredOwners"]==2
    assert ok["stats"]["validatedPairs"]==ok["stats"]["matchedOuter"]==1 and ok["stats"]["commits"]==ok["stats"]["nativeApply"]==0
    faults=table(fixtures["expected/faults.tsv"])
    assert len(faults)==13
    for f in faults:
        label=f["role"]
        bytes_=fixtures[f"model-faults/{label}.json"]
        p=probe/(label+".json")
        write(p,bytes_)
        if label.startswith("mixed-"):
            a,b=(4,5) if label=="mixed-a-prior-b-current" else (5,4)
            assert json.loads(bytes_)["books"]==[owned["A",a],owned["B",b]]
            assert sha(bytes_) not in (C4,C5)
        failure=command(exe,label,evidence,("probe-paired-preflight",meta,p,sha(bytes_),C4),
                        work,1,work,meta_open+["probe/"+p.name])
        acceptable={"A_B_rosterRequired":{"roster","closedRoster"}}.get(f["disposition"],{f["disposition"]})
        assert failure["stage"] in acceptable,(label,failure)
        assert failure["kind"]=="pairedPaperPortfolioUnavailable" and all(failure[k] is None for k in ("books","cut","generation","availableCashCents"))
        stats=failure["stats"]
        assert stats["matchedOuter"]==1 and stats["validatedPairs"]==0
        assert stats["createdOwners"]==stats["nativeApply"]==stats["pauseEdges"]==stats["commits"]==0
        assert stats["ownedQuotes"]==stats["restoredOwners"]==stats["historicalApply"]==0
    assert capture_state(store,expected[1])==after
    write(evidence/"summary.json",raw(dict(actualColdBooks=2,oldQuotes=8,freshQuotes=2,
        actualNativeApply=8,actualPausesAtSeed=2,actualHeldLockPublications=2,coherentNegativeBeforeConstruction=13,
        mixedIndependentlyValidBeforeConstruction=2,c4Bytes=3485,c5Bytes=3771,aColdApply=0,bColdApply=1)))
    print("Paired paper portfolio: 2 actual books / 10 owned quotes / 8 native Apply / 2 native Pauses / 2 whole publications.")
    print("Before construction: both exact coherent mixed pairs and all 13 re-pinned controls refused; stale actual head untouched.")
    print("Cold no-prefix restore preserved both Paused, cash unknown and shared admission unavailable; actual B-only confirmation.")


if __name__ == "__main__":
    main()
