"""Open both exact native demos after a source- and SDK-free handoff of one package."""

import base64
from copy import deepcopy
from decimal import Decimal
import fcntl
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_explorer_history import CUTS, EPOCH, RUN, assert_prefix, fake as explorer_fake, obtain
from verify_native_reattach_gtk import TITLES
from verify_omarchy_paced_stream import expect_headless, native_env
from verify_portable_omarchy_demo import actual, digest, git, ordered, runtime_only, test_evidence

ROOT = Path(__file__).resolve().parents[1]
SUITE_KIND = "egmOfflineOmarchyDemoSuite"
LEGACY_KIND = "egmOfflineOmarchyPacedDemo"
SLOTS = ("replay-assembly", "replay-deps", "replay-runtime", "replay-snapshot",
         "preview-assembly", "preview-deps", "preview-runtime", "preview-snapshot")
FIXTURES = ("synthetic-quotes.jsonl", "synthetic-same-run-paper-v1.json", "synthetic-same-run-policy-v1.json",
            "synthetic-same-run-receipts-v1.json", "synthetic-risk-scenario.json", "synthetic-risk-policy.json")
SCRIPTS = ("omarchy_paced_stream.py", "package_omarchy_demo.py", "package_omarchy_suite.py",
           "omarchy_explorer_history.py", "omarchy_demo.py")
PRIOR_GOLDEN = {"paced": (9, "680c4437101fff0a28c05c5914ec27fe828e94d06121a367af6c551cb3ac2d37"),
                "explorer": (17, "a60e313dbbe81b98f3abc69e4bbb824aa9ccf200ebfe90bf3c8577150740998b")}
PACED = ("synthetic-same-run-paper", "snapshot-pipe")
EXPLORER = ("snapshot-pipe", "recorded-quote-receipt", "recorded-quote-clock")
MODE_FLAGS = {
    ("paced", False): "--native-advisory-reattach-plan",
    ("paced", True): "--gtk-local-advisory-reattach",
    ("explorer", False): "--native-explorer-history-plan",
    ("explorer", True): "--gtk-explorer-history",
}
PROBE = r'''#!/usr/bin/env python3
import fcntl, json, os, stat, subprocess, sys, time
from pathlib import Path

mode=sys.argv[2]
args=sys.argv[3:]
work=Path.cwd()
assert work.name=="egm-omarchy-suite-capsule" and stat.S_IMODE(work.stat().st_mode)==0o700
assert Path(sys.argv[1]).parent.parent==work and os.readlink("/proc/self/fd/0")=="/dev/null"
assert "DOTNET_STARTUP_HOOKS" not in os.environ and "DOTNET_ADDITIONAL_DEPS" not in os.environ
ids=[]
if mode.startswith("--"):
    if "advisory" in mode:
        assert len(args)==5
        ids=list(map(int,args[2:4]))
        proof=args[4:]
    else:
        assert "explorer-history" in mode and len(args)==5
        ids=list(map(int,args[:2]))
        proof=args[2:]
    assert len(set(ids))==2 and min(ids)>2 and all(Path(f).parent==work and Path(f).is_file() for f in proof)
    assert len({(os.fstat(f).st_dev,os.fstat(f).st_ino) for f in ids})==2
    assert all(stat.S_ISFIFO(os.fstat(f).st_mode) and fcntl.fcntl(f,fcntl.F_GETFL)&os.O_ACCMODE==os.O_RDONLY for f in ids)
else:
    assert mode in ("synthetic-same-run-paper","snapshot-pipe","recorded-quote-receipt","recorded-quote-clock")
    assert Path(args[0]).parent==work
listed=set()
for name in os.listdir("/proc/self/fd"):
    fd=int(name)
    if fd<3:
        continue
    try:
        os.fstat(fd)
    except OSError:
        continue
    listed.add(fd)
assert listed==set(ids), (listed,ids)
with open(os.environ["EGM_SUITE_TEST_LOG"],"a") as out:
    out.write(json.dumps(dict(mode=mode,work=str(work),pid=os.getpid()))+"\n")
real=os.environ["EGM_SUITE_TEST_RUNTIME"]
fault=os.environ.get("EGM_SUITE_TEST_FAULT")
if fault=="refuse-clock" and mode=="recorded-quote-clock":
    p=subprocess.run([real,*sys.argv[1:]],capture_output=True,timeout=5)
    assert p.returncode==0 and not p.stderr and len(p.stdout)==3348
    sys.stdout.buffer.write(p.stdout[:-1])
    sys.exit(0)
if fault=="wait-proof" and mode=="snapshot-pipe":
    time.sleep(60)
os.execv(real,[real,*sys.argv[1:]])
'''


