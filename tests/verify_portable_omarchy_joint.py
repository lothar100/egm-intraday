"""Export and open the exact combined demo after deleting the origin and its build."""
import base64
from copy import deepcopy
from decimal import Decimal
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_explorer_history import assert_prefix, fake
from verify_joint_manual_review import HEAD as REVIEW_HEAD, GTK as REVIEW_GTK, read_plan as review_plan, verify_trace as review_trace
from verify_joint_paper_operator import EXPECTED_SEMANTIC, RUN, compact, products
from verify_native_reattach_gtk import queued
from verify_portable_omarchy_demo import actual, digest, git, ordered, runtime_only, test_evidence
from verify_portable_omarchy_suite import facts, wait_for

ROOT = Path(__file__).resolve().parents[1]
KIND = "egmOfflineOmarchyJointPaper"
EXPORT_KIND = "egmPortableOmarchyJointCreated"
PRODUCERS = ("snapshot-pipe", "recorded-quote-receipt", "recorded-quote-clock", "synthetic-joint-same-run-paper")
HEAD = "--native-joint-paper-plan"
GTK = "--gtk-joint-paper"
SLOTS = ("replay-assembly", "replay-deps", "replay-runtime", "replay-snapshot",
         "preview-assembly", "preview-deps", "preview-runtime", "preview-snapshot")
FIXTURES = ("synthetic-quotes.jsonl", "synthetic-joint-paper-v1.json",
            "synthetic-joint-policy-v1.json", "synthetic-joint-receipts-v1.json")
LEGACY = ("synthetic-same-run-paper-v1.json", "synthetic-same-run-policy-v1.json",
          "synthetic-same-run-receipts-v1.json", "synthetic-risk-scenario.json", "synthetic-risk-policy.json")
HELPER_NAMES = ("omarchy_paced_stream.py", "package_omarchy_joint.py", "package_omarchy_demo.py",
                "omarchy_joint_paper.py", "omarchy_demo.py", "omarchy_explorer_history.py", "package_omarchy_suite.py")
