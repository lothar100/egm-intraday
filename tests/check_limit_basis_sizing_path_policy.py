#!/usr/bin/env python3
"""Check only the read-only build path policy in a private dummy tree.

This never gives a refused path to restore, build, or any write-capable
project target. The approved verifier runs actual ordinary builds separately.
"""
from pathlib import Path
import hashlib
import os
import stat
import subprocess
import sys

host, policy, scratch = sys.argv[1:]
work = Path(scratch).resolve()
work.mkdir(mode=0o700)
checkout = work / "dummy-source"
outside = work / "output"
foreign = work / "dummy-neighbor"
checkout.mkdir()
outside.mkdir()
foreign.mkdir()
(checkout / "sentinel.txt").write_bytes(b"unchanged dummy sources\n")
(foreign / "sentinel.txt").write_bytes(b"unchanged dummy neighbor\n")

def need(ok, msg):
    if not ok:
        raise AssertionError(msg)

def state():
    rows = {}
    for root in (checkout, outside, foreign):
        for p, dirs, files in os.walk(root, followlinks=False):
            for name in dirs + files:
                child = Path(p) / name
                s = child.lstat()
                content = None
                if stat.S_ISLNK(s.st_mode):
                    content = child.readlink().as_posix()
                elif stat.S_ISREG(s.st_mode):
                    content = hashlib.sha256(child.read_bytes()).hexdigest()
                rows[str(child)] = (s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_nlink, content)
    return rows

def validate(tag, root, *paths, verdict="refused", source=checkout):
    before = state()
    p = subprocess.run([host, policy, str(source), str(root), *map(str, paths)],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12, check=False)
    output = work / f"{tag}.status"
    output.write_bytes(p.stdout)
    need((p.returncode, p.stderr, p.stdout) == (0, b"", (verdict + "\n").encode("ascii")), tag)
    need(state() == before, (tag, "read-only policy mutated the dummy tree"))

tag = "limit-basis-sizing-optin"
canonical = outside / "canonical" / tag
validate("fresh-suffix", canonical, canonical / "obj" / "project.assets.json", verdict="admitted")
canonical.mkdir(parents=True)
(canonical / "obj").mkdir()
(canonical / "obj" / "project.assets.json").write_bytes(b"dummy regular object\n")
validate("existing-ordinary", canonical, canonical / "obj" / "project.assets.json",
         str(canonical / "bin") + "/", verdict="admitted")
validate("inside", checkout / tag, checkout / tag / "obj")
validate("escaped-declaration", canonical, foreign / "obj")
validate("ambiguous-declaration", canonical, str(canonical) + "//obj")
validate("relative-root", tag, canonical / "obj")

# All aliases below are inputs only to the pure validator; these are unrelated dummy trees.
direct = outside / "direct"
direct.mkdir()
(direct / tag).symlink_to(foreign, target_is_directory=True)
validate("direct-link", direct / tag, direct / tag / "obj")
ancestor = outside / "ancestor"
ancestor.symlink_to(foreign, target_is_directory=True)
validate("ancestors-and-missing-suffix", ancestor / "not-created" / tag, ancestor / "not-created" / tag / "obj")
dangling = outside / "dangling"
dangling.mkdir()
(dangling / tag).symlink_to(work / "absent-target")
validate("dangling-root", dangling / tag, dangling / tag / "obj")
source_alias = work / "dummy-source-alias"
source_alias.symlink_to(checkout, target_is_directory=True)
validate("source-alias", canonical, canonical / "bin", source=source_alias)
replacement = canonical / "bin"
replacement.symlink_to(work / "absent-bin")
validate("dangling-descendant", canonical, canonical / "obj" / "project.assets.json")
replacement.unlink()
for project in ("Egm.LimitBasisSizingEvidence", "Egm.Replay", "Egm.Snapshot", "Egm.SyntheticEntryRules"):
    lane = canonical / "obj" / project
    lane.symlink_to(foreign, target_is_directory=True)
    validate("dummy-descendant-" + project, canonical, canonical / "bin" / "expected")
    lane.unlink()
hard = canonical / "obj" / "hard"
os.link(foreign / "sentinel.txt", hard)
validate("shared-regular-inode", canonical, canonical / "bin")
hard.unlink()
fifo = canonical / "obj" / "special"
os.mkfifo(fifo)
validate("special-node", canonical, canonical / "bin")
fifo.unlink()
validate("post-check-clean", canonical, canonical / "obj" / "project.assets.json", verdict="admitted")
print("Sizing path policy: 18 read-only dummy validations, no alias passed to a build target.")