def refused(result, message, code=1):
    assert result.returncode == code and not result.stdout and message in result.stderr, result


def normalized(raw, mode):
    count, golden = PRIOR_GOLDEN[mode]
    prepared, replacements = re.subn(rb'"readPending":(?:true|false)', b'"readPending":null', raw)
    assert raw.endswith(b"\n") and replacements == count and len(raw.splitlines()) == count
    assert digest(prepared) == golden, (mode, digest(prepared))
    return prepared


def check_explorer(raw, tape, clock, frames):
    rows = [json.loads(line, parse_float=Decimal) for line in raw.splitlines()]
    must = [("initial", None, 0, "noSnapshot", None),
            *[("update", i, i+1, "validatedSnapshot", None) for i in range(13)],
            ("end", 12, 13, "staleLastKnown", "endOfStream"),
            ("armed", 12, 0, "staleLastKnown", None),
            ("end", 12, 0, "staleLastKnown", "endOfStream")]
    observed = {}
    for i, (row, (stage, rev, number, status, reason)) in enumerate(zip(rows, must, strict=True)):
        view, plan = row["value"], row["plan"]
        assert (row["stage"], view["version"], view["frames"], view["endReason"]) == (stage, i, number, reason)
        snapshot = json.loads(frames[rev][4:]) if rev is not None else None
        cursor = dict(status=status, revision=rev, runId=RUN if snapshot else None, epoch=EPOCH if snapshot else None,
                      snapshotSha256=snapshot["snapshotSha256"] if snapshot else None)
        assert plan["cursor"] == view["projection"]["cursor"] == cursor and plan["controlsAvailable"] is False
        windows = plan["initialWindows"]
        assert [w["title"] for w in windows] == TITLES and all("recordedQuotes" not in w for w in windows[1:])
        chart = windows[0].get("recordedQuotes")
        cut = CUTS[rev] if stage == "update" else None
        if cut is None:
            assert chart is None, (stage, rev)
        else:
            assert_prefix(chart, cut, tape, clock)
            observed[rev] = chart
    assert observed[3]["maxPrice"] == Decimal("100.03")
    assert observed[4]["status"] == "noPriceAtActionCut"
    assert [p["x"] for p in observed[11]["segments"][-1]["points"]][-2:] == [1, 1]


def origin(outer):
    directory = outer / "synthetic trusted checkout"
    (directory / "ops").mkdir(parents=True)
    (directory / "fixtures").mkdir()
    for name in SCRIPTS:
        shutil.copyfile(ROOT / "ops" / name, directory / "ops" / name)
    for name in FIXTURES:
        shutil.copyfile(ROOT / "fixtures" / name, directory / "fixtures" / name)
    git(directory, "init", "-q")
    git(directory, "add", ".")
    commit(directory, "Trusted portable-suite test export")
    return directory


def commit(path, message):
    git(path, "-c", "user.name=Offline", "-c", "user.email=offline@example.invalid", "commit", "-qm", message)


def provenance(path):
    return git(path, "rev-parse", "HEAD"), git(path, "rev-parse", "HEAD^{tree}")


def cmd_export(repo, evidence, output, commit_id, tree, build, *, suite=True):
    script = "package_omarchy_suite.py" if suite else "package_omarchy_demo.py"
    return [sys.executable, repo/"ops"/script, evidence, output, commit_id, tree, build]