REFUSAL = b"Portable Omarchy joint demo refused: could not verify or present the sealed capsule.\n"
PROBE = r'''#!/usr/bin/env python3
import fcntl, hashlib, json, os, stat, subprocess, sys, time
from pathlib import Path

mode = sys.argv[2]
args = sys.argv[3:]
work = Path.cwd()
assert work.name == "egm-omarchy-joint-capsule" and stat.S_IMODE(work.stat().st_mode) == 0o700
assert Path(sys.argv[1]).parent.parent == work and os.readlink("/proc/self/fd/0") == "/dev/null"
assert "DOTNET_STARTUP_HOOKS" not in os.environ and "DOTNET_ADDITIONAL_DEPS" not in os.environ
fds = []
names = [p.name for p in (work/"fixtures").iterdir()]
assert sorted(names) == sorted(("synthetic-quotes.jsonl", "synthetic-joint-paper-v1.json",
                                "synthetic-joint-policy-v1.json", "synthetic-joint-receipts-v1.json"))
expected = {
    "snapshot-pipe": ("synthetic-quotes.jsonl", "synthetic-joint-paper-v1.json", "synthetic-joint-policy-v1.json"),
    "recorded-quote-receipt": ("synthetic-quotes.jsonl",),
    "recorded-quote-clock": ("synthetic-quotes.jsonl",),
    "synthetic-joint-same-run-paper": ("synthetic-quotes.jsonl", "synthetic-joint-paper-v1.json",
                                      "synthetic-joint-policy-v1.json", "synthetic-joint-receipts-v1.json"),
}
if mode in ("--native-joint-paper-plan", "--gtk-joint-paper", "--native-joint-review-plan", "--gtk-joint-review"):
    assert Path(sys.argv[1]).name == "Egm.Omarchy.Preview.dll"
    if mode in ("--native-joint-paper-plan", "--gtk-joint-paper"):
        assert len(args) == 6
        fds = list(map(int, args[:2]))
        assert min(fds) > 2 and len({(os.fstat(f).st_dev, os.fstat(f).st_ino) for f in fds}) == 2
        assert all(stat.S_ISFIFO(os.fstat(f).st_mode) and fcntl.fcntl(f, fcntl.F_GETFL)&os.O_ACCMODE == os.O_RDONLY for f in fds)
        args = args[2:]
    assert tuple(args) == tuple(str(work/name) for name in
        ("native.frames", "native-quotes.json", "native-quote-clock.json", "joint.json"))
    pins = ("5c61047ae1141ad8280def9555ff251b95a6e42578ba7da2291caafd71159b31",
            "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c",
            "6f8b8c27ae81f288c491907b571e6e332631931f2ef53c7f1feb8cd2d3302e28",
            "3532c4a0d8a2b8002da309daa4c57be4547fe8d4aa87d095b719cda61bbaf3f8")
    assert all(hashlib.sha256(Path(path).read_bytes()).hexdigest() == pin for path, pin in zip(args, pins, strict=True))
else:
    assert mode in expected and Path(sys.argv[1]).name == "Egm.Replay.dll"
    assert tuple(a for a in args if a.startswith("/")) == tuple(str(work/f) for f in expected[mode])
    assert not (work/"capsule.json").exists()

actually_open = set()
for name in os.listdir("/proc/self/fd"):
    fd = int(name)
    if fd > 2:
        try: os.fstat(fd)
        except OSError: continue
        actually_open.add(fd)
assert actually_open == set(fds), (actually_open, fds)
with open(os.environ["EGM_JOINT_CAPSULE_LOG"], "a") as out:
    out.write(json.dumps(dict(mode=mode, work=str(work), pid=os.getpid()))+"\n")
real = os.environ["EGM_JOINT_CAPSULE_RUNTIME"]
fault = os.environ.get("EGM_JOINT_CAPSULE_TEST_FAULT")
if fault == "corrupt-fourth" and mode == "synthetic-joint-same-run-paper":
    p = subprocess.run([real, *sys.argv[1:]], capture_output=True, timeout=6)
    assert p.returncode == 0 and not p.stderr and len(p.stdout) == 11432
    assert hashlib.sha256(p.stdout).hexdigest() == "3532c4a0d8a2b8002da309daa4c57be4547fe8d4aa87d095b719cda61bbaf3f8"
    sys.stdout.buffer.write(p.stdout[:-1]+b"x")  # Same-length native corruption after correct package checks.
    sys.exit(0)
if fault == "review-extra-record" and mode == "--native-joint-review-plan":
    p = subprocess.run([real, *sys.argv[1:]], capture_output=True, timeout=6)
    assert p.returncode == 0 and not p.stderr and json.loads(p.stdout)["kind"] == "omarchyJointHistoricalReview"
    sys.stdout.buffer.write(p.stdout + b'{}\n')
    sys.exit(0)
if fault == "stall-producer" and mode == "snapshot-pipe":
    time.sleep(60)
os.execv(real, [real, *sys.argv[1:]])
'''


def commit(root, message):
    git(root, "-c", "user.name=Offline", "-c", "user.email=offline@example.invalid", "commit", "-qm", message)


def ids(root):
    return git(root, "rev-parse", "HEAD"), git(root, "rev-parse", "HEAD^{tree}")


def pack(origin, evidence, output, source_ids, buildpin, *, script="package_omarchy_joint.py"):
    return [sys.executable, "-B", origin/"ops"/script, evidence, output, *source_ids, buildpin]


def opener(helper, path, pin, buildpin, *flags, command=("open-joint",)):
    return [sys.executable, "-I", helper, *command, path, pin, buildpin, *flags]


def refusal(result, *, message=REFUSAL, code=1):
    assert (result.returncode, result.stdout) == (code, b"") and message in result.stderr, result


def entry(name, raw):
    return dict(name=name, bytes=len(raw), sha256=digest(raw), data=base64.b64encode(raw).decode("ascii"))


def total_bytes(members):
    return sum(item["bytes"] for item in members)


