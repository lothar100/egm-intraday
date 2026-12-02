"""Explicit bounded offline saved portfolio transport seam; not an official suite."""
import json
import os
from pathlib import Path
import runpy
import selectors
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
LEGACY = runpy.run_path(str(HERE / "check_paired_paper_portfolio.py"))
META, HEAD, LOCK = (LEGACY[k] for k in ("METADATA", "HEAD", "LOCK"))
write, raw, sha, table = (LEGACY[k] for k in ("write", "raw", "sha", "table"))
WATCH = LEGACY["WATCH"]["WatchReads"]
inventory = LEGACY["WATCH"]["inventory"]
LITERAL = HERE / "paired-paper-sync"
MANIFEST = "e75c3f98381762535a1f555dc3de69032b809d71b01ca6eb51bcd52d67eb54bb"
ROLE_NAMES = ("continue-token.bin", "current-malformed.json", "expected-transitions.tsv", "known-c4.json",
              "known-c5.json", "known-mixed-a-current-b-prior.json", "proposed-steps.tsv", "protocol.txt")
STATES = {
    "X": ("unattached", None, None), "E": ("empty", None, None), "EU": ("empty", "unavailable", None),
    "C4V": ("verifiedAsOf", None, 4), "C5V": ("verifiedAsOf", None, 5),
    "C4HD": ("historical", "detached", 4), "C5HO": ("historical", "olderRevision", 5),
    "C5HU": ("historical", "unavailable", 5), "C5HI": ("historical", "invalidImage", 5),
}
BARRIER = b'{"kind":"pairedSyncDetachedReady"}\n'


def roles():
    manifest = (LITERAL / "exact-role-pins.tsv").read_bytes()
    assert sha(manifest) == MANIFEST
    assert tuple(row.split("\t")[0] for row in manifest.decode("ascii").splitlines()) == ROLE_NAMES
    assert {p.name for p in LITERAL.iterdir()} == {*ROLE_NAMES, "exact-role-pins.tsv"}
    result = {}
    for row in manifest.decode("ascii").splitlines():
        name, size, pin = row.split("\t")
        data = (LITERAL / name).read_bytes()
        assert (len(data), sha(data)) == (int(size), pin)
        result[name] = data
    return result


class Witness:
    def __init__(self, command, cwd, output):
        self.command, self.output = command, output
        self.owned = subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, bufsize=0)
        self.start = time.monotonic()
        self.start_ns = time.monotonic_ns()
        self.selector = selectors.DefaultSelector()
        self.actual = {"stdout": bytearray(), "stderr": bytearray()}
        self.eof = set()
        try:
            for field in self.actual:
                self.selector.register(getattr(self.owned, field), selectors.EVENT_READ, field)
            proc = Path(f"/proc/{self.owned.pid}/stat").read_text()
            self.ticks = int(proc[proc.rindex(")") + 2:].split()[19])
        except BaseException:
            self.close()
            raise

    def next(self, deadline):
        now = time.monotonic()
        assert now < deadline and len(self.eof) < 2, "owned observer incomplete"
        for key, _ in self.selector.select(deadline - now):
            part = os.read(key.fileobj.fileno(), 4096)
            if not part:
                self.eof.add(key.data)
                self.selector.unregister(key.fileobj)
                continue
            self.actual[key.data] += part
            assert len(self.actual[key.data]) <= (131072 if key.data == "stdout" else 4096)

    def barrier(self, store):
        while b"\n" not in self.actual["stdout"]:
            self.next(self.start + 30)
        assert self.actual["stdout"] == BARRIER and not self.actual["stderr"] and not self.eof
        assert self.owned.poll() is None
        opened = Path(f"/proc/{self.owned.pid}/fd")
        for fd in opened.iterdir():
            try:
                path = os.readlink(fd)
            except FileNotFoundError:
                continue
            assert path != str(store) and not path.startswith(f"{store}/"), "read descriptor leaked at barrier"
        write(self.output / "sync-barrier.stdout", BARRIER)

    def finish(self, token):
        assert time.monotonic() <= self.start + 30
        assert self.owned.stdin.write(token) == len(token)
        self.owned.stdin.close()
        while len(self.eof) != 2:
            self.next(self.start + 60)
        code = self.owned.wait(timeout=max(0.01, self.start + 60 - time.monotonic()))
        record = dict(pid=self.owned.pid,startTicks=self.ticks,startMonoNs=self.start_ns,endMonoNs=time.monotonic_ns(),
                      argv=self.command,exit=code,stdoutEOF=True,stderrEOF=True)
        for role in ("stdout", "stderr"):
            write(self.output / f"sync.{role}", self.actual[role])
        write(self.output / "sync.status", f"{code}\n".encode())
        write(self.output / "sync.owner.json", raw(record))
        out, err = bytes(self.actual["stdout"]), bytes(self.actual["stderr"])
        assert code == 0 and not err and out.startswith(BARRIER) and out.count(b"\n") == 2 and out.endswith(b"\n")
        return json.loads(out[len(BARRIER):])

    def close(self):
        if self.owned.poll() is None:
            self.owned.kill()
            self.owned.wait(timeout=3)
        for f in (self.owned.stdin, self.owned.stdout, self.owned.stderr):
            f.close()
        self.selector.close()


