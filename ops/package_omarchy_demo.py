"""Create a deterministic portable capsule from independently pinned, existing offline demo bytes."""
import argparse
import base64
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

# The source check includes ignored artifacts. Importing the trusted local protocol must leave no cache.
sys.dont_write_bytecode = True
from omarchy_paced_stream import (BUILD_SLOTS, CAPSULE_LIMIT, DECODED_LIMIT, PHASE_LIMIT, CapsuleProfile,
                                 Cancelled, build_manifest, cancellation, canonical_capsule, capsule_layout, emit,
                                 hex_pin, owned_child, read_bounded, sha256)

ROOT = Path(__file__).resolve().parents[1]
GIT = "/usr/bin/git"
PASS = rb"PASS: [1-9][0-9]{0,4} synthetic suites; no real-market, brokerage, service or desktop verification\.\n"


class UncertainPublication(Exception):
    """The requested name may now exist; do not overwrite it or derive a trusted pin from it."""


def clean_origin(root, commit, tree, check, *, suite=False, profile=None):
    profile, fixtures, _ = capsule_layout(suite=suite, profile=profile)
    if not hex_pin(commit, 40) or not hex_pin(tree, 40):
        raise ValueError("supply the independently expected origin commit and tree")
    # Match only the selected local Git checkout. Never lazy-fetch missing objects or run fsmonitor.
    env = dict(PATH="/usr/bin:/bin", TZ="UTC", LC_ALL="C", HOME="/nonexistent",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_TERMINAL_PROMPT="0",
               GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")

    def git(*arguments, limit=4096):
        with owned_child([GIT, "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.filemode=true",
                          "-c", "core.untrackedCache=false", *arguments], root, env, check, limit) as io:
            io.wait_until(io.done, time.monotonic() + PHASE_LIMIT)
            if io.child.returncode or io.errors:
                raise ValueError("could not verify the trusted local origin with Git")
            return bytes(io.output)

    if (git("rev-parse", "--show-toplevel") != os.fsencode(root) + b"\n" or
            git("rev-parse", "--verify", "HEAD^{commit}") != (commit + "\n").encode("ascii") or
            git("rev-parse", "--verify", "HEAD^{tree}") != (tree + "\n").encode("ascii")):
        raise ValueError("origin checkout does not match the expected commit and tree")
    if git("status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching", "--ignore-submodules=none", "-z"):
        raise ValueError("origin checkout must be clean, including ignored and untracked files")
    flags = git("ls-files", "-v", "-z", limit=256 * 1024).split(b"\0")
    if not flags[0] or flags[-1] or any(not field.startswith(b"H ") for field in flags[:-1]):
        raise ValueError("origin checkout has masked worktree entries")
    # Exact portable inputs must be tracked, not merely added through a different ignored view.
    tracked = {field[2:] for field in flags[:-1]}
    relevant = {"ops/package_omarchy_demo.py", "ops/omarchy_paced_stream.py",
                *(f"fixtures/{name}" for name, _, _ in fixtures)}
    if profile is CapsuleProfile.SUITE:
        relevant.update(("ops/package_omarchy_suite.py", "ops/omarchy_explorer_history.py", "ops/omarchy_demo.py"))
    if profile is CapsuleProfile.JOINT:
        relevant.update(("ops/package_omarchy_joint.py", "ops/omarchy_joint_paper.py",
                         "ops/omarchy_explorer_history.py", "ops/omarchy_demo.py"))
    if not {name.encode("ascii") for name in relevant} <= tracked:
        raise ValueError("origin checkout lacks a tracked portable input")


def release_members(evidence, expected, check):
    if not hex_pin(expected):
        raise ValueError("supply the independently retained, already tested build manifest SHA-256")
    recorded = read_bounded(evidence / "demo-build.sha256", 4096)
    if sha256(recorded) != expected:
        raise ValueError("origin build manifest does not match the independently retained tested build")
    if not re.fullmatch(PASS, read_bounded(evidence / "PASS", 256)):
        raise ValueError("origin offline run has no expected completion marker")
    inventory = {}
    for _, relative, app, name, _ in BUILD_SLOTS:
        folder = (evidence / relative).parent
        inventory.setdefault(folder, set()).update((name, app, f"{app}.pdb", "Egm.Snapshot.pdb"))
    for folder, allowed in inventory.items():
        check()
        if folder.resolve(strict=True) != folder:
            raise ValueError("portable build member parents must be real directories")
        # The guarded build may also emit its apphost and debug symbols. Never include them.
        with os.scandir(folder) as items:
            for item in items:
                if item.name not in allowed or not item.is_file(follow_symlinks=False):
                    raise ValueError("unexpected file in the observed portable build directory")
    result = {}
    for slot, relative, _, _, ceiling in BUILD_SLOTS:
        check()
        result[slot] = read_bounded(evidence / relative, ceiling)
    if build_manifest(result) != recorded:
        raise ValueError("captured real build files differ from the exact retained manifest")
    return result


def make_capsule(root, evidence, commit, tree, expected, check, *, suite=False, profile=None):
    profile, fixtures, members_spec = capsule_layout(suite=suite, profile=profile)
    clean_origin(root, commit, tree, check, profile=profile)
    contents = release_members(evidence, expected, check)
    if (root / "fixtures").resolve(strict=True) != root / "fixtures":
        raise ValueError("portable fixture directory must not alias another path")
    for name, size, digest in fixtures:
        check()
        data = read_bounded(root / "fixtures" / name, size)
        if len(data) != size or sha256(data) != digest:
            kind = {CapsuleProfile.PACED: "same-run", CapsuleProfile.SUITE: "suite", CapsuleProfile.JOINT: "joint"}
            raise ValueError(f"portable origin fixture is not the fixed {kind[profile]} input")
        contents[name] = data
    if sum(map(len, contents.values())) > DECODED_LIMIT:
        raise ValueError("portable demo decoded input exceeds its byte ceiling")
    members = []
    for name, _ in members_spec:
        check()
        data = contents[name]
        members.append(dict(name=name, bytes=len(data), sha256=sha256(data),
                            data=base64.b64encode(data).decode("ascii")))
    payload = canonical_capsule(dict(schemaVersion=1, kind=profile.value,
                                    sourceCommit=commit,
                                    sourceTree=tree, buildManifestSha256=expected, members=members))
    if len(payload) > CAPSULE_LIMIT:
        raise ValueError("portable capsule exceeds its encoded byte ceiling")
    clean_origin(root, commit, tree, check, profile=profile)
    return payload


def install_new(path, payload, check):
    parent = path.parent.resolve(strict=True)
    target = parent / path.name
    if path.name in ("", ".", "..") or target.is_relative_to(ROOT):
        raise ValueError("choose a new capsule filename outside the source checkout")
    fd, name = tempfile.mkstemp(prefix=".egm-omarchy-capsule-", dir=parent)
    pending = Path(name)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        check()
        try:
            os.link(pending, target, follow_symlinks=False)
        except FileExistsError:
            raise ValueError("the portable capsule destination already exists") from None
        except OSError as error:
            raise UncertainPublication("exclusive link") from error
        step = "pending-file cleanup"
        try:
            pending.unlink()
            step = "directory sync"
            directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError as error:
            raise UncertainPublication(step) from error
    finally:
        try:
            pending.unlink(missing_ok=True)
        except OSError:
            # No cancellation/error may roll back or modify a visible target.
            pass


def package(args, check, *, suite=False, profile=None):
    profile, _, _ = capsule_layout(suite=suite, profile=profile)
    evidence = args.evidence.resolve(strict=True)
    if evidence.is_relative_to(ROOT):
        raise ValueError("select the previously validated offline evidence outside the source checkout")
    capsule = make_capsule(ROOT, evidence, args.source_commit, args.source_tree, args.build_sha256, check, profile=profile)
    install_new(args.output, capsule, check)
    receipt_kind = {
        CapsuleProfile.PACED: "egmPortableOmarchyCapsuleCreated",
        CapsuleProfile.SUITE: "egmPortableOmarchySuiteCreated",
        CapsuleProfile.JOINT: "egmPortableOmarchyJointCreated",
    }[profile]
    receipt = canonical_capsule(dict(kind=receipt_kind, schemaVersion=1,
                                     capsuleSha256=sha256(capsule), bytes=len(capsule),
                                     buildManifestSha256=args.build_sha256,
                                     sourceCommit=args.source_commit, sourceTree=args.source_tree))
    try:
        emit(sys.stdout.fileno(), receipt, check)
    except (OSError, ValueError) as error:
        raise ValueError("capsule was created, but its success receipt was not delivered; do not overwrite") from error
    check()
    return 0


def main(*, suite=False, profile=None):
    profile, _, _ = capsule_layout(suite=suite, profile=profile)
    description = {
        CapsuleProfile.PACED: __doc__,
        CapsuleProfile.SUITE: "Package both independently pinned offline demos into one portable suite.",
        CapsuleProfile.JOINT: "Package the verified combined paper demo into one portable Joint capsule.",
    }[profile]
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("evidence", type=Path, help="output directory from an already successful trusted offline run")
    parser.add_argument("output", type=Path, help="new local capsule filename outside the checkout")
    parser.add_argument("source_commit")
    parser.add_argument("source_tree")
    parser.add_argument("build_sha256", help="independently retained hash of that exact tested build manifest")
    args = parser.parse_args()
    try:
        with cancellation() as check:
            try:
                return package(args, check, profile=profile)
            except UncertainPublication as error:
                message = f"Portable capsule publication uncertain after {error}; the name may exist, never repin it."
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                message = f"Portable Omarchy export refused: {error}"
            try:
                emit(sys.stderr.fileno(), (message + "\n").encode("utf-8", errors="replace"), check)
            except (OSError, ValueError):
                pass
            check()
            return 1
    except Cancelled as error:
        return error.args[0]


if __name__ == "__main__":
    sys.exit(main())
