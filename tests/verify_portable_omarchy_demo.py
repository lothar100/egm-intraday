"""Exercise the public portable demo exporter and one-file runtime-only receiver."""
import base64
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_omarchy_paced_stream import (
    GTK, HEAD, MANAGED, expect_headless, native_env, probe, records, refuse, timeout_still_alive,
)
from verify_native_reattach_gtk import queued

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ("synthetic-quotes.jsonl", "synthetic-same-run-paper-v1.json",
            "synthetic-same-run-policy-v1.json", "synthetic-same-run-receipts-v1.json")
APP_FILES = ("package_omarchy_demo.py", "omarchy_paced_stream.py")
INPUT_CEILING = 5 * 1024**2
SDK_SHIM = ("build", "restore", "--version", "--list-sdks", "msbuild")


def digest(contents):
    return sha256(contents).hexdigest()


def ordered(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")+b"\n"


def actual(argv, cwd, env=None, timeout=20):
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout)


def git(root, *args):
    p = actual(["/usr/bin/git", *args], root)
    assert p.returncode == 0, p
    return p.stdout.decode().strip()


def origin(parent):
    root = parent / "trusted origin source"
    (root/"ops").mkdir(parents=True)
    (root/"fixtures").mkdir()
    for name in APP_FILES:
        shutil.copyfile(ROOT/"ops"/name, root/"ops"/name)
    for name in FIXTURES:
        shutil.copyfile(ROOT/"fixtures"/name, root/"fixtures"/name)
    (root/".gitignore").write_text("ignored fixture\n")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "-c", "user.name=Offline", "-c", "user.email=offline@example.invalid",
        "commit", "-qm", "Trusted local fixture exporter")
    return root, git(root, "rev-parse", "HEAD"), git(root, "rev-parse", "HEAD^{tree}")


def test_evidence(parent, source):
    # Only the suite's private origin fixture needs this shape marker. The outer runner
    # writes its real PASS after every suite, and this does not change its or the caller's evidence.
    destination = parent/"trusted origin build"
    destination.mkdir()
    manifest = (source/"demo-build.sha256").read_bytes()
    (destination/"demo-build.sha256").write_bytes(manifest)
    (destination/"PASS").write_bytes(b"PASS: 94 synthetic suites; no real-market, brokerage, service or desktop verification.\n")
    for line in manifest.decode().splitlines():
        rel = line.split("  ")[1]
        (destination/rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source/rel, destination/rel)
    return destination, manifest


def export_command(repo, evidence, output, commit, tree, known_build):
    return [sys.executable, str(repo/"ops"/APP_FILES[0]), evidence, output, commit, tree, known_build]


def assert_export(proc, output, commit, tree, build):
    assert proc.returncode == 0 and not proc.stderr, proc
    raw = output.read_bytes()
    assert 0 < len(raw) < INPUT_CEILING
    receipt = json.loads(proc.stdout)
    assert proc.stdout == ordered(receipt)
    assert receipt == dict(kind="egmPortableOmarchyCapsuleCreated", schemaVersion=1,
                           capsuleSha256=digest(raw), bytes=len(raw), sourceCommit=commit,
                           sourceTree=tree, buildManifestSha256=build)
    value = json.loads(raw)
    assert raw == ordered(value) and value["sourceCommit"] == commit and value["sourceTree"] == tree
    return raw