class ReadInterval:
    def __init__(self, work, out, label):
        self.work, self.out, self.label = work, out, label
        self.before = inventory(work)
        self.watch = WATCH(work, self.before)
        write(out / f"{label}.before.json", raw(self.before))

    def finish(self, opens=None):
        if self.watch is None:
            return
        watch, self.watch = self.watch, None
        events = watch.finish()
        write(self.out / f"{self.label}.events.json", raw(events))
        after = inventory(self.work)
        write(self.out / f"{self.label}.after.json", raw(after))
        assert after == self.before and not any(mask & WATCH.CHANGE for _, mask in events)
        if opens is not None:
            actual = [p for p, mask in events if mask & WATCH.OPEN]
            assert actual == opens, (actual, opens)


def projection(body, pin):
    def book(values):
        key, _, saved = values
        order = saved["orders"][0]
        return dict(key=key,instrument=saved["instrument"],owner=saved["bookOwner"],position=saved["position"],
                    reservedBuy=saved["workingBuyReserved"],workingOrder=saved["workingOrder"],entryControl="paused",
                    cancellation="pending" if order[7] else "confirmed" if order[4] else "none")
    return dict(schemaVersion=1,kind="pairedPaperSavedView",enrollmentSha256=body["enrollmentSha256"],
                portfolioScope=body["scope"],headSha256=pin,revision=body["generation"],cut=body["cohort"][0],
                receiver=body["cohort"][1],predecessorSha256=body["predecessorSha256"],a=book(body["books"][0]),
                b=book(body["books"][1]),sharedAdmission="unavailable",availableCashCents=None,operatingAuthority=False)


def verify(report, literal, physical):
    states = {cut: projection(json.loads(b), sha(b)) for cut, b in zip((4,5),physical,strict=True)}
    assert report.keys() == {"kind","data","scope","mixed","steps"}
    assert (report["kind"],report["data"],report["scope"]) == ("syntheticPairedSavedReadSync","offlineSynthetic","savedObservationOnly")
    assert report["mixed"] == {"stage":"crossCohort","typed":1,"matchedOuter":1,"verified":0}
    asked, expected = map(table,(literal["proposed-steps.tsv"],literal["expected-transitions.tsv"]))
    assert len(report["steps"]) == len(asked) == len(expected) == 55
    totals, last = [0]*5, [None,None]
    previous_local = [None,None]
    for result, ask, want in zip(report["steps"], asked, expected, strict=True):
        assert result.keys() == {"step","capture","sourceTyped","bytes","typed","consume","changedA","changedB","a","b"}
        row = tuple(map(int,(want["captureDelta"],want["captureDelta"],want["clientByteAdmissionDelta"],
                             want["clientTypedReadHeadDelta"],want["consumeDelta"])))
        assert ask["step"] == want["step"] == result["step"]
        assert row == tuple(result[k] for k in ("capture","sourceTyped","bytes","typed","consume"))
        totals = [i+j for i,j in zip(totals,row,strict=True)]
        for j,(actual,name,changed) in enumerate(zip(("a","b"),("A-state","B-or-Bnew-state"),("changedA","changedB"),strict=True)):
            state, reason, cut = STATES[want[name]]
            assert result[actual] == dict(state=state,reason=reason,pair=states.get(cut)), (ask,result)
            assert result[changed] is (cut != last[j]), (ask,result)
            if ask["step"] in {"14","20","25","26","29","31","43"}:
                assert result[actual] == previous_local[j], (ask,result)
            last[j] = cut
            previous_local[j] = result[actual]
    assert totals == [8,8,10,8,13]
    return dict(events=55,wholeSharedReads=8,sourceTyped=8,clientByteAdmissions=10,clientTyped=8,
                latestConsumes=13,pureTypedInvalid=1,readOnlyNativeEdges=0)


