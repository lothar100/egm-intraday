"""Prove real publisher loss at local replace with exact source-free retained reads."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ("retained_history_artifact.py", "portable_paper_checkpoint.py")
BLOBS = ("Egm.Replay.deps.json", "Egm.Replay.dll", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll")
INPUTS = ("synthetic-quotes.jsonl", "synthetic-risk-scenario.json", "synthetic-risk-policy.json")
PINS = {5: "cfa0ef2085e80cfaa88d636116aade9f17a750c03a5906f1a5232d02ca12a0b5",
        6: "cf556ee38e4929db022fafb744a75dc890a5f8209306f4961d2a836dc694892b"}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def compact(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode()


def token(frame):
    s = frame["snapshot"]
    return dict(runId=s["runId"], epoch=s["epoch"], revision=s["revision"], snapshotSha256=frame["snapshotSha256"])


def run(*args, cwd, env=None, code=0, marker=None):
    p = subprocess.run(list(map(str,args)), cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=24, check=False)
    assert p.returncode == code, (p.args,p.returncode,p.stdout,p.stderr)
    if marker is None:
        assert not p.stderr, (p.args,p.stderr)
    else:
        assert not p.stdout and marker in p.stderr, (p.args,p.stdout,p.stderr)
    return p.stdout


def release_pin(path):
    return sha("".join(f"{sha((path/n).read_bytes())}  {n}\n" for n in BLOBS).encode())


def child_publisher(args):
    helper, phase, *params = args
    sys.path.insert(0, helper)
    from retained_history_artifact import publish
    store, candidate, archive_sha, history_sha, release, release_sha, previous_archive, previous_history = params
    def gate(event):
        if event == phase:
            # Real stop of this exact private publisher, after the syscall on the post side.
            os.kill(os.getpid(), signal.SIGSTOP)
            raise RuntimeError("Stopped test publisher must not be resumed.")
    payload = publish(Path(store), Path(candidate), 6, archive_sha, history_sha, Path(release), release_sha,
                      previous_archive, previous_history, boundary=gate)
    sys.stdout.buffer.write(payload)


def lose_at(phase, params, *, cwd):
    cmd = [sys.executable, str(Path(__file__).resolve()), "--stop-child", *map(str, params[:1]), phase,
           *map(str, params[1:])]
    child = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, start_new_session=True)
    try:
        deadline = time.monotonic()+18
        while time.monotonic()<deadline:
            pid, result = os.waitpid(child.pid, os.WNOHANG | os.WUNTRACED)
            if pid:
                assert pid == child.pid
                if not os.WIFSTOPPED(result):
                    child.returncode = os.waitstatus_to_exitcode(result)
                    raise AssertionError(("publisher exited before target boundary",child.returncode,*child.communicate()))
                assert os.WSTOPSIG(result) == signal.SIGSTOP
                child.kill()
                stdout, stderr = child.communicate(timeout=7)
                assert child.returncode == -signal.SIGKILL and stdout == stderr == b""
                return dict(realStoppedPublisher=True, realReapedKill=True, acknowledged=False)
            time.sleep(0.02)
        raise AssertionError("Actual private publisher never reached the target stop boundary.")
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate(timeout=7)


def prove(dll, out):
    with TemporaryDirectory(prefix="retained-artifact-actual-", dir=out.parent) as tmp_:
        tmp = Path(tmp_)
        origin, publication, reader, carry, release = (tmp/n for n in
            ("original native producer", "new writer", "fresh unrelated inspector", "data only", "separate trusted build"))
        for d in (origin,publication,reader,carry,release):
            d.mkdir(mode=0o700)
        for tool in TOOLS:
            for d in (publication,reader):
                shutil.copy2(ROOT/"ops"/tool, d/tool)
        actual_dotnet = Path(shutil.which("dotnet")).resolve(strict=True)
        orig_dll = origin/"Egm.Replay.dll"
        for name in BLOBS:
            shutil.copy2(dll.parent/name, origin/name)
            shutil.copy2(dll.parent/name, release/name)
        trusted_build = release_pin(release)
        inputs = tuple(origin/n for n in INPUTS)
        for p in inputs:
            shutil.copy2(ROOT/"fixtures"/p.name, p)

        # Origin controls: exact old native command's bytes independently pin every ordinal.
        ordinary = run(actual_dotnet, orig_dll, "engine-rehearsal", inputs[0], "--scenario", inputs[1],
                       "--policy", inputs[2], "--max-quote-age-ms", "250", cwd=origin)
        assert sha(ordinary) == "46356e9a7643cfde759b4d1abaed6ab4b1881653de95f4ac7f4cff38365611c9"
        native = [x["frame"] for x in json.loads(ordinary)["snapshots"]]
        pins = {n: sha(compact(dict(status="available",reason=None,anchor=token(native[4]),
                    watermark=token(native[n]),orderedTargets=[token(x) for x in native[5:n+1]]))) for n in (5,6)}
        assert pins == PINS
        copies, captured, archive_pins = {}, {}, {}
        for n in (5,6):
            raw = run(actual_dotnet, orig_dll, "synthetic-retained-artifact-capture", *inputs, n, cwd=origin)
            captured[n] = raw
            archive_pins[n] = sha(raw)
            artifact = json.loads(raw)
            assert artifact["floor"] == native[4] and sha(compact(artifact["history"])) == pins[n]
            assert [r["next"] for r in artifact["records"]] == [token(x) for x in native[5:n+1]]
            copies[n] = carry/f"captured-{n}.json"
            copies[n].write_bytes(raw)
        shutil.rmtree(origin)
        assert not origin.exists() and not orig_dll.exists() and not any(x.exists() for x in inputs)

        # The fresh observer only has the copied verifier helpers and its chosen pinned Release.
        # Spy fails on any attempt to run a native replay/producer, not just a flag in the result.
        watcher = reader/"dotnet"
        calls = reader/"loads.log"
        watcher.write_text(
            "#!/bin/sh\n"
            'test "$#" = 5 || exit 97\n'
            'test "$2" = synthetic-retained-artifact-inspect || exit 98\n'
            'test "$(find . -maxdepth 1 -type f | wc -l)" = 5 || exit 99\n'
            'printf "%s:%s\\n" "$2" "$4" >> "$EGM_LOADS"\n'
            f"exec {shlex.quote(str(actual_dotnet))} \"$@\"\n", encoding="ascii")
        watcher.chmod(0o700)
        observer_env = dict(os.environ, PATH=f"{reader}:{os.environ['PATH']}", EGM_LOADS=str(calls),
                            PYTHONDONTWRITEBYTECODE="1")
        tool = "retained_history_artifact.py"

        def inspect(store, head, artifact=None, ordered=None, build=release, code=0, marker=None):
            return run(sys.executable, reader/tool, "inspect", store, head, artifact or archive_pins[head],
                       ordered or pins[head], build, trusted_build, cwd=reader, env=observer_env, code=code, marker=marker)

        def publish_five(store):
            store.mkdir(mode=0o700)
            output = run(sys.executable, publication/tool, "publish", store, copies[5], 5,
                         archive_pins[5], pins[5], release, trusted_build, cwd=publication)
            assert json.loads(output)["head"] == 5
            assert (store/"retained-history.json").read_bytes() == captured[5]

        def verify_observation(doc, revision):
            assert doc["artifactSha256"] == archive_pins[revision] and doc["releaseSha256"] == trusted_build
            body = doc["inspection"]
            assert body["historicalOnly"] and not any(body[x] for x in ("current","nativeReplayed","controlsAvailable"))
            assert body["historySha256"] == pins[revision] and body["head"] == token(native[revision])
            assert body["floor"] == token(native[4]) and body["history"] == native[4:revision+1]

        cases = []
        for phase, head in (("beforeReplace",5),("afterReplace",6)):
            store = tmp/f"private {phase}"
            publish_five(store)
            record = lose_at(phase, (publication,store,copies[6],archive_pins[6],pins[6],release,trusted_build,
                                     archive_pins[5],pins[5]), cwd=publication)
            actual = (store/"retained-history.json").read_bytes()
            assert actual == captured[head]
            pending = list(store.glob(".retained-pending-*"))
            assert len(pending) == (1 if head == 5 else 0)
            if pending:
                assert pending[0].read_bytes() == captured[6]
            positive = json.loads(inspect(store, head))
            verify_observation(positive, head)
            opposite = 6 if head==5 else 5
            inspect(store, opposite, code=1, marker=b"independently retained exact artifact pin")
            inspect(store, opposite, artifact=archive_pins[head], code=1, marker=b"entire pinned ordered chain")
            cases.append(dict(boundary=phase, **record, publishedHead=head, ignoredPrivatePending=bool(pending),
                              reopened=positive["inspection"], otherHeadWithheld=True))

        # Positive scope remains available only at its exact artifact and separately retained history pins.
        first = tmp/"private beforeReplace"
        later = tmp/"private afterReplace"
        assert inspect(first, 5) and inspect(later,6)
        before_wrong_replace = (first/"retained-history.json").read_bytes()
        run(sys.executable, publication/tool, "publish", first, copies[6], 6, archive_pins[6], pins[6], release,
            trusted_build, "--previous-artifact-sha256","b"*64,"--previous-history-sha256",pins[5],
            cwd=publication, code=1, marker=b"independently retained exact artifact pin")
        assert (first/"retained-history.json").read_bytes() == before_wrong_replace

        ordinary_store = tmp/"documented clean workflow"
        publish_five(ordinary_store)
        publish_six = (sys.executable, publication/tool, "publish", ordinary_store, copies[6], 6,
                       archive_pins[6], pins[6], release, trusted_build,
                       "--previous-artifact-sha256",archive_pins[5],"--previous-history-sha256",pins[5])
        acknowledgement = json.loads(run(*publish_six, cwd=publication))
        assert acknowledgement["head"] == 6 and acknowledgement["artifactSha256"] == archive_pins[6]
        verify_observation(json.loads(inspect(ordinary_store, 6)), 6)
        run(*publish_six, cwd=publication, code=1, marker=b"independently retained exact artifact pin")
        assert (ordinary_store/"retained-history.json").read_bytes() == captured[6]

        def within_store(name, raw):
            p = tmp/name
            p.mkdir(mode=0o700)
            artifact = p/"retained-history.json"
            fd = os.open(artifact,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            with os.fdopen(fd,"wb") as f:
                f.write(raw)
            return p

        def reject(name, raw):
            store = within_store(name, raw)
            inspect(store, 6, artifact=sha(raw), code=1, marker=b"entire pinned ordered chain")

        actual = json.loads(captured[6])
        # Self-consistent forged r5 with a recomputed local patch, link, ordered-vector digest
        # and wrapper. Head r6 remains byte-identical; only the independent history pin rules it out.
        unsupported = copy.deepcopy(native[5]["snapshot"])
        unsupported["state"]["heldUnits"] = 2
        unsupported["state"]["contingentBuyUnits"] = 2
        forged_middle = token(dict(snapshot=unsupported,snapshotSha256=sha(compact(unsupported))))
        forged = copy.deepcopy(actual)
        forged["records"][0].update(next=forged_middle,heldUnits=2,contingentBuyUnits=2)
        forged["records"][1]["previous"] = forged_middle
        forged["history"]["orderedTargets"][0] = forged_middle
        assert forged["records"][1]["next"] == forged["history"]["watermark"] == token(native[6])
        fields = ("complete","heldUnits","contingentBuyUnits","potentialUnits","workingOrderId","lastAction")
        forged_final = dict(unsupported,revision=6,state=dict(unsupported["state"],**{k:forged["records"][1][k] for k in fields}))
        assert forged_final == native[6]["snapshot"] and sha(compact(forged_final)) == native[6]["snapshotSha256"]
        assert sha(compact(forged["history"])) != pins[6]
        reject("rehash forged historical member", compact(forged)+b"\n")

        # Even with fixed ordered stamps a broken final link cannot expose a valid prefix.
        wrong_update = copy.deepcopy(actual)
        wrong_update["records"][1]["previous"] = token(native[4])
        reject("broken tail", compact(wrong_update)+b"\n")
        reject("truncated", captured[6][:-2])
        no_middle = copy.deepcopy(actual)
        del no_middle["records"][0]
        reject("gap", compact(no_middle)+b"\n")
        foreign = copy.deepcopy(actual)
        foreign["history"]["anchor"]["epoch"] = "foreign"
        reject("foreign scope", compact(foreign)+b"\n")

        tmp_only = tmp/"no committed head"
        tmp_only.mkdir(mode=0o700)
        (tmp_only/".retained-pending-exact").write_bytes(captured[6])
        inspect(tmp_only, 6, code=1, marker=b"retained-history.json")
        break_release = tmp/"changed Release"
        shutil.copytree(release,break_release)
        (break_release/"Egm.Snapshot.dll").write_bytes((break_release/"Egm.Snapshot.dll").read_bytes()+b"!")
        before = calls.read_bytes()
        inspect(later,6,build=break_release,code=1,marker=b"independent Release pin")
        assert calls.read_bytes() == before  # not one unverified startup
        lines = calls.read_text().splitlines()
        assert all(line in {"synthetic-retained-artifact-inspect:5","synthetic-retained-artifact-inspect:6"} for line in lines)
        assert len(lines) >= 9 and not any((reader/n).exists() for n in INPUTS)
        report = dict(schemaVersion=1,kind="syntheticHistoricalRetainedProcessLossProof",syntheticOnly=True,
                      historicalOnly=True,nativeReplayedByInspector=False,networkServiceTested=False,
                      originalProducerAndInputsRemoved=True,retainedSource=cases,
                      independentR5HistorySha256=pins[5],independentR6HistorySha256=pins[6],
                      forgedMiddleWithGenuineR6Withheld=True,pendingOnlyWithheld=True,wrongReleaseNeverLoaded=True)
        (out/"synthetic-retained-artifact-process-loss.json").write_bytes(compact(report)+b"\n")
        print("PASS: actual publisher stopped/reaped before and after local replace; source-free exact archived chains and independent pins.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--stop-child"]:
        child_publisher(sys.argv[2:])
    else:
        prove(*(Path(p).resolve() for p in sys.argv[1:]))
