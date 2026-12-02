"""Explicit clean-checkout offline regression for the private synthetic shadow view."""
from pathlib import Path
import errno
import hashlib
import json
import os
import platform
import re
import selectors
import signal
import socket
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve(strict=True).parent
ROOT = HERE.parents[1]
FIXTURES = {
    "quotes": ("fixtures/synthetic-quotes.jsonl", 5105, "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"),
    "scenario": ("fixtures/synthetic-same-run-paper-v1.json", 449, "a29ba1aa4271aaebb5f40e36660bef0039128bbf0d4c5563218b0a92ab78742e"),
    "policy": ("fixtures/synthetic-same-run-policy-v1.json", 224, "10fe325bf4c39b5db732108924d1c5f8e26d7a9aec0c0d3efc5c83fdcb4d5673"),
    "legacy-receipts": ("fixtures/synthetic-same-run-receipts-v1.json", 11078, "9045f1b7754db69c699d41ae1335aedbe864e73aa0cdc5e253e90fb82d45511e"),
}
SNAPSHOT_PIPE_ROLES = ("quotes", "scenario", "policy")
SAME_RUN_REPORT_ROLES = (*SNAPSHOT_PIPE_ROLES, "legacy-receipts")
RESOURCES = {
    "replay": ("replay", "Egm.Replay", "src/Egm.Replay/Egm.Replay.csproj"),
    "ordinary": ("ordinary", "Egm.Omarchy.Preview", "src/Egm.Omarchy.Preview/Egm.Omarchy.Preview.csproj"),
    "opted": ("shadow-advisory-evidence", "Egm.Omarchy.Preview", "src/Egm.Omarchy.Preview/Egm.Omarchy.Preview.csproj"),
    "witness": ("witness", "ShadowEvidenceWitness", "tests/shadow_advisory/ShadowEvidenceWitness.csproj"),
}
PIN = "112c5bc286905e934e517ee8b6895bd7b712c9182024693b48ed5fd8ef038d8a"
GIT_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_OPTIONAL_LOCKS": "0"}