def exporter(evidence, outer):
    repo, commit, tree = origin(outer)
    assumed, manifest = test_evidence(outer, evidence)
    build = digest(manifest)
    out1, out2 = outer/"sample capsule one", outer/"sample capsule two"
    for out, cwd in ((out1, repo), (out2, outer)):
        p = actual(export_command(repo, assumed, out, commit, tree, build), cwd)
        assert_export(p, out, commit, tree, build)
    original = out1.read_bytes()
    assert out2.read_bytes() == original

    # Two honest writers can race. Exactly one creates the selected filename.
    contested = outer/"contested"
    argv = export_command(repo, assumed, contested, commit, tree, build)
    with subprocess.Popen(argv, cwd=outer, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        with subprocess.Popen(argv, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as q:
            results = [(x, *x.communicate(timeout=10)) for x in (p, q)]
    assert sorted(x.returncode for x, _, _ in results) == [0,1] and contested.read_bytes() == original
    for process, out, err in results:
        if process.returncode:
            assert b"already exists" in err and not out
        else:
            assert out and not err
    alias = outer/"symlink target"
    alias.symlink_to(outer/"does not exist")
    refuse(actual(export_command(repo, assumed, alias, commit, tree, build), outer), b"already exists")
    assert alias.is_symlink() and not alias.exists()
    refuse(actual(export_command(repo, assumed, contested, commit, tree, build), outer), b"already exists")
    assert contested.read_bytes() == original

    denied = outer/"denied"
    refuse(actual(export_command(repo, assumed, denied, "a"*40, tree, build), outer), b"expected commit and tree")
    refuse(actual(export_command(repo, assumed, denied, commit, "a"*40, build), outer), b"expected commit and tree")
    refuse(actual(export_command(repo, assumed, denied, commit, tree, "a"*64), outer), b"retained tested build")
    changed = repo/"fixtures"/FIXTURES[1]
    old = changed.read_bytes()
    changed.write_bytes(old+b" ")
    refuse(actual(export_command(repo, assumed, denied, commit, tree, build), outer), b"must be clean")
    git(repo, "add", ".")
    refuse(actual(export_command(repo, assumed, denied, commit, tree, build), outer), b"must be clean")
    changed.write_bytes(old)
    git(repo, "add", ".")
    for extra in (repo/"ignored fixture", repo/"fixtures/untracked.json"):
        extra.write_text("not used")
        refuse(actual(export_command(repo, assumed, denied, commit, tree, build), outer), b"must be clean")
        extra.unlink()
    git(repo, "update-index", "--assume-unchanged", f"fixtures/{FIXTURES[1]}")
    refuse(actual(export_command(repo, assumed, denied, commit, tree, build), outer), b"masked worktree")
    git(repo, "update-index", "--no-assume-unchanged", f"fixtures/{FIXTURES[1]}")
    completion = assumed/"PASS"
    passage = completion.read_bytes()
    completion.write_bytes(b"No completion.\n")
    refuse(actual(export_command(repo, assumed, denied, commit, tree, build), outer), b"completion marker")
    completion.write_bytes(passage)
    rels = [row.split("  ")[1] for row in manifest.decode().splitlines()]
    extra = (assumed/rels[0]).parent/"unlisted.dll"
    extra.write_bytes(b"not packaged")
    refuse(actual(export_command(repo, assumed, denied, commit, tree, build), outer), b"unexpected file")
    extra.unlink()
    snap_a, snap_b = assumed/rels[3], assumed/rels[7]
    a, b = snap_a.read_bytes(), snap_b.read_bytes()
    assert len(a) == len(b) and digest(a) != digest(b)
    snap_a.write_bytes(b)
    refuse(actual(export_command(repo, assumed, denied, commit, tree, build), outer), b"differ from the exact retained manifest")
    snap_a.write_bytes(a)
    assert not denied.exists() and not list(outer.glob(".egm-omarchy-capsule-*"))

    # Retain paths only for explicit source destruction after handing off; the receiver
    # is launched from a completely separate location and no longer knows these paths.
    return repo, assumed, out1, original, manifest


def publication_faults(outer):
    # Exercise synchronous filesystem failure around exclusivity without changing the runner or actual device.
    code = r"""
import errno, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import package_omarchy_demo as p
original = os.fsync
calls = 0
def fail(number):
    def inject(fd):
        global calls
        calls += 1
        if calls == number:
            raise OSError(errno.EIO, "synthetic filesystem failure")
        return original(fd)
    return inject
root = Path(sys.argv[2])
existing = root/"foreign destination"
existing.write_bytes(b"owned by another caller")
os.fsync = fail(1)
try:
    p.install_new(existing, b"new bytes", lambda: None)
except OSError:
    pass
else:
    raise AssertionError("pending fsync failure must stop")
assert existing.read_bytes() == b"owned by another caller"
calls = 0
visible = root/"uncertain destination"
os.fsync = fail(2)
try:
    p.install_new(visible, b"expected visible bytes", lambda: None)
except p.UncertainPublication as error:
    assert str(error) == "directory sync"
else:
    raise AssertionError("directory fsync must not claim success")
assert visible.read_bytes() == b"expected visible bytes"
assert not list(root.glob(".egm-omarchy-capsule-*"))
"""
    p = actual([sys.executable, "-B", "-c", code, str(ROOT/"ops"), str(outer)], outer)
    assert p.returncode == 0 and not p.stdout and not p.stderr, p


def recipient(outer, origin_info):
    repo, build_directory, capsule, raw, manifest = origin_info
    target = outer/"relocated recipient"
    target.mkdir()
    ready = target/"standalone trusted helper.py"
    incoming = target/"received capsule"
    shutil.copyfile(repo/"ops"/APP_FILES[1], ready)
    incoming.write_bytes(raw)
    checkout_cwd = target/"unrelated read only working dir"
    checkout_cwd.mkdir(mode=0o555)
    shutil.rmtree(repo)
    shutil.rmtree(build_directory)
    capsule.unlink()
    assert not any(x.exists() for x in (repo, build_directory, capsule))
    return target, ready, incoming, checkout_cwd, digest(raw), digest(manifest)


def runtime_only(outer):
    """Retain the trusted, preinstalled host/runtime and nothing from the local SDK layout."""
    installed = Path(shutil.which("dotnet")).resolve(strict=True)
    target = outer/"trusted runtime only"
    target.mkdir()
    host = target/"dotnet"
    shutil.copy2(installed, host)
    for name in ("host", "shared"):
        (target/name).symlink_to(installed.parent/name, target_is_directory=True)
    assert not (target/"sdk").exists()
    sdks = actual([str(host), "--list-sdks"], target)
    runtimes = actual([str(host), "--list-runtimes"], target)
    assert sdks.returncode == 0 and not sdks.stdout and not sdks.stderr
    assert runtimes.returncode == 0 and b"Microsoft.NETCore.App 10." in runtimes.stdout, runtimes
    return host


def receive_command(receiver, path, cap, build, *options):
    return [sys.executable, "-I", str(receiver), "open", str(path), cap, build, *options]


def stable(raw):
    raw, count = re.subn(rb'"readPending":(?:true|false)', b'"readPending":null', raw)
    assert count == 9
    return raw


def invalid_capsules(ready, incoming, cwd, cap, build, manifest, env, log):
    data = incoming.read_bytes()
    target = incoming.with_name("counterfixture")
    run = lambda path, wanted=cap, sha=build: actual(receive_command(ready, path, wanted, sha, "--gtk"), cwd, env, 8)

    def rejected(raw, reason, wanted=None):
        target.write_bytes(raw)
        refuse(run(target, digest(raw) if wanted is None else wanted), reason)
        assert not log.exists()

    obj = lambda: json.loads(data)
    rejected(data[:-1], b"retained SHA", wanted=cap)
    rejected(data[:-1], b"canonical encoding")
    changed = data.replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1', 1)
    assert changed != data
    rejected(changed, b"duplicate portable")
    rejected(b"["*5000 + b"0" + b"]"*5000, b"Portable Omarchy demo refused")
    for alter in ("order", "duplicate", "traversal", "extra", "wrong-type", "too-large", "base64"):
        val = obj()
        m = val["members"]
        reason = b"portable capsule member"
        if alter == "order":
            m[0], m[1] = m[1], m[0]
        elif alter == "duplicate":
            m[0] = m[1]
        elif alter == "traversal":
            m[0]["name"] = "../redirected"
        elif alter == "extra":
            m.append(m[-1])
            reason = b"unexpected portable capsule identity or shape"
        elif alter == "wrong-type":
            m[0]["bytes"] = True
        elif alter == "too-large":
            m[0]["bytes"] = 2 * 1024**2 + 1
        else:
            m[0]["data"] = "%"+m[0]["data"][1:]
            reason = b"invalid portable capsule Base64"
        rejected(ordered(val), reason)

    def update(entry, raw):
        entry.update(bytes=len(raw), sha256=digest(raw), data=base64.b64encode(raw).decode())

    # Rehash the complete outer package, every changed member, and the claimed tested manifest.
    # A separate saved original build pin cannot be replaced by these self-consistent edits.
    forged = obj()
    entry = forged["members"][4]
    original = base64.b64decode(entry["data"])
    update(entry, original[:-1]+bytes([original[-1]^1]))
    rejected(ordered(forged), b"independently retained tested build")
    original_rows = manifest.decode().splitlines()
    new_rows = [f'{m["sha256"]}  {row.split("  ")[1]}' for m,row in zip(forged["members"],original_rows)]
    forged["buildManifestSha256"] = digest(("\n".join(new_rows)+"\n").encode())
    assert forged["buildManifestSha256"] != build
    rejected(ordered(forged), b"unexpected portable capsule identity or shape")

    swapped = obj()
    a,b = swapped["members"][3],swapped["members"][7]
    assert a["name"]=="replay-snapshot" and b["name"]=="preview-snapshot" and a["bytes"]==b["bytes"]
    old_a,old_b = base64.b64decode(a["data"]),base64.b64decode(b["data"])
    assert digest(old_a)!=digest(old_b)
    update(a,old_b)
    update(b,old_a)
    rejected(ordered(swapped),b"independently retained tested build")

    fixture = obj()
    q = fixture["members"][8]
    old = base64.b64decode(q["data"])
    update(q,old[:-1]+b" ")
    rejected(ordered(fixture),b"different fixed fixture")
    refuse(run(incoming, cap, "a"*64), b"portable capsule identity")
    assert not log.exists()

    target.write_bytes(b"")
    refuse(run(target), b"bounded regular file")
    with target.open("wb") as output:
        output.truncate(INPUT_CEILING+1)
    refuse(run(target), b"bounded regular file")
    target.unlink()
    target.mkdir()
    refuse(run(target), b"bounded regular file")
    target.rmdir()
    os.mkfifo(target)
    refuse(run(target), b"bounded regular file")
    target.unlink()
    target.symlink_to(incoming)
    refuse(run(target), b"Portable Omarchy demo refused")
    assert not log.exists()


def stable_read(ready, incoming, cwd, cap, build, env, log, raw):
    # A path replacement after the actual first native producer starts must not be a second source.
    separate = incoming.with_name("path replaced during receipt")
    separate.write_bytes(raw)
    with subprocess.Popen(receive_command(ready, separate, cap, build), cwd=cwd, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        timeout_still_alive(p, log)
        replacement = separate.with_name("different receipt")
        replacement.write_bytes(b"not the captured capsule")
        replacement.replace(separate)
        output, errors = p.communicate(timeout=8)
        expect_headless(subprocess.CompletedProcess(p.args, p.returncode, output, errors))
    records(log, (*MANAGED,HEAD))
    assert separate.read_bytes()==b"not the captured capsule"


def cancel_output(ready, incoming, cwd, cap, build, env, log, temporary):
    for sig in (signal.SIGINT,signal.SIGTERM):
        read, write = os.pipe()
        capacity = fcntl.fcntl(write, fcntl.F_SETPIPE_SZ, 8192)
        assert capacity == 8192 and os.get_blocking(write)
        with os.fdopen(read,"rb",buffering=0) as reader, os.fdopen(write,"wb",buffering=0) as writer:
            with subprocess.Popen(receive_command(ready,incoming,cap,build),cwd=cwd,env=env,
                                  stdin=subprocess.DEVNULL,stdout=writer,stderr=subprocess.PIPE) as p:
                deadline=time.monotonic()+8
                while queued(read)!=capacity:
                    assert p.poll() is None and time.monotonic()<deadline
                    time.sleep(.02)
                records(log,(*MANAGED,HEAD))
                assert not any(temporary.iterdir())
                p.send_signal(sig)
                assert p.wait(timeout=3)==128+sig and not p.stderr.read() and os.get_blocking(write)
                writer.close()
                assert len(reader.read())==capacity


def test_recipient(evidence, outer, origin_info):
    target,ready,incoming,cwd,cap,build=recipient(outer,origin_info)
    probe_dir=outer/"runtime command path"
    probe_dir.mkdir()
    env,log,temporary=probe(probe_dir)
    (probe_dir/"python3").symlink_to(sys.executable)
    env["EGM_PACED_REAL_DOTNET"]=str(runtime_only(outer))
    env["PATH"]=str(probe_dir)
    env["DOTNET_STARTUP_HOOKS"]=str(target/"not a pinned startup hook")
    env["DOTNET_ADDITIONAL_DEPS"]=str(target/"not the pinned manifest")
    assert shutil.which("git",path=env["PATH"]) is None and not any((probe_dir/tool).exists() for tool in SDK_SHIM)

    result=actual(receive_command(ready,incoming,cap,build),cwd,env)
    received=expect_headless(result)
    records(log,(*MANAGED,HEAD))
    old=actual([sys.executable,ROOT/"ops/omarchy_demo.py","--paced-stream",evidence],cwd)
    expect_headless(old)
    assert stable(old.stdout)==stable(result.stdout) and len(received)==9
    invalid_capsules(ready,incoming,cwd,cap,build,origin_info[-1],env,log)
    stable_read(ready,incoming,cwd,cap,build,env,log,origin_info[-2])
    cancel_output(ready,incoming,cwd,cap,build,env,log,temporary)

    refuse(actual(receive_command(ready,incoming,cap,build,"--gtk"),cwd,env),b"local Linux Wayland display",3)
    records(log,(*MANAGED,GTK))
    if cc:=shutil.which("cc"):
        trace=target/"simulated native callbacks"
        fake=native_env(target,env,cc)
        fake.update(EGM_PACED_GTK_TEST_TRACE=str(trace),EGM_PACED_GTK_TEST_MODE="normal")
        result=actual(receive_command(ready,incoming,cap,build,"--gtk"),cwd,fake)
        assert result.returncode==0 and not result.stdout and not result.stderr,result
        records(log,(*MANAGED,GTK))
        lines=trace.read_text().splitlines()
        assert "reopened:detail" in lines and lines[-1]=="last-window-closed"
        for rev,stale,bars in [(1,0,"50%:50%:0%:0%"),(2,0,"-:-:-:100%"),
                               (3,0,"33.3333%:33.3334%:33.3333%:-"),(4,1,"-:-:-:-")]:
            assert any(line.startswith(f"sample:{rev}:{stale}:") and f":{bars}:" in line for line in lines)
    assert not list(temporary.iterdir()) and not list(cwd.iterdir())


def main(evidence):
    if not sys.platform.startswith("linux"):
        print("SKIP: portable Omarchy pipe/GTK rehearsal needs a local Linux runtime.")
        return
    with TemporaryDirectory(prefix="portable-omarchy-tests-") as private:
        root=Path(private)
        publication_faults(root)
        test_recipient(evidence,root,exporter(evidence,root))
    print("PASS: deterministic portable capsule, independent build and capsule pins, actual source-free runtime-only native demo")


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
