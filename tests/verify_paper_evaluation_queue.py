"""Check finite admission, real evaluator lifetimes, exact artifacts, and fail-closed queue verification."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "ops/paper_evaluation_queue.py"
BATCH = ROOT / "ops/strategy_batch.py"
STRESS = ROOT / "fixtures/synthetic-strategy-exit-stress-v1.json"
RECEIPT = "queue-receipt.json"
TIMEOUT = 25


def wire(x):
    return (json.dumps(x, sort_keys=True, separators=(",", ":")) + "\n").encode()


def sha(x):
    return hashlib.sha256(x).hexdigest()


def invoke(path, *args):
    return subprocess.run([sys.executable, path, *args], timeout=TIMEOUT, capture_output=True)


def ok(p):
    assert p.returncode == 0 and not p.stderr and p.stdout.count(b"\n") == 1, p
    return json.loads(p.stdout)


def refused(p):
    assert p.returncode == 1 and not p.stdout and b"queue refused" in p.stderr, p


def wait_for(predicate, process, timeout=4):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        assert process.poll() is None, "Coordinator ended before observable worker barrier"
        time.sleep(.01)
    raise AssertionError("Evaluator did not reach the process barrier")


def alive(pid):
    return Path(f"/proc/{pid}").exists()


class Case:
    def __init__(self, root, release):
        self.root = root
        self.release = release
        self.inputs = root / "input"
        self.inputs.mkdir()
        self.gates = root / "gates"
        self.gates.mkdir()
        self.runtime = Path(shutil.which("dotnet")).resolve(strict=True)
        self.cohorts = {}

    def seal(self, name, weight, case="frozen", *, overlap=None, rejected=False, skipped=False):
        recipes = ["two-ready-bids-v1", "fixedEntry", "trailingBid", "noTrade"]
        body = [dict(alias=f"test{i}", recipe="badRecipe" if rejected else recipes[i], parentAlias=None,
                     hypothesis=f"Freeze {overlap if overlap is not None and i == 0 else name} {i}.",
                     disposition="skip" if skipped else "evaluate") for i in range(max(1, weight))]
        source = self.root / f"{name}.json"
        source.write_bytes(wire(dict(schemaVersion=1, batchId=name, maxAttempts=4, maxAdmissions=4, proposals=body)))
        folder = self.inputs / name
        result = ok(invoke(BATCH, "seal", source, case, self.release, folder))
        self.cohorts[name] = dict(id=name, sealFile=f"{name}/batch-seal.json", sealSha256=result["sealSha256"])
        return self.cohorts[name]

    def document(self, name, p, v, w, *rows):
        rows = [self.cohorts[row] if type(row) is str else row for row in rows]
        data = wire(dict(schemaVersion=1, maxParallelCohorts=p, maxReservedVersions=v, maxWaitingCohorts=w, cohorts=rows))
        path = self.inputs / name
        path.write_bytes(data)
        return self.inputs, name, sha(data)

    def standin(self, name, *, barrier=True, crash_stress=False):
        # A trusted launch wrapper holds the actual evaluator process at the exec boundary. In success
        # it execs the original .NET runtime with the same PID/arguments. The other process can be killed.
        shim = self.root / name
        shim.write_text(f"""#!{sys.executable}
import hashlib, os, pathlib, signal, sys, time
assert len(sys.argv) == 4 and sys.argv[2] == "strategy-selector-report"
assert not set(os.environ) - set("TZ LANG LC_ALL DOTNET_EnableDiagnostics DOTNET_CLI_TELEMETRY_OPTOUT DOTNET_NOLOGO DOTNET_MULTILEVEL_LOOKUP".split())
gate = pathlib.Path({str(self.gates)!r})
kind = "stress" if hashlib.sha256(pathlib.Path(sys.argv[3]).read_bytes()).hexdigest() == {sha(STRESS.read_bytes())!r} else "frozen"
events = sorted(gate.glob(kind + "-*-start"))
token = kind + "-" + str(len(events)+1)
(gate/(token+"-start")).write_text(str(os.getpid()))
if {barrier!r}:
    while not (gate/(token+"-go")).exists():
        time.sleep(.01)
if {crash_stress!r} and kind == "stress":
    os.kill(os.getpid(), signal.SIGKILL)