def export(evidence, root):
    origin = root/"trusted clean joint source"
    (origin/"ops").mkdir(parents=True)
    (origin/"fixtures").mkdir()
    for f in HELPER_NAMES:
        shutil.copyfile(ROOT/"ops"/f, origin/"ops"/f)
    for f in (*FIXTURES, *LEGACY):
        shutil.copyfile(ROOT/"fixtures"/f, origin/"fixtures"/f)
    git(origin, "init", "-q")
    git(origin, "add", ".")
    commit(origin, "Fixed three portable protocol test origin")
    frozen = ids(origin)
    assumed, manifest = test_evidence(root, evidence)
    buildpin = digest(manifest)
    slots = []
    for slot, encoded in zip(SLOTS, manifest.decode().splitlines(), strict=True):
        s, p = encoded.split("  ", 1)
        blob = (assumed/p).read_bytes()
        assert digest(blob) == s
        slots.append(entry(slot, blob))
    expected = slots + [entry(f, (origin/"fixtures"/f).read_bytes()) for f in FIXTURES]
    assert len(expected) == 12 and total_bytes(expected) < 3*1024*1024
    assert 0 < slots[0]["bytes"] < 2*1024*1024
    assert slots[3]["bytes"] == slots[7]["bytes"] and slots[3]["sha256"] != slots[7]["sha256"]
    raw = ordered(dict(kind=KIND, schemaVersion=1, sourceCommit=frozen[0], sourceTree=frozen[1],
                       buildManifestSha256=buildpin, members=expected))
    assert len(raw) < 5*1024*1024
    cap = digest(raw)
    one, two = root/"source capsule one", root/"source capsule two"
    for output, cwd in ((one, origin), (two, root)):
        answer = actual(pack(origin, assumed, output, frozen, buildpin), cwd)
        assert answer.returncode == 0 and not answer.stderr, answer
        assert output.read_bytes() == raw
        assert answer.stdout == ordered(dict(kind=EXPORT_KIND, schemaVersion=1,
                                             capsuleSha256=cap, bytes=len(raw), sourceCommit=frozen[0],
                                             sourceTree=frozen[1], buildManifestSha256=buildpin))
    contested = root/"exclusive destination race"
    cmd = pack(origin, assumed, contested, frozen, buildpin)
    with subprocess.Popen(cmd, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as first, \
         subprocess.Popen(cmd, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as second:
        outcomes = [subprocess.CompletedProcess(p.args, None, *p.communicate(timeout=15)) for p in (first, second)]
        for result, p in zip(outcomes, (first, second), strict=True):
            result.returncode = p.returncode
    assert sorted(r.returncode for r in outcomes) == [0, 1] and contested.read_bytes() == raw
    failure = next(r for r in outcomes if r.returncode == 1)
    refusal(failure, message=b"already exists")
    contested.unlink()

    old, suite = root/"old capsule", root/"suite capsule"
    for name, out in (("package_omarchy_demo.py", old), ("package_omarchy_suite.py", suite)):
        answer = actual(pack(origin, assumed, out, frozen, buildpin, script=name), root)
        assert answer.returncode == 0 and not answer.stderr, answer

    original = one.read_bytes()
    link = root/"unsafe existing alias"
    link.symlink_to(one)
    for output in (one, link):
        refusal(actual(pack(origin, assumed, output, frozen, buildpin), root), message=b"already exists")
        assert one.read_bytes() == original and link.is_symlink()
    denied = root/"must not create partial package"
    refusal(actual(pack(origin, assumed, denied, (frozen[0], "0"*40), buildpin), root), message=b"expected commit and tree")
    refusal(actual(pack(origin, assumed, denied, frozen, "3"*64), root), message=b"build manifest does not match")
    foreign = origin/"untrusted local file"
    foreign.write_bytes(b"extra")
    refusal(actual(pack(origin, assumed, denied, frozen, buildpin), root), message=b"checkout must be clean")
    foreign.unlink()
    # Asserting clean, committed bytes isn't enough if a compiled fixture changed or is missing.
    member = f"fixtures/{FIXTURES[-1]}"
    (origin/member).write_bytes(b"not the fixed receipt")
    git(origin, "add", member)
    commit(origin, "Wrong joint receipts")
    refusal(actual(pack(origin, assumed, denied, ids(origin), buildpin), root), message=b"fixed joint input")
    git(origin, "rm", member)
    commit(origin, "Omit a joint-only fixture")
    refusal(actual(pack(origin, assumed, denied, ids(origin), buildpin), root), message=b"lacks a tracked portable input")
    assert not denied.exists() and not list(root.glob(".egm-omarchy-capsule-*"))
    return origin, assumed, one, two, old, suite, cap, buildpin


def normalize(raw, proofs):
    _, frames, tape, clock = proofs
    rows = [json.loads(s, parse_float=Decimal) for s in raw.splitlines()]
    assert len(rows) == 9 and raw.endswith(b"\n")
    result = [json.loads(s) for s in raw.splitlines()]
    plan = [("initial",None), *[("update",i) for i in range(5)], ("end",4), ("armed",4), ("end",4)]
    for row, (want_stage, rev), normalized in zip(rows, plan, result, strict=True):
        assert row["stage"] == want_stage
        expected = json.loads(frames[rev][4:]) if rev is not None else None
        cursor = row["plan"]["cursor"]
        assert cursor["revision"] == rev and cursor["snapshotSha256"] == (expected["snapshotSha256"] if expected else None)
        assert row["plan"]["selectedRunId"] == RUN and not row["plan"]["controlsAvailable"]
        assert row["value"]["projection"]["cursor"] == cursor
        assert isinstance(normalized["value"].pop("readPending"), bool)
        assert row["value"]["projection"]["state"] == (expected["snapshot"]["state"] if expected else None)
        e, p, d, l = row["plan"]["initialWindows"]
        assert [w["role"] for w in (e, p, d, l)] == ["explorer", "paper", "detail", "liveDisabled"]
        cut = {1:2, 2:3, 3:7}.get(rev) if want_stage == "update" else None
        if cut:
            segments = assert_prefix(e["recordedQuotes"], cut, tape, clock)
            assert segments == {2:[[2]], 3:[[2,3]], 7:[[2,3],[7]]}[cut]
            assert [b["barText"] for b in d["recordedForecast"]["rows"]] == {
                2:["50%","50%","0%"], 3:[], 7:["33.3333%","33.3334%","33.3333%"]}[cut]
            assert d["recordedNativeRule"].get("percent") == {2:0, 3:100, 7:None}[cut]
            if cut == 3:
                assert d["recordedForecast"]["abstainReason"] == "lateReceipt"
                assert expected["snapshot"]["state"]["contingentBuyUnits"] == 4
        else:
            assert "recordedQuotes" not in e and "recordedForecast" not in d and "recordedNativeRule" not in d
    stable = b"\n".join(compact(row) for row in result) + b"\n"
    assert digest(stable) == EXPECTED_SEMANTIC, digest(stable)
    return stable


def reject_all(helper, received, legacy, suite, cap, buildpin, cwd, env, log):
    target = received.with_name("repinned altered package")
    raw = received.read_bytes()
    assert digest(raw) == cap

    def deny(data, *, pin=None, keep_build=buildpin, gtk=False, cmd=("open-joint",)):
        target.write_bytes(data)
        got = actual(opener(helper, target, pin or digest(data), keep_build,
                            *(("--gtk",) if gtk else ()), command=cmd), cwd, env, timeout=6)
        if cmd == ("open-joint",):
            refusal(got)
        else:
            refusal(got, message=b"Portable Omarchy demo refused:")
        assert not log.exists()

    # Exact existing kinds and relabelled kinds must both fail. Paced and Joint
    # have the same member count and Replay/Preview bytes, so count is no shortcut.
    for p, cmd in ((legacy, ("open",)), (suite, ("open-suite", "explorer"))):
        captured = p.read_bytes()
        deny(captured)
        deny(raw, cmd=cmd)
        foreign = json.loads(captured)
        kind = foreign["kind"]
        foreign["kind"] = KIND
        deny(ordered(foreign), gtk=True)
        relabelled = json.loads(raw)
        relabelled["kind"] = kind
        deny(ordered(relabelled), gtk=True, cmd=cmd)

    deny(raw, pin="0"*64)
    deny(raw, keep_build="f"*64)
    deny(b" "+raw)
    deny(raw.replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1'))
    deny(raw.replace(b'"schemaVersion":1', b'"schemaVersion":true'))
    deny(raw[:-1])
    original = json.loads(raw)

    bad = deepcopy(original)
    # Intentionally valid member hashes after swap, retained authentic 8-slot build still rejects.
    a, b = bad["members"][3], bad["members"][7]
    a["data"], b["data"] = b["data"], a["data"]
    a["sha256"], b["sha256"] = b["sha256"], a["sha256"]
    deny(ordered(bad), gtk=True)
    for f in (lambda xs: xs.pop(), lambda xs: xs.reverse(), lambda xs: xs.append(xs[-1]),
              lambda xs: xs.__setitem__(0, xs[4]), lambda xs: xs[-1].update(data="?" + xs[-1]["data"][1:]),
              lambda xs: xs[-1].update(bytes=xs[-1]["bytes"]+1),
              lambda xs: xs[-1].update(name="fixtures/../../other"),
              lambda xs: xs.__setitem__(-1, entry(FIXTURES[-1], b"x"*2739))):
        altered = deepcopy(original)
        f(altered["members"])
        deny(ordered(altered), gtk=True)

    for mode in ("fifo", "symlink", "empty", "over", "directory"):
        target.unlink(missing_ok=True)
        if mode == "fifo":
            os.mkfifo(target)
        elif mode == "symlink":
            target.symlink_to(received)
        elif mode == "directory":
            target.mkdir()
        else:
            with target.open("wb") as out:
                if mode == "over":
                    out.truncate(5*1024*1024+1)
        refusal(actual(opener(helper, target, cap, buildpin, "--gtk"), cwd, env, timeout=4))
        assert not log.exists()
    target.rmdir()


def observed_once(argv, cwd, env, log, temporary, raw):
    moved = Path(argv[4]).with_name("capsule path changed during native steps")
    moved.write_bytes(raw)
    with subprocess.Popen([*argv[:4], moved, *argv[5:]], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        wait_for(lambda: log.exists() and bool(log.read_bytes()))
        backup = moved.with_name("changed capsule body")
        backup.write_bytes(b"not the captured package")
        backup.replace(moved)
        out, err = proc.communicate(timeout=12)
        assert proc.returncode == 0 and out and not err
    facts(log, (*PRODUCERS, HEAD))
    assert not list(temporary.iterdir())
    return out


def interrupt(argv, cwd, env, log, temporary):
    for sig, stalled_child in ((signal.SIGINT, False), (signal.SIGTERM, False), (signal.SIGTERM, True)):
        opts = dict(env)
        if stalled_child:
            opts["EGM_JOINT_CAPSULE_TEST_FAULT"] = "stall-producer"
        with subprocess.Popen(argv, cwd=cwd, env=opts, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              stdin=subprocess.DEVNULL, pipesize=8192) as proc:
            try:
                want = 1 if stalled_child else 5
                wait_for(lambda: log.exists() and len(log.read_bytes().splitlines()) == want and
                         (stalled_child or not list(temporary.iterdir())))
                assert proc.poll() is None and fcntl.fcntl(proc.stdout, fcntl.F_GETPIPE_SZ) == 8192
                if not stalled_child:
                    wait_for(lambda: queued(proc.stdout) == 8192)
                proc.send_signal(sig)
                proc.wait(timeout=4)  # Before draining initially backpressured stdout.
                out, err = proc.communicate(timeout=3)
                assert proc.returncode == 128+sig and not err
                assert (not out) if stalled_child else (0 < len(out) <= 8192)
                facts(log, ("snapshot-pipe",) if stalled_child else (*PRODUCERS, HEAD))
                assert not list(temporary.iterdir())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)


def main(evidence, report):
    with TemporaryDirectory(prefix="portable-joint-fixture-") as temp:
        root = Path(temp)
        independently_proven = root/"independent native products"
        independently_proven.mkdir()
        proofs = products(evidence, independently_proven)
        origin, assumed, one, two, old, suite, cap, buildpin = export(evidence, root)
        ordinary = actual([sys.executable, ROOT/"ops/omarchy_joint_paper.py", evidence, buildpin], root)
        assert ordinary.returncode == 0 and not ordinary.stderr
        observed_checkout = normalize(ordinary.stdout, proofs)
        recipient = root/"relocated isolated recipient"
        recipient.mkdir()
        helper, received = (recipient/f for f in ("one trusted stand alone helper.py", "received joint package"))
        comparisons = root/"independent other package kinds"
        comparisons.mkdir()
        legacy_copy, suite_copy = (comparisons/f for f in ("known paced kind", "known suite kind"))
        for source, dest in ((origin/"ops"/"omarchy_paced_stream.py", helper), (one, received),
                             (old, legacy_copy), (suite, suite_copy)):
            shutil.copyfile(source, dest)
        shutil.rmtree(origin)
        shutil.rmtree(assumed)
        for p in (one, two, old, suite):
            p.unlink()
        assert all(not p.exists() for p in (origin, assumed, one, two, old, suite))
        assert {p.name for p in recipient.iterdir()} == {helper.name, received.name}
        cwd = recipient/"unrelated read only working dir"
        cwd.mkdir(mode=0o555)
        cwd.chmod(0o555)
        path = recipient/"trusted runtime command path"
        path.mkdir()
        (path/"python3").symlink_to(sys.executable)
        dotnet = path/"dotnet"
        dotnet.write_text(PROBE)
        dotnet.chmod(0o755)
        temp_dir, log = recipient/"private stage", recipient/"managed command log"
        temp_dir.mkdir(mode=0o700)
        host = runtime_only(root)
        env = dict(os.environ, PATH=str(path), TMPDIR=str(temp_dir), EGM_JOINT_CAPSULE_LOG=str(log),
                   EGM_JOINT_CAPSULE_RUNTIME=str(host), DOTNET_ADDITIONAL_DEPS="/void/foreign-deps",
                   DOTNET_STARTUP_HOOKS="/void/foreign-hook", PYTHONPATH="/void/foreign-import")
        for var in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
            env.pop(var, None)
        assert shutil.which("git", path=env["PATH"]) is None and not (host.parent/"sdk").exists() and not list(cwd.iterdir())
        args = opener(helper, received, cap, buildpin)
        result = actual(args, cwd, env)
        assert result.returncode == 0 and not result.stderr
        facts(log, (*PRODUCERS, HEAD))
        stable = normalize(result.stdout, proofs)
        assert stable == observed_checkout == normalize(observed_once(args, cwd, env, log, temp_dir, received.read_bytes()), proofs)

        historical = actual([*args,"--review"], cwd, env)
        assert historical.returncode == 0 and not historical.stderr
        review_plan(historical.stdout, *proofs[1:])
        facts(log, (*PRODUCERS, REVIEW_HEAD))
        for wrong_kind in (legacy_copy, suite_copy):
            wrong = opener(helper, wrong_kind, digest(wrong_kind.read_bytes()), buildpin, "--review")
            refusal(actual(wrong,cwd,env)); assert not log.exists()
        for operation in (("open",),("open-suite","paced")):
            args_wrong=opener(helper, received, cap, buildpin, "--review", command=operation)
            refusal(actual(args_wrong,cwd,env),message=b"usage:",code=2); assert not log.exists()
        broken = dict(env, EGM_JOINT_CAPSULE_TEST_FAULT="corrupt-fourth")
        refusal(actual([*args,"--review"],cwd,broken)); facts(log, PRODUCERS)
        extra_result = dict(env, EGM_JOINT_CAPSULE_TEST_FAULT="review-extra-record")
        refusal(actual([*args,"--review"],cwd,extra_result)); facts(log, (*PRODUCERS,REVIEW_HEAD))
        reject_all(helper, received, legacy_copy, suite_copy, cap, buildpin, cwd, env, log)
        for malformed in ((*args, "--gt"), opener(helper, received, cap, buildpin, command=("open-join",))):
            refusal(actual(malformed, cwd, env), message=b"usage:", code=2)
            assert not log.exists()
        refusal(actual([*args,"--gtk"], cwd, env, timeout=8), message=b"local Linux Wayland", code=3)
        facts(log, (*PRODUCERS, GTK))
        # Actual fourth process runs, but inconsistent captured output prevents either kind of presenter.
        for opts in ([], ["--gtk"]):
            corrupt = dict(env, EGM_JOINT_CAPSULE_TEST_FAULT="corrupt-fourth")
            refusal(actual([*args, *opts], cwd, corrupt))
            facts(log, PRODUCERS)
        interrupt(args, cwd, env, log, temp_dir)
        direct_read, direct_write = os.pipe()
        os.close(direct_read)  # A real output sink that ceased to have a reader.
        with os.fdopen(direct_write, "wb", buffering=0) as absent_consumer:
            denied = subprocess.run(args, cwd=cwd, env=env, stdout=absent_consumer, stderr=subprocess.PIPE,
                                    stdin=subprocess.DEVNULL, timeout=10)
        assert denied.returncode == 1 and denied.stderr == REFUSAL, denied
        facts(log, (*PRODUCERS, HEAD))

        compiler = shutil.which("cc")
        assert compiler, "The offline native callback test requires the locally installed C compiler."
        abi = fake(root/"joint ABI shim", compiler, "-DSTREAM_ADVISORY", "-DPACED_EXPLORER", "-DJOINT_OPERATOR")
        trace = recipient/"observed native callbacks"
        gtk = dict(env, EGM_EXPLORER_TEST_TRACE=str(trace))
        gtk.update({k:abi[k] for k in ("LD_LIBRARY_PATH", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY")})
        presented = actual([*args, "--gtk"], cwd, gtk, timeout=25)
        assert presented.returncode == 0 and not presented.stdout and not presented.stderr, presented
        facts(log, (*PRODUCERS, GTK))
        lines = trace.read_text().splitlines()
        assert lines[0].startswith("ready:") and lines[-1] == "closed"
        assert sum(x.startswith("view:") for x in lines) == 4
        for observation in (
            "observed:1:0:2:2:50%:50%:0%:0%", "observed:2:0:4:4:-:-:-:100%",
            "observed:3:0:6:4:33.3333%:33.3334%:33.3333%:-", "observed:4:1:0:0:-:-:-:-",
        ):
            assert observation in lines, (observation, lines)
        review_abi=fake(root/"historical Joint ABI shim", compiler, "-DSTREAM_ADVISORY", "-DREVIEW_LAUNCHER")
        historical_trace=recipient/"historical callback trace"
        historical_env=dict(env,EGM_JOINT_REVIEW_ABI_TRACE=str(historical_trace))
        historical_env.update({k:review_abi[k] for k in ("LD_LIBRARY_PATH","XDG_RUNTIME_DIR","WAYLAND_DISPLAY")})
        reviewed=actual([*args,"--review","--gtk"],cwd,historical_env,timeout=12)
        assert reviewed.returncode==0 and not reviewed.stderr and not reviewed.stdout,reviewed
        facts(log,(*PRODUCERS,REVIEW_GTK))
        review_trace(historical_trace)
        assert not list(temp_dir.iterdir()) and not list(cwd.iterdir()) and not log.exists()
        report.write_bytes(stable)
    print("PASS: distinct 12-slot portable Joint demo, 4 regenerated native proof phases, true SDK-free relocation and matching chart/rule/forecast callbacks.")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve())
