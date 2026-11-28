"""Opt-in local reproducible build of the four Replay files used by the synthetic checkpoint."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

PROTOCOL = "synthetic-paper-release-linux-x64-v1"
SDK = "10.0.403"
RUNTIME = "10.0.14"
RELEASE = ("Egm.Replay.deps.json", "Egm.Replay.dll", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll")
COMPONENTS = ("host", "packs", "sdk", "sdk-manifests", "shared")
REQUIRED = (
    f"host/fxr/{RUNTIME}/libhostfxr.so",
    f"shared/Microsoft.NETCore.App/{RUNTIME}/libcoreclr.so",
    f"sdk/{SDK}/Roslyn/bincore/csc.dll",
    f"sdk/{SDK}/Roslyn/bincore/Microsoft.CodeAnalysis.CSharp.dll",
    f"sdk/{SDK}/MSBuild.dll",
    f"sdk/{SDK}/NuGet.Build.Tasks.dll",
    f"sdk/{SDK}/Sdks/Microsoft.NET.Sdk/tools/net10.0/Microsoft.NET.Build.Tasks.dll",
    f"packs/Microsoft.NETCore.App.Ref/{RUNTIME}/ref/net10.0/System.Runtime.dll",
    f"packs/Microsoft.NETCore.App.Host.linux-x64/{RUNTIME}/runtimes/linux-x64/native/apphost",
)
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
SOURCE = re.compile(r"(global\.json|src/(Egm\.Replay|Egm\.Snapshot)/[A-Za-z0-9_.-]+\.(cs|csproj))\Z")
SOURCE_ROOTS = ("global.json", "src/Egm.Replay", "src/Egm.Snapshot")
# This is a closed package-free build recipe, not a general executor for arbitrary project files.
BUILD_RECIPE = {
    "global.json": "20c93ca7812d0a9825eef71217156f95ab2f4fe5aadfeb22ebc1c24b630018d3",
    "src/Egm.Replay/Egm.Replay.csproj": "ad8a9d8c8f6da4c11719d21412f8880c4655d84862849c4e4c45260c528529e4",
    "src/Egm.Snapshot/Egm.Snapshot.csproj": "3472fccce5613343d3b55f6c2bbc48cbfd3de01f9cf32fd8607b8ac3a7e26395",
}
GIT = "/usr/bin/git"
NCFG = b"<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>\n"


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def capture_file(path, limit, block=False):
    """Bound, refuse aliases, hash exact bytes with no symlink-following on the leaf."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        before = os.fstat(stream.fileno())
        min_size = 0 if block else 1
        need(stat.S_ISREG(before.st_mode) and min_size <= before.st_size <= limit,
             "Expected a bounded regular build member.")
        if not block:
            result = stream.read(limit + 1)
            read = len(result)
        else:
            digest = hashlib.sha256()
            read = 0
            while chunk := stream.read(1 << 20):
                read += len(chunk)
                need(read <= before.st_size, "Toolchain member grew during inventory.")
                digest.update(chunk)
            result = digest.hexdigest()
        after = os.fstat(stream.fileno())
        fingerprint = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        need(read == before.st_size and fingerprint(before) == fingerprint(after),
             "Build member changed while reading.")
        return result, read


def singleton(parent, expected):
    need(parent.is_dir() and not parent.is_symlink() and {p.name for p in parent.iterdir()} == {expected},
         "Select the fixed, separately installed SDK/runtime tree (no alternative version lookup).")