os.execv({str(self.runtime)!r}, [{str(self.runtime)!r}, *sys.argv[1:]])
""")
        shim.chmod(0o700)
        return shim

    def await_start(self, token, p):
        slot = self.gates / (token + "-start")
        wait_for(lambda: slot.exists() and slot.stat().st_size > 0, p)
        return int(slot.read_text())

    def release_gate(self, token):
        (self.gates / (token + "-go")).touch()

    def finish(self, command, *, mutate=False, reverse=False, crash=False):
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
            try:
                first = self.await_start("frozen-1", p)
                other = self.await_start("stress-1", p)
                assert first != other and alive(first) and alive(other)
                assert len(list(self.gates.glob("*-start"))) == 2
                if mutate:
                    # The observed first children prove preflight finished. Change queued seal and file names
                    # in the original source; the second wave must run only its private captured bytes.
                    input_seal = self.inputs/"late"/"batch-seal.json"
                    saved = input_seal.read_bytes()
                    input_seal.write_bytes(b"tampered after capture")
                earlier, later = (("stress-1", other), ("frozen-1", first)) if reverse else (
                    ("frozen-1", first), ("stress-1", other))
                self.release_gate(earlier[0])
                wait_for(lambda: not alive(earlier[1]), p)
                assert alive(later[1]) and len(list(self.gates.glob("*-start"))) == 2
                self.release_gate(later[0])
                queued = self.await_start("frozen-2", p)
                assert not alive(first) and not alive(other) and alive(queued)
                self.release_gate("frozen-2")
                stdout, stderr = p.communicate(timeout=TIMEOUT)
                assert p.returncode == 0 and not stderr, stderr
                if mutate:
                    input_seal.write_bytes(saved)
                linked = json.loads(stdout)
                assert linked["completion"] == ("completedWithFailures" if crash else "completed")
                for f in self.gates.iterdir():
                    f.unlink()
                return linked["receiptSha256"]
            finally:
                if p.poll() is None:
                    # Unblock launch stand-ins before aborting the isolated fixture.
                    for token in ("frozen-1", "stress-1", "frozen-2"):
                        self.release_gate(token)
                    p.kill()
                    p.communicate(timeout=TIMEOUT)


def bounded_inventory():
    # Exercise the hard early-termination boundary without creating a huge directory.
    sys.path.insert(0, str(ROOT/"ops"))
    from paper_evaluation_queue import require_members
    def first_bad():
        yield SimpleNamespace(name="expected")
        yield SimpleNamespace(name="unexpected")
        raise AssertionError("Verifier kept enumerating after first unknown entry")
    def make(entries):
        class Scan:
            def __enter__(self):
                return entries
            def __exit__(self, *_):
                return False
        return Scan()
    with patch("os.scandir", return_value=make(first_bad())):
        try:
            require_members(0, {"expected"})
        except ValueError as err:
            assert "Unexpected" in str(err)
        else:
            raise AssertionError("Unexpected entry was accepted")


def receipts(case, args):
    dest = case.root
    one = case.standin("trusted-controlled")
    fault = case.standin("trusted-fault", crash_stress=True)
    def cmd(exe, name):
        return [sys.executable, QUEUE, "run", *args, case.release, exe, dest/name]
    pin1 = case.finish(cmd(one, "result-one"), mutate=True, reverse=True)
    pin2 = case.finish(cmd(one, "result-two"), reverse=False)
    assert pin1 == pin2 and (dest/"result-one"/RECEIPT).read_bytes() == (dest/"result-two"/RECEIPT).read_bytes()
    broken = case.finish(cmd(fault, "result-fault"), reverse=True, crash=True)
    good = json.loads((dest/"result-one"/RECEIPT).read_bytes())
    bad = json.loads((dest/"result-fault"/RECEIPT).read_bytes())
    assert [a["status"] for a in good["outcomes"]] == ["evaluated", "evaluated", "evaluated", "deferredBackpressure"]
    assert [a["status"] for a in bad["outcomes"]] == ["evaluated", "evaluationFailed", "evaluated", "deferredBackpressure"]
    assert bad["outcomes"][1] == dict(ordinal=2, status="evaluationFailed", reason="executionOrEvidenceFailure", ledgerSha256=None)
    assert {x.name for x in (dest/"result-fault"/"results").iterdir()} == {"01", "03"}
    assert not list(case.gates.iterdir())
    for directory, digest, count in (("result-one", pin1, 3), ("result-fault", broken, 2)):
        assert ok(invoke(QUEUE, "verify", dest/directory, args[2], digest))["verifiedCohortLedgers"] == count

    # Leave the stress child blocked. The existing bounded runner, not the harness, must
    # SIGKILL and reap it before dispatching the next wave.
    with subprocess.Popen(cmd(one, "result-timeout"), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        try:
            earlier = case.await_start("frozen-1", p)
            hung = case.await_start("stress-1", p)
            case.release_gate("frozen-1")
            wait_for(lambda: not alive(hung), p, timeout=13)
            following = case.await_start("frozen-2", p)
            assert not alive(earlier) and not alive(hung) and alive(following)
            case.release_gate("frozen-2")
            stdout, stderr = p.communicate(timeout=TIMEOUT)
            assert p.returncode == 0 and not stderr, stderr
            linked = json.loads(stdout)
            assert linked["completion"] == "completedWithFailures"
            assert (dest/"result-timeout"/RECEIPT).read_bytes() == (dest/"result-fault"/RECEIPT).read_bytes()
        finally:
            if p.poll() is None:
                for token in ("frozen-1", "stress-1", "frozen-2"):
                    case.release_gate(token)
                p.kill()
                p.communicate(timeout=TIMEOUT)
            for f in case.gates.iterdir():
                f.unlink()

    checked_dir = dest/"result-one"
    for rel in (".", "captured-seals", "results", "results/01"):
        member = checked_dir/rel/"unexpected"
        member.touch()
        refused(invoke(QUEUE, "verify", checked_dir, args[2], pin1))
        member.unlink()
    for rel in (RECEIPT, "captured-seals/04.json", "results/01", "results/01/selector-report.json"):
        member = checked_dir/rel
        hold = dest/"withheld"
        member.rename(hold)
        refused(invoke(QUEUE, "verify", checked_dir, args[2], pin1))
        hold.rename(member)
    assert ok(invoke(QUEUE, "verify", checked_dir, args[2], pin1))["verifiedCohortLedgers"] == 3
    raw = (checked_dir/RECEIPT).read_bytes()
    refused(invoke(QUEUE, "run", *args, case.release, one, dest/"result-one"))
    assert (dest/"result-one"/RECEIPT).read_bytes() == raw and not list(case.gates.iterdir())
    forged = json.loads(raw)
    forged["outcomes"][0]["status"] = "noEvaluationScheduled"
    (dest/"result-one"/RECEIPT).write_bytes(wire(forged))
    refused(invoke(QUEUE, "verify", dest/"result-one", args[2], pin1))
    refused(invoke(QUEUE, "verify", dest/"result-one", args[2], sha(wire(forged))))
    (dest/"result-one"/RECEIPT).write_bytes(raw)
    captured = dest/"result-one"/"captured-seals"/"04.json"
    captured.write_bytes(captured.read_bytes()+b" ")
    refused(invoke(QUEUE, "verify", dest/"result-one", args[2], pin1))
    # Same fixed build and input: every admitted job produces byte-identical legacy outputs.
    for i, name in enumerate(("a", "b", "late"), 1):
        target = dest/f"legacy-{name}"
        co = case.cohorts[name]
        ok(invoke(BATCH, "evaluate", case.inputs/name, co["sealSha256"], case.release, target))
        actual = dest/"result-two"/"results"/f"{i:02d}"
        assert {f.name: f.read_bytes() for f in target.iterdir()} == {f.name: f.read_bytes() for f in actual.iterdir()}


def verify(release):
    bounded_inventory()
    with TemporaryDirectory() as t:
        case = Case(Path(t), release)
        for name, weight, kind in (("a", 2, "frozen"), ("b", 1, "stress"), ("late", 3, "frozen"), ("defer", 1, "stress"),
                                   ("h1", 2, "frozen"), ("h2", 2, "stress"), ("h3", 1, "frozen"),
                                   ("h4", 2, "stress"), ("h5", 1, "frozen"), ("large", 4, "frozen")):
            case.seal(name, weight, kind)
        case.seal("skip", 1, skipped=True)
        case.seal("rejected", 1, rejected=True)
        case.seal("overlap", 3, overlap="a")
        args = case.document("head-of-line.json", 2, 3, 2, "h1", "h2", "h3", "h4", "h5")
        h = ok(invoke(QUEUE, "plan", *args))
        assert [x["wave"] for x in h["cohorts"]] == [1, 2, 2, None, None]
        assert [x["admission"] for x in h["cohorts"]] == ["admitted"]*3 + ["deferredBackpressure"]*2
        process = case.document("count.json", 1, 16, 2, "a", "b", "late")
        assert [x["wave"] for x in ok(invoke(QUEUE, "plan", *process))["cohorts"]] == [1, 2, 3]
        cap0 = case.document("no-wait.json", 3, 3, 0, "a", "late", "h3")
        assert [x["wave"] for x in ok(invoke(QUEUE, "plan", *cap0))["cohorts"]] == [1, None, None]
        dup = dict(case.cohorts["skip"], id="skip-again")
        dispositions = case.document("reasons.json", 3, 3, 4, "a", "overlap", "large", "skip", dup, "rejected", "h3")
        rows = ok(invoke(QUEUE, "plan", *dispositions))["cohorts"]
        assert [x["admission"] for x in rows] == ["admitted", "overlappingAdmittedVersion",
                                                 "exceedsVersionCapacity", "noEvaluationScheduled",
                                                 "duplicateSeal", "noEvaluationScheduled", "admitted"]
        assert rows[1]["overlappingVersions"] == [rows[0]["versions"][0]] and rows[-1]["wave"] == 1
        noop = case.document("noop.json", 1, 1, 0, "skip", "rejected")
        do_nothing = ok(invoke(QUEUE, "run", *noop, "/not-a-release", "/no-dotnet", case.root/"all-skipped"))
        assert do_nothing["completion"] == "completed"
        assert ok(invoke(QUEUE, "verify", case.root/"all-skipped", noop[2], do_nothing["receiptSha256"]))["verifiedCohortLedgers"] == 0
        for name, p, v, w in (("bad-p", 0, 2, 0), ("bad-v", 2, 0, 0), ("bad-w", 2, 2, -1),
                               ("bool", True, 2, 0), ("excess-p", 5, 2, 0)):
            refused(invoke(QUEUE, "plan", *case.document(name+".json", p, v, w, "a")))
        refused(invoke(QUEUE, "plan", *case.document("repeat-id.json", 2, 3, 2, "a", "a")))
        refused(invoke(QUEUE, "plan", *case.document("excess.json", 4, 16, 16, *(
            dict(case.cohorts["a"], id=f"row-{i}") for i in range(25)))))
        args = case.document("run.json", 3, 3, 1, "a", "b", "late", "defer")
        assert [x["wave"] for x in ok(invoke(QUEUE, "plan", *args))["cohorts"]] == [1, 1, 2, None]
        spy = case.standin("unused", barrier=False)
        def denied(plan, release_override=release):
            out = case.root/"not-created"
            refused(invoke(QUEUE, "run", *plan, release_override, spy, out))
            assert not out.exists() and not list(case.gates.iterdir())
        denied((args[0], args[1], "a"*64))
        member = case.inputs/"defer"/"batch-seal.json"
        saved = member.read_bytes()
        member.write_bytes(saved+b" ")
        denied(args)  # even deferred seals must be captured and verified
        member.write_bytes(saved)
        no_work = case.inputs/"skip"/"batch-seal.json"
        original = no_work.read_bytes()
        no_work.write_bytes(b"{}")
        denied(noop)
        no_work.write_bytes(original)
        symlink = case.inputs/"linked"
        symlink.symlink_to(case.inputs/"a")
        genuine = case.cohorts["a"]
        os.mkfifo(case.inputs/"fifo")
        direct = case.inputs/"direct.json"
        direct.symlink_to(case.inputs/"a"/"batch-seal.json")
        for way in ("../outside.json", "/absolute.json", "linked/batch-seal.json", "fifo", "direct.json"):
            denied(case.document("bad-file.json", 2, 3, 1, "b", dict(genuine, sealFile=way)))
        bogus = case.root/"bad-release"
        shutil.copytree(release, bogus)
        (bogus/"Egm.Replay.dll").write_bytes(b"foreign-build")
        denied(args, bogus)
        alias = case.root/"link-release"
        alias.symlink_to(release)
        denied(args, alias)
        nested = case.root/"link-root"
        nested.symlink_to(case.inputs)
        denied((nested, args[1], args[2]))
        denied((args[0], str(case.inputs/args[1]), args[2]))
        receipts(case, args)
    print("PASS: FIFO/no backfill, actual bounded evaluator waves, failure/reap and immutable verified queue artifacts")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True).parent)