def expected_package(repo, evidence, git_ids, manifest, *, suite):
    def member(name, blob):
        return dict(name=name, bytes=len(blob), sha256=digest(blob), data=base64.b64encode(blob).decode("ascii"))
    binaries = []
    for slot, row in zip(SLOTS, manifest.decode().splitlines(), strict=True):
        pin, path = row.split("  ", 1)
        data = (evidence / path).read_bytes()
        assert digest(data) == pin
        binaries.append(member(slot, data))
    fixtures = [member(path, (repo / "fixtures" / path).read_bytes()) for path in (FIXTURES if suite else FIXTURES[:4])]
    return ordered(dict(kind=SUITE_KIND if suite else LEGACY_KIND, schemaVersion=1,
                        sourceCommit=git_ids[0], sourceTree=git_ids[1], buildManifestSha256=digest(manifest),
                        members=binaries+fixtures))


def package(evidence, outer):
    repo = origin(outer)
    ids = provenance(repo)
    build_dir, raw_manifest = test_evidence(outer, evidence)
    build = digest(raw_manifest)
    one, two, old = (outer / name for name in ("demo suite", "repeat export", "original format"))
    expected_suite = expected_package(repo, build_dir, ids, raw_manifest, suite=True)
    assert 0 < len(expected_suite) < 5 * 1024 * 1024
    for out, cwd in ((one, repo), (two, outer)):
        result = actual(cmd_export(repo, build_dir, out, *ids, build), cwd)
        assert result.returncode == 0 and not result.stderr, result
        assert out.read_bytes() == expected_suite
        assert result.stdout == ordered(dict(kind="egmPortableOmarchySuiteCreated", schemaVersion=1,
                                             capsuleSha256=digest(expected_suite), bytes=len(expected_suite),
                                             sourceCommit=ids[0], sourceTree=ids[1], buildManifestSha256=build))
    prior = actual(cmd_export(repo, build_dir, old, *ids, build, suite=False), outer)
    assert prior.returncode == 0 and not prior.stderr and old.read_bytes() == expected_package(
        repo, build_dir, ids, raw_manifest, suite=False)
    assert expect_user_rejection(repo, build_dir, one, *ids, build, cwd=outer) == expected_suite
    alias = outer / "existing symlink"
    alias.symlink_to(one)
    refused(actual(cmd_export(repo, build_dir, alias, *ids, build), outer), b"already exists")
    assert alias.is_symlink() and one.read_bytes() == expected_suite
    denied = outer / "never created"
    refused(actual(cmd_export(repo, build_dir, denied, ids[0], "a"*40, build), outer), b"expected commit and tree")
    extra = repo / "untrusted local file"
    extra.write_bytes(b"extra")
    refused(actual(cmd_export(repo, build_dir, denied, *ids, build), outer), b"must be clean")
    extra.unlink()
    git(repo, "rm", "fixtures/" + FIXTURES[-1])
    commit(repo, "Omit a suite-only tracked fixture")
    refused(actual(cmd_export(repo, build_dir, denied, *provenance(repo), build), outer), b"lacks a tracked portable input")
    legacy_without_extra = outer / "legacy independent of suite inputs"
    r = actual(cmd_export(repo, build_dir, legacy_without_extra, *provenance(repo), build, suite=False), outer)
    assert r.returncode == 0 and not r.stderr and legacy_without_extra.exists()
    assert not denied.exists() and not list(outer.glob(".egm-omarchy-capsule-*"))
    return repo, build_dir, one, two, old, raw_manifest


def expect_user_rejection(repo, build_dir, existing, commit_id, tree, build, *, cwd):
    prior = existing.read_bytes()
    refused(actual(cmd_export(repo, build_dir, existing, commit_id, tree, build), cwd), b"already exists")
    assert existing.read_bytes() == prior
    return prior


def opener(helper, mode, path, capsule, build, *args):
    return [sys.executable, "-I", helper, "open-suite", mode, path, capsule, build, *args]