def main():
    host, dll, out = map(lambda arg: Path(arg).resolve(),sys.argv[1:])
    assert host.name == "dotnet" and dll.name == "PaperPortfolioAuthority.dll"
    os.umask(0o077)
    out.mkdir(mode=0o700); work=out/"work"; output=out/"observed"; work.mkdir();output.mkdir()
    prior, literal = LEGACY["load"](), roles()
    make = LEGACY["make"]
    metadata = make(work,"metadata",prior,META)
    old_names = ("A-old-quotes.jsonl","B-old-quotes.jsonl","A-old-actions.json","B-old-actions.json")
    new_names = tuple(n.replace("-old-","-fresh-") for n in old_names)
    old, new = make(work,"old-ingress",prior,old_names), make(work,"fresh-ingress",prior,new_names)
    store = make(work,"portfolio-basket",prior)
    cases = make(work,"sync-input",prior)
    case_names = ("proposed-steps.tsv","known-mixed-a-current-b-prior.json","current-malformed.json")
    for name in case_names:
        write(cases / name,literal[name])
    physical = [literal[f"known-c{n}.json"] for n in (4,5)]
    bodies = list(map(json.loads,physical))
    edges = table(prior["expected/native-actions.tsv"])
    phases = {r["phase"]:r for r in table(prior["expected/owned-phases.tsv"])}
    assert len(edges) == 8
    old_call, facts, capture, assert_phase, native = (LEGACY[k] for k in ("command","facts","capture_state","expected_phase","expected_native"))
    command = (host,dll)
    seed = old_call(command,"native-seed",output,("seed-portfolio",metadata,old,store),work,0)
    assert seed["kind"] == "pairedPaperPortfolioSeed"
    assert_phase(seed,"seedC4",phases,created=2); native(edges[:7],seed); facts(seed,1,bodies[0])
    before = capture(store,physical[0]); sample4 = (store/HEAD).read_bytes()
    write(output/"actual-c4.json",sample4)
    assert sorted(x.name for x in old.iterdir()) == sorted(old_names)
    for n in old_names:
        (old/n).unlink()
    old.rmdir()
    assert not old.exists() and sorted(p.name for p in new.iterdir()) == sorted(new_names)
    c4 = ReadInterval(work,output,"read-c4")
    c5 = None
    observer = None
    store_opens = [f"portfolio-basket/{name}" for name in (LOCK,HEAD)]
    try:
        argv = list(map(str,(*command,"exercise-paired-read-sync",metadata,store,cases)))
        observer = Witness(argv,work,output)
        observer.barrier(store)
        c4.finish([*(f"metadata/{n}" for n in META),*(f"sync-input/{n}" for n in case_names),*store_opens*3])
        assert capture(store,physical[0]) == before
        cold = old_call(command,"native-advance",output,("continue-portfolio",metadata,new,store,sha(sample4)),work,0)
        assert cold["kind"] == "pairedPaperPortfolioContinued" and cold["observedFresh"] == ["ready","ready"]
        assert_phase(cold,"coldStepC5",phases,created=2); native(edges[7:],cold); facts(cold,2,bodies[1])
        assert cold["hydrated"] == seed["snapshot"]["books"]
        after = capture(store,physical[1]); sample5 = (store/HEAD).read_bytes()
        assert (before[1] == after[1] and before[0][:2] != after[0][:2])
        write(output/"actual-c5.json",sample5)
        c5 = ReadInterval(work,output,"read-c5")
        received = observer.finish(literal["continue-token.bin"])
        c5.finish(store_opens*5)
        assert capture(store,physical[1]) == after
        assert before[1] == after[1]
        write(output/"physical-head-identities.json",raw(dict(c4=before,c5=after)))
        counts = verify(received,literal,(sample4,sample5))
        write(output/"summary.json",raw(counts))
        print(raw(counts).decode("ascii").rstrip())
    finally:
        if observer is not None:
            observer.close()
        c4.finish()
        if c5 is not None:
            c5.finish()


if __name__ == "__main__":
    main()