def toolchain(root):
    need(platform.system() == "Linux" and platform.machine() == "x86_64" and sys.byteorder == "little",
         "The reproducible profile is for local Linux x86-64 only.")
    libc = os.confstr("CS_GNU_LIBC_VERSION")
    need(isinstance(libc, str) and re.fullmatch(r"glibc [0-9.]+", libc), "The local glibc platform is required.")
    singleton(root / "sdk", SDK)
    singleton(root / "host" / "fxr", RUNTIME)
    singleton(root / "shared" / "Microsoft.NETCore.App", RUNTIME)

    def descend(path, chain=0):
        need(chain < 18 and not path.is_symlink() and path.is_dir(), "Unexpected SDK member directory or link.")
        for p in sorted(path.iterdir()):
            need(not p.is_symlink(), "SDK member links are not accepted in this profile.")
            if p.is_dir():
                yield from descend(p, chain + 1)
            else:
                yield p

    paths = [root / "dotnet"]
    for part in COMPONENTS:
        for path in descend(root / part):
            need(len(paths) < 12_000, "Toolchain inventory record cap.")
            paths.append(path)
    members = []
    total = 0
    for p in sorted(paths):
        key = p.relative_to(root).as_posix()
        need(re.fullmatch(r"[\x20-\x7e]+", key) and "\\" not in key, "Unsupported toolchain member name.")
        value, size = capture_file(p, 128 << 20, block=True)
        total += size
        need(total <= 800 << 20, "Toolchain inventory byte cap.")
        mode = p.stat(follow_symlinks=False).st_mode
        members.append(dict(path=key, bytes=size, executionBits=mode & 0o111, sha256=value))
    known = {m["path"]: m for m in members}
    need("dotnet" in known and known["dotnet"]["executionBits"] and all(k in known for k in REQUIRED),
         "Required compiler, SDK tasks, runtime, ref pack or apphost missing.")
    inventory = dict(schemaVersion=1, kind="reproduciblePaperToolchainInventory", protocol=PROTOCOL,
                     sdk=SDK, runtime=RUNTIME, platform="linux-x64-little-endian", libc=libc, members=members)
    return inventory, sha(canonical(inventory))


def proc(command, cwd, env, timeout=70):
    r = subprocess.run([str(arg) for arg in command], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, check=False, timeout=timeout)
    if r.returncode != 0:
        brief = (r.stderr + r.stdout)[-2500:].decode("utf-8", errors="replace").strip()
        raise ValueError(f"Local {Path(command[0]).name} step failed (exit {r.returncode}): {brief}")
    need(len(r.stdout) <= 2 << 20, "Local command output byte cap.")
    return r.stdout