def facts(log, modes):
    seen = [json.loads(row) for row in log.read_text().splitlines()]
    log.unlink()
    assert [row["mode"] for row in seen] == list(modes), seen
    assert len({row["work"] for row in seen}) == 1
    for row in seen:
        assert not Path(row["work"]).exists() and not Path(f"/proc/{row['pid']}").exists(), seen


def reject_members(receiver, filename, legacy, cwd, env, log, build, build_manifest, good_bytes):
    target = filename.with_name("repinned invalid suite")
    outer_sha = digest(good_bytes)

    def send(raw, reason, *, mode="paced", saved_build=build, saved_outer=None):
        target.write_bytes(raw)
        argv = opener(receiver, mode, target, saved_outer or digest(raw), saved_build, "--gtk")
        refused(actual(argv, cwd, env, 8), reason)
        assert not log.exists()

    doc = json.loads(good_bytes)
    send(good_bytes[:-1], b"retained SHA", saved_outer=outer_sha)
    send(good_bytes[:-1], b"canonical encoding")
    mutated = deepcopy(doc)
    mutated["kind"] = LEGACY_KIND
    send(ordered(mutated), b"unexpected portable capsule identity")
    refused(actual(opener(receiver, "explorer", legacy, digest(legacy.read_bytes()), build), cwd, env),
            b"unexpected portable capsule identity")
    refused(actual([sys.executable, "-I", receiver, "open", filename, outer_sha, build], cwd, env),
            b"unexpected portable capsule identity")
    for arg in ([], ["typo"]):
        result = actual([sys.executable, "-I", receiver, "open-suite", *arg, filename, outer_sha, build], cwd, env)
        refused(result, b"usage:", code=2)
    assert not log.exists()
    for bad in ("slot-order", "renamed-slot", "extra", "missing"):
        edited = deepcopy(doc)
        members = edited["members"]
        if bad == "slot-order":
            members[4], members[5] = members[5], members[4]
        elif bad == "renamed-slot":
            members[3]["name"] = "preview-snapshot"
        elif bad == "extra":
            members.append(members[-1])
        else:
            members.pop()
        send(ordered(edited), b"unexpected portable capsule")
    # Explicitly damage the OTHER mode's input after repinning all enclosing bytes.
    for mode, fixture in (("paced", FIXTURES[-1]), ("explorer", FIXTURES[3])):
        edited = deepcopy(doc)
        slot = next(x for x in edited["members"] if x["name"] == fixture)
        raw = base64.b64decode(slot["data"])
        replacement = raw[:-1] + b" "
        assert replacement != raw and len(raw) == len(replacement)
        slot.update(sha256=digest(replacement), data=base64.b64encode(replacement).decode())
        send(ordered(edited), b"different fixed fixture", mode=mode)

    swapped = deepcopy(doc)
    a, b = swapped["members"][3], swapped["members"][7]
    assert (a["name"], b["name"]) == ("replay-snapshot", "preview-snapshot")
    assert a["bytes"] == b["bytes"] and a["sha256"] != b["sha256"]
    for key in ("data", "sha256"):
        a[key], b[key] = b[key], a[key]
    send(ordered(swapped), b"independently retained tested build")
    paths = [row.split("  ", 1)[1] for row in build_manifest.decode().splitlines()]
    substituted = "".join(f'{slot["sha256"]}  {path}\n' for slot, path in zip(swapped["members"][:8], paths, strict=True))
    swapped["buildManifestSha256"] = digest(substituted.encode())
    assert swapped["buildManifestSha256"] != build
    send(ordered(swapped), b"unexpected portable capsule identity")
    send(good_bytes, b"unexpected portable capsule identity", saved_build="a"*64)
    target.unlink()
    os.mkfifo(target)
    refused(actual(opener(receiver, "explorer", target, outer_sha, build), cwd, env, 5), b"bounded regular file")
    assert not log.exists()
    target.unlink()
    with target.open("wb") as out:
        out.truncate(5*1024*1024+1)
    refused(actual(opener(receiver, "paced", target, outer_sha, build), cwd, env, 5), b"bounded regular file")
    assert not log.exists()


