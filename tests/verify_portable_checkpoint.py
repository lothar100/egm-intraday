"""Prove transfer of only the data bundle plus trusted release, not workspace recovery."""
import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from verify_recorded_forecast import sha

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops" / "portable_paper_checkpoint.py"
BUILD = ("Egm.Replay.deps.json", "Egm.Replay.dll", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll")
SOURCE = "f3e7a553165f72cd3396b0eb2073226fd28dfeab"  # Declaration example, not an attestation.
CUT = "cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e"
RESUME = "af18cf39edda214fd9f4895597429fc8df53ce44980c1f2bf3b22eb846e4883c"
FINAL = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
FIXTURES = ("synthetic-quotes.jsonl", "synthetic-risk-scenario.json", "synthetic-risk-policy.json")


def enc(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii") + b"\n"


def release_pin(directory):
    manifest = "".join(f"{sha((directory / name).read_bytes())}  {name}\n" for name in BUILD).encode("ascii")
    return sha(manifest)


def invoke(script, *args, cwd, env=None):
    return subprocess.run([sys.executable, str(script), *map(str, args)], cwd=cwd, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=25)


def success(result):
    assert result.returncode == 0 and not result.stderr and result.stdout.endswith(b"\n"), result
    assert result.stdout == enc(json.loads(result.stdout))
    return json.loads(result.stdout)


def fail(result, marker, code=1):
    assert result.returncode == code and not result.stdout and marker in result.stderr, result


def relative_tools(destination):
    (destination / "ops").mkdir()
    script = destination / "ops" / SCRIPT.name
    shutil.copy2(SCRIPT, script)
    return script


def copy_release(source, dest):
    dest.mkdir()
    for name in BUILD:
        shutil.copy2(source / name, dest / name)


def trace_env(target):
    shim = target / "dotnet"
    real = shutil.which("dotnet")
    assert real
    shim.write_text("""#!/usr/bin/env python3
import hashlib
import json
import os
from pathlib import Path
import sys
def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
mode = sys.argv[2]
record = dict(mode=mode, cwd=str(Path.cwd()), basename=Path(sys.argv[1]).name)
if mode == "engine-resume":
    record["cutDigest"] = sha(Path(sys.argv[sys.argv.index("--checkpoint") + 1]))
    record["quotesDigest"] = sha(Path(sys.argv[3]))
with open(os.environ["PORTABLE_PROCESS_LOG"],"a") as log:
    log.write(json.dumps(record)+"\\n")
os.execv(os.environ["PORTABLE_REAL_DOTNET"],[os.environ["PORTABLE_REAL_DOTNET"],*sys.argv[1:]])
""")
    shim.chmod(0o700)
    return dict(os.environ, PATH=f"{target}{os.pathsep}{os.environ['PATH']}",
                PORTABLE_REAL_DOTNET=str(Path(real).resolve()), PORTABLE_PROCESS_LOG=str(target / "children.jsonl"))


def faulted_pack(script, target, release, expected_release, phase, cwd, env):
    # Inject I/O failure in a fresh Python process running the actual CLI and actual engine checkpoint.
    # Fstat differentiates the ordinary file sync from the directory sync after the final link.
    code = """
import errno
import os
import runpy
import stat
import sys
mode, *args = sys.argv[1:]
original_fsync, original_link, original_write = os.fsync, os.link, os.write
sent_prefix = False
def write(fd, data):
    global sent_prefix
    if mode == "partial-output" and fd == sys.stdout.fileno():
        if sent_prefix:
            raise OSError(errno.EIO, "injected output failure after prefix")
        sent_prefix = True
        return original_write(fd, data[:13])
    return original_write(fd, data)
def fsync(fd):
    if (mode == "file" and stat.S_ISREG(os.fstat(fd).st_mode)) or (
        mode == "directory" and stat.S_ISDIR(os.fstat(fd).st_mode)
    ):
        raise OSError(errno.EIO, "injected " + mode + " fsync failure")
    return original_fsync(fd)
def link(*a, **kw):
    if mode == "link":
        raise OSError(errno.EIO, "injected exclusive-link failure")
    return original_link(*a, **kw)
os.fsync, os.link, os.write = fsync, link, write
sys.argv = args
runpy.run_path(args[0], run_name="__main__")
"""
    return subprocess.run([sys.executable, "-c", code, phase, str(script), "pack", str(target),
                           str(release), expected_release, SOURCE], cwd=cwd, env=env, timeout=20,
                           stdin=subprocess.DEVNULL, capture_output=True)


def check_uncertain(result, stage):
    assert result.returncode == 1 and not result.stdout, result
    assert result.stderr.endswith(b"\n")
    j = json.loads(result.stderr)
    assert result.stderr == enc(j)
    assert j == dict(schemaVersion=1, kind="portableSyntheticCheckpointPublicationUncertain", stage=stage,
                     finalNameMayExist=True, durabilityConfirmed=False, successReceiptIssued=False,
                     nextAction="Inspect the destination without modifying it. Retry only to a new path.")
    assert b"bundleSha256" not in result.stderr


def closed_stdout(script, *args, cwd, env):
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    with os.fdopen(write_fd, "wb", buffering=0) as sink:
        return subprocess.run([sys.executable, str(script), *map(str, args)], cwd=cwd, env=env,
                              stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.PIPE, timeout=20)


def check_delivery_failure(result, dest=None, prefix=b""):
    assert result.returncode == 1 and (result.stdout or b"") == prefix, result
    expected = (dict(schemaVersion=1, kind="portableSyntheticCheckpointCommittedReceiptDeliveryFailed",
                     finalNameCreated=True, localDurabilityConfirmed=True, destinationName=dest.name,
                     usableReceiptDeliveryConfirmed=False,
                     nextAction="Do not overwrite this destination. Retry only to a new path with independent verification.")
                if dest is not None else
                dict(schemaVersion=1, kind="portableSyntheticCheckpointResumeReceiptDeliveryFailed",
                     localReplayCompleted=True, publicationAttempted=False, bundleModified=False,
                     usableReceiptDeliveryConfirmed=False, nextAction="Repeat the read-only resume if a result is needed."))
    assert result.stderr == enc(expected) and b"bundleSha256" not in result.stderr


def check_resume(receipt, original, release):
    assert receipt["schemaVersion"] == 1 and receipt["kind"] == "portableSyntheticCheckpointResumed"
    assert receipt["syntheticOnly"] is receipt["historicalOnly"] is True and receipt["accountAuthority"] is False
    assert (receipt["bundleSha256"], receipt["releaseSha256"], receipt["checkpointSha256"]) == (original, release, CUT)
    assert receipt["resumeReportSha256"] == RESUME and receipt["finalRiskReportSha256"] == FINAL
    assert receipt["sourceCommitDeclaration"] == SOURCE
    before, restored, first, terminal = (receipt[k]["snapshot"] for k in
                                        ("originalCheckpoint", "restored", "firstNextSnapshot", "terminal"))
    b, r, f, t = (s["state"] for s in (before, restored, first, terminal))
    assert before["epoch"] != restored["epoch"] == first["epoch"] == terminal["epoch"]
    assert before["runId"] == restored["runId"] == first["runId"] == terminal["runId"]
    assert before["revision"] == restored["revision"] == 4 and b == r
    assert (r["heldUnits"], r["contingentBuyUnits"], r["workingOrderId"], r["complete"]) == (2, 2, "B", False)
    assert (r["lastAction"]["id"], r["lastAction"]["type"], r["lastAction"]["outcome"]) == ("C2", "requestCancel", "accepted")
    assert first["revision"] == 5
    assert (f["heldUnits"],f["contingentBuyUnits"],f["workingOrderId"],f["complete"]) == (3, 1, "B", False)
    assert (f["lastAction"]["id"], f["lastAction"]["type"], f["lastAction"]["outcome"]) == ("F2", "fill", "accepted")
    assert terminal["revision"] == 12 and t["complete"]


def verify(actual_release, evidence):
    # The test harness has access to the checkout so it can prepare provenance. It removes all original
    # inputs from a copied exporter and executes a separately copied importer that never had them.
    with tempfile.TemporaryDirectory(prefix="portable-checkpoint-test-", dir=evidence.parent) as tmp:
        root = Path(tmp)
        origin, destination = (root / n for n in ("origin", "unrelated-destination"))
        origin.mkdir()
        destination.mkdir()
        export_tool = relative_tools(origin)
        restore_tool = relative_tools(destination)
        (origin / "fixtures").mkdir()
        fixture_bytes = {}
        for name in FIXTURES:
            fixture_bytes[name] = (ROOT / "fixtures" / name).read_bytes()
            (origin / "fixtures" / name).write_bytes(fixture_bytes[name])
        old_release = origin / "release"
        copy_release(actual_release, old_release)
        saved_release = release_pin(old_release)
        origin_file = root / "original-checkpoint.bundle"
        env = trace_env(root)
        log = root / "children.jsonl"
        pack = lambda target: invoke(export_tool, "pack", target, old_release, saved_release, SOURCE, cwd=origin, env=env)
        packed = success(pack(origin_file))
        raw = origin_file.read_bytes()
        bundle_pin = sha(raw)
        assert packed == dict(schemaVersion=1, kind="portableSyntheticCheckpointPacked", syntheticOnly=True, dataOnly=True,
                              bundleSha256=bundle_pin, bundleBytes=len(raw), releaseSha256=saved_release, checkedCut=4,
                              checkpointSha256=CUT, complete=False, accountAuthority=False)
        assert stat.S_IMODE(origin_file.stat().st_mode) == 0o600 and len(raw) <= 16 * 1024
        members = json.loads(raw)
        assert raw == enc(members)
        assert [r["role"] for r in members["members"]] == ["quotes","scenario","policy","checkpoint"]
        assert set(members) == {"schemaVersion","protocol","syntheticOnly","sourceCommitDeclaration","releaseSha256","members"}
        for item, filename in zip(members["members"], (*FIXTURES, None), strict=True):
            b = base64.b64decode(item["bytesBase64"], validate=True)
            assert set(item)=={"role","byteCount","sha256","bytesBase64"} and (len(b), sha(b)) == (item["byteCount"],item["sha256"])
            if filename is not None: assert b == fixture_bytes[filename]
            else: assert sha(b)==CUT and len(b)==299
        fail(pack(origin_file), b"already exists")
        assert origin_file.read_bytes() == raw

        pre = root / "pre-link-io-fault.bundle"
        failure = faulted_pack(export_tool, pre, old_release, saved_release, "file", origin, env)
        fail(failure, b"refused without publishing a new final name")
        assert b"injected file fsync failure" in failure.stderr and not pre.exists()
        uncertain = root / "post-link-dir-sync-fault.bundle"
        check_uncertain(faulted_pack(export_tool, uncertain, old_release, saved_release, "directory", origin, env),
                        "directorySync")
        assert uncertain.read_bytes() == raw and sha(uncertain.read_bytes()) == bundle_pin
        assert stat.S_IMODE(uncertain.stat().st_mode) == 0o600
        fail(pack(uncertain), b"already exists")
        assert uncertain.read_bytes() == raw
        link = root / "link-io-fault.bundle"
        check_uncertain(faulted_pack(export_tool, link, old_release, saved_release, "link", origin, env),
                        "exclusiveLink")
        assert not link.exists()
        assert not list(root.glob(".paper-checkpoint-*"))

        # Broken stdout after a fully synced local publication is not a pre-link or durability error.
        broken = root / "committed-with-broken-stdout.bundle"
        check_delivery_failure(closed_stdout(export_tool, "pack", broken, old_release, saved_release, SOURCE,
                                             cwd=origin, env=env), broken)
        assert broken.read_bytes() == raw
        fail(pack(broken), b"already exists")
        partial = root / "committed-with-partial-receipt.bundle"
        prefix = enc(packed)[:13]
        check_delivery_failure(faulted_pack(export_tool, partial, old_release, saved_release, "partial-output", origin, env),
                               partial, prefix)
        assert partial.read_bytes() == raw and b"\n" not in prefix
        full = Path("/dev/full")
        if full.is_char_device():
            committed = root / "committed-with-full-stdout.bundle"
            with full.open("wb", buffering=0) as full_sink:
                blocked = subprocess.run([sys.executable, str(export_tool), "pack", str(committed),
                                          str(old_release), saved_release, SOURCE], cwd=origin, env=env,
                                         stdin=subprocess.DEVNULL, stdout=full_sink, stderr=subprocess.PIPE, timeout=20)
            check_delivery_failure(blocked, committed)
            assert committed.read_bytes() == raw
            fail(pack(committed), b"already exists")
        else:
            print("SKIP: /dev/full output delivery fault is not available on this platform.")

        # A genuine create-new race. A successful identical stage is not another publication.
        racing = root / "racing-checkpoint.bundle"
        commands = [subprocess.Popen([sys.executable, str(export_tool), "pack", str(racing), str(old_release),
                                      saved_release, SOURCE], cwd=origin, env=env, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, stdin=subprocess.DEVNULL) for _ in range(2)]
        try:
            results = [(p.communicate(timeout=20),p.returncode) for p in commands]
            assert sorted(code for (_,code) in results)==[0,1]
            for (out,err),code in results:
                if code==0: assert json.loads(out)["bundleSha256"]==bundle_pin and not err
                else: assert not out and b"exists" in err
        finally:
            for p in commands:
                if p.poll() is None: p.kill();p.wait()
        assert racing.read_bytes()==raw and not list(root.glob(".paper-checkpoint-*"))

        # Copy just a data file and the independent release. Hide/erase their original sources.
        isolated_release = destination / "trusted-release"
        copy_release(old_release, isolated_release)
        imported = destination / "incoming.checkpoint"
        imported.write_bytes(raw)
        shutil.rmtree(origin)
        origin_file.unlink()
        racing.unlink()
        uncertain.unlink()
        assert not origin.exists() and not old_release.exists() and not origin_file.exists()
        assert not (destination / "fixtures").exists()
        for n in (*FIXTURES,"checkpoint.json"):
            (destination / n).write_bytes(b"DECOY: restore must stage only sealed members")
        logs_before = len(log.read_text().splitlines())

        def resume(receipt=imported, pin=bundle_pin, release=isolated_release, build=saved_release):
            return invoke(restore_tool, "resume", receipt, pin, release, build, cwd=destination, env=env)

        verified = success(resume())
        check_resume(verified, bundle_pin, saved_release)
        records = [json.loads(line) for line in log.read_text().splitlines()[logs_before:]]
        (record,) = records
        assert record["mode"] == "engine-resume" and record["basename"] == "Egm.Replay.dll"
        assert record["cutDigest"] == CUT and record["quotesDigest"] == sha(fixture_bytes[FIXTURES[0]])
        assert Path(record["cwd"]) != destination and not Path(record["cwd"]).exists()
        assert imported.read_bytes() == raw and release_pin(isolated_release)==saved_release
        assert all((destination / n).read_bytes().startswith(b"DECOY") for n in (*FIXTURES,"checkpoint.json"))
        before_blocked_resume = {path.name: path.stat().st_size for path in destination.iterdir()}
        failed_restore = closed_stdout(restore_tool, "resume", imported, bundle_pin, isolated_release, saved_release,
                                       cwd=destination, env=env)
        check_delivery_failure(failed_restore)
        assert imported.read_bytes() == raw and release_pin(isolated_release) == saved_release
        assert {path.name: path.stat().st_size for path in destination.iterdir()} == before_blocked_resume
        records_after = [json.loads(line) for line in log.read_text().splitlines()[logs_before:]]
        assert [row["mode"] for row in records_after] == ["engine-resume", "engine-resume"]
        initial_count = len(log.read_text().splitlines())
        corrupt = destination / "corrupt.bundle"
        fail(resume(pin="0"*64), b"independent bundle pin")
        fail(resume(build="0"*64), b"separate Release identity")
        for malformed, marker in [(raw[:-1], b"not canonical"), (b" " + raw, b"not canonical"),
                                  (raw.replace(b'"schemaVersion":1',b'"schemaVersion":1,"schemaVersion":1'), b"Duplicate"),
                                  (raw.replace(b'"role":"quotes"',b'"role":"../outside"'), b"member identity")]:
            corrupt.write_bytes(malformed)
            fail(resume(corrupt, pin=sha(malformed)), marker)
        for edit, marker in [(lambda x: x["members"].pop(), b"missing a fixed member"),
                             (lambda x: x["members"].reverse(), b"member identity"),
                             (lambda x: x.update(syntheticOnly=False), b"contract"),
                             (lambda x: x["members"][0].update(bytesBase64="A"*len(x["members"][0]["bytesBase64"])),
                              b"Wrong exact synthetic member"),
                             (lambda x: x.update(path="../outside"), b"contract")]:
            changed = deepcopy(members)
            edit(changed)
            replacement = enc(changed)
            corrupt.write_bytes(replacement)
            fail(resume(corrupt, pin=sha(replacement)), marker)
        # Internally recomputing quote and receipt hashes cannot change the independently frozen members.
        for index in (0, 3):
            changed = deepcopy(members)
            item = changed["members"][index]
            b = base64.b64decode(item["bytesBase64"])
            replacement = b.replace(b'"afterActions":4', b'"afterActions":5') if index == 3 else b.replace(b'"sequence":1',b'"sequence":2',1)
            assert replacement!=b
            item.update(sha256=sha(replacement),bytesBase64=base64.b64encode(replacement).decode("ascii"))
            data = enc(changed)
            corrupt.write_bytes(data)
            fail(resume(corrupt), b"independent bundle pin")
            fail(resume(corrupt, pin=sha(data)), b"member identity")
        bad_build = destination / "changed-release"
        copy_release(isolated_release,bad_build)
        with (bad_build / BUILD[0]).open("ab") as f: f.write(b" ")
        fail(resume(release=bad_build), b"independent Release pin")
        bad_exe = destination / "symlink-release"
        copy_release(isolated_release,bad_exe)
        (bad_exe / BUILD[1]).unlink()
        (bad_exe / BUILD[1]).symlink_to(isolated_release / BUILD[1])
        fail(resume(release=bad_exe), b"refused")
        left = destination / "pending-only"
        left.symlink_to(imported)
        fail(resume(left), b"refused")
        corrupt.write_bytes(b"x" * (16*1024+1))
        fail(resume(corrupt), b"Invalid byte size")
        assert len(log.read_text().splitlines()) == initial_count
        (evidence / "portable-paper-checkpoint.json").write_bytes(enc(verified))
    print("PASS: portable data-only bundle, independent pins, true source removal, fresh actual resume, create-new, explicit EIO and failed/partial stdout outcomes.")


if __name__ == "__main__":
    dll, out = (Path(p).resolve(strict=True) for p in sys.argv[1:])
    verify(dll.parent, out)