def picked_paths(checkout, wanted_commit, wanted_tree):
    need(HEX40.fullmatch(wanted_commit) and HEX40.fullmatch(wanted_tree), "Expected independent commit and tree SHA-1 pins.")
    need((checkout / ".git").is_dir() or (checkout / ".git").is_file(), "Expected a real local Git checkout.")
    env = dict(PATH="/usr/bin:/bin", TZ="UTC", LC_ALL="C", HOME="/nonexistent", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL="/dev/null", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0",
               GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    def git(*args):
        return proc([GIT, "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.filemode=true",
                     "-C", checkout, *args], checkout, env, 20)
    need(Path(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n"))) == checkout,
         "Select the checkout root, not a nested or aliased directory.")
    need(git("rev-parse", "--verify", "HEAD").strip() == wanted_commit.encode("ascii") and
         git("rev-parse", "--verify", f"{wanted_commit}^{{tree}}").strip() == wanted_tree.encode("ascii"),
         "Local checkout does not match the independent exact commit and tree.")
    def pristine():
        need(not git("status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching", "-z"),
             "Reproducible build requires a pristine checkout without untracked or ignored artifacts.")
        flags = git("ls-files", "-v", "-z").split(b"\0")
        need(bool(flags[0]) and all(x.startswith(b"H ") for x in flags[:-1]),
             "Skip-worktree, assume-unchanged and sparse flags do not establish a pristine checkout.")
    pristine()
    paths = []
    inventory = []
    listing = git("ls-tree", "-r", "-z", wanted_commit, "--", *SOURCE_ROOTS)
    for line in listing.rstrip(b"\0").split(b"\0"):
        header, _, path = line.partition(b"\t")
        fields = header.decode("ascii").split(" ")
        name = path.decode("ascii")
        need(len(fields) == 3 and fields[:2] == ["100644", "blob"] and HEX40.fullmatch(fields[2]) and
             SOURCE.fullmatch(name) and len(name) <= 128 and len(paths) < 180,
             "Unsupported or excessive committed build inputs.")
        oid = fields[2]
        size_raw = git("cat-file", "-s", oid).strip()
        need(size_raw.isdigit() and 0 < int(size_raw) <= 128 << 10, "Committed build input byte cap.")
        size = int(size_raw)
        raw = git("cat-file", "blob", oid)
        exact = hashlib.sha1(b"blob " + str(size).encode("ascii") + b"\0" + raw).hexdigest()
        need(len(raw) == size and exact == oid, "Captured source bytes do not match the selected Git blob.")
        local = checkout / name
        need(local.resolve(strict=True) == local and capture_file(local, 128 << 10)[0] == raw,
             "Pristine checkout build bytes differ from the committed Git object.")
        digest = sha(raw)
        if name == "global.json" or name.endswith(".csproj"):
            need(BUILD_RECIPE.get(name) == digest, "The fixed offline SDK/project build recipe changed.")
        paths.append((name, raw))
        inventory.append(dict(path=name, bytes=size, gitBlobSha1=oid, sha256=digest))
    names = {name for name, _ in paths}
    need(len(names) == len(paths) and {"global.json", "src/Egm.Replay/Egm.Replay.csproj",
         "src/Egm.Replay/Program.cs", "src/Egm.Snapshot/Egm.Snapshot.csproj", "src/Egm.Snapshot/SnapshotContract.cs"} <= names,
         "Incomplete committed replay source set.")
    need(wanted_commit.encode("ascii") == git("rev-parse", "--verify", "HEAD").strip(), "Checkout HEAD changed during input capture.")
    pristine()
    return paths, inventory


def path_slot(path):
    # MSBuild property/list delimiters are not part of this local path contract. Spaces are supported.
    need(path.is_absolute() and re.fullmatch(r"[-A-Za-z0-9_./ ]+", str(path)),
         "A build root contains unsupported compiler PathMap delimiters.")
    return path


def fresh_root(parent):
    root = Path(parent)
    names = ("source", "artifacts", "home", "cli", "temp", "data", "config", "cache", "runtime", "packages", "offline-feed")
    for name in names:
        (root / name).mkdir(mode=0o700)
    return root


def run_build(root, tool, files, source_commit):
    s, b = root / "source", root / "artifacts"
    for name, raw in files:
        p = s / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("xb") as f:
            f.write(raw)
    cfg = root / "NuGet.Config"
    cfg.write_bytes(NCFG)
    env = dict(
        PATH=f"{tool}:/usr/bin:/bin", HOME=str(root / "home"), TMPDIR=str(root / "temp"), TZ="UTC", LC_ALL="C",
        DOTNET_ROOT=str(tool), DOTNET_ROOT_X64=str(tool), DOTNET_CLI_HOME=str(root / "cli"),
        DOTNET_MULTILEVEL_LOOKUP="0", DOTNET_ROLL_FORWARD="Disable", DOTNET_NOLOGO="1",
        DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_GENERATE_ASPNET_CERTIFICATE="false",
        DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1", DOTNET_CLI_USE_MSBUILD_SERVER="0",
        DOTNET_EnableDiagnostics="0", NUGET_PACKAGES=str(root / "packages"),
        XDG_DATA_HOME=str(root / "data"), XDG_CONFIG_HOME=str(root / "config"), XDG_CACHE_HOME=str(root / "cache"),
        XDG_RUNTIME_DIR=str(root / "runtime"))
    dotnet = tool / "dotnet"
    need(proc([dotnet, "--version"], s, env).strip() == SDK.encode("ascii"), "The actual selected SDK is not the fixed profile.")
    installed = proc([dotnet, "--list-runtimes"], s, env)
    want = f"Microsoft.NETCore.App {RUNTIME} [{tool}/shared/Microsoft.NETCore.App]".encode()
    need(installed.splitlines().count(want) == 1, "The actual runtime does not match the pinned toolchain root.")
    pathmap = "%2C".join(f"{path_slot(a)}={name}" for a, name in
                         ((s, "/egm-src"), (b / "obj", "/egm-obj"), (b / "bin", "/egm-bin")))
    # Disable automatic MSBuild.rsp and ancestor Directory.Build.rsp before evaluation in BOTH
    # commands; turning off Directory.Build.props/targets does not disable response files.
    # Roslyn's separately automatic source-ancestor .editorconfig/.globalconfig discovery
    # is also disabled; the SDK's generated analyzer configuration is unaffected.
    # Unsupported switches fail the local command before a Release can be published.
    props = ["-noAutoResponse", "--artifacts-path", b, "-p:ImportDirectoryBuildProps=false", "-p:ImportDirectoryBuildTargets=false",
             "-p:ImportDirectoryPackagesProps=false", "-p:DiscoverEditorConfigFiles=false",
             "-p:DiscoverGlobalAnalyzerConfigFiles=false", "-p:EnableSourceControlManagerQueries=false",
             "-p:EnableSourceLink=false", f"-p:SourceRevisionId={source_commit}", "-p:UseSharedCompilation=false",
             "-p:MSBuildEnableWorkloadResolver=false", "-p:NuGetAudit=false", "-p:Deterministic=true",
             "-p:UseAppHost=false", f"-p:PathMap={pathmap}"]
    project = "src/Egm.Replay/Egm.Replay.csproj"
    proc([dotnet, "restore", project, "--configfile", cfg, "--source", root / "offline-feed", *props], s, env)
    proc([dotnet, "build", project, "-c", "Release", "--no-restore", "--warnaserror", *props], s, env)
    release = b / "bin/Egm.Replay/release"
    return {name: capture_file(release / name, 5 << 20)[0] for name in RELEASE}


def build(checkout, commit, tree, tool, expected_toolchain, output):
    need(HEX64.fullmatch(expected_toolchain), "Supply the independently retained toolchain digest.")
    parent = output.parent.resolve(strict=True)
    need(output.name not in ("", ".", "..") and not parent.is_relative_to(checkout) and not parent.is_relative_to(tool),
         "Choose a fresh output directory outside both input roots.")
    target = parent / output.name
    need(not target.exists() and not target.is_symlink(), "Expected a new build output directory.")
    path_slot(parent)
    path_slot(tool)
    inventory, observed = toolchain(tool)
    need(observed == expected_toolchain, "Installed toolchain bytes/platform do not match the independent pin.")
    files, source_members = picked_paths(checkout, commit, tree)
    with TemporaryDirectory(prefix=".egm-reproducible-", dir=parent) as private:
        release = run_build(fresh_root(private), tool, files, commit)
        # A moving trusted installation is unsupported; never certify two inconsistent observations.
        _, again = toolchain(tool)
        need(again == observed, "Toolchain bytes/platform changed across the build.")
        names = "".join(f"{sha(release[name])}  {name}\n" for name in RELEASE).encode("ascii")
        result = dict(schemaVersion=1, kind="reproducibleSyntheticPaperRelease", protocol=PROTOCOL,
                      gitCommit=commit, gitTree=tree, sourceInputsSha256=sha(canonical(source_members)),
                      toolchainSha256=observed, sdk=inventory["sdk"], runtime=inventory["runtime"],
                      platform=inventory["platform"], releaseSha256=sha(names), members=len(RELEASE),
                      syntheticOnly=True, deployed=False)
        # Local output is not a durability guarantee. No receipt before all exact outputs and the routine manifest.
        target.mkdir(mode=0o700)
        for name, raw in (*release.items(), ("release.sha256", names), ("release-manifest.json", canonical(result))):
            with (target / name).open("xb") as dest:
                dest.write(raw)
    return canonical(result)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="mode", required=True)
    info = commands.add_parser("inventory", help="Fingerprint a local toolchain you already trust; no SDK execution.")
    info.add_argument("dotnet_root", type=Path)
    make = commands.add_parser("build", help="Build exact committed inputs and write a new local Replay release.")
    make.add_argument("checkout", type=Path)
    make.add_argument("commit")
    make.add_argument("tree")
    make.add_argument("dotnet_root", type=Path)
    make.add_argument("toolchain_sha256")
    make.add_argument("output", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    try:
        dotnet = args.dotnet_root.resolve(strict=True)
        if args.mode == "inventory":
            inventory, digest = toolchain(dotnet)
            data = canonical(dict(toolchainSha256=digest, inventory=inventory))
        else:
            data = build(args.checkout.resolve(strict=True), args.commit, args.tree, dotnet,
                         args.toolchain_sha256, args.output)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        print(f"Reproducible local paper Release refused: {e}", file=sys.stderr)
        return 1
    try:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    except OSError:
        print("Output delivery failed. A build may have produced a local directory; no usable success receipt was delivered.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
