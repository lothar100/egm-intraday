"""Actual opt-in A/B rebuilds, data-only handoff, exact original-pin native restore, rejects tampered B."""
import argparse
import base64
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / "ops/reproducible_paper_release.py"
RESTORE = ROOT / "ops/portable_paper_checkpoint.py"
MEMBERS = ("Egm.Replay.deps.json", "Egm.Replay.dll", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll")
FIXTURES = ("synthetic-quotes.jsonl", "synthetic-risk-scenario.json", "synthetic-risk-policy.json")
GIT = "/usr/bin/git"
PYTHON = sys.executable
FINAL = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
CUT = "cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def compact(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n"


def run(argv, cwd, env, status=0, error=None, timeout=80):
    r = subprocess.run(list(map(str, argv)), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, check=False, timeout=timeout)
    assert r.returncode == status, (argv, r.returncode, r.stdout[-2048:], r.stderr[-4096:])
    if error is None:
        assert not r.stderr, (argv, r.stderr)
    else:
        assert not r.stdout and error in r.stderr, (argv, r.stdout, r.stderr)
    return r.stdout


def shell_env(folder, kit):
    h, t, cli, runtime = (folder / n for n in ("home", "tmp", "cli", "runtime"))
    for p in (h, t, cli, runtime):
        p.mkdir(mode=0o700)
    return dict(PATH=f"{kit}:/usr/bin:/bin", HOME=str(h), TMPDIR=str(t), DOTNET_CLI_HOME=str(cli),
                DOTNET_ROOT=str(kit), XDG_RUNTIME_DIR=str(runtime), TZ="UTC", LC_ALL="C",
                DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1", PYTHONDONTWRITEBYTECODE="1",
                GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_TERMINAL_PROMPT="0",
                GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
                GIT_AUTHOR_DATE="2026-11-28T00:00:00Z", GIT_COMMITTER_DATE="2026-11-28T00:00:00Z")


def mirror_fixture(directory, env):
    # Sealed, project-owned source from this checkout only. Build inputs are precisely the current
    # project files; no original repo metadata, credentials, local history or prebuilt artifacts.
    material = directory / "material"
    material.mkdir()
    files = ["global.json", "ops/portable_paper_checkpoint.py", "ops/reproducible_paper_release.py",
             *(f"fixtures/{name}" for name in FIXTURES)]
    files += [str(p.relative_to(ROOT)) for proj in ("Egm.Replay", "Egm.Snapshot")
              for p in (ROOT / "src" / proj).iterdir() if p.is_file() and p.suffix in (".cs", ".csproj")]
    for name in files:
        to = material / name
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes((ROOT / name).read_bytes())
    run((GIT, "init", "-q", material), directory, env)
    run((GIT, "add", "--", "."), material, env)
    run((GIT, "-c", "commit.gpgsign=false", "commit", "-qm", "Exact local fixture build inputs (not a GitHub release)"),
        material, env)
    commit = run((GIT, "rev-parse", "HEAD"), material, env).decode().strip()
    tree = run((GIT, "rev-parse", "HEAD^{tree}"), material, env).decode().strip()
    mirror = directory / "private-mirror.git"
    run((GIT, "clone", "-q", "--bare", "--no-local", material, mirror), directory, env)
    shutil.rmtree(material)
    return mirror, commit, tree


def clone(folder, mirror, commit, tree, env):
    folder.mkdir()
    checkout = folder / "checkout source"
    run((GIT, "clone", "-q", "--no-local", mirror, checkout), folder, env)
    assert run((GIT, "rev-parse", "HEAD"), checkout, env).decode().strip() == commit
    assert run((GIT, "rev-parse", "HEAD^{tree}"), checkout, env).decode().strip() == tree
    assert not run((GIT, "status", "--porcelain=v1", "--ignored=matching", "-z"), checkout, env)
    return checkout


def release_check(directory, result, commit, tree, pin):
    assert set(p.name for p in directory.iterdir()) == {*MEMBERS, "release.sha256", "release-manifest.json"}
    manifest = "".join(f"{sha((directory / n).read_bytes())}  {n}\n" for n in MEMBERS).encode("ascii")
    out = json.loads(result)
    assert result == compact(out) == (directory / "release-manifest.json").read_bytes()
    assert manifest == (directory / "release.sha256").read_bytes() and out["releaseSha256"] == sha(manifest)
    assert out["gitCommit"] == commit and out["gitTree"] == tree and out["toolchainSha256"] == pin
    assert out["sdk"] == "10.0.403" and out["runtime"] == "10.0.14" and out["platform"] == "linux-x64-little-endian"
    assert out["members"] == 4 and out["syntheticOnly"] and not out["deployed"]
    assert b"/egm-obj/Egm.Replay/release/Egm.Replay.pdb" in (directory / "Egm.Replay.dll").read_bytes()
    return out["releaseSha256"], {name: sha((directory / name).read_bytes()) for name in MEMBERS}, out


def mutate_kit_copy(kit, bad_kit, inventory):
    """Same physical layout/version, changed actual compiler bytes; never write through a link."""
    for row in inventory["members"]:
        src, dst = kit / row["path"], bad_kit / row["path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(src, dst)
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
            shutil.copy2(src, dst)
    name = "sdk/10.0.403/Roslyn/bincore/csc.dll"
    sibling = bad_kit / name
    forged = sibling.with_suffix(".changed")
    original = sibling.read_bytes()
    with forged.open("xb") as f:
        f.write(original + b"not-the-pinned-compiler")
    forged.chmod(sibling.stat().st_mode & 0o777)
    forged.replace(sibling)  # replacement, not in-place mutation of the trusted installation.
    assert sibling.read_bytes() != (kit / name).read_bytes() == original


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dotnet_root", type=Path)
    cli.add_argument("--ordinary-release", type=Path, help="Optional separately built old-profile negative control")
    args = cli.parse_args()
    kit = args.dotnet_root.resolve(strict=True)
    with TemporaryDirectory(prefix="egm-reproducible-release-proof-") as temporary:
        root = Path(temporary)
        env = shell_env(root, kit)
        raw_inventory = run((PYTHON, ENTRY, "inventory", kit), root, env)
        parsed = json.loads(raw_inventory)
        checked_toolchain_pin = parsed["toolchainSha256"]
        inventory = parsed["inventory"]
        assert raw_inventory == compact(parsed) and sha(compact(inventory)) == checked_toolchain_pin
        assert len(inventory["members"]) > 500
        selected = (
            "dotnet", "sdk/10.0.403/MSBuild.dll", "sdk/10.0.403/Roslyn/bincore/csc.dll",
            "sdk/10.0.403/Sdks/Microsoft.NET.Sdk/tools/net10.0/Microsoft.NET.Build.Tasks.dll",
            "packs/Microsoft.NETCore.App.Ref/10.0.14/ref/net10.0/System.Runtime.dll",
            "shared/Microsoft.NETCore.App/10.0.14/libcoreclr.so",
        )
        actual = {r["path"]: r["sha256"] for r in inventory["members"]}
        for k in selected:
            assert actual[k] == sha((kit / k).read_bytes())
        mirror, commit, tree = mirror_fixture(root, env)
        origin = root / "author independently generated"
        a = clone(origin, mirror, commit, tree, env)
        build_a = origin / "fresh release"
        transfer = root / "data transfer after disconnect"
        transfer.mkdir()
        bundle_a = transfer / "original checkpoint.data"

        def build(c, target, *, git_commit=commit, git_tree=tree, sdk=kit,
                  expected=checked_toolchain_pin, status=0, error=None):
            return run((PYTHON, c / "ops/reproducible_paper_release.py", "build", c,
                        git_commit, git_tree, sdk, expected, target), root, env, status, error, timeout=90)

        bad_output = transfer / "never created"
        build(a, bad_output, git_commit="a"*40, status=1, error=b"exact commit and tree")
        build(a, bad_output, git_tree="b"*40, status=1, error=b"exact commit and tree")
        build(a, bad_output, expected="c"*64, status=1, error=b"toolchain bytes/platform")
        ignored = a / "src/Egm.Replay/obj"
        # Git stores the exact fixture .gitignore from an external process in real checkouts;
        # a test-only local ignore rule exercises ignored compiler-object refusal too.
        (a / ".git/info/exclude").write_text("**/obj/\n", encoding="ascii")
        ignored.mkdir()
        (ignored / "prior-assembly.dll").write_bytes(b"not compiler output")
        build(a, bad_output, status=1, error=b"without untracked or ignored")
        shutil.rmtree(ignored)
        tracked = a / "src/Egm.Replay/Program.cs"
        saved = tracked.read_bytes()
        tracked.write_bytes(saved+b"\n")
        build(a, bad_output, status=1, error=b"without untracked or ignored")
        tracked.write_bytes(saved)
        relative = tracked.relative_to(a)
        run((GIT, "update-index", "--assume-unchanged", "--", relative), a, env)
        tracked.write_bytes(saved+b"\n")
        build(a, bad_output, status=1, error=b"assume-unchanged")
        tracked.write_bytes(saved)
        run((GIT, "update-index", "--no-assume-unchanged", "--", relative), a, env)
        bad_kit = root / "isolated altered toolchain"
        mutate_kit_copy(kit, bad_kit, inventory)
        build(a, bad_output, sdk=bad_kit, status=1, error=b"toolchain bytes/platform")
        shutil.rmtree(bad_kit)
        rejected = root / "different committed build recipe"
        c = clone(rejected, mirror, commit, tree, env)
        recipe = c / "src/Egm.Replay/Egm.Replay.csproj"
        recipe.write_bytes(recipe.read_bytes()+b"\n")
        run((GIT, "-c", "commit.gpgsign=false", "commit", "-qam", "Alter the package-free project recipe"), c, env)
        other_head = run((GIT, "rev-parse", "HEAD"), c, env).decode().strip()
        other_tree = run((GIT, "rev-parse", "HEAD^{tree}"), c, env).decode().strip()
        build(c, bad_output, git_commit=other_head, git_tree=other_tree, status=1, error=b"build recipe changed")
        shutil.rmtree(rejected)
        assert not bad_output.exists()
        pin_a, member_a, manifest_a = release_check(build_a, build(a, build_a), commit, tree, checked_toolchain_pin)
        build(a, build_a, status=1, error=b"new build output")
        assert not run((GIT, "status", "--porcelain=v1", "--ignored=matching", "-z"), a, env)

        pack = run((PYTHON, a / "ops/portable_paper_checkpoint.py", "pack", bundle_a, build_a, pin_a, commit),
                   origin, env)
        made = json.loads(pack)
        assert made["releaseSha256"] == pin_a and made["checkpointSha256"] == CUT and made["dataOnly"]
        pinned_bundle_sha = made["bundleSha256"]
        assert sha(bundle_a.read_bytes()) == pinned_bundle_sha
        archive = json.loads(bundle_a.read_bytes())
        # Exact data roles only, no private toolchain, manifest, compiled artifact, or mutable path.
        assert set(archive) == {"schemaVersion", "protocol", "syntheticOnly", "sourceCommitDeclaration", "releaseSha256", "members"}
        assert archive["releaseSha256"] == pin_a
        assert [r["role"] for r in archive["members"]] == ["quotes", "scenario", "policy", "checkpoint"]
        assert all(set(r) == {"role", "byteCount", "sha256", "bytesBase64"} for r in archive["members"])
        for role, fixture in zip(archive["members"][:3], FIXTURES, strict=True):
            assert base64.b64decode(role["bytesBase64"], validate=True) == (a / "fixtures" / fixture).read_bytes()
        assert sha(base64.b64decode(archive["members"][-1]["bytesBase64"], validate=True)) == CUT
        shutil.rmtree(origin)
        assert not origin.exists() and not a.exists() and not build_a.exists()
        assert {p.name for p in transfer.iterdir()} == {bundle_a.name}

        receiver = root / "totally different receiver"
        b = clone(receiver, mirror, commit, tree, env)  # no B checkout/build until A is gone
        # The private compiler root is staged below receiver. This ancestor response file is
        # not part of either fixture checkout and v1 silently compiled different bytes with it.
        (receiver / "Directory.Build.rsp").write_text("-p:Optimize=false\n", encoding="ascii")
        # Roslyn finds each of these independently from the staged source tree. On the fixed
        # SDK this diagnostic flags existing literal text; either file alone can break v2.
        (receiver / ".editorconfig").write_text(
            "root = true\n[*.cs]\ndotnet_diagnostic.CA1303.severity = error\n", encoding="ascii")
        (receiver / ".globalconfig").write_text(
            "is_global = true\ndotnet_diagnostic.CA1303.severity = error\n", encoding="ascii")
        # The ordinary properties/targets are a separate ambient mechanism. Their imports are
        # suppressed explicitly; these sentinel files are never compiled/executed.
        for name in ("Directory.Build.props", "Directory.Build.targets", "Directory.Packages.props"):
            (receiver / name).write_text("<this-is-not-a-valid-project", encoding="ascii")
        build_b = receiver / "independently rebuilt files"
        pin_b, member_b, manifest_b = release_check(build_b, build(b, build_b), commit, tree, checked_toolchain_pin)
        assert pin_b == pin_a and member_b == member_a and manifest_a == manifest_b
        # If either restore or build accepts an automatic response file, this unknown
        # switch terminates that command. Suppression must cover both, not only optimization.
        (receiver / "Directory.Build.rsp").write_text("-unexpectedScopedResponseMarker\n", encoding="ascii")
        ambient = receiver / "same bytes with malformed response"
        pin_ambient, members_ambient, manifest_ambient = release_check(
            ambient, build(b, ambient), commit, tree, checked_toolchain_pin)
        assert (pin_ambient, members_ambient, manifest_ambient) == (pin_a, member_a, manifest_a)
        assert not run((GIT, "status", "--porcelain=v1", "--ignored=matching", "-z"), b, env)
        isolated = root / "restore process without original source"
        isolated.mkdir()
        helper = isolated / "standalone-receiver.py"
        helper.write_bytes((b / "ops/portable_paper_checkpoint.py").read_bytes())
        (isolated / "synthetic-quotes.jsonl").write_bytes(b"decoy; not original fixture\n")
        rebuilt_bundle = isolated / "from original.data"
        rebuilt_bundle.write_bytes(bundle_a.read_bytes())
        assert sha(rebuilt_bundle.read_bytes()) == pinned_bundle_sha
        shutil.rmtree(b)
        shutil.rmtree(mirror)

        def resume(release, *, status=0, error=None, process_env=env):
            # Caller retains A's pin independent of both the file and regenerated output.
            return run((PYTHON, helper, "resume", rebuilt_bundle, pinned_bundle_sha, release, pin_a),
                       isolated, process_env, status, error)
        received = resume(build_b)
        outcome = json.loads(received)
        assert outcome["releaseSha256"] == pin_a and outcome["resumeReportSha256"] == "af18cf39edda214fd9f4895597429fc8df53ce44980c1f2bf3b22eb846e4883c"
        assert outcome["sourceCommitDeclaration"] == commit and outcome["checkpointSha256"] == CUT
        assert outcome["bundleSha256"] == pinned_bundle_sha and not outcome["accountAuthority"] and outcome["historicalOnly"]
        original, restored, next_state, complete = [outcome[k]["snapshot"] for k in
            ("originalCheckpoint", "restored", "firstNextSnapshot", "terminal")]
        assert original["revision"] == restored["revision"] == 4 and original["state"] == restored["state"]
        assert (restored["state"]["heldUnits"], restored["state"]["contingentBuyUnits"]) == (2, 2)
        assert next_state["revision"] == 5 and next_state["state"]["lastAction"]["id"] == "F2"
        assert (next_state["state"]["heldUnits"], next_state["state"]["contingentBuyUnits"]) == (3, 1)
        assert complete["revision"] == 12 and complete["state"]["complete"] and outcome["finalRiskReportSha256"] == FINAL
        assert resume(build_b) == received and sha(rebuilt_bundle.read_bytes()) == pinned_bundle_sha
        altered = receiver / "forged exact version"
        shutil.copytree(build_b, altered)
        runtime = altered / "Egm.Replay.dll"
        blob = runtime.read_bytes()
        runtime.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
        # Rewrite subordinate checksums too; the original off-packet expected Release pin stays unchanged.
        forgery = "".join(f"{sha((altered / n).read_bytes())}  {n}\n" for n in MEMBERS).encode("ascii")
        (altered / "release.sha256").write_bytes(forgery)
        (altered / "release-manifest.json").write_bytes(compact(dict(manifest_b, releaseSha256=sha(forgery))))
        blocked_tools = isolated / "detect execution"
        blocked_tools.mkdir()
        marker = isolated / "unexpected-dotnet"
        sentinel = blocked_tools / "dotnet"
        sentinel.write_text('#!/bin/sh\nprintf invoked >"$EGM_UNEXPECTED_DOTNET"\nexit 99\n', encoding="ascii")
        sentinel.chmod(0o700)
        denied_env = dict(env, PATH=f"{blocked_tools}:{env['PATH']}", EGM_UNEXPECTED_DOTNET=str(marker))
        resume(altered, status=1, error=b"does not match the independent Release pin", process_env=denied_env)
        if args.ordinary_release is not None:
            resume(args.ordinary_release.resolve(strict=True), status=1, error=b"does not match the independent Release pin",
                   process_env=denied_env)
        assert not marker.exists(), "An unpinned Release reached native execution."

        print("PASS: fixed toolchain byte identity, pristine local Git source and negative compiler/dirty/tree controls.")
        print("PASS: ancestor response/property/package/analyzer files did not alter or stop the verified local build.")
        print("PASS: two real fresh builds; original source and Release gone; data-only pinned restore reached native F2 and r12.")
        # Fixture receipt is for this test invocation, not a peer-supplied manifest or real account truth.
        print(compact(dict(kind="reproducibleSyntheticCheckpointProof", members=4, primaryBuilds=2, extraAmbientControlBuilds=1, originalUnavailable=True,
                           releaseSha256=pin_a, originalCheckpointSha256=CUT, toolchainSha256=checked_toolchain_pin,
                           riskSha256=FINAL, firstNextAction="F2", terminalRevision=12,
                           syntheticOnly=True, accountAuthority=False)).decode("ascii"), end="")


if __name__ == "__main__":
    main()