def wait_for(test, seconds=9):
    deadline = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < deadline
        time.sleep(.01)


def delivery_cancel(argv, cwd, env, log, temporary):
    for signum, fault in ((signal.SIGINT, None), (signal.SIGTERM, "wait-proof")):
        opts = dict(env)
        if fault:
            opts["EGM_SUITE_TEST_FAULT"] = fault
        with subprocess.Popen(argv, cwd=cwd, env=opts, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              stdin=subprocess.DEVNULL, pipesize=8192) as p:
            try:
                def ready():
                    if not log.exists():
                        return False
                    if fault:
                        return log.read_text().endswith("\n")
                    return len(log.read_text().splitlines()) == 4 and not list(temporary.iterdir())
                wait_for(ready)
                assert p.poll() is None
                if not fault:
                    # The Explorer transcript is larger than the unread pipe. Wait
                    # for the final bounded delivery, not a renderer or file stage.
                    wait_for(lambda: bool(select.select([p.stdout], [], [], 0)[0]))
                    assert fcntl.fcntl(p.stdout, fcntl.F_GETPIPE_SZ) == 8192
                p.send_signal(signum)
                # Wait for exit *before* draining; the old blocking output bug
                # would need the test to drain before delivering cancellation.
                p.wait(timeout=4)
                stdout, stderr = p.communicate(timeout=3)
                assert p.returncode == 128 + signum and not stderr
                assert (not stdout) if fault else (0 < len(stdout) <= 8192), (fault, len(stdout))
                facts(log, ("snapshot-pipe",) if fault else (*EXPLORER, MODE_FLAGS[("explorer", False)]))
                assert not list(temporary.iterdir())
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=5)


def transplant(evidence, outer, package_info, proofs):
    repo, build_dir, one, two, old, manifest = package_info
    target = outer / "relocated runtime-only reader"
    target.mkdir()
    helper, capsule, legacy = (target / x for x in ("independently trusted helper.py", "received suite.json", "old capsule"))
    shutil.copyfile(repo / "ops" / "omarchy_paced_stream.py", helper)
    shutil.copyfile(one, capsule)
    shutil.copyfile(old, legacy)
    raw_suite, saved = capsule.read_bytes(), digest(manifest)
    cap = digest(raw_suite)
    cwd = target / "unrelated read-only cwd"
    cwd.mkdir()
    cwd.chmod(0o555)
    # Destroy the origin copies, including both duplicate exports, before launching.
    shutil.rmtree(repo)
    shutil.rmtree(build_dir)
    for src in (one, two, old):
        src.unlink()
    assert all(not p.exists() for p in (repo, build_dir, one, two, old))
    host = runtime_only(outer)
    path = target / "trusted command path"
    path.mkdir()
    real = path / "dotnet"
    real.write_text(PROBE)
    real.chmod(0o755)
    (path / "python3").symlink_to(sys.executable)
    temp, log = target / "private launcher temporaries", target / "native process log"
    temp.mkdir(mode=0o700)
    env = dict(os.environ, PATH=str(path), TMPDIR=str(temp), EGM_SUITE_TEST_LOG=str(log),
               EGM_SUITE_TEST_RUNTIME=str(host), DOTNET_STARTUP_HOOKS="/nonexistent/untrusted-overlay",
               DOTNET_ADDITIONAL_DEPS="/nonexistent/untrusted-deps")
    for display in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
        env.pop(display, None)
    assert shutil.which("git", path=env["PATH"]) is None and not (host.parent / "sdk").exists()
    assert stat_mode(cwd) == 0o555 and not list(cwd.iterdir())

    from_checkout = {
        "paced": actual([sys.executable, ROOT/"ops"/"omarchy_demo.py", "--paced-stream", evidence], cwd),
        "explorer": actual([sys.executable, ROOT/"ops"/"omarchy_explorer_history.py", evidence, saved], cwd),
    }
    _, frames, tape, clock = proofs
    for mode, producers in (("paced", PACED), ("explorer", EXPLORER)):
        args = opener(helper, mode, capsule, cap, saved)
        result = actual(args, cwd, env)
        facts(log, (*producers, MODE_FLAGS[(mode, False)]))
        assert result.returncode == 0 and not result.stderr, result
        assert normalized(result.stdout, mode) == normalized(from_checkout[mode].stdout, mode)
        if mode == "paced":
            expect_headless(result)
        else:
            check_explorer(result.stdout, tape, clock, frames)
        refused(actual([*args, "--gtk"], cwd, env), b"local Linux Wayland", code=3)
        facts(log, (*producers, MODE_FLAGS[(mode, True)]))

    reject_members(helper, capsule, legacy, cwd, env, log, saved, manifest, raw_suite)
    cancelex = opener(helper, "explorer", capsule, cap, saved)
    refused(actual(cancelex, cwd, dict(env, EGM_SUITE_TEST_FAULT="refuse-clock")), b"proof did not verify")
    facts(log, EXPLORER)
    delivery_cancel(cancelex, cwd, env, log, temp)
    native_views(helper, capsule, cap, saved, cwd, env, log, target)
    assert not list(temp.iterdir()) and not list(cwd.iterdir())