def need(ok, msg):
    if not ok:
        raise ValueError(msg)

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def dump(path, value):
    with path.open("xb") as out:
        out.write((json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8"))

def no_ip():
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            with socket.socket(family, socket.SOCK_STREAM):
                raise ValueError("Both IP socket families must be denied by the inherited sandbox.")
        except PermissionError as e:
            need(e.errno in (errno.EPERM, errno.EACCES), "No confirmed inherited no-IP policy.")

def absolute(raw):
    p = Path(raw)
    need(p.is_absolute() and str(p) == raw and p != Path("/") and
         len(os.fsencode(raw)) <= 4095 and not any(ord(x) < 32 or ord(x) == 127 for x in raw),
         "Expected one canonical absolute path.")
    return p

def regular(p, cap):
    s = p.lstat()
    need(p.resolve(strict=True) == p and stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and 0 < s.st_size <= cap,
         "A required role is not a bounded regular physical file.")
    with p.open("rb") as fd:
        b = fd.read(cap + 1)
        ss = os.fstat(fd.fileno())
    need(len(b) == s.st_size and (ss.st_dev, ss.st_ino, ss.st_size, ss.st_mtime_ns, ss.st_ctime_ns) ==
         (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns), "A required role changed during its read.")
    return b, s

def literal_pins():
    raw, _ = regular(HERE / "literal-role-pins.sha256", 4096)
    need(sha(raw) == PIN and raw.endswith(b"\n"), "Literal manifest SHA differs.")
    rows = re.findall(rb"([0-9a-f]{64})  ([a-zA-Z0-9.-]{1,48})\n", raw)
    need(b"".join(h + b"  " + n + b"\n" for h, n in rows) == raw and len(rows) == 22,
         "Literal manifest inventory is malformed.")
    names = [n.decode("ascii") for _, n in rows]
    need(names == sorted(set(names)) and {a.name for a in (HERE / "literals").iterdir()} == set(names),
         "Expected the closed ordered literal inventory.")
    for digest, n in rows:
        data, _ = regular(HERE / "literals" / n.decode("ascii"), 8192)
        need(sha(data).encode("ascii") == digest, "A frozen literal SHA differs.")
    return raw

def fixture_bindings(keys):
    values = {}
    for role in keys:
        relative, n, h = FIXTURES[role]
        file = ROOT / relative
        b, _ = regular(file, n)
        need(len(b) == n and sha(b) == h, "An independent existing native fixture pin differs.")
        values[role] = {"relativePath": relative, "path": str(file), "bytes": n, "sha256": h}
    return values

def source_identity():
    def git(*argv):
        r = subprocess.run(["/usr/bin/git", "-C", str(ROOT), *argv], env=GIT_ENV, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        need(r.returncode == 0 and not r.stderr and len(r.stdout) <= 32768, "Could not verify exact local source.")
        return r.stdout
    need(not git("status", "--porcelain", "--untracked-files=all"), "A clean source checkout is required.")
    ids = git("rev-parse", "HEAD", "HEAD^{tree}").decode("ascii").splitlines()
    need(len(ids) == 2 and all(re.fullmatch(r"[0-9a-f]{40}", x) for x in ids), "Need commit and complete tree identity.")
    for _, _, project in RESOURCES.values():
        pl = (ROOT / project).parent
        need(not any((pl / name).exists() or (pl / name).is_symlink() for name in ("bin", "obj")),
             "Build only from a clean checkout without local project artifacts.")
    return dict(commit=ids[0], tree=ids[1])

def owned_process(argv, name, out, env, seconds, caps):
    """Observe both actual physical pipe EOF and the same owned child wait."""
    folder = out / name
    folder.mkdir(mode=0o700)
    start = time.monotonic_ns()
    child = subprocess.Popen(list(map(str, argv)), env=env, cwd=ROOT, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    eof = [False, False]
    received = [bytearray(), bytearray()]
    reason = None
    try:
        deadline = time.monotonic() + seconds
        with selectors.DefaultSelector() as sel:
            sel.register(child.stdout, selectors.EVENT_READ, 0)
            sel.register(child.stderr, selectors.EVENT_READ, 1)
            while sel.get_map():
                remaining = deadline - time.monotonic()
                need(remaining > 0, "Owned worker reached a stream deadline.")
                ready = sel.select(remaining)
                need(bool(ready), "Owned worker had no terminal before deadline.")
                for event, _ in ready:
                    k = event.data
                    raw = os.read(event.fileobj.fileno(), min(8192, caps[k] + 1 - len(received[k])))
                    if not raw:
                        eof[k] = True
                        sel.unregister(event.fileobj)
                    else:
                        received[k] += raw
                        need(len(received[k]) <= caps[k], "Owned worker exceeded a stream cap.")
        child.wait(timeout=max(.05, deadline - time.monotonic()))
    except (ValueError, OSError, subprocess.TimeoutExpired) as e:
        reason = type(e).__name__
        if child.poll() is None:
            # Only a process group just created and still owned by this driver.
            os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=5)
    finally:
        child.stdout.close()
        child.stderr.close()
        for key, raw in zip(("stdout", "stderr"), received, strict=True):
            (folder / key).write_bytes(raw)
        dump(folder / "terminal.json", {"argv": list(map(str, argv)), "pid": child.pid, "wait": child.returncode,
             "startMonoNs": start, "endMonoNs": time.monotonic_ns(), "stdoutEOF": eof[0], "stderrEOF": eof[1],
             "stdoutN": len(received[0]), "stderrN": len(received[1]),
             "stdoutSha256": sha(received[0]), "stderrSha256": sha(received[1]), "captureFailure": reason})
    need(reason is None and all(eof) and child.returncode == 0, "Owned command failed; see its retained terminal.")
    return bytes(received[0]), bytes(received[1])

def artifact_path(out, role):
    home, app, _ = RESOURCES[role]
    return out / "artifacts" / home / "bin" / app / "release"

def build(dotnet, out, env):
    graph = {}
    for role, (scope, assembly, project) in RESOURCES.items():
        base = out / "artifacts" / scope
        options = [f"-p:ArtifactsPath={base}", "-p:UseArtifactsOutput=true", "-m:1", "-nr:false"]
        flags = ["-p:EgmShadowAdvisoryEvidence=true"] if role == "opted" else []
        restore, err = owned_process([dotnet, "restore", ROOT / project, "--configfile", out / "NuGet.Config",
                                      "-p:NuGetAudit=false", "-p:RestoreIgnoreFailedSources=false", *options, *flags],
                                     role + "-restore", out, env, 55, (2 << 20, 256 << 10))
        need(not err and bool(restore), "Unexpected isolated restore diagnostics.")
        log = out / (role + "-build-msbuild.log")
        text, err = owned_process([dotnet, "build", ROOT / project, "-c", "Release", "--no-restore",
                                   "-p:UseSharedCompilation=false", "--warnaserror", *options, *flags,
                                   "-fl", f"-flp:LogFile={log};Verbosity=diagnostic"], role + "-build", out, env,
                                  90, (2 << 20, 256 << 10))
        need(not err and b"Build succeeded." in text, "Unexpected isolated build diagnostics.")
        full, _ = regular(log, 32 << 20)
        text = full.decode("utf-8")
        compiler = {}
        for m in re.finditer(r'Task "Csc" \(TaskId:(\d+)\)', text):
            end = text.index(f'Done executing task "Csc". (TaskId:{m[1]})', m.end())
            block = text[m.start():end]
            arr = next(a for a in block.splitlines() if "Task Parameter:OutputAssembly=" in a)
            output = Path(arr.split("=", 1)[1].rsplit(" (TaskId:", 1)[0])
            unit = output.stem
            need(unit not in compiler and output == base / "obj" / unit / "release" / (unit + ".dll"),
                 "Compiler role did not stay in its scoped output root.")
            extra = "ShadowAdvisoryMailbox.cs" in block
            need(extra == (role == "opted" and unit == assembly), "Unexpected private source inclusion.")
            compiler[unit] = {"compilerBlockSha256": sha(block.encode("utf-8")), "privateMailbox": extra,
                              "relativeArtifact": str(output.relative_to(out))}
        need(set(compiler) == ({assembly} if role == "witness" else {assembly, "Egm.Snapshot"}),
             "Unexpected isolated build graph.")
        actual_assets = set(base.rglob("project.assets.json"))
        need(actual_assets == {base / "obj" / a / "project.assets.json" for a in compiler}, "Restore graph differs.")
        dirs = artifact_path(out, role)
        roles = [dirs / (assembly + suffix) for suffix in (".dll", ".deps.json", ".runtimeconfig.json")]
        if role != "witness":
            roles.append(dirs / "Egm.Snapshot.dll")
        files = {}
        for p in roles + sorted(actual_assets):
            b, s = regular(p, 16 << 20)
            if role in ("ordinary", "opted") and p.name == "Egm.Omarchy.Preview.dll":
                need(len(b) <= 1_048_575, "Existing Preview payload limit exceeded.")
            files[str(p.relative_to(out))] = {"bytes": len(b), "sha256": sha(b), "device": s.st_dev, "inode": s.st_ino}
        graph[role] = {"compiler": compiler, "roles": files}
    ids = [(value["device"], value["inode"]) for record in graph.values() for value in record["roles"].values()]
    need(len(set(ids)) == len(ids), "Build role identities alias each other.")
    dump(out / "build-roles.json", graph)

def main():
    need(sys.version_info >= (3, 11) and sys.flags.isolated and sys.flags.dont_write_bytecode and not sys.flags.optimize,
         "Run with Python 3.11+ and -I -B.")
    need(sys.platform == "linux" and platform.machine() == "x86_64", "Use the bounded Linux x64 offline fixture environment.")
    need(len(sys.argv) == 5 and sys.argv[1] == "--dotnet" and sys.argv[3] == "--out",
         "Usage: python3 -I -B tests/shadow_advisory/run_offline.py --dotnet ABS_LOCAL_DOTNET --out ABS_NEW_PRIVATE_EVIDENCE")
    no_ip()
    dotnet, out = absolute(sys.argv[2]), absolute(sys.argv[4])
    need(dotnet.name == "dotnet" and ":" not in str(dotnet.parent) and dotnet.resolve(strict=True) == dotnet and dotnet.is_file() and os.access(dotnet, os.X_OK),
         "Select a physical executable from a local .NET SDK.")
    need(out.parent.resolve(strict=True) == out.parent and out.parent.is_dir() and
         not out.is_relative_to(ROOT) and not out.exists() and not out.is_symlink(), "Use a fresh physical evidence root outside the checkout.")
    lit = literal_pins()
    initial = fixture_bindings(SAME_RUN_REPORT_ROLES)
    scope = source_identity()
    out.mkdir(mode=0o700)
    for directory in ("home", "packages", "xdg", "tmp", "artifacts"):
        (out / directory).mkdir(mode=0o700)
    env = {"HOME": str(out / "home"), "DOTNET_CLI_HOME": str(out / "home"), "NUGET_PACKAGES": str(out / "packages"),
           "XDG_RUNTIME_DIR": str(out / "xdg"), "TMPDIR": str(out / "tmp"), "DOTNET_ROOT": str(dotnet.parent),
           "PATH": str(dotnet.parent) + ":/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", "TZ": "UTC",
           "DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
           "DOTNET_NOLOGO": "1", "DOTNET_CLI_USE_MSBUILD_SERVER": "0", "DOTNET_MULTILEVEL_LOOKUP": "0"}
    dump(out / "preflight.json", dict(source=scope, literalSha256=sha(lit), repoFixtures=initial,
                                    inheritedIPv4Denied=True, inheritedIPv6Denied=True))
    (out / "NuGet.Config").write_bytes(b"<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>\n")
    version, err = owned_process([dotnet, "--version"], "sdk", out, env, 10, (1024, 1024))
    need(not err and bool(re.fullmatch(rb"10\.0\.[0-9]{3}\n", version)), "Select an existing supported stable .NET 10 SDK.")
    build(dotnet, out, env)
    raw, err = owned_process([sys.executable, "-I", "-B", HERE / "witness_arms.py", str(out), str(dotnet)],
                             "focused", out, env, 100, (1 << 20, 1 << 20))
    need(not err and bool(raw) and source_identity() == scope, "Focus terminal or clean source identity differs.")
    dump(out / "qualified-focused.json", dict(source=scope, actualFocusedStdoutSha256=sha(raw), literalSha256=sha(lit)))
    sys.stdout.buffer.write(raw)

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.TimeoutExpired) as e:
        print("Shadow advisory offline check stopped: " + str(e), file=sys.stderr)
        sys.exit(1)