def stat_mode(path):
    return path.stat().st_mode & 0o777


def native_views(helper, capsule, cap, build, cwd, env, log, target):
    cc = shutil.which("cc")
    assert cc, "This portable suite verification requires a local C compiler for both native callbacks."
    paced_trace = target / "paced native callback trace"
    paced = native_env(target, env, cc)
    paced.update(EGM_PACED_GTK_TEST_TRACE=str(paced_trace), EGM_PACED_GTK_TEST_MODE="normal")
    result = actual(opener(helper, "paced", capsule, cap, build, "--gtk"), cwd, paced, 32)
    assert result.returncode == 0 and not result.stdout and not result.stderr, result
    facts(log, (*PACED, MODE_FLAGS[("paced", True)]))
    lines = paced_trace.read_text().splitlines()
    assert "reopened:detail" in lines and lines[-1] == "last-window-closed"
    for revision, stale, bars in [(1,0,"50%:50%:0%:0%"), (2,0,"-:-:-:100%"),
                                  (3,0,"33.3333%:33.3334%:33.3333%:-"), (4,1,"-:-:-:-")]:
        assert any(line.startswith(f"sample:{revision}:{stale}:") and f":{bars}:" in line for line in lines)

    explorer_trace = target / "explorer native callback trace"
    explorer = dict(env)
    actual_abi = explorer_fake(target/"explorer Cairo ABI", cc, "-DPACED_EXPLORER")
    explorer.update({name: actual_abi[name] for name in ("LD_LIBRARY_PATH", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY")})
    explorer["EGM_EXPLORER_TEST_TRACE"] = str(explorer_trace)
    result = actual(opener(helper, "explorer", capsule, cap, build, "--gtk"), cwd, explorer, 40)
    assert result.returncode == 0 and not result.stdout and not result.stderr, result
    facts(log, (*EXPLORER, MODE_FLAGS[("explorer", True)]))
    lines = explorer_trace.read_text().splitlines()
    assert lines[0].startswith("ready:") and lines[1:5] == [f"view:{x}" for x in TITLES]
    assert lines[-1] == "closed"
    for expected in ("observed:3:0:4:4", "observed:4:0:4:4", "observed:5:0:6:4",
                     "observed:6:0:6:4", "observed:11:0:12:6", "observed:12:1:0:0"):
        assert expected in lines, (expected, lines)


if __name__ == "__main__":
    argument = Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory(prefix="egm-portable-suite-tests-") as private:
        outer = Path(private)
        proof_dir = outer / "independent accepted native proof"
        proof_dir.mkdir()
        original_proofs = obtain(argument, proof_dir)
        packaged = package(argument, outer)
        transplant(argument, outer, packaged, original_proofs)
    print("PASS: exact 14-slot offline suite, both source-free runtime-only native transcripts and callbacks, independent pins and bounded cleanup")
